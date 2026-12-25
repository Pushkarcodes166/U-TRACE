"""Job-based orchestration: acquire -> classify -> change-detect -> persist.

Every long-running step writes progress into analysis_jobs so the frontend can poll
real status instead of showing a fake spinner. Failures are recorded with detail.
"""
from __future__ import annotations

import json
import logging
import traceback
from datetime import date, datetime
from pathlib import Path

import numpy as np
from sqlalchemy import text

from ..config import ARTIFACT_DIR
from . import change as change_svc
from . import classify as clf
from . import satellite as sat
from .geo import as_multipolygon, area_sqm

log = logging.getLogger("utrace.pipeline")


# ---------------------------------------------------------------------------
# job plumbing
# ---------------------------------------------------------------------------
def create_job(session, job_type: str, params: dict) -> int:
    ref = f"{job_type}-{datetime.now().strftime('%Y%m%d%H%M%S')}-{np.random.randint(1000,9999)}"
    job_id = int(session.execute(text("""
        INSERT INTO property_monitor.analysis_jobs (job_ref, job_type, status, params, started_at)
        VALUES (:ref,:t,'running',CAST(:p AS jsonb), now()) RETURNING id"""),
        {"ref": ref, "t": job_type, "p": json.dumps(params, default=str)}).scalar())
    session.commit()   # the background task runs in another session; commit before returning
    return job_id


def update_job(session, job_id: int, progress: int | None = None, stage: str | None = None,
               status: str | None = None, result: dict | None = None,
               error: str | None = None) -> None:
    sets, params = [], {"j": job_id}
    if progress is not None:
        sets.append("progress_pct=:p"); params["p"] = int(progress)
    if stage:
        sets.append("stage=:s"); params["s"] = stage
    if status:
        sets.append("status=:st"); params["st"] = status
        if status in ("completed", "failed", "cancelled"):
            sets.append("finished_at=now()")
    if result is not None:
        sets.append("result=CAST(:r AS jsonb)"); params["r"] = json.dumps(result, default=str)
    if error:
        sets.append("error_detail=:e"); params["e"] = error[:4000]
    if sets:
        session.execute(text(f"UPDATE property_monitor.analysis_jobs SET {', '.join(sets)} WHERE id=:j"),
                        params)
    session.commit()


def fail_job(session, job_id: int, exc: Exception) -> None:
    log.error("job %s failed: %s", job_id, exc)
    # A failure inside a transaction leaves it aborted; clear it before writing the
    # failure record, otherwise the error report itself is rejected by PostgreSQL.
    try:
        session.rollback()
    except Exception:
        pass
    update_job(session, job_id, status="failed",
               error=f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-1500:]}")


# ---------------------------------------------------------------------------
# AOI helpers
# ---------------------------------------------------------------------------
def aoi_bbox(session, aoi_id: int) -> list[float]:
    row = session.execute(text("""
        SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e)
          FROM (SELECT ST_Envelope(geom) AS e FROM property_monitor.aoi_regions WHERE id=:i) q"""),
        {"i": aoi_id}).first()
    if row is None:
        raise ValueError(f"AOI {aoi_id} not found")
    return [float(v) for v in row]


def aoi_geom(session, aoi_id: int):
    from shapely import wkt as shp_wkt

    w = session.execute(text("SELECT ST_AsText(geom) FROM property_monitor.aoi_regions WHERE id=:i"),
                        {"i": aoi_id}).scalar()
    return shp_wkt.loads(w) if w else None


