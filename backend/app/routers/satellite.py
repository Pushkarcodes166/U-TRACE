"""Satellite acquisition and observation listing."""
from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..schemas import AcquireRequest
from ..services import pipeline

router = APIRouter(prefix="/api/satellite", tags=["Satellite"])


@router.get("/search")
def search_catalogue(aoi_id: int, start_date: date, end_date: date,
                     max_cloud_pct: float = 20.0, db: Session = Depends(get_db)):
    """Catalogue search only — no pixels downloaded. Lets the UI show what exists."""
    from ..services import satellite as sat

    try:
        bbox = pipeline.aoi_bbox(db, aoi_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    try:
        stac = sat.stac_search(bbox, start_date, end_date, max_cloud=max_cloud_pct, limit=25)
    except Exception as exc:
        raise HTTPException(503, f"STAC catalogue unreachable: {exc}")
    items = sat.simplify_items(stac)
    chosen = sat.pick_best_per_period(items, 2, bbox=bbox)
    return {
        "aoi_id": aoi_id, "bbox": bbox,
        "available_scenes": len(items),
        "scenes": [{k: it.get(k) for k in ("item_id", "acquired_at", "cloud_cover", "platform")}
                   for it in items],
        "recommended_pair": [{k: it.get(k) for k in ("item_id", "acquired_at", "cloud_cover")}
                             for it in chosen],
        "note": "Recommendation keeps the least-cloudy scene per month and prefers the "
                "MGRS tile whose footprint contains the AOI centre.",
    }


def _run_acquire(job_id: int, payload: AcquireRequest):
    db = SessionLocal()
    try:
        obs = pipeline.acquire_observations(
            db, payload.aoi_id, payload.start_date, payload.end_date,
            n_periods=payload.n_periods, max_cloud=payload.max_cloud_pct, job_id=job_id)
        ok = [o for o in obs if o["status"] == "cached"]
        if not ok:
            pipeline.update_job(db, job_id, status="failed",
                                error="no scenes could be acquired (all reads failed)")
            return
        pipeline.update_job(
            db, job_id, progress=100, stage="done", status="completed",
            result={"observations": obs, "cache_mode": "disk-cached .npz per AOI/scene"})
    except Exception as exc:
        pipeline.fail_job(db, job_id, exc)
    finally:
        db.close()


@router.post("/acquire", status_code=202)
def acquire(payload: AcquireRequest, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Queue a real Sentinel-2 acquisition. Returns a job to poll."""
    try:
        pipeline.aoi_bbox(db, payload.aoi_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    if payload.end_date <= payload.start_date:
        raise HTTPException(400, "end_date must be after start_date")
    job_id = pipeline.create_job(db, "satellite_acquire",
                                 payload.model_dump(mode="json"))
    background.add_task(_run_acquire, job_id, payload)
    return {"job_id": job_id, "status": "running",
            "message": "Acquisition started. Poll /api/satellite/jobs/{job_id}.",
            "poll_url": f"/api/satellite/jobs/{job_id}"}


@router.get("/jobs")
def list_jobs(db: Session = Depends(get_db), limit: int = 25):
    rows = db.execute(text("""
        SELECT id, job_ref, job_type, status, progress_pct, stage, error_detail,
               started_at, finished_at, created_at
          FROM property_monitor.analysis_jobs ORDER BY id DESC LIMIT :l"""), {"l": limit}).all()
    return {"jobs": [{**dict(r._mapping),
                      "started_at": r.started_at.isoformat() if r.started_at else None,
                      "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                      "created_at": r.created_at.isoformat() if r.created_at else None}
                     for r in rows]}


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("SELECT * FROM property_monitor.analysis_jobs WHERE id=:i"),
                   {"i": job_id}).first()
    if not r:
        raise HTTPException(404, f"job {job_id} not found")
    d = dict(r._mapping)
    for k in ("started_at", "finished_at", "created_at"):
        if d.get(k):
            d[k] = d[k].isoformat()
    return d


@router.get("/observations")
def list_observations(aoi_id: int | None = None, db: Session = Depends(get_db)):
    sql = """
        SELECT o.id, o.aoi_id, a.name AS aoi_name, o.item_id, o.platform, o.acquired_at,
               o.observation_date, o.cloud_cover_pct, o.ingest_mode, o.status,
               o.pixel_size_m, o.bands_available, o.error_detail,
               (SELECT count(*) FROM property_monitor.landuse_predictions p
                 WHERE p.observation_id=o.id) AS prediction_count
          FROM property_monitor.satellite_observations o
          LEFT JOIN property_monitor.aoi_regions a ON a.id=o.aoi_id
         {where}
         ORDER BY o.observation_date DESC, o.id DESC LIMIT 200
    """.format(where="WHERE o.aoi_id=:a" if aoi_id else "")
    params = {"a": aoi_id} if aoi_id else {}
    rows = db.execute(text(sql), params).all()
    return {"observations": [{**dict(r._mapping),
                              "acquired_at": r.acquired_at.isoformat() if r.acquired_at else None,
                              "observation_date": (r.observation_date.isoformat()
                                                   if r.observation_date else None)}
                             for r in rows]}


@router.get("/observations/{obs_id}")
def get_observation(obs_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("""
        SELECT o.*, ST_AsGeoJSON(o.footprint) AS footprint_gj
          FROM property_monitor.satellite_observations o WHERE o.id=:i"""), {"i": obs_id}).first()
    if not r:
        raise HTTPException(404, f"observation {obs_id} not found")
    d = dict(r._mapping)
    d.pop("geom", None)
    d["footprint"] = json.loads(d.pop("footprint_gj")) if d.get("footprint_gj") else None
    d.pop("footprint_gj", None)
    for k in ("acquired_at", "created_at"):
        if d.get(k):
            d[k] = d[k].isoformat()
    if d.get("observation_date"):
        d["observation_date"] = d["observation_date"].isoformat()
    preds = db.execute(text("""
        SELECT id, class_area_ha, class_pixel_counts, mean_confidence, raster_path, created_at
          FROM property_monitor.landuse_predictions WHERE observation_id=:i ORDER BY id DESC"""),
        {"i": obs_id}).all()
    d["predictions"] = [{**dict(p._mapping),
                         "created_at": p.created_at.isoformat() if p.created_at else None}
                        for p in preds]
    return d
