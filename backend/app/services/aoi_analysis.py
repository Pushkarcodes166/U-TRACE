"""End-to-end AOI intelligence: latest Sentinel-2 -> ML classes -> ESA baseline screen.

The screen measures apparent land-cover conversion only. It does not infer legal
ownership or determine whether a structure is an unlawful encroachment.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from sqlalchemy import text

from ..config import settings
from ..db import SessionLocal
from . import classify as clf
from . import pipeline, satellite as sat, trainer, worldcover
from .geo import area_sqm

log = logging.getLogger("utrace.aoi_analysis")

MIN_TEMPORAL_SEPARATION_DAYS = 30
MAX_MAP_FEATURES = 400


def _persist_scene(session, aoi_id: int, item: dict, bbox: list[float]) -> dict | None:
    """Cache one selected STAC item and register its observation without duplicates."""
    existing = session.execute(text("""
        SELECT id, scene_path, observation_date, item_id, cloud_cover_pct
          FROM property_monitor.satellite_observations
         WHERE aoi_id=:a AND item_id=:item"""),
        {"a": aoi_id, "item": item["item_id"]}).first()
    if existing and existing.scene_path and Path(existing.scene_path).exists():
        return {
            "observation_id": int(existing.id),
            "item_id": existing.item_id,
            "date": existing.observation_date.isoformat(),
            "cloud_cover_pct": float(existing.cloud_cover_pct)
            if existing.cloud_cover_pct is not None else item.get("cloud_cover"),
            "status": "cached",
        }

    try:
        scene = sat.cache_scene(item, bbox)
        status, error, mode = "cached", None, "stac_cog"
    except Exception as exc:
        log.warning("selected Sentinel-2 item %s could not be read: %s", item.get("item_id"), exc)
        scene = None
        status, error, mode = "failed", str(exc)[:1000], "stac_cog"

    obs_id = session.execute(text("""
        INSERT INTO property_monitor.satellite_observations
          (aoi_id, source_key, platform, item_id, acquired_at, observation_date,
           cloud_cover_pct, bands_available, ingest_mode, status, pixel_size_m,
           scene_path, footprint, metadata, error_detail)
        VALUES (:a,'sentinel2_l2a',:platform,:item,:acquired,:obs_date,:cloud,
                CAST(:bands AS jsonb),:mode,:status,:pixel_size,:scene_path,
                CASE WHEN :footprint IS NULL THEN NULL
                     ELSE ST_SetSRID(ST_GeomFromGeoJSON(:footprint),4326) END,
                CAST(:metadata AS jsonb),:error)
        ON CONFLICT (aoi_id, item_id) DO UPDATE SET
          status=EXCLUDED.status, scene_path=EXCLUDED.scene_path,
          pixel_size_m=EXCLUDED.pixel_size_m, metadata=EXCLUDED.metadata,
          error_detail=EXCLUDED.error_detail
        RETURNING id"""), {
            "a": aoi_id,
            "platform": item.get("platform"),
            "item": item["item_id"],
            "acquired": item["acquired_at"],
            "obs_date": item["acquired_at"][:10],
            "cloud": item.get("cloud_cover"),
            "bands": json.dumps(list(item.get("bands", {}).keys())),
            "mode": mode,
            "status": status,
            "pixel_size": float(scene["meta"]["effective_pixel_m"]) if scene else None,
            "scene_path": scene["npz_path"] if scene else None,
            "footprint": json.dumps(item["footprint"]) if item.get("footprint") else None,
            "metadata": json.dumps(scene["meta"] if scene else {"error": error}, default=str),
            "error": error,
        }).scalar()
    session.commit()
    if not scene:
        return None
    return {
        "observation_id": int(obs_id),
        "item_id": item["item_id"],
        "date": item["acquired_at"][:10],
        "cloud_cover_pct": item.get("cloud_cover"),
        "status": status,
    }


def _cached_observations(session, aoi_id: int) -> list[dict]:
    rows = session.execute(text("""
        SELECT id, item_id, observation_date, cloud_cover_pct, scene_path
          FROM property_monitor.satellite_observations
         WHERE aoi_id=:a AND status IN ('cached','completed') AND scene_path IS NOT NULL
         ORDER BY observation_date, id"""), {"a": aoi_id}).all()
    return [dict(r._mapping) for r in rows
            if r.scene_path and Path(r.scene_path).exists()]


def _json_geometry(geometry):
    from shapely.geometry import mapping

    # Each raster component is polygonised separately; use Polygon where possible
    # so common map clients do not mistake a one-part MultiPolygon for a hole ring.
    if geometry.geom_type == "MultiPolygon" and len(geometry.geoms) == 1:
        geometry = geometry.geoms[0]
    return mapping(geometry)


def _vectorize_candidate_regions(mask: np.ndarray, transform, src_crs: str,
                                min_area_sqm: float, confidence: np.ndarray,
                                simplify_m: float) -> tuple[list[dict], list[dict], list[dict]]:
    """Return all pixel patches plus the >=MMU and below-MMU subsets.

    Small components still contribute to pixel-area screening and stay available for
    map review. The minimum mapping unit classifies map patches; it does not erase the
    underlying screen signal.
    """
    if not mask.any():
        return [], [], []
    all_regions = clf.mask_to_polygons(
        mask, transform, src_crs, 0.0, conf=confidence, simplify_m=simplify_m)
    all_regions.sort(key=lambda p: p["area_sqm"], reverse=True)
    mapped = [p for p in all_regions if p["area_sqm"] >= min_area_sqm]
    below_mmu = [p for p in all_regions if p["area_sqm"] < min_area_sqm]
    return all_regions, mapped, below_mmu


def _warp_previous(previous: dict, current: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Align prior class, max-probability and validity grids to the latest scene."""
    from affine import Affine
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    src, dst = previous["_arrays"], current["_arrays"]
    shape = dst["classes"].shape
    target_transform = Affine(*dst["meta"]["transform"][:6])
    classes = np.zeros(shape, dtype=np.uint8)
    confidence = np.zeros(shape, dtype=np.float32)
    valid = np.zeros(shape, dtype=np.uint8)
    for source, destination, method, nodata in (
        (src["classes"], classes, Resampling.nearest, 0),
        (src["confidence"], confidence, Resampling.nearest, 0),
        (src["valid"].astype(np.uint8), valid, Resampling.nearest, 0),
    ):
        reproject(
            source=source,
            destination=destination,
            src_transform=Affine(*src["meta"]["transform"][:6]),
            src_crs=src["meta"]["crs"],
            src_nodata=nodata,
            dst_transform=target_transform,
            dst_crs=dst["meta"]["crs"],
            dst_nodata=0,
            resampling=method,
            init_dest_nodata=True,
        )
    return classes, confidence, valid.astype(bool)


