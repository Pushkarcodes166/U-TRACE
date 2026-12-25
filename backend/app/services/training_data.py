"""Training-data construction for the U-TRACE land-cover model.

Honesty rules baked into this module:
  * Labels produced here are WEAK-LABEL PROXIES derived from spectral indices and
    OSM road/rail centrelines. They are not human-verified ground truth, and every
    row records that fact.
  * Provenance (scene id, acquisition date, label source, label rule) is stored per
    sample so validation metrics can be reported alongside their real quality.
  * Training/validation splits are SPATIAL (blocked by tile group), never random
    pixel splits.
"""
from __future__ import annotations

import csv
import json
import logging
import math
from datetime import date
from pathlib import Path
from typing import Iterable

import numpy as np
from pyproj import Transformer

from ..config import ARTIFACT_DIR
from . import satellite as sat

log = logging.getLogger("utrace.training")

CLASSES = {1: "Built-up", 2: "Road", 3: "Railway", 4: "Vegetation/Open Area", 5: "Water"}
FEATURES = ["B02", "B03", "B04", "B08", "NDVI", "NDWI", "NDBI"]

# Mumbai sub-windows used to build a spatially varied training set.
# Each entry: (label, bbox=[minx,miny,maxx,maxy], dominant-expected-class hint)
TRAINING_AREAS = [
    ("dense_urban_dadar",   [72.830, 19.005, 72.860, 19.030]),
    ("dense_urban_bandra",  [72.820, 19.045, 72.850, 19.070]),
    ("port_industrial",     [72.845, 18.940, 72.880, 18.970]),
    ("suburban_andehri",    [72.845, 19.105, 72.880, 19.135]),
    ("green_airoli",        [72.980, 19.140, 73.020, 19.175]),
    ("coastal_water",       [72.780, 18.990, 72.815, 19.020]),
    ("marshland_thanekh",   [72.960, 19.180, 73.000, 19.215]),
    ("airport_open",        [72.855, 19.080, 72.890, 19.110]),
    ("slum_dharavi",        [72.845, 19.035, 72.870, 19.060]),
    ("suburb_powai",        [72.900, 19.110, 72.935, 19.140]),
    ("harbour_water",       [72.870, 18.955, 72.910, 18.985]),
    ("thane_creek_water",   [72.930, 19.030, 72.970, 19.060]),
    ("central_rail_corridor", [72.885, 19.010, 72.915, 19.040]),
    ("western_rail_corridor", [72.815, 19.015, 72.845, 19.045]),
    ("suburb_ghatkopar",    [72.890, 19.080, 72.920, 19.110]),
    ("industrial_wadala",   [72.860, 19.000, 72.890, 19.025]),
    ("mangrove_navi",       [72.985, 19.060, 73.020, 19.090]),
    ("open_land_aarey",     [72.955, 19.170, 72.995, 19.205]),
]


def _weak_label(feats, ndvi: np.ndarray, ndwi: np.ndarray, ndbi: np.ndarray,
                road: np.ndarray, rail: np.ndarray) -> np.ndarray:
    """Deterministic, documented weak-labelling rule.

    Order matters and is recorded in the dataset manifest:
      1. rail buffer  -> Railway (3)
      2. road buffer AND built-up-like spectrum -> Road (2); a road buffer over
         vegetation or water is not labelled as road, because a 12 m buffer around
         a centreline clips adjacent land cover (documented limitation).
      3. NDWI > 0.10  -> Water (5)
      4. NDVI > 0.35 and NDBI < 0.00 -> Vegetation/Open Area (4)
      5. NDBI > 0.00 or NDVI < 0.15  -> Built-up (1)
      6. otherwise    -> 0 (ambiguous, excluded from training)
    """
    labels = np.zeros(len(ndvi), dtype=np.int16)
    # exclude vegetation/water pixels that merely fall inside a road corridor buffer
    builtup_like = (ndvi < 0.35) & (ndwi <= 0.10)
    labels[rail] = 3
    labels[(labels == 0) & road & builtup_like] = 2
    labels[(labels == 0) & (ndwi > 0.10)] = 5
    labels[(labels == 0) & (ndvi > 0.35) & (ndbi < 0.00)] = 4
    labels[(labels == 0) & ((ndbi > 0.00) | (ndvi < 0.15))] = 1
    return labels


