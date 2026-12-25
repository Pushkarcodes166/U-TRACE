"""Dashboard aggregates — every number is a live database query."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import ARTIFACT_DIR
from ..db import get_db
from ..services import classify as clf

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"])


def _scalar(db, sql, params=None, default=0):
    try:
        v = db.execute(text(sql), params or {}).scalar()
        return v if v is not None else default
    except Exception:
        return default


@router.get("/metrics")
def metrics(db: Session = Depends(get_db)):
    """Live KPI set. No hardcoded values anywhere in this response."""
    m = {
        "total_aois": _scalar(db, "SELECT count(*) FROM property_monitor.aoi_regions"),
        "study_area_ha": _scalar(db,
            "SELECT round((sum(ST_Area(ST_Transform(geom,32643)))/10000.0)::numeric,1) "
            "FROM property_monitor.aoi_regions"),
        "parcels_loaded": _scalar(db, "SELECT count(*) FROM property_monitor.land_parcels"),
        "demonstration_parcels": _scalar(db,
            "SELECT count(*) FROM property_monitor.land_parcels WHERE is_demonstration"),
        "satellite_observations": _scalar(db,
            "SELECT count(*) FROM property_monitor.satellite_observations"),
        "observations_with_pixels": _scalar(db,
            "SELECT count(*) FROM property_monitor.satellite_observations "
            "WHERE status IN ('cached','completed')"),
        "landcover_predictions": _scalar(db,
            "SELECT count(*) FROM property_monitor.landuse_predictions"),
        "builtup_regions": _scalar(db,
            "SELECT count(*) FROM property_monitor.builtup_regions"),
        "candidate_change_regions": _scalar(db,
            "SELECT count(*) FROM property_monitor.change_regions"),
        "candidate_builtup_change_ha": _scalar(db,
            "SELECT round((sum(CASE WHEN change_type IN ('newly_detected_builtup','expanded_builtup') "
            "THEN area_sqm ELSE 0 END)/10000.0)::numeric,2) FROM property_monitor.change_regions"),
        "candidate_discrepancies": _scalar(db,
            "SELECT count(*) FROM property_monitor.discrepancy_results "
            "WHERE status IN ('potential_discrepancy','pending_review')"),
        "pending_verification": _scalar(db,
            "SELECT count(*) FROM property_monitor.discrepancy_results "
            "WHERE status IN ('pending_review','potential_discrepancy')"),
        "verified_overlaps": _scalar(db,
            "SELECT count(*) FROM property_monitor.discrepancy_results "
            "WHERE status='verified_overlap'"),
        "rejected": _scalar(db,
            "SELECT count(*) FROM property_monitor.discrepancy_results WHERE status='rejected'"),
        "evidence_records": _scalar(db, "SELECT count(*) FROM property_monitor.evidence"),
        "reports_generated": _scalar(db, "SELECT count(*) FROM property_monitor.generated_reports"),
        "open_investigations": _scalar(db,
            "SELECT count(*) FROM property_monitor.investigation_records "
            "WHERE status IN ('open','in_progress','awaiting_field')"),
        "total_overlap_sqm": _scalar(db,
            "SELECT round(sum(overlap_area_sqm)::numeric,2) FROM property_monitor.discrepancy_results"),
    }

    models = sorted((ARTIFACT_DIR / "models").glob("*/metrics.json"),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    model = None
    if models:
        import json

        meta = json.loads(models[0].read_text())
        model = {
            "version_tag": meta["version_tag"], "algorithm": meta["algorithm"],
            "spatial_macro_f1": meta["metrics_spatial_holdout"]["macro_f1"],
            "spatial_accuracy": meta["metrics_spatial_holdout"]["accuracy"],
            "is_proxy_label": meta.get("is_proxy_label", True),
        }

    latest_job = db.execute(text("""
        SELECT job_ref, job_type, status, progress_pct, stage, error_detail, created_at
          FROM property_monitor.analysis_jobs ORDER BY id DESC LIMIT 1""")).first()

    obs_range = db.execute(text("""
        SELECT min(observation_date), max(observation_date)
          FROM property_monitor.satellite_observations""")).first()

    return {
        "metrics": m,
        "model": model,
        "latest_job": ({**dict(latest_job._mapping),
                        "created_at": latest_job.created_at.isoformat()}
                       if latest_job else None),
        "observation_period": {
            "earliest": obs_range[0].isoformat() if obs_range and obs_range[0] else None,
            "latest": obs_range[1].isoformat() if obs_range and obs_range[1] else None,
        },
        "data_mode": ("demonstration" if m["demonstration_parcels"] and
                      m["demonstration_parcels"] == m["parcels_loaded"] else "mixed"),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


@router.get("/landcover-mix")
def landcover_mix(db: Session = Depends(get_db)):
    """Land-cover distribution from the most recent prediction per AOI."""
    rows = db.execute(text("""
        SELECT DISTINCT ON (p.aoi_id) p.aoi_id, a.name, p.class_area_ha, o.observation_date
          FROM property_monitor.landuse_predictions p
          JOIN property_monitor.aoi_regions a ON a.id=p.aoi_id
          JOIN property_monitor.satellite_observations o ON o.id=p.observation_id
         ORDER BY p.aoi_id, o.observation_date DESC""")).all()
    agg: dict[int, float] = {}
    for r in rows:
        for k, v in (r.class_area_ha or {}).items():
            agg[int(k)] = agg.get(int(k), 0.0) + float(v)
    total = sum(agg.values()) or 1
    return {"mix": [{"class_id": cid, "name": clf.CLASSES.get(cid, "?"),
                     "area_ha": round(v, 2), "share_pct": round(100 * v / total, 2),
                     "color": clf.CLASS_COLORS.get(cid, "#888")}
                    for cid, v in sorted(agg.items(), key=lambda kv: -kv[1])],
            "total_ha": round(total, 2)}


@router.get("/change-trend")
def change_trend(db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT c.change_type, count(*) AS count, round((sum(c.area_sqm)/10000.0)::numeric,3) AS area_ha,
               round(avg(c.confidence)::numeric,3) AS mean_confidence
          FROM property_monitor.change_regions c GROUP BY c.change_type
         ORDER BY area_ha DESC NULLS LAST""")).all()
    return {"trend": [dict(r._mapping) for r in rows],
            "change_type_labels": {
                "newly_detected_builtup": "Newly detected built-up",
                "expanded_builtup": "Expanded built-up",
                "persistent_builtup": "Persistent built-up",
                "removed_builtup": "No longer detected",
                "uncertain_change": "Uncertain change"}}


@router.get("/activity")
def activity(db: Session = Depends(get_db), limit: int = 12):
    """Recent real activity: jobs, verifications and reports."""
    jobs = db.execute(text("""
        SELECT id, job_type, status, progress_pct, stage, created_at
          FROM property_monitor.analysis_jobs ORDER BY id DESC LIMIT :l"""), {"l": limit}).all()
    verifs = db.execute(text("""
        SELECT entity_type, entity_id, decision, reviewer, decided_at
          FROM property_monitor.verification_history ORDER BY id DESC LIMIT :l"""),
        {"l": limit}).all()
    reports = db.execute(text("""
        SELECT id, report_ref, report_type, file_format, created_at
          FROM property_monitor.generated_reports ORDER BY id DESC LIMIT :l"""),
        {"l": limit}).all()
    return {
        "jobs": [{**dict(j._mapping), "created_at": j.created_at.isoformat()} for j in jobs],
        "verifications": [{**dict(v._mapping), "decided_at": v.decided_at.isoformat()}
                          for v in verifs],
        "reports": [{**dict(r._mapping), "created_at": r.created_at.isoformat()}
                    for r in reports],
    }