def _class_rows(summary: dict) -> dict:
    out = {}
    for class_id, row in summary.items():
        out[row["name"]] = {"class_id": int(class_id), **row}
    return out


def _osm_road_summary(aoi_geometry) -> dict:
    """Optional OSM centerline length; never convert centerlines into legal ROW area."""
    from shapely.geometry import LineString
    from shapely.ops import transform as shapely_transform
    from pyproj import Transformer

    from ..config import CACHE_DIR

    paths = sorted(CACHE_DIR.glob("osm_road_*.json"), key=lambda p: p.stat().st_mtime,
                   reverse=True)
    for path in paths:
        try:
            data = json.loads(path.read_text())
            roads = data.get("roads") or []
            if not roads:
                continue
            minx, miny, maxx, maxy = aoi_geometry.bounds
            to_metric = Transformer.from_crs("EPSG:4326", settings.metric_crs,
                                              always_xy=True)
            total_m = 0.0
            intersecting = 0
            for road in roads:
                coords = road.get("coords") or []
                if len(coords) < 2:
                    continue
                xs = [p[0] for p in coords]
                ys = [p[1] for p in coords]
                if max(xs) < minx or min(xs) > maxx or max(ys) < miny or min(ys) > maxy:
                    continue
                line = LineString(coords)
                clipped = line.intersection(aoi_geometry)
                if clipped.is_empty:
                    continue
                metric = shapely_transform(to_metric.transform, clipped)
                total_m += float(metric.length)
                intersecting += 1
            return {
                "available": True,
                "source": data.get("source", "OpenStreetMap reference extract"),
                "license": data.get("license", "ODbL 1.0"),
                "attribution": data.get("attribution", "© OpenStreetMap contributors"),
                "intersecting_way_count": intersecting,
                "centerline_length_m": round(total_m, 1),
                "centerline_length_km": round(total_m / 1000.0, 3),
                "note": (
                    "OSM road centerline length only; this is not road-surface area, "
                    "a surveyed boundary, or a legal right-of-way width. Missing OSM "
                    "features do not establish that a road is absent."
                ),
            }
        except Exception as exc:
            log.warning("could not summarize OSM cache %s: %s", path.name, exc)
    return {
        "available": False,
        "intersecting_way_count": None,
        "centerline_length_m": None,
        "centerline_length_km": None,
        "note": "No cached OSM road reference is available for this AOI.",
    }


