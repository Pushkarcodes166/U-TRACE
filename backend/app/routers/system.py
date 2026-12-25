"""System, health and data-source endpoints."""
from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import ARTIFACT_DIR, CACHE_DIR, settings
from ..db import db_health, get_db

router = APIRouter(prefix="/api/system", tags=["System"])


def _rows(db, sql, params=None):
    return [dict(r._mapping) for r in db.execute(text(sql), params or {}).all()]


@router.get("/status")
def system_status(db: Session = Depends(get_db)):
    """Honest system status: database, model, data counts, external reachability."""
    dbh = db_health()
    counts = {}
    if dbh.get("connected"):
        for key, sql in {
            "aois": "SELECT count(*) FROM property_monitor.aoi_regions",
            "observations": "SELECT count(*) FROM property_monitor.satellite_observations",
            "predictions": "SELECT count(*) FROM property_monitor.landuse_predictions",
            "builtup_regions": "SELECT count(*) FROM property_monitor.builtup_regions",
            "parcels": "SELECT count(*) FROM property_monitor.land_parcels",
            "change_regions": "SELECT count(*) FROM property_monitor.change_regions",
            "discrepancies": "SELECT count(*) FROM property_monitor.discrepancy_results",
            "evidence": "SELECT count(*) FROM property_monitor.evidence",
            "reports": "SELECT count(*) FROM property_monitor.generated_reports",
        }.items():
            try:
                counts[key] = int(db.execute(text(sql)).scalar() or 0)
            except Exception:
                counts[key] = None

    model = None
    models = sorted((ARTIFACT_DIR / "models").glob("*/metrics.json"),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    if models:
        import json

        m = json.loads(models[0].read_text())
        model = {
            "version_tag": m["version_tag"],
            "algorithm": m["algorithm"],
            "training_rows": m["training_rows"],
            "spatial_macro_f1": m["metrics_spatial_holdout"]["macro_f1"],
            "spatial_accuracy": m["metrics_spatial_holdout"]["accuracy"],
            "is_proxy_label": m.get("is_proxy_label", True),
            "created": m.get("created"),
        }

    cache_files = len(list(CACHE_DIR.glob("*.npz"))) if CACHE_DIR.exists() else 0
    usage = shutil.disk_usage(str(Path.home()))

    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "database": dbh,
        "model": model,
        "counts": counts,
        "cache": {"scenes": cache_files, "path": str(CACHE_DIR)},
        "resources": {
            "disk_free_gb": round(usage.free / 1e9, 2),
            "disk_total_gb": round(usage.total / 1e9, 2),
        },
        "config": {
            "metric_crs": settings.metric_crs,
            "default_tolerance_m": settings.default_tolerance_m,
            "min_mapping_unit_sqm": settings.min_mapping_unit_sqm,
            "stac_url": settings.stac_url,
            "offline_mode": settings.offline_mode,
        },
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }


@router.get("/resources")
def resources():
    usage = shutil.disk_usage(str(Path.home()))
    return {
        "disk": {"free_gb": round(usage.free / 1e9, 2), "total_gb": round(usage.total / 1e9, 2)},
        "cached_scenes": len(list(CACHE_DIR.glob("*.npz"))) if CACHE_DIR.exists() else 0,
        "model_artifacts": len(list((ARTIFACT_DIR / "models").glob("*/metrics.json"))),
    }


@router.get("/data-sources")
def data_sources(db: Session = Depends(get_db)):
    """Every source with its true status and limitations."""
    rows = _rows(db, """
        SELECT source_key, display_name, provider, source_url, license, resolution_m,
               reference_year, is_verified_truth, limitations, retrieved_at
          FROM property_monitor.data_sources ORDER BY source_key""")
    for r in rows:
        r["status"] = _probe_source(db, r["source_key"])
    return {"sources": rows,
            "note": "is_verified_truth = FALSE means the layer is a model prediction, "
                    "proxy label or reference vector — not surveyed ground truth."}


def _probe_source(db: Session, key: str) -> dict:
    try:
        if key == "sentinel2_l2a":
            n = db.execute(text("""SELECT count(*) FROM property_monitor.satellite_observations
                                    WHERE source_key='sentinel2_l2a'""")).scalar()
            ok = db.execute(text("""SELECT count(*) FROM property_monitor.satellite_observations
                                     WHERE status IN ('cached','completed')""")).scalar()
            return {"state": "connected" if ok else ("empty" if not n else "partial"),
                    "detail": f"{ok or 0}/{n or 0} observations with cached pixels"}
        if key == "esa_worldcover":
            return {"state": "reference_only",
                    "detail": "Read on demand from the public ESA 2021 v200 COG for AOI screening; static baseline, not current truth."}
        if key == "dynamic_world":
            return {"state": "reference_only",
                    "detail": "Catalogued as an optional cross-check; not queried by this deployment."}
        if key == "osm_reference":
            n = len(list(CACHE_DIR.glob("osm_*.json")))
            return {"state": "connected" if n else "empty",
                    "detail": f"{n} cached OSM extracts"}
        if key == "mumbai_boundary_gbopen":
            n = db.execute(text("""SELECT count(*) FROM property_monitor.aoi_regions
                                    WHERE source_key='mumbai_boundary_gbopen'""")).scalar()
            return {"state": "connected" if n else "empty", "detail": f"{n} AOI rows"}
        if key in ("mybmc_building_sac", "mybmc_building_sac_crosscheck"):
            layer_url = (
                settings.bmc_buildings_layer_url
                if key == "mybmc_building_sac"
                else settings.bmc_buildings_id_check_layer_url
            )
            response = httpx.get(
                layer_url,
                params={"f": "json"},
                timeout=min(float(settings.http_timeout_s), 8.0),
                headers={"User-Agent": "U-TRACE/1.0 source status check"},
            )
            response.raise_for_status()
            layer = response.json()
            field_names = {field.get("name") for field in layer.get("fields", [])}
            if layer.get("error") or "SAC_NUMBER" not in field_names:
                return {"state": "error", "detail": "Public layer metadata is unavailable or no longer includes SAC_NUMBER."}
            if key == "mybmc_building_sac_crosscheck":
                return {
                    "state": "connected",
                    "detail": "The separate public BUID/IPVS layer can be queried for SAC_NUMBER and footprint cross-checks. A match is not a citizen-portal verification; the layers may share upstream data.",
                }
            return {
                "state": "connected",
                "detail": "Live AOI-scoped polygon queries are enabled. Some records lack SAC_NUMBER; returned values are not individually checked in the citizen portal and the exact layer-to-app linkage is unconfirmed. Records are not a verified unique-building count. Licence is not stated in the public item metadata.",
            }
        if key in ("demo_parcels", "cadastral_test", "authoritative_cadastral"):
            n = db.execute(text("""SELECT count(*) FROM property_monitor.land_parcels lp
                                     JOIN property_monitor.parcel_sources ps ON ps.id=lp.parcel_source_id
                                    WHERE ps.source_key=:k"""), {"k": key}).scalar()
            return {"state": "populated" if n else "empty", "detail": f"{n} parcels"}
    except Exception as exc:
        return {"state": "error", "detail": str(exc)}
    return {"state": "unknown", "detail": ""}