# ---------------------------------------------------------------------------
# stage: acquire
# ---------------------------------------------------------------------------
def acquire_observations(session, aoi_id: int, start: date, end: date,
                         n_periods: int = 2, max_cloud: float = 20.0,
                         job_id: int | None = None) -> list[dict]:
    bbox = aoi_bbox(session, aoi_id)
    if job_id:
        update_job(session, job_id, progress=10, stage="searching STAC catalogue")
    stac = sat.stac_search(bbox, start, end, max_cloud=max_cloud, limit=20)
    items = sat.simplify_items(stac)
    if not items:
        raise RuntimeError(
            f"No Sentinel-2 scenes with <{max_cloud}% cloud cover in {start}..{end} over this AOI. "
            "Widen the date range or raise the cloud threshold.")
    chosen = sat.pick_best_per_period(items, n_periods, bbox=bbox)

    out = []
    for k, it in enumerate(chosen):
        if job_id:
            update_job(session, job_id, progress=15 + int(25 * k / max(1, len(chosen))),
                       stage=f"reading scene {k+1}/{len(chosen)} ({it['item_id']})")
        try:
            scene = sat.cache_scene(it, bbox)
            status, err, mode = "cached", None, "stac_cog"
        except Exception as exc:
            log.warning("scene read failed: %s", exc)
            scene = None
            status, err, mode = "failed", str(exc), "stac_cog"

        footprint = it.get("footprint")
        obs_id = session.execute(text("""
            INSERT INTO property_monitor.satellite_observations
              (aoi_id, source_key, platform, item_id, acquired_at, observation_date,
               cloud_cover_pct, bands_available, ingest_mode, status, pixel_size_m,
               scene_path, footprint, metadata, error_detail)
            VALUES (:aoi,'sentinel2_l2a',:plat,:item,:acq,:d,:cc,CAST(:bands AS jsonb),
                    :mode,:status,:px,:path,
                    CASE WHEN :fp IS NULL THEN NULL
                         ELSE ST_SetSRID(ST_GeomFromGeoJSON(:fp),4326) END,
                    CAST(:meta AS jsonb),:err)
            ON CONFLICT (aoi_id, item_id) DO UPDATE SET
              status=EXCLUDED.status, scene_path=EXCLUDED.scene_path,
              metadata=EXCLUDED.metadata, error_detail=EXCLUDED.error_detail
            RETURNING id"""),
            {"aoi": aoi_id, "plat": it.get("platform"), "item": it["item_id"],
             "acq": it["acquired_at"], "d": it["acquired_at"][:10],
             "cc": it.get("cloud_cover"), "bands": json.dumps(list(it["bands"].keys())),
             "mode": mode, "status": status,
             "px": float(scene["meta"]["effective_pixel_m"]) if scene else None,
             "path": scene["npz_path"] if scene else None,
             "fp": json.dumps(footprint) if footprint else None,
             "meta": json.dumps(scene["meta"] if scene else {"error": err}, default=str),
             "err": err}).scalar()
        session.commit()
        out.append({"observation_id": int(obs_id), "item_id": it["item_id"],
                    "date": it["acquired_at"][:10], "cloud_cover": it.get("cloud_cover"),
                    "status": status, "error": err,
                    "pixel_size_m": scene["meta"]["effective_pixel_m"] if scene else None})
    return out


