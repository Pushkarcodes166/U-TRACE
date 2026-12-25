"""Land-cover classification + change detection endpoints."""
from __future__ import annotations

import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..schemas import ChangeRequest, ClassifyRequest
from ..services import classify as clf
from ..services import pipeline, trainer

router = APIRouter(prefix="/api", tags=["Land Cover & Change"])


def _model():
    try:
        return trainer.load_active_model()
    except FileNotFoundError as exc:
        raise HTTPException(503, str(exc))


# ---------------------------------------------------------------------------
# land cover
# ---------------------------------------------------------------------------
@router.post("/landcover/classify", status_code=202)
def classify(payload: ClassifyRequest, background: BackgroundTasks, db: Session = Depends(get_db)):
    model = _model()
    job_id = pipeline.create_job(db, "landcover_classify", payload.model_dump())

    def _run(jid: int, obs_id: int):
        s = SessionLocal()
        try:
            payload_model = trainer.load_active_model()
            pipeline.update_job(s, jid, progress=25, stage="running inference")
            res = pipeline.classify_observation(s, obs_id, payload_model, job_id=jid)
            res.pop("_arrays", None)
            pipeline.update_job(s, jid, progress=100, stage="done", status="completed", result=res)
        except Exception as exc:
            pipeline.fail_job(s, jid, exc)
        finally:
            s.close()

    background.add_task(_run, job_id, payload.observation_id)
    return {"job_id": job_id, "status": "running",
            "model": model["metrics"]["version_tag"], "poll_url": f"/api/satellite/jobs/{job_id}"}


@router.get("/landcover/results")
def results(aoi_id: int | None = None, db: Session = Depends(get_db)):
    where = "WHERE p.aoi_id=:a" if aoi_id else ""
    rows = db.execute(text(f"""
        SELECT p.id, p.observation_id, o.observation_date, o.item_id, p.aoi_id,
               m.version_tag AS model_version, p.class_area_ha, p.class_pixel_counts,
               p.mean_confidence, p.pixel_size_m, p.raster_width, p.raster_height,
               p.status, p.created_at
          FROM property_monitor.landuse_predictions p
          JOIN property_monitor.satellite_observations o ON o.id=p.observation_id
          LEFT JOIN property_monitor.model_versions m ON m.id=p.model_version_id
         {where} ORDER BY p.id DESC LIMIT 100"""),
        {"a": aoi_id} if aoi_id else {}).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["observation_date"] = d["observation_date"].isoformat() if d["observation_date"] else None
        d["created_at"] = d["created_at"].isoformat() if d["created_at"] else None
        for numk in ("mean_confidence", "pixel_size_m"):
            if d.get(numk) is not None:
                d[numk] = float(d[numk])
        ha = d.get("class_area_ha") or {}
        total = sum(float(v) for v in ha.values()) or 1
        d["class_shares"] = {
            (clf.CLASSES[int(k)] if int(k) in clf.CLASSES else k):
            round(100 * float(v) / total, 2) for k, v in ha.items()}
        out.append(d)
    return {"results": out, "count": len(out),
            "class_legend": {str(k): {"name": v, "color": clf.CLASS_COLORS[k]}
                             for k, v in clf.CLASSES.items()}}


@router.get("/landcover/summary")
def landcover_summary(aoi_id: int | None = None, db: Session = Depends(get_db)):
    """Current-state land-cover mix for the most recent prediction of each AOI."""
    where = "WHERE p.aoi_id=:a" if aoi_id else ""
    rows = db.execute(text(f"""
        SELECT DISTINCT ON (p.aoi_id) p.aoi_id, a.name, p.class_area_ha, p.mean_confidence,
               o.observation_date
          FROM property_monitor.landuse_predictions p
          JOIN property_monitor.aoi_regions a ON a.id=p.aoi_id
          JOIN property_monitor.satellite_observations o ON o.id=p.observation_id
         {where} ORDER BY p.aoi_id, o.observation_date DESC"""),
        {"a": aoi_id} if aoi_id else {}).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        ha = d.pop("class_area_ha") or {}
        total = sum(float(v) for v in ha.values()) or 1
        d["observation_date"] = d["observation_date"].isoformat() if d["observation_date"] else None
        d["distribution"] = [
            {"class_id": int(k), "name": clf.CLASSES.get(int(k), "?"),
             "area_ha": round(float(v), 3), "share_pct": round(100 * float(v) / total, 2),
             "color": clf.CLASS_COLORS.get(int(k), "#888")}
            for k, v in sorted(ha.items(), key=lambda kv: -float(kv[1]))]
        out.append(d)
    return {"summaries": out}


