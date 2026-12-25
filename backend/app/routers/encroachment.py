"""Parcel-level encroachment / spatial discrepancy analysis."""
from __future__ import annotations

import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..schemas import EncroachmentRequest
from ..services import parcels as parcel_svc
from ..services import pipeline

router = APIRouter(prefix="/api/encroachment", tags=["Encroachment"])


@router.post("/analyze", status_code=202)
def analyze(payload: EncroachmentRequest, background: BackgroundTasks,
            db: Session = Depends(get_db)):
    if not db.execute(text("SELECT 1 FROM property_monitor.land_parcels WHERE id=:i"),
                      {"i": payload.parcel_id}).scalar():
        raise HTTPException(404, f"parcel {payload.parcel_id} not found")
    n_regions = db.execute(text("""SELECT count(*) FROM property_monitor.change_regions
                                    WHERE status IN ('candidate','pending_review')""")).scalar()
    if not n_regions:
        raise HTTPException(
            409, "No candidate change regions exist yet. Run change detection first so there is "
                 "something to intersect the parcel with.")
    job_id = pipeline.create_job(db, "encroachment_analysis", payload.model_dump())

    def _run(jid: int):
        s = SessionLocal()
        try:
            pipeline.update_job(s, jid, progress=40, stage="PostGIS intersection in metric CRS")
            res = parcel_svc.analyse_parcel(
                s, payload.parcel_id, payload.change_region_ids or [],
                tolerance_m=payload.tolerance_m, metric_crs=payload.metric_crs)
            pipeline.update_job(s, jid, progress=100, stage="done", status="completed", result=res)
        except Exception as exc:
            pipeline.fail_job(s, jid, exc)
        finally:
            s.close()

    background.add_task(_run, job_id)
    return {"job_id": job_id, "status": "running", "poll_url": f"/api/satellite/jobs/{job_id}"}


@router.post("/analyze-sync")
def analyze_sync(payload: EncroachmentRequest, db: Session = Depends(get_db)):
    """Synchronous variant — used by the demo script and tests where the parcel
    set is small enough to answer immediately."""
    try:
        return parcel_svc.analyse_parcel(
            db, payload.parcel_id, payload.change_region_ids or [],
            tolerance_m=payload.tolerance_m, metric_crs=payload.metric_crs)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@router.get("/results")
def results(status: str | None = None, parcel_id: int | None = None,
            db: Session = Depends(get_db)):
    clauses, params = [], {}
    if status:
        clauses.append("d.status=:s"); params["s"] = status
    if parcel_id:
        clauses.append("d.parcel_id=:p"); params["p"] = parcel_id
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(text(f"""
        SELECT d.id, d.parcel_id, lp.external_id AS parcel_external_id,
               lp.parcel_category, lp.is_demonstration, d.analysis_type, d.metric_crs, d.tolerance_m,
               d.parcel_area_sqm, d.overlap_area_sqm, d.beyond_tolerance_sqm, d.affected_pct,
               d.status, d.change_region_id, c.change_type, c.confidence AS region_confidence,
               d.provenance, d.created_at
          FROM property_monitor.discrepancy_results d
          JOIN property_monitor.land_parcels lp ON lp.id=d.parcel_id
          LEFT JOIN property_monitor.change_regions c ON c.id=d.change_region_id
          {where} ORDER BY d.overlap_area_sqm DESC LIMIT 500"""), params).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["created_at"] = d["created_at"].isoformat() if d["created_at"] else None
        is_pub = parcel_svc.is_public_parcel_category(d.get("parcel_category"))
        d["is_public_land"] = is_pub
        d["triage_priority"] = (
            "high"
            if is_pub
            and d.get("change_type") in ("newly_detected_builtup", "expanded_builtup")
            and d.get("status") in ("potential_discrepancy", "pending_review")
            else "normal"
        )
        out.append(d)
    totals = {
        "count": len(out),
        "total_overlap_sqm": round(sum(x["overlap_area_sqm"] or 0 for x in out), 2),
        "potential_discrepancies": sum(1 for x in out if x["status"] == "potential_discrepancy"),
        "verified_overlaps": sum(1 for x in out if x["status"] == "verified_overlap"),
        "pending_review": sum(1 for x in out if x["status"] == "pending_review"),
        "public_land_high_priority": sum(1 for x in out if x["triage_priority"] == "high"),
    }
    return {"results": out, "totals": totals}