# ---------------------------------------------------------------------------
# stage: classify
# ---------------------------------------------------------------------------
def classify_observation(session, observation_id: int, model_payload: dict,
                         job_id: int | None = None, persist: bool = True,
                         replace_existing: bool = False) -> dict:
    from shapely import wkt as shp_wkt

    row = session.execute(text("""
        SELECT o.id, o.aoi_id, o.item_id, o.scene_path, o.metadata, o.observation_date,
               m.id AS model_id
          FROM property_monitor.satellite_observations o
          LEFT JOIN property_monitor.model_versions m ON m.is_active
         WHERE o.id=:i"""), {"i": observation_id}).first()
    if row is None:
        raise ValueError(f"observation {observation_id} not found")
    if not row.scene_path or not Path(row.scene_path).exists():
        raise RuntimeError("observation has no cached scene; re-run acquisition")

    data = np.load(row.scene_path)
    scene = {
        "bands": {k.replace("band_", ""): data[k] for k in data.files if k.startswith("band_")},
        "scl": data["scl"] if "scl" in data.files else None,
        "meta": row.metadata,
    }
    comp = sat.composite(scene)
    aoi_shape = aoi_geom(session, row.aoi_id) if row.aoi_id else None
    pred = clf.predict(comp, model_payload, aoi_geom_wgs84=aoi_shape)
    px_sqm = meta_px_area(comp["meta"])
    summary = clf.class_summary(pred["classes"], pred["confidence"], pred["valid"], px_sqm)

    raster_path = None
    if persist:
        raster_path = str(ARTIFACT_DIR / "landuse" / "predictions" / f"obs_{observation_id}_classes.tif")
        from rasterio.transform import Affine

        tr = comp["meta"]["transform"]
        clf.save_class_raster(Path(raster_path), pred["classes"],
                              Affine(*tr[:6]), comp["meta"]["crs"])

    pred_id = None
    if persist:
        feature_set = json.dumps({"features": model_payload["features"],
                                  "bands": list(model_payload.get("features", []))})
        class_counts = json.dumps({k: v["pixels"] for k, v in summary.items()})
        class_areas = json.dumps({k: v["area_ha"] for k, v in summary.items()})
        mean_confidence = round(
            float(np.mean(pred["confidence"][pred["valid"]])) if pred["valid"].any() else 0, 3)
        pred_values = {
            "o": observation_id, "m": row.model_id, "a": row.aoi_id,
            "fs": feature_set, "rp": raster_path, "crs": comp["meta"]["crs"],
            "w": int(pred["classes"].shape[1]), "h": int(pred["classes"].shape[0]),
            "px": px_sqm, "cpc": class_counts, "cah": class_areas, "mc": mean_confidence,
        }
        existing_id = None
        if replace_existing:
            existing_id = session.execute(text("""
                SELECT id FROM property_monitor.landuse_predictions
                 WHERE observation_id=:o AND model_version_id=:m
                 ORDER BY id DESC LIMIT 1"""),
                {"o": observation_id, "m": row.model_id}).scalar()
        if existing_id:
            pred_id = int(existing_id)
            session.execute(text("""
                UPDATE property_monitor.landuse_predictions
                   SET aoi_id=:a, feature_set=CAST(:fs AS jsonb), raster_path=:rp,
                       raster_crs=:crs, raster_width=:w, raster_height=:h, pixel_size_m=:px,
                       class_pixel_counts=CAST(:cpc AS jsonb), class_area_ha=CAST(:cah AS jsonb),
                       mean_confidence=:mc, status='completed', error_detail=NULL
                 WHERE id=:id"""), {**pred_values, "id": pred_id})
            session.execute(text("DELETE FROM property_monitor.builtup_regions WHERE prediction_id=:p"),
                            {"p": pred_id})
        else:
            pred_id = session.execute(text("""
                INSERT INTO property_monitor.landuse_predictions
                  (observation_id, model_version_id, aoi_id, feature_set, raster_path,
                   raster_crs, raster_width, raster_height, pixel_size_m,
                   class_pixel_counts, class_area_ha, mean_confidence, status)
                VALUES (:o,:m,:a,CAST(:fs AS jsonb),:rp,:crs,:w,:h,:px,CAST(:cpc AS jsonb),
                        CAST(:cah AS jsonb),:mc,'completed') RETURNING id"""),
                pred_values).scalar()

        # built-up candidate polygons, each carrying its own mean model score
        min_mmu = 500.0
        polys = clf.mask_to_polygons((pred["classes"] == 1) & pred["valid"],
                                     Affine(*comp["meta"]["transform"][:6]),
                                     comp["meta"]["crs"], min_mmu,
                                     conf=pred["confidence"], simplify_m=3.0)
        for p in polys:
            session.execute(text("""
                INSERT INTO property_monitor.builtup_regions
                  (prediction_id, observation_id, aoi_id, geom, area_sqm, mean_confidence, label)
                VALUES (:pr,:o,:a, ST_Multi(ST_GeomFromText(:w,4326)), :ar, :mc,
                        'apparent_builtup_region')"""),
                {"pr": pred_id, "o": observation_id, "a": row.aoi_id,
                 "w": p["geom_wgs84"].wkt, "ar": p["area_sqm"],
                 "mc": p.get("mean_confidence", mean_confidence)})
        session.commit()

    return {
        "observation_id": observation_id,
        "prediction_id": pred_id,
        "class_summary": summary,
        "pixel_area_sqm": px_sqm,
        "valid_pixel_fraction": round(comp["valid_fraction"], 4),
        "builtup_polygons": len(polys) if persist else 0,
        "raster_path": raster_path,
        "grid_shape": list(pred["classes"].shape),
        "_arrays": {"classes": pred["classes"], "confidence": pred["confidence"],
                    "valid": pred["valid"], "meta": comp["meta"]},
    }


def meta_px_area(meta: dict) -> float:
    tr = meta.get("transform")
    if not tr:
        return 100.0
    return abs(float(tr[0])) * abs(float(tr[4]))


