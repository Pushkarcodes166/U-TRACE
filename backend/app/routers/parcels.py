"""Land parcel catalogue: import, search, detail, geometry, history."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..schemas import ParcelImportRequest
from ..services import parcels as parcel_svc
from ..services import pipeline

router = APIRouter(prefix="/api/parcels", tags=["Land Parcels"])


@router.get("/sources")
def sources(db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT ps.*, (SELECT count(*) FROM property_monitor.land_parcels lp
                       WHERE lp.parcel_source_id=ps.id) AS parcel_count
          FROM property_monitor.parcel_sources ps ORDER BY ps.id""")).all()
    return {"sources": [{**dict(r._mapping),
                         "source_date": r.source_date.isoformat() if r.source_date else None,
                         "retrieved_at": r.retrieved_at.isoformat() if r.retrieved_at else None}
                        for r in rows]}


@router.get("")
def list_parcels(page: int = 1, page_size: int = Query(50, le=500),
                 district: str | None = None, taluka: str | None = None,
                 village: str | None = None, source_key: str | None = None,
                 db: Session = Depends(get_db)):
    clauses, params = [], {}
    for k, v in (("district", district), ("taluka", taluka), ("village", village)):
        if v:
            clauses.append(f"lp.{k} ILIKE :{k}"); params[k] = f"%{v}%"
    if source_key:
        clauses.append("ps.source_key=:sk"); params["sk"] = source_key
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    total = db.execute(text(f"""SELECT count(*) FROM property_monitor.land_parcels lp
                                 JOIN property_monitor.parcel_sources ps ON ps.id=lp.parcel_source_id
                                 {where}"""), params).scalar()
    params.update({"lim": page_size, "off": (page - 1) * page_size})
    rows = db.execute(text(f"""
        SELECT lp.id, lp.external_id, lp.district, lp.taluka, lp.village, lp.locality,
               lp.parcel_category, lp.area_sqm, lp.geometry_quality, lp.is_demonstration,
               lp.verification_status, ps.source_key, ps.data_class
          FROM property_monitor.land_parcels lp
          JOIN property_monitor.parcel_sources ps ON ps.id=lp.parcel_source_id
          {where} ORDER BY lp.id LIMIT :lim OFFSET :off"""), params).all()
    return {"parcels": [dict(r._mapping) for r in rows], "total": int(total or 0),
            "page": page, "page_size": page_size}


@router.get("/search")
def search(q: str = Query(..., min_length=1), db: Session = Depends(get_db)):
    """Search by parcel id, survey no, CTS no, plot no, village, taluka or district."""
    pattern = f"%{q.strip()}%"
    rows = db.execute(text("""
        SELECT DISTINCT lp.id, lp.external_id, lp.district, lp.taluka, lp.village,
               lp.locality, lp.area_sqm, lp.is_demonstration, lp.verification_status,
               lp.geometry_quality, ps.source_key, ps.data_class,
               ST_AsGeoJSON(lp.geom) AS gj,
               (SELECT string_agg(pi.id_type || ':' || pi.id_value, ' | ')
                  FROM property_monitor.parcel_identifiers pi
                 WHERE pi.parcel_id = lp.id) AS identifiers
          FROM property_monitor.land_parcels lp
          JOIN property_monitor.parcel_sources ps ON ps.id=lp.parcel_source_id
          LEFT JOIN property_monitor.parcel_identifiers pi ON pi.parcel_id=lp.id
         WHERE lp.external_id ILIKE :p
            OR lp.village ILIKE :p OR lp.taluka ILIKE :p OR lp.district ILIKE :p
            OR lp.locality ILIKE :p
            OR pi.id_value ILIKE :p
         ORDER BY lp.id LIMIT 100"""), {"p": pattern}).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["geometry"] = json.loads(d.pop("gj"))
        out.append(d)
    return {"query": q, "count": len(out), "results": out}