@router.get("/spillovers")
def spillovers(
    aoi_id: int | None = None,
    min_parcels: int = Query(2, ge=2, le=20),
    public_only: bool = False,
    db: Session = Depends(get_db),
):
    """Detect candidate change regions that straddle two or more adjacent parcels."""
    return parcel_svc.detect_cross_parcel_spillovers(
        db, aoi_id=aoi_id, min_parcels=min_parcels, public_only=public_only
    )


@router.post("/triage-public")
def triage_public(
    tolerance_m: float | None = Query(None, ge=0),
    metric_crs: str | None = None,
    db: Session = Depends(get_db),
):
    """Evaluate all public-land parcels and open high-priority investigations for overlaps."""
    return parcel_svc.triage_public_land_parcels(
        db, tolerance_m=tolerance_m, metric_crs=metric_crs
    )


@router.get("/{discrepancy_id}")
def result_detail(discrepancy_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("""
        SELECT d.*, lp.external_id AS parcel_external_id, lp.parcel_category,
               lp.is_demonstration, lp.village, lp.taluka, lp.district,
               c.change_type, c.confidence AS region_confidence, c.confidence_factors,
               ST_AsGeoJSON(ST_Intersection(ST_Transform(lp.geom,32643),
                                            ST_Transform(c.geom,32643))) AS overlap_gj_utm
          FROM property_monitor.discrepancy_results d
          JOIN property_monitor.land_parcels lp ON lp.id=d.parcel_id
          LEFT JOIN property_monitor.change_regions c ON c.id=d.change_region_id
         WHERE d.id=:i"""), {"i": discrepancy_id}).first()
    if not r:
        raise HTTPException(404, f"discrepancy {discrepancy_id} not found")
    d = dict(r._mapping)
    d["created_at"] = d["created_at"].isoformat() if d["created_at"] else None
    d["is_public_land"] = parcel_svc.is_public_parcel_category(d.get("parcel_category"))
    d["overlap_geometry_utm"] = json.loads(d.pop("overlap_gj_utm")) if d.get("overlap_gj_utm") else None

    gj = db.execute(text("""
        SELECT ST_AsGeoJSON(ST_Transform(
                 ST_Intersection(ST_Transform(lp.geom,32643), ST_Transform(c.geom,32643)), 4326))
          FROM property_monitor.land_parcels lp, property_monitor.change_regions c
         WHERE lp.id=:p AND c.id=:c"""),
        {"p": d["parcel_id"], "c": d["change_region_id"]}).scalar()
    d["overlap_geometry"] = json.loads(gj) if gj else None
    d["parcel_geometry"] = json.loads(db.execute(text(
        "SELECT ST_AsGeoJSON(geom) FROM property_monitor.land_parcels WHERE id=:i"),
        {"i": d["parcel_id"]}).scalar() or "null")
    d["evidence"] = [{**dict(x._mapping),
                      "created_at": x.created_at.isoformat() if x.created_at else None}
                     for x in db.execute(text("""
        SELECT id, evidence_type, title, description, quality_weight, created_at
          FROM property_monitor.evidence
         WHERE discrepancy_id=:i OR (parcel_id=:p AND change_region_id=:c)
         ORDER BY id DESC"""),
        {"i": discrepancy_id, "p": d["parcel_id"], "c": d["change_region_id"]}).all()]
    d["verification_history"] = [{**dict(x._mapping),
                                 "decided_at": x.decided_at.isoformat() if x.decided_at else None}
                                for x in db.execute(text("""
        SELECT previous_status, new_status, decision, reviewer, notes, decided_at
          FROM property_monitor.verification_history
         WHERE entity_type='discrepancy' AND entity_id=:i ORDER BY id DESC"""),
        {"i": discrepancy_id}).all()]
    d["disclaimer"] = ("A spatial overlap is a machine-derived candidate. It is not a finding of "
                       "illegal occupation and requires field verification by an authorised officer.")
    return d