# ---------------------------------------------------------------------------
# change detection
# ---------------------------------------------------------------------------
@router.post("/change-detection/run", status_code=202)
def run_change(payload: ChangeRequest, background: BackgroundTasks,
               db: Session = Depends(get_db)):
    _model()
    if payload.earlier_observation_id == payload.later_observation_id:
        raise HTTPException(400, "earlier and later observations must differ")
    for oid in (payload.earlier_observation_id, payload.later_observation_id):
        if not db.execute(text("SELECT 1 FROM property_monitor.satellite_observations WHERE id=:i"),
                          {"i": oid}).scalar():
            raise HTTPException(404, f"observation {oid} not found")
    job_id = pipeline.create_job(db, "change_detection", payload.model_dump())

    def _run(jid: int):
        s = SessionLocal()
        try:
            m = trainer.load_active_model()
            res = pipeline.run_change_detection(
                s, payload.aoi_id, payload.earlier_observation_id,
                payload.later_observation_id, m,
                min_area_sqm=payload.min_area_sqm, tolerance_m=payload.tolerance_m, job_id=jid)
            pipeline.update_job(s, jid, progress=100, stage="done", status="completed", result=res)
        except Exception as exc:
            pipeline.fail_job(s, jid, exc)
        finally:
            s.close()

    background.add_task(_run, job_id)
    return {"job_id": job_id, "status": "running", "poll_url": f"/api/satellite/jobs/{job_id}"}


@router.get("/change-detection/results")
def change_results(aoi_id: int | None = None, change_type: str | None = None,
                   min_confidence: float = 0.0, db: Session = Depends(get_db)):
    clauses, params = [], {}
    if aoi_id:
        clauses.append("c.aoi_id=:a"); params["a"] = aoi_id
    if change_type:
        clauses.append("c.change_type=:t"); params["t"] = change_type
    if min_confidence:
        clauses.append("c.confidence >= :mc"); params["mc"] = min_confidence
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(text(f"""
        SELECT c.id, c.aoi_id, a.name AS aoi_name, c.change_type, c.area_sqm, c.confidence,
               c.confidence_factors, c.persistence_score, c.status,
               c.earlier_observation_id, c.later_observation_id,
               eo.observation_date AS earlier_date, lo.observation_date AS later_date,
               ST_AsGeoJSON(c.geom) AS gj, c.created_at
          FROM property_monitor.change_regions c
          LEFT JOIN property_monitor.aoi_regions a ON a.id=c.aoi_id
          LEFT JOIN property_monitor.satellite_observations eo ON eo.id=c.earlier_observation_id
          LEFT JOIN property_monitor.satellite_observations lo ON lo.id=c.later_observation_id
          {where} ORDER BY c.confidence DESC, c.area_sqm DESC LIMIT 1000"""), params).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["geometry"] = json.loads(d.pop("gj"))
        d["earlier_date"] = d["earlier_date"].isoformat() if d["earlier_date"] else None
        d["later_date"] = d["later_date"].isoformat() if d["later_date"] else None
        d["created_at"] = d["created_at"].isoformat() if d["created_at"] else None
        out.append(d)
    agg = {}
    for c in out:
        a = agg.setdefault(c["change_type"], {"count": 0, "area_sqm": 0.0})
        a["count"] += 1
        a["area_sqm"] = round(a["area_sqm"] + float(c["area_sqm"]), 1)
    for a in agg.values():
        a["area_ha"] = round(a["area_sqm"] / 10000, 3)
    return {"features": out, "count": len(out), "aggregate": agg}


@router.get("/change-detection/{region_id}")
def change_detail(region_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("""
        SELECT c.*, ST_AsGeoJSON(c.geom) AS gj
          FROM property_monitor.change_regions c WHERE c.id=:i"""), {"i": region_id}).first()
    if not r:
        raise HTTPException(404, f"change region {region_id} not found")
    d = dict(r._mapping)
    d["geometry"] = json.loads(d.pop("gj"))
    d.pop("geom", None)
    d["created_at"] = d["created_at"].isoformat()
    d["history"] = [{**dict(h._mapping),
                     "created_at": h.created_at.isoformat()}
                    for h in db.execute(text("""
                        SELECT event_type, detail, actor, created_at
                          FROM property_monitor.region_history
                         WHERE change_region_id=:i ORDER BY id"""), {"i": region_id}).all()]
    d["evidence"] = [{**dict(e._mapping),
                      "created_at": e.created_at.isoformat()}
                     for e in db.execute(text("""
                        SELECT id, evidence_type, title, description, quality_weight, created_at
                          FROM property_monitor.evidence
                         WHERE change_region_id=:i ORDER BY id"""), {"i": region_id}).all()]
    d["intersecting_parcels"] = [
        {**dict(p._mapping), "overlap_sqm": round(float(p.overlap_sqm or 0), 2)}
        for p in db.execute(text("""
            SELECT lp.id, lp.external_id, lp.is_demonstration,
                   ST_Area(ST_Intersection(ST_Transform(lp.geom,32643),
                                           ST_Transform(c.geom,32643))) AS overlap_sqm
              FROM property_monitor.land_parcels lp
              JOIN property_monitor.change_regions c ON c.id=:i
             WHERE ST_Intersects(lp.geom, c.geom)
             ORDER BY overlap_sqm DESC LIMIT 25"""), {"i": region_id}).all()]
    return d