# ---------------------------------------------------------------------------
# stage: change detection
# ---------------------------------------------------------------------------
def run_change_detection(session, aoi_id: int, earlier_obs: int, later_obs: int,
                         model_payload: dict, min_area_sqm: float | None = None,
                         tolerance_m: float | None = None, job_id: int | None = None) -> dict:
    from rasterio.transform import Affine

    from ..config import settings

    min_area_sqm = min_area_sqm or settings.min_mapping_unit_sqm
    tolerance_m = settings.default_tolerance_m if tolerance_m is None else tolerance_m

    if job_id:
        update_job(session, job_id, progress=10, stage="classifying earlier observation")
    e = classify_observation(session, earlier_obs, model_payload, persist=False)
    if job_id:
        update_job(session, job_id, progress=40, stage="classifying later observation")
    l = classify_observation(session, later_obs, model_payload, persist=False)

    ea, la = e["_arrays"], l["_arrays"]
    if ea["classes"].shape != la["classes"].shape:
        raise RuntimeError("observations have different grids; cannot compare directly")

    if job_id:
        update_job(session, job_id, progress=60, stage="computing temporal difference")
    result = change_svc.compare(ea, la, min_area_sqm=min_area_sqm)
    tr = Affine(*ea["meta"]["transform"][:6])
    polys = change_svc.vectorise_changes(result, tr, ea["meta"]["crs"], min_area_sqm,
                                        tolerance_m, conf_floor=0.25)
    if job_id:
        update_job(session, job_id, progress=80, stage=f"persisting {len(polys)} candidates")

    # Clear previous candidates for this observation PAIR so re-runs are idempotent.
    #
    # The pair is matched in EITHER direction: comparing (A→B) and (B→A) describes the
    # same geography, so leaving both in the table would double-count every region and
    # also let a later overlap analysis attach to regions from a stale orientation.
    # Dependent rows are removed first; otherwise evidence and overlap rows survive
    # with a dangling change_region_id and quietly inflate the evidence register.
    stale_ids = [r[0] for r in session.execute(text("""
        SELECT id FROM property_monitor.change_regions
         WHERE (earlier_observation_id=:e AND later_observation_id=:l)
            OR (earlier_observation_id=:l AND later_observation_id=:e)"""),
        {"e": earlier_obs, "l": later_obs}).all()]

    if stale_ids:
        ids = {"ids": stale_ids}
        for table in ("evidence", "region_history", "region_lineage",
                      "discrepancy_results"):
            col = ("parent_region_id" if table == "region_lineage" else "change_region_id")
            session.execute(text(
                f"DELETE FROM property_monitor.{table} WHERE {col} = ANY(:ids)"), ids)
            if table == "region_lineage":
                session.execute(text(
                    "DELETE FROM property_monitor.region_lineage "
                    "WHERE child_region_id = ANY(:ids)"), ids)
        session.execute(text(
            "DELETE FROM property_monitor.change_regions WHERE id = ANY(:ids)"), ids)

    inserted = []
    for p in polys:
        rid = session.execute(text("""
            INSERT INTO property_monitor.change_regions
              (aoi_id, earlier_observation_id, later_observation_id, change_type, geom,
               area_sqm, confidence, confidence_factors, persistence_score, min_area_sqm)
            VALUES (:a,:e,:l,:t, ST_Multi(ST_GeomFromText(:w,4326)), :ar, :cf,
                    CAST(:fac AS jsonb), :ps, :mmu)
            RETURNING id"""),
            {"a": aoi_id, "e": earlier_obs, "l": later_obs, "t": p["change_type"],
             "w": p["geom_wgs84"].wkt, "ar": p["area_sqm"], "cf": p["confidence"],
             "fac": json.dumps(p["confidence_factors"]), "ps": p["persistence_score"],
             "mmu": min_area_sqm}).scalar()
        session.execute(text("""
            INSERT INTO property_monitor.region_history (change_region_id, event_type, detail)
            VALUES (:r,'detected',CAST(:d AS jsonb))"""),
            {"r": rid, "d": json.dumps({"area_sqm": p["area_sqm"],
                                        "confidence_factors": p["confidence_factors"]})})
        # evidence row per candidate, with an explicit quality weight
        session.execute(text("""
            INSERT INTO property_monitor.evidence
              (evidence_type, title, description, change_region_id, observation_id,
               source_key, quality_weight, payload, geom)
            VALUES ('change_region', :t, :d, :r, :o, 'sentinel2_l2a', :qw,
                    CAST(:p AS jsonb), ST_Multi(ST_GeomFromText(:w,4326)))"""),
            {"t": f"{p['change_type'].replace('_',' ').title()} candidate ({p['area_sqm']:.0f} m²)",
             "d": (f"Satellite-derived candidate from Sentinel-2 comparison. "
                   f"Confidence {p['confidence']:.2f} built from "
                   + ", ".join(f"{k}={v}" for k, v in p["confidence_factors"].items())),
             "r": rid, "o": later_obs, "qw": p["confidence"],
             "p": json.dumps({"change_type": p["change_type"],
                              "factors": p["confidence_factors"],
                              "limitation": "apparent built-up region at 10 m; not a surveyed building footprint"}),
             "w": p["geom_wgs84"].wkt})
        inserted.append({"id": int(rid), **{k: p[k] for k in
                        ("change_type", "area_sqm", "confidence", "persistence_score")}})

    session.commit()
    summary = change_svc.summarize(polys)
    return {
        "aoi_id": aoi_id,
        "earlier_observation_id": earlier_obs,
        "later_observation_id": later_obs,
        "pairs": {"earlier": earlier_obs, "later": later_obs,
                  "replaced_stale_regions": len(stale_ids)},
        "temporal_separation_days": change_svc.temporal_separation_days(
            session.execute(text("SELECT observation_date FROM property_monitor.satellite_observations WHERE id=:i"),
                            {"i": earlier_obs}).scalar(),
            session.execute(text("SELECT observation_date FROM property_monitor.satellite_observations WHERE id=:i"),
                            {"i": later_obs}).scalar()),
        "min_mapping_unit_sqm": min_area_sqm,
        "tolerance_m": tolerance_m,
        "change_summary": summary,
        "candidates": inserted,
        "total_candidates": len(inserted),
        "limits": {
            "sentinel2_pixel_m": 10,
            "note": "10 m imagery yields apparent built-up regions, not individual building footprints.",
        },
    }