@router.post("/import", status_code=202)
def import_parcels(payload: ParcelImportRequest, background: BackgroundTasks,
                   db: Session = Depends(get_db)):
    if not payload.generate_demo and not payload.file_path:
        raise HTTPException(400, "supply file_path or set generate_demo=true")
    job_ref = f"parcel_import-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    file_name = payload.file_path or f"demo_grid_{payload.rows}x{payload.cols}"
    job_id = int(db.execute(text("""
        INSERT INTO property_monitor.parcel_import_jobs
          (job_ref, source_key, file_name, file_format, data_class, status, started_at)
        VALUES (:r,:s,:f,:fmt,:dc,'running',now()) RETURNING id"""),
        {"r": job_ref, "s": payload.source_key, "f": file_name,
         "fmt": "generated" if payload.generate_demo else Path(payload.file_path).suffix.lstrip("."),
         "dc": payload.data_class}).scalar())
    db.commit()

    def _run(jid: int, req: ParcelImportRequest):
        s = SessionLocal()
        try:
            if req.generate_demo:
                bbox = req.demo_bbox
                if not bbox:
                    aoi = s.execute(text("SELECT id FROM property_monitor.aoi_regions ORDER BY id LIMIT 1")).scalar()
                    bbox = pipeline.aoi_bbox(s, aoi) if aoi else [72.855, 19.055, 72.885, 19.080]
                demo = parcel_svc.generate_demo_parcels(bbox, rows=req.rows, cols=req.cols)
                res = parcel_svc.insert_demo_parcels(s, demo, source_key=req.source_key)
                res["note"] = ("Synthetic demonstration parcels. Geometry is real, but these are "
                               "NOT real BMC cadastral parcels.")
            else:
                res = parcel_svc.import_parcels(
                    s, Path(req.file_path), req.source_key, req.data_class,
                    field_map=req.field_map, job_id=jid)
            s.execute(text("""UPDATE property_monitor.parcel_import_jobs
                               SET status='completed', finished_at=now(),
                                   total_records=:t, processed_records=:t,
                                   inserted_records=:i, updated_records=:u
                             WHERE id=:j"""),
                      {"t": res.get("total", res.get("inserted", 0)),
                       "i": res.get("inserted", 0), "u": res.get("updated", 0), "j": jid})
            s.commit()
        except Exception as exc:
            s.rollback()
            s.execute(text("""UPDATE property_monitor.parcel_import_jobs
                               SET status='failed', finished_at=now(), error_log=CAST(:e AS jsonb)
                             WHERE id=:j"""),
                      {"e": json.dumps([{"error": str(exc)}]), "j": jid})
            s.commit()
        finally:
            s.close()

    background.add_task(_run, job_id, payload)
    return {"job_id": job_id, "import_job_id": job_id, "status": "running",
            "poll_url": f"/api/parcels/import-jobs/{job_id}"}