def _osm_line_buffer(bbox: list[float], kind: str, buffer_m: float) -> dict:
    """Road/rail centrelines from OSM, used ONLY as weak labels for classes 2 and 3.

    Fails soft: if OSM is unreachable that is recorded and road/rail weak labels
    are simply absent rather than invented.
    """
    from . import osm

    data = osm.cached_fetch(bbox, tag=kind)
    lines = osm.as_lines(data["roads"] if kind == "road" else data["rails"])
    return {
        "available": bool(lines),
        "lines": lines,
        "buffer_m": buffer_m,
        "source": data.get("source"),
        "license": data.get("license"),
        "retrieved": data.get("retrieved"),
        "feature_count": len(lines),
        "errors": data.get("errors", []),
    }


DATASET_VERSION = "utrace_weaklabel_v2"


def build_dataset(out_dir: Path | None = None, per_area_samples: int = 600,
                  max_cloud: float = 20.0, period: tuple[date, date] | None = None) -> dict:
    """Acquire real Sentinel-2 pixels over Mumbai and emit a versioned training CSV."""
    out_dir = out_dir or (ARTIFACT_DIR / "landuse" / f"{DATASET_VERSION}_dataset")
    out_dir.mkdir(parents=True, exist_ok=True)
    period = period or (date(2025, 1, 1), date(2025, 3, 31))

    rng = np.random.default_rng(42)
    rows: list[dict] = []
    area_meta = []
    osm_summary = {"road": 0, "rail": 0, "areas_with_osm": 0}

    for gid, (name, bbox) in enumerate(TRAINING_AREAS):
        try:
            stac = sat.stac_search(bbox, period[0], period[1], max_cloud=max_cloud, limit=6)
            items = sat.simplify_items(stac)
            if not items:
                log.warning("no scenes for %s", name)
                area_meta.append({"group": gid, "name": name, "status": "no_scenes"})
                continue
            chosen = sat.pick_best_per_period(items, 1, bbox=bbox)[0]
            scene = sat.cache_scene(chosen, bbox)
            comp = sat.composite(scene)
        except Exception as exc:
            log.warning("acquisition failed for %s: %s", name, exc)
            area_meta.append({"group": gid, "name": name, "status": f"failed: {exc}"})
            continue

        feats = comp["features"]
        mask = feats["_valid"]
        h, w = mask.shape
        idx = np.argwhere(mask)
        if len(idx) == 0:
            area_meta.append({"group": gid, "name": name, "status": "no_valid_pixels"})
            continue
        take = min(per_area_samples, len(idx))
        sel = idx[rng.choice(len(idx), size=take, replace=False)]

        # OSM weak labels for road / rail
        road_buf = _osm_line_buffer(bbox, "road", 18.0)
        rail_buf = _osm_line_buffer(bbox, "rail", 22.0)
        osm_ok = road_buf["available"] or rail_buf["available"]
        if osm_ok:
            osm_summary["areas_with_osm"] += 1
            osm_summary["road"] += road_buf.get("feature_count", 0)
            osm_summary["rail"] += rail_buf.get("feature_count", 0)

        meta = comp["meta"]
        tr = meta["transform"]
        def px_to_ll(r, c):
            # array coordinates are in the downsampled grid; transform is for that grid
            x = tr[0] * (c + 0.5) + tr[1] * (r + 0.5) + tr[2]
            y = tr[3] * (c + 0.5) + tr[4] * (r + 0.5) + tr[5]
            return x, y
        if meta["crs"] not in ("EPSG:4326", "OGC:CRS84"):
            t = Transformer.from_crs(meta["crs"], "EPSG:4326", always_xy=True)

            def to_ll(x, y):
                return t.transform(x, y)
        else:
            def to_ll(x, y):
                return x, y

        lls = np.array([to_ll(*px_to_ll(int(r), int(c))) for r, c in sel])

        # rasterise OSM buffers onto sample points (in degrees → use metric distance)
        def buffer_hit(lines, buf_m, idx_rows):
            hits = np.zeros(len(idx_rows), dtype=bool)
            if not lines:
                return hits
            pts_ll = np.array([to_ll(*px_to_ll(int(r), int(c))) for r, c in idx_rows])
            tm = Transformer.from_crs("EPSG:4326", "EPSG:32643", always_xy=True)
            pts_m = np.array([tm.transform(lo, la) for lo, la in pts_ll])
            for ln in lines:
                lm = np.array([tm.transform(x, y) for x, y in ln.coords])
                if len(lm) < 2:
                    continue
                for i, (px, py) in enumerate(pts_m):
                    # cheap distance to polyline segments
                    a = lm[:-1]; b = lm[1:]
                    ab = b - a
                    ap = np.stack([px - a[:, 0], py - a[:, 1]], axis=1)
                    denom = (ab ** 2).sum(axis=1)
                    denom[denom == 0] = 1e-9
                    tt = np.clip((ap * ab).sum(axis=1) / denom, 0, 1)
                    proj = a + ab * tt[:, None]
                    d = np.hypot(px - proj[:, 0], py - proj[:, 1]).min()
                    if d <= buf_m:
                        hits[i] = True
            return hits

        road_hit = buffer_hit(road_buf.get("lines", []), road_buf.get("buffer_m", 18.0), sel)
        rail_hit = buffer_hit(rail_buf.get("lines", []), rail_buf.get("buffer_m", 22.0), sel)

        ndvi_s = np.array([feats["NDVI"][r, c] for r, c in sel])
        ndwi_s = np.array([feats["NDWI"][r, c] for r, c in sel])
        ndbi_s = np.array([feats["NDBI"][r, c] for r, c in sel])
        labels = _weak_label(None, ndvi_s, ndwi_s, ndbi_s, road_hit, rail_hit)

        for i, (r, c) in enumerate(sel):
            lab = int(labels[i])
            if lab == 0:
                continue
            rows.append({
                "B02": float(feats["B02"][r, c]),
                "B03": float(feats["B03"][r, c]),
                "B04": float(feats["B04"][r, c]),
                "B08": float(feats["B08"][r, c]),
                "NDVI": float(ndvi_s[i]),
                "NDWI": float(ndwi_s[i]),
                "NDBI": float(ndbi_s[i]),
                "class_id": lab,
                "class_name": CLASSES[lab],
                "label_source": "weak_label_rule_" + ("osm_buffer" if (road_hit[i] or rail_hit[i]) else "spectral_index"),
                "spatial_group": gid,
                "area_name": name,
                "lon": float(lls[i][0]),
                "lat": float(lls[i][1]),
                "scene_id": meta["item_id"],
                "acquired_at": meta["acquired_at"],
                "label_is_verified": False,
                "label_caveat": "weak-label proxy derived from spectral indices/OSM; not field-verified",
            })

        area_meta.append({"group": gid, "name": name, "status": "ok",
                          "scene": meta["item_id"], "acquired_at": meta["acquired_at"],
                          "samples": int(len(sel)),
                          "valid_fraction": comp["valid_fraction"],
                          "osm_available": osm_ok})

    csv_path = out_dir / "samples.csv"
    with csv_path.open("w", newline="") as fh:
        if rows:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    counts = {}
    for r in rows:
        counts[r["class_name"]] = counts.get(r["class_name"], 0) + 1

    manifest = {
        "dataset_version": DATASET_VERSION,
        "created": date.today().isoformat(),
        "source": "COPERNICUS/S2_SR_HARMONIZED equivalents via AWS earth-search STAC",
        "period": [period[0].isoformat(), period[1].isoformat()],
        "features": FEATURES,
        "class_mapping": CLASSES,
        "labeling_rule": "rail_buffer(22m) > road_buffer(18m) AND not_vegetation_or_water > NDWI>0.10 Water > NDVI>0.35&NDBI<0 Vegetation > NDBI>0 or NDVI<0.15 Built-up > else ambiguous/excluded",
        "total_samples": len(rows),
        "class_counts": counts,
        "areas": area_meta,
        "osm_reference": osm_summary,
        "is_verified_truth": False,
        "limitations": [
            "Labels are weak-label proxies, not field-verified ground truth.",
            "Road/Railway labels depend on OSM centreline buffers; OSM coverage in dense Mumbai is incomplete.",
            "10 m Sentinel-2 pixels mix land covers at boundaries; mixed pixels inflate label noise.",
            "Spatial splits are required for honest metrics; random pixel splits leak.",
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
    manifest["csv_path"] = str(csv_path)
    return manifest