def run(job_id: int, aoi_id: int, options: dict) -> None:
    """Background worker. Writes a full, traceable AOI result to its analysis job."""
    db = SessionLocal()
    try:
        from affine import Affine
        from pyproj import Transformer
        from shapely.ops import transform as shapely_transform

        model = trainer.load_active_model()
        metrics = model.get("metrics", {})
        metric_srid = int(settings.metric_crs.rsplit(":", 1)[-1])
        aoi_row = db.execute(text("""
            SELECT id, name, boundary_kind,
                   ST_AsText(geom) AS wkt,
                   ST_Area(ST_Transform(geom,:srid)) AS area_sqm
              FROM property_monitor.aoi_regions WHERE id=:i"""),
            {"i": aoi_id, "srid": metric_srid}).first()
        if not aoi_row:
            raise ValueError(f"AOI {aoi_id} not found")
        from shapely import wkt as shapely_wkt

        aoi_geometry = shapely_wkt.loads(aoi_row.wkt)
        aoi_area = float(aoi_row.area_sqm or area_sqm(aoi_geometry))
        bbox = pipeline.aoi_bbox(db, aoi_id)
        today = datetime.now(timezone.utc).date()
        start = today - timedelta(days=int(options.get("lookback_days", 365)))
        max_cloud = float(options.get("max_cloud_pct", 35.0))

        pipeline.update_job(db, job_id, progress=5, stage="searching latest Sentinel-2 L2A scenes")
        stac_error = None
        selected_items = []
        if settings.offline_mode:
            stac_error = "offline mode is enabled; using cached scenes only"
        else:
            try:
                catalog = sat.stac_search(
                    bbox, start, today, max_cloud=max_cloud, limit=100,
                    sort_direction="desc")
                items = sat.simplify_items(catalog)
                selected_items = sat.pick_best_per_period(items, 2, bbox=bbox)
            except Exception as exc:
                stac_error = f"{type(exc).__name__}: {exc}"
                log.warning("AOI %s STAC search failed; will try local cached scenes: %s",
                            aoi_id, exc)

        acquisition = []
        for index, item in enumerate(selected_items):
            pipeline.update_job(
                db, job_id, progress=10 + int(20 * (index / max(1, len(selected_items)))),
                stage=f"reading Sentinel-2 scene {index + 1}/{len(selected_items)}")
            item_result = _persist_scene(db, aoi_id, item, bbox)
            if item_result:
                acquisition.append(item_result)

        observations = _cached_observations(db, aoi_id)
        in_window = [o for o in observations
                     if (o["observation_date"].date() if hasattr(o["observation_date"], "date")
                         else o["observation_date"]) >= start]
        pool = in_window if in_window else observations
        if not pool:
            detail = f"; STAC: {stac_error}" if stac_error else ""
            raise RuntimeError(
                f"No readable Sentinel-2 observations were found for this AOI in "
                f"the last {options.get('lookback_days', 365)} days and no cached scene "
                f"is available{detail}. Try a wider date window or lower cloud threshold."
            )
        pool = sorted(pool, key=lambda o: (o["observation_date"], int(o["id"])))
        latest = pool[-1]
        latest_date = latest["observation_date"].date() if hasattr(latest["observation_date"], "date") else latest["observation_date"]
        earlier_candidates = []
        for obs in pool[:-1]:
            obs_date = obs["observation_date"].date() if hasattr(obs["observation_date"], "date") else obs["observation_date"]
            if (latest_date - obs_date).days >= MIN_TEMPORAL_SEPARATION_DAYS:
                earlier_candidates.append(obs)
        earlier = earlier_candidates[-1] if earlier_candidates else None

        cached_fallback = not bool(selected_items)
        acquisition_mode = "stac_latest" if not cached_fallback else "cached_fallback"
        pipeline.update_job(db, job_id, progress=35, stage="classifying latest AOI observation")
        earlier_result = None
        if earlier:
            pipeline.update_job(db, job_id, progress=40, stage="classifying prior observation")
            earlier_result = pipeline.classify_observation(
                db, int(earlier["id"]), model, job_id=job_id,
                persist=True, replace_existing=True)
        current_result = pipeline.classify_observation(
            db, int(latest["id"]), model, job_id=job_id,
            persist=True, replace_existing=True)

        current_arrays = current_result["_arrays"]
        current_classes = current_arrays["classes"]
        current_confidence = current_arrays["confidence"]
        current_valid = current_arrays["valid"]
        meta = current_arrays["meta"]
        pixel_area_sqm = float(current_result["pixel_area_sqm"])
        model_aoi_mask = clf.aoi_pixel_mask(meta, aoi_geometry)
        if model_aoi_mask is None:
            model_aoi_mask = np.ones(current_classes.shape, dtype=bool)
        scene_coverage = min(100.0, 100.0 * int(model_aoi_mask.sum()) * pixel_area_sqm
                             / max(aoi_area, 1.0))
        valid_coverage = min(100.0, 100.0 * int(current_valid.sum()) * pixel_area_sqm
                             / max(aoi_area, 1.0))

        pipeline.update_job(db, job_id, progress=72, stage="reading ESA WorldCover 2021 reference tiles")
        world_grid = worldcover.make_metric_grid(aoi_geometry, target_crs=meta["crs"])
        world = worldcover.summarize_aoi(aoi_geometry, world_grid)
        world_model_grid = worldcover.warp_to_grid(
            world["_classes_grid"], world_grid, meta, current_classes.shape,
            resampling="nearest", src_nodata=0, dst_nodata=0)
        world_model_valid = (world_model_grid != 0) & model_aoi_mask
        comparable = current_valid & world_model_valid
        model_worldcover_coverage = (
            round(100.0 * int(world_model_valid.sum()) / max(1, int(model_aoi_mask.sum())), 2)
            if world["available"] else 0.0
        )

        threshold = float(options.get("confidence_threshold", 0.60))
        current_builtup = ((current_classes == 1) & current_valid
                           & (current_confidence >= threshold))
        baseline_classes = np.asarray(worldcover.NON_BUILTUP_REFERENCE_CLASSES, dtype=np.uint8)
        baseline_nonbuilt = np.isin(world_model_grid, baseline_classes)
        baseline_conversion = current_builtup & world_model_valid & baseline_nonbuilt

        recent_new_builtup = None
        confidence_grid = current_confidence.copy()
        temporal = None
        if earlier and earlier_result:
            prev_classes, prev_confidence, prev_valid = _warp_previous(earlier_result, current_result)
            prev_date = earlier["observation_date"].date() if hasattr(earlier["observation_date"], "date") else earlier["observation_date"]
            separation_days = (latest_date - prev_date).days
            temporal_valid = current_valid & prev_valid & (prev_confidence >= threshold)
            recent_new_builtup = (current_builtup & temporal_valid & (prev_classes != 1))
            confidence_grid = np.minimum(current_confidence, prev_confidence)
            temporal = {
                "earlier_observation_id": int(earlier["id"]),
                "earlier_date": prev_date.isoformat(),
                "latest_observation_id": int(latest["id"]),
                "latest_date": latest_date.isoformat(),
                "separation_days": separation_days,
                "new_builtup_pixels": int(recent_new_builtup.sum()),
                "new_builtup_area_sqm": round(int(recent_new_builtup.sum()) * pixel_area_sqm, 1),
                "confidence_threshold": threshold,
                "note": "Both dates are classified by the same active model and aligned to the latest scene grid.",
            }

        if world["available"]:
            candidate_mask = baseline_conversion
            if recent_new_builtup is not None:
                candidate_mask = candidate_mask & recent_new_builtup
            candidate_basis = (
                "Latest Sentinel-2 Built-up pixels over ESA WorldCover 2021 non-built-up classes"
                + (" that also changed from non-built-up in the earlier Sentinel-2 scene."
                   if recent_new_builtup is not None else ". Timing of conversion is unknown.")
            )
            baseline_for_candidates = world_model_grid
        elif recent_new_builtup is not None:
            candidate_mask = recent_new_builtup
            candidate_basis = "Recent Sentinel-2 Built-up change only; ESA baseline was unavailable."
            baseline_for_candidates = np.zeros_like(current_classes)
        else:
            candidate_mask = np.zeros_like(current_valid, dtype=bool)
            candidate_basis = "Not assessable: neither ESA baseline nor a usable temporal pair is available."
            baseline_for_candidates = np.zeros_like(current_classes)

        pipeline.update_job(db, job_id, progress=84, stage="measuring and vectorising possible conversion candidates")
        from rasterio.transform import Affine

        min_candidate_area = float(options.get("min_candidate_area_sqm", 500.0))
        # Preserve all candidate pixel islands for the screen/map. The minimum
        # mapping unit is a cartographic threshold, not a reason to erase their area.
        all_candidate_polygons, mapped_candidate_polygons, below_mmu_polygons = (
            _vectorize_candidate_regions(
                candidate_mask,
                Affine(*meta["transform"][:6]),
                meta["crs"],
                min_candidate_area,
                confidence_grid,
                simplify_m=max(1.0, pixel_area_sqm ** 0.5 / 2.0),
            )
        )
        candidate_pixel_count = int(candidate_mask.sum())
        # The exact analysis-grid pixel area remains the aggregate screen total;
        # vector areas below are retained separately for >=MMU map regions.
        candidate_area = round(candidate_pixel_count * pixel_area_sqm, 1)
        mapped_area = round(sum(p["area_sqm"] for p in mapped_candidate_polygons), 2)
        below_mmu_area = round(sum(p["area_sqm"] for p in below_mmu_polygons), 2)
        candidate_scores = confidence_grid[candidate_mask]
        mean_score = round(float(candidate_scores.mean()), 3) if candidate_scores.size else None

        candidate_features = []
        for index, poly in enumerate(all_candidate_polygons[:MAX_MAP_FEATURES], start=1):
            meets_mmu = poly["area_sqm"] >= min_candidate_area
            candidate_features.append({
                "id": index,
                "change_type": "potential_encroachment",
                "is_screen_candidate": True,
                "area_sqm": poly["area_sqm"],
                "confidence": poly.get("mean_confidence"),
                "meets_minimum_mapping_unit": meets_mmu,
                "mapping_status": "mapped" if meets_mmu else "below_minimum_mapping_unit",
                "geometry": _json_geometry(poly["geom_wgs84"]),
            })

        baseline_histogram = []
        if candidate_mask.any() and world["available"]:
            values = baseline_for_candidates[candidate_mask]
            for raw_id in np.unique(values):
                class_id = int(raw_id)
                if class_id not in worldcover.WORLD_COVER_CLASSES:
                    continue
                pixels = int((values == raw_id).sum())
                info = worldcover.WORLD_COVER_CLASSES[class_id]
                baseline_histogram.append({
                    "class_id": class_id,
                    "name": info["name"],
                    "pixels": pixels,
                    "area_sqm": round(pixels * pixel_area_sqm, 1),
                })
            baseline_histogram.sort(key=lambda row: row["area_sqm"], reverse=True)

        warnings = [
            "Model outputs are weak-label proxy predictions; classifier scores are uncalibrated and are not verified truth.",
            "ESA WorldCover is a static 2021 reference map, not a real-time layer; its map classes are not locally surveyed truth.",
            "This screen does not determine legal encroachment. Authoritative cadastral/public-land/right-of-way boundaries and field verification are required.",
            "WorldCover does not have a separate road class. Road and Railway areas come from the U-TRACE model; their spatial-holdout F1 scores are 0.513 and 0.339 respectively.",
            "Sentinel-2 is nominally 10 m and mixed pixels cannot establish individual building footprints.",
        ]
        if stac_error:
            warnings.append(f"Live STAC search was unavailable; cached imagery was used where possible ({stac_error[:240]}).")
        if scene_coverage < 95:
            warnings.append(f"The selected Sentinel-2 scene footprint covers about {scene_coverage:.1f}% of the AOI grid; class areas cover only the observed portion.")
        if valid_coverage < 70:
            warnings.append(f"Cloud/shadow-masked valid pixels cover only about {valid_coverage:.1f}% of the AOI area; candidate totals may be incomplete.")
        if world["coverage_pct"] < 95:
            warnings.append(f"ESA WorldCover covers {world['coverage_pct']:.1f}% of its AOI reference grid; unclassified cells are excluded.")
        if below_mmu_polygons:
            warnings.append(
                f"{len(below_mmu_polygons)} candidate pixel patches are below the "
                f"{min_candidate_area:.0f} m² minimum mapping unit. They remain visible "
                "as preliminary screen signals and are not mapped-size findings."
            )
        if len(all_candidate_polygons) > MAX_MAP_FEATURES:
            warnings.append(f"Map preview is limited to the {MAX_MAP_FEATURES} largest candidate regions; pixel-area totals include all candidates.")

        if not world["available"] and recent_new_builtup is None:
            screen_status = "not_assessable"
        elif scene_coverage < 70 or valid_coverage < 50:
            screen_status = "partial"
        else:
            screen_status = "screening_only"

        screen = {
            "status": screen_status,
            "label": "Potential built-up conversion screen — not a legal encroachment finding",
            "basis": candidate_basis,
            "baseline_year": worldcover.PRODUCT_YEAR if world["available"] else None,
            "baseline_classes": baseline_histogram,
            "minimum_mapping_unit_sqm": min_candidate_area,
            "candidate_pixel_count": candidate_pixel_count,
            "candidate_region_count": len(all_candidate_polygons),
            "mapped_region_count": len(mapped_candidate_polygons),
            "below_minimum_mapping_unit_region_count": len(below_mmu_polygons),
            "map_feature_count": len(candidate_features),
            "map_features_truncated": len(all_candidate_polygons) > MAX_MAP_FEATURES,
            "area_sqm": candidate_area if (world["available"] or recent_new_builtup is not None) else None,
            "candidate_pixel_area_sqm": candidate_area
            if (world["available"] or recent_new_builtup is not None) else None,
            "area_ha": round(candidate_area / 10000.0, 4)
            if (world["available"] or recent_new_builtup is not None) else None,
            "share_of_aoi_pct": round(100.0 * candidate_area / aoi_area, 4)
            if aoi_area and (world["available"] or recent_new_builtup is not None) else None,
            "mapped_area_sqm": mapped_area,
            "mapped_area_ha": round(mapped_area / 10000.0, 4),
            "mapped_share_of_aoi_pct": round(100.0 * mapped_area / aoi_area, 4) if aoi_area else None,
            "below_minimum_mapping_unit_area_sqm": below_mmu_area,
            "mean_classifier_confidence": mean_score,
            "confidence_pct": round(mean_score * 100.0, 1) if mean_score is not None else None,
            "confidence_definition": (
                "Area-weighted mean of the classifier's uncalibrated max-class score on candidate pixels. "
                "With a temporal pair, each pixel uses the lower of the latest and earlier max-class scores. "
                "This is not verified accuracy or a probability of legal encroachment."
            ),
            "comparison_coverage_pct": round(
                100.0 * int(comparable.sum()) / max(1, int(model_aoi_mask.sum())), 2),
            "candidate_features": candidate_features,
            "legal_finding": False,
            "disclaimer": warnings[2],
        }

        current_conf_scores = current_confidence[current_valid]
        current_landcover = {
            "observation_id": int(latest["id"]),
            "item_id": latest["item_id"],
            "observation_date": latest_date.isoformat(),
            "cloud_cover_pct": float(latest["cloud_cover_pct"])
            if latest.get("cloud_cover_pct") is not None else None,
            "pixel_size_m": round(float(current_arrays.get("pixel_size_m") or
                                          meta.get("effective_pixel_m") or 10.0), 2),
            "pixel_area_sqm": round(pixel_area_sqm, 2),
            "model_version": metrics.get("version_tag"),
            "algorithm": metrics.get("algorithm_display", metrics.get("algorithm")),
            "features": model.get("features", []),
            "classes": _class_rows(current_result["class_summary"]),
            "mean_classifier_confidence": round(float(current_conf_scores.mean()), 3)
            if current_conf_scores.size else None,
            "valid_pixel_coverage_pct_of_aoi": round(valid_coverage, 2),
            "prediction_id": current_result.get("prediction_id"),
            "raster_path": current_result.get("raster_path"),
        }
        if earlier_result:
            prev_conf_scores = earlier_result["_arrays"]["confidence"][earlier_result["_arrays"]["valid"]]
            current_landcover["earlier_observation"] = {
                "observation_id": int(earlier["id"]),
                "observation_date": (earlier["observation_date"].date().isoformat()
                                     if hasattr(earlier["observation_date"], "date")
                                     else earlier["observation_date"].isoformat()),
                "mean_classifier_confidence": round(float(prev_conf_scores.mean()), 3)
                if prev_conf_scores.size else None,
            }

        # Strip large numpy arrays before writing JSONB; they were only needed for
        # the calculations in this worker.
        result = {
            "aoi": {
                "id": int(aoi_row.id), "name": aoi_row.name,
                "area_sqm": round(aoi_area, 1), "area_ha": round(aoi_area / 10000.0, 4),
                "boundary_kind": aoi_row.boundary_kind,
            },
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "acquisition": {
                "mode": acquisition_mode,
                "lookback_days": int(options.get("lookback_days", 365)),
                "max_cloud_pct": max_cloud,
                "scenes_read": acquisition,
                "stac_search_error": stac_error,
                "note": "Latest available Sentinel-2 L2A scene in the requested window; satellite revisit is not live video.",
            },
            "current_landcover": current_landcover,
            "reference_landcover": {
                "available": world["available"],
                "product": world["product"],
                "reference_year": world["reference_year"],
                "native_resolution_m": world["native_resolution_m"],
                "analysis_resolution_m": world["analysis_resolution_m"],
                "coverage_pct": world["coverage_pct"],
                "classified_area_sqm": world["classified_area_sqm"],
                "tiles": world["tiles"],
                "requested_tiles": world["requested_tiles"],
                "errors": world["errors"],
                "classes": world["classes"],
                "license": world["license"],
                "attribution": world["attribution"],
                "roads_note": "ESA WorldCover does not separate roads; see the Sentinel model's Road class and OSM centerline reference below.",
            },
            "coverage": {
                "scene_footprint_pct_of_aoi": round(scene_coverage, 2),
                "valid_sentinel_pct_of_aoi": round(valid_coverage, 2),
                "worldcover_pct_of_aoi_grid": world["coverage_pct"],
                "model_worldcover_comparison_pct": model_worldcover_coverage,
            },
            "temporal_comparison": temporal,
            "road_network_reference": _osm_road_summary(aoi_geometry),
            "encroachment_screen": screen,
            "warnings": warnings,
            "provenance": {
                "sentinel_collection": "Sentinel-2 L2A via AWS Earth Search STAC",
                "worldcover_product": "ESA WorldCover 10 m 2021 v200 (public AWS COG)",
                "model_is_proxy_label": bool(metrics.get("is_proxy_label", True)),
                "class_mapping": metrics.get("class_mapping", {}),
                "spatial_holdout_macro_f1": metrics.get("metrics_spatial_holdout", {}).get("macro_f1"),
                "worldcover_global_overall_accuracy_pct": 76.7,
                "worldcover_accuracy_note": "Published global overall accuracy; not Mumbai-specific and not used as per-pixel confidence.",
                "reference_classes_considered_nonbuiltup": list(worldcover.NON_BUILTUP_REFERENCE_CLASSES),
                "confidence_threshold": threshold,
            },
        }
        pipeline.update_job(db, job_id, progress=100, stage="AOI analysis complete",
                            status="completed", result=result)
    except Exception as exc:
        pipeline.fail_job(db, job_id, exc)
    finally:
        db.close()