@router.get("/import-jobs")
def import_jobs(db: Session = Depends(get_db)):
    rows = db.execute(text("""SELECT * FROM property_monitor.parcel_import_jobs
                               ORDER BY id DESC LIMIT 50""")).all()
    return {"jobs": [{**dict(r._mapping),
                      "started_at": r.started_at.isoformat() if r.started_at else None,
                      "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                      "created_at": r.created_at.isoformat() if r.created_at else None}
                     for r in rows]}


@router.get("/import-jobs/{job_id}")
def import_job(job_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("SELECT * FROM property_monitor.parcel_import_jobs WHERE id=:i"),
                   {"i": job_id}).first()
    if not r:
        raise HTTPException(404, f"import job {job_id} not found")
    d = dict(r._mapping)
    for k in ("started_at", "finished_at", "created_at"):
        if d.get(k):
            d[k] = d[k].isoformat()
    return d


@router.get("/{parcel_id}")
def parcel_detail(parcel_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("""
        SELECT lp.*, ps.source_key, ps.display_name AS source_name, ps.data_class,
               ps.authority, ps.license, ST_AsGeoJSON(lp.geom) AS gj
          FROM property_monitor.land_parcels lp
          JOIN property_monitor.parcel_sources ps ON ps.id=lp.parcel_source_id
         WHERE lp.id=:i"""), {"i": parcel_id}).first()
    if not r:
        raise HTTPException(404, f"parcel {parcel_id} not found")
    d = dict(r._mapping)
    d["geometry"] = json.loads(d.pop("gj"))
    d.pop("geom", None)
    d.pop("properties", None) if False else None
    for k in ("imported_at",):
        if d.get(k):
            d[k] = d[k].isoformat()
    if d.get("source_date"):
        d["source_date"] = d["source_date"].isoformat()

    d["identifiers"] = [dict(x._mapping) for x in db.execute(text("""
        SELECT id_type, id_value, is_primary, source_field
          FROM property_monitor.parcel_identifiers WHERE parcel_id=:i ORDER BY is_primary DESC"""),
        {"i": parcel_id}).all()]

    d["discrepancies"] = [{**dict(x._mapping),
                           "created_at": x.created_at.isoformat() if x.created_at else None}
                          for x in db.execute(text("""
        SELECT d.id, d.analysis_type, d.metric_crs, d.tolerance_m, d.parcel_area_sqm,
               d.overlap_area_sqm, d.beyond_tolerance_sqm, d.affected_pct, d.status,
               d.method, d.provenance, d.change_region_id, d.created_at,
               c.change_type, c.confidence AS region_confidence
          FROM property_monitor.discrepancy_results d
          LEFT JOIN property_monitor.change_regions c ON c.id=d.change_region_id
         WHERE d.parcel_id=:i ORDER BY d.id DESC"""), {"i": parcel_id}).all()]

    d["evidence"] = [{**dict(x._mapping),
                      "created_at": x.created_at.isoformat() if x.created_at else None}
                     for x in db.execute(text("""
        SELECT id, evidence_type, title, description, quality_weight, source_key,
               change_region_id, discrepancy_id, created_by, created_at
          FROM property_monitor.evidence WHERE parcel_id=:i ORDER BY id DESC"""),
        {"i": parcel_id}).all()]

    d["verification_history"] = [{**dict(x._mapping),
                                 "decided_at": x.decided_at.isoformat() if x.decided_at else None}
                                for x in db.execute(text("""
        SELECT previous_status, new_status, decision, reviewer, notes, decided_at
          FROM property_monitor.verification_history
         WHERE entity_type='parcel' AND entity_id=:i ORDER BY id DESC"""), {"i": parcel_id}).all()]

    d["occupied_area_sqm"] = db.execute(text("""
        SELECT ROUND(ST_Area(ST_Transform(geom,32643))::numeric,2)
          FROM property_monitor.land_parcels WHERE id=:i"""), {"i": parcel_id}).scalar()

    d["data_integrity"] = {
        "is_demonstration": bool(d.get("is_demonstration")),
        "disclaimer": ("DEMONSTRATION PARCEL — synthetic geometry, not a legal boundary or a real "
                       "property record." if d.get("is_demonstration") else
                       "Source geometry as published by the authority named above. "
                       "Overlap findings remain candidates requiring verification."),
    }
    return d


@router.get("/{parcel_id}/geometry")
def parcel_geometry(parcel_id: int, db: Session = Depends(get_db)):
    gj = db.execute(text("SELECT ST_AsGeoJSON(geom) FROM property_monitor.land_parcels WHERE id=:i"),
                    {"i": parcel_id}).scalar()
    if not gj:
        raise HTTPException(404, f"parcel {parcel_id} not found")
    return {"type": "Feature", "properties": {"parcel_id": parcel_id},
            "geometry": json.loads(gj)}


@router.get("/{parcel_id}/history")
def parcel_history(parcel_id: int, db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT version_no, change_type, repair_note, created_at,
               ROUND(ST_Area(ST_Transform(geom,32643))::numeric,2) AS area_sqm
          FROM property_monitor.parcel_geometry_versions WHERE parcel_id=:i ORDER BY version_no"""),
        {"i": parcel_id}).all()
    return {"parcel_id": parcel_id,
            "versions": [{**dict(r._mapping), "created_at": r.created_at.isoformat()} for r in rows]}


@router.get("/{parcel_id}/discrepancies")
def parcel_discrepancies(parcel_id: int, db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT d.*, c.change_type, c.confidence AS region_confidence
          FROM property_monitor.discrepancy_results d
          LEFT JOIN property_monitor.change_regions c ON c.id=d.change_region_id
         WHERE d.parcel_id=:i ORDER BY d.id DESC"""), {"i": parcel_id}).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        if d.get("created_at"):
            d["created_at"] = d["created_at"].isoformat()
        out.append(d)
    return {"parcel_id": parcel_id, "discrepancies": out, "count": len(out)}
