"""Build a CITY-WIDE Mumbai training dataset (v3) from real Sentinel-2 pixels.

What this does
--------------
The v2 dataset sampled 18 hand-placed windows in Mumbai. v3 tiles the whole
municipal extent on a regular grid, so the training set covers the entire city
rather than a few chosen neighbourhoods:

  bbox     72.77 - 73.02 E, 18.87 - 19.28 N   (~28 x 45 km)
  grid     ~2.2 km x 2.2 km cells  ->  ~250 cells
  samples  per-area cap, drawn only from valid (cloud/shadow masked) pixels
  labels   the same documented weak-label rule (OSM road/rail buffers + spectral)

It never overwrites v2. Output goes to a new versioned folder.

Usage
-----
  python scripts/build_city_dataset.py                    # full city, ~250 cells
  python scripts/build_city_dataset.py --cells 60         # quick subset
  python scripts/build_city_dataset.py --per-cell 250
  python scripts/build_city_dataset.py --resume           # continue a stopped run

Resumability matters: the full city takes 30-50 minutes of network reads, so a
partial run must be continuable rather than restarted. Completed cells are recorded
in `progress.json` next to the CSV.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import satellite as sat          # noqa: E402
from app.services import training_data as td       # noqa: E402

CITY_BBOX = [72.77, 18.87, 73.02, 19.28]
VERSION = "utrace_weaklabel_v3_city"
OUT = td.ARTIFACT_DIR / "landuse" / f"{VERSION}_dataset"
CSV_PATH = OUT / "samples.csv"
PROGRESS = OUT / "progress.json"

FIELDS = ["spatial_group", "area_name", "lon", "lat", *td.FEATURES,
          "class_id", "class_name", "label_source", "label_is_verified",
          "label_caveat", "scene_id", "acquired_at", "valid_frac"]


def tile_city(bbox, cell_deg_x=0.022, cell_deg_y=0.020):
    """Regular grid over the whole city extent (≈2.2 km cells at this latitude)."""
    minx, miny, maxx, maxy = bbox
    cells = []
    y = miny
    while y < maxy:
        x = minx
        while x < maxx:
            cells.append([round(x, 4), round(y, 4),
                          round(min(x + cell_deg_x, maxx), 4),
                          round(min(y + cell_deg_y, maxy), 4)])
            x += cell_deg_x
        y += cell_deg_y
    return cells


def city_osm_lines(kind, bbox):
    """Fetch road/rail centrelines ONCE for the whole city and cache them.

    The v2 builder called Overpass per study area. Across 250 cells that is 500
    Overpass requests for the same city — slow, and rude to a volunteer service.
    One city-wide fetch, clipped in memory per cell, is both faster and more polite.
    """
    from app.services import osm
    data = osm.cached_fetch(bbox, tag=kind)
    lines = osm.as_lines(data["roads"] if kind == "road" else data["rails"])
    print(f"  OSM {kind}: {len(lines)} centrelines (source {data.get('source')})", flush=True)
    return lines, data


def clip_lines(lines, bbox, pad_deg=0.004):
    from shapely.geometry import box as shp_box
    win = shp_box(bbox[0] - pad_deg, bbox[1] - pad_deg,
                  bbox[2] + pad_deg, bbox[3] + pad_deg)
    return [ln for ln in lines if ln.intersects(win)]


def land_cells(aoi_geom, cells):
    """Keep only cells that actually contain Mumbai land.

    A raw bbox grid over Mumbai is roughly half Arabian Sea and Thane Creek; sampling
    those cells wastes minutes of downloads and floods the dataset with water pixels.
    """
    from shapely.geometry import box as shp_box
    keep = []
    for c in cells:
        cell = shp_box(*c)
        if aoi_geom.intersects(cell):
            frac = cell.intersection(aoi_geom).area / max(cell.area, 1e-12)
            if frac > 0.02:
                keep.append((c, round(frac, 3)))
    return keep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cells", type=int, default=0, help="limit number of grid cells")
    ap.add_argument("--per-cell", type=int, default=260)
    ap.add_argument("--max-cloud", type=float, default=20.0)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--all-cells", action="store_true",
                    help="include sea cells (much slower, biases Water heavily)")
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--end", default="2025-03-31")
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    period = (date.fromisoformat(args.start), date.fromisoformat(args.end))
    cells = tile_city(CITY_BBOX)
    land_frac = {}
    if not args.all_cells:
        import json as _json
        from shapely.geometry import shape
        from sqlalchemy import text as _text
        from app.db import engine
        with engine.connect() as conn:
            row = conn.execute(_text("""
                SELECT ST_AsGeoJSON(geom) FROM property_monitor.aoi_regions
                 WHERE aoi_type IN ('study_area','district')
                 ORDER BY ST_Area(geom) DESC LIMIT 1""")).first()
        if row and row[0]:
            aoi_geom = shape(_json.loads(row[0]))
            kept = land_cells(aoi_geom, cells)
            land_frac = {tuple(c): f for c, f in kept}
            cells = [c for c, _ in kept]
            print(f"clipped to Mumbai land: {len(cells)} of {len(tile_city(CITY_BBOX))} cells",
                  flush=True)
    if args.cells:
        # spread the subset across the city rather than taking the first N (which
        # would all be in the south-west corner and badly biased)
        step = max(1, len(cells) // args.cells)
        cells = cells[::step][:args.cells]

    done = {}
    if args.resume and PROGRESS.exists():
        done = json.loads(PROGRESS.read_text())
        print(f"resuming: {sum(1 for v in done.values() if v.get('status') == 'ok')} "
              f"cells already complete", flush=True)

    print(f"city bbox {CITY_BBOX} -> {len(cells)} cells, {args.per_cell} samples/cell",
          flush=True)
    print(f"output: {CSV_PATH}", flush=True)

    print("fetching city-wide OSM centrelines once…", flush=True)
    city_roads, road_meta = city_osm_lines("road", CITY_BBOX)
    city_rails, rail_meta = city_osm_lines("rail", CITY_BBOX)

    rng = np.random.default_rng(7)
    write_header = not (args.resume and CSV_PATH.exists())
    fh = CSV_PATH.open("a" if not write_header else "w", newline="")
    w = csv.DictWriter(fh, fieldnames=FIELDS)
    if write_header:
        w.writeheader()

    totals = {c: 0 for c in td.CLASSES.values()}
    rows_written = 0
    ok_cells = failed = empty = 0
    t0 = time.time()

    try:
        for gid, bbox in enumerate(cells):
            key = f"{gid}:{bbox}"
            if done.get(key, {}).get("status") == "ok":
                continue
            name = f"city_cell_{gid:03d}"
            try:
                stac = sat.stac_search(bbox, period[0], period[1],
                                       max_cloud=args.max_cloud, limit=6)
                items = sat.simplify_items(stac)
                if not items:
                    done[key] = {"status": "no_scenes", "bbox": bbox}
                    empty += 1
                    continue
                chosen = sat.pick_best_per_period(items, 1, bbox=bbox)[0]
                comp = sat.composite(sat.cache_scene(chosen, bbox))
            except Exception as exc:
                done[key] = {"status": f"failed: {type(exc).__name__}", "bbox": bbox}
                failed += 1
                print(f"  [{gid:3d}] {name} FAILED {type(exc).__name__}", flush=True)
                continue

            feats = comp["features"]
            mask = feats["_valid"]
            idx = np.argwhere(mask)
            if len(idx) < 50:
                done[key] = {"status": "no_valid_pixels", "bbox": bbox}
                empty += 1
                continue

            take = min(args.per_cell, len(idx))
            sel = idx[rng.choice(len(idx), size=take, replace=False)]

            # clip the city-wide lines to this cell instead of re-querying Overpass
            road = {"available": True, "lines": clip_lines(city_roads, bbox),
                    "buffer_m": 18.0, "source": road_meta.get("source"),
                    "license": road_meta.get("license")}
            rail = {"available": True, "lines": clip_lines(city_rails, bbox),
                    "buffer_m": 22.0, "source": rail_meta.get("source"),
                    "license": rail_meta.get("license")}

            meta = comp["meta"]
            tr = meta["transform"]

            def px_xy(r, c):
                return (tr[0] * (c + 0.5) + tr[1] * (r + 0.5) + tr[2],
                        tr[3] * (c + 0.5) + tr[4] * (r + 0.5) + tr[5])

            if meta["crs"] not in ("EPSG:4326", "OGC:CRS84"):
                from pyproj import Transformer
                tf = Transformer.from_crs(meta["crs"], "EPSG:4326", always_xy=True)
                to_ll = tf.transform
            else:
                to_ll = lambda x, y: (x, y)  # noqa: E731

            xs, ys = zip(*(px_xy(int(r), int(c)) for r, c in sel))
            lls = np.array([to_ll(x, y) for x, y in zip(xs, ys)])

            def hits(lines, buf_m):
                out = np.zeros(len(lls), dtype=bool)
                if not lines:
                    return out
                from shapely.geometry import Point
                from shapely.ops import unary_union
                try:
                    from pyproj import Geod
                    geod = Geod(ellps="WGS84")
                    buff = unary_union([ln.buffer(max(buf_m, 1e-6) / 111320.0)
                                        for ln in lines])
                except Exception:
                    return out
                for i, (lon, lat) in enumerate(lls):
                    if buff.contains(Point(lon, lat)):
                        out[i] = True
                return out

            road_hit = hits(road["lines"], road["buffer_m"])
            rail_hit = hits(rail["lines"], rail["buffer_m"])

            # sample the feature arrays at the selected pixels
            def col(key):
                return feats[key][tuple(sel.T)]

            ndvi, ndwi, ndbi = col("NDVI"), col("NDWI"), col("NDBI")
            labels = td._weak_label(None, ndvi, ndwi, ndbi, road_hit, rail_hit)

            vf = float(mask.mean())
            kept = 0
            for i, lab in enumerate(labels):
                if lab == 0:
                    continue
                row = {
                    "spatial_group": gid, "area_name": name,
                    "lon": round(float(lls[i][0]), 6), "lat": round(float(lls[i][1]), 6),
                    "class_id": int(lab), "class_name": td.CLASSES[int(lab)],
                    "label_source": "osm_buffer+spectral_rule_v1",
                    "label_is_verified": "false",
                    "label_caveat": ("Weak label derived from OSM centrelines and spectral "
                                     "indices, not field-verified truth."),
                    "scene_id": chosen["item_id"],
                    "acquired_at": chosen.get("acquired_at", ""),
                    "valid_frac": round(vf, 3),
                }
                for f in td.FEATURES:
                    row[f] = round(float(feats[f][sel[i][0], sel[i][1]]), 6)
                w.writerow(row)
                totals[td.CLASSES[int(lab)]] += 1
                kept += 1
            rows_written += kept
            ok_cells += 1
            done[key] = {"status": "ok", "bbox": bbox, "rows": kept,
                         "scene": chosen["item_id"]}

            if ok_cells % 5 == 0:
                fh.flush()
                PROGRESS.write_text(json.dumps(done, indent=1))
                el = time.time() - t0
                rate = ok_cells / max(el, 1e-6)
                remaining = len(cells) - (ok_cells + failed + empty)
                eta = remaining / rate / 60 if rate > 0 else 0
                print(f"  [{gid:3d}/{len(cells)}] {name} +{kept} rows "
                      f"| total {rows_written} | {rate*60:.1f} cells/min | ETA {eta:.0f} min",
                      flush=True)
    finally:
        fh.flush()
        fh.close()
        PROGRESS.write_text(json.dumps(done, indent=1))

    meta = {
        "dataset_version": VERSION,
        "created": date.today().isoformat(),
        "source": "Sentinel-2 L2A via AWS Earth Search STAC (open, no credentials)",
        "city_bbox": CITY_BBOX,
        "grid_cells": len(cells),
        "cells_ok": ok_cells, "cells_failed": failed, "cells_empty": empty,
        "per_cell_sample_cap": args.per_cell,
        "period": [str(period[0]), str(period[1])],
        "features": td.FEATURES,
        "classes": td.CLASSES,
        "label_rule": "utm_weak_rule_v1 (rail 22m > road 18m > NDWI > NDVI/NDBI)",
        "label_is_verified_truth": False,
        "rows_total": rows_written,
        "class_totals": totals,
        "spatial_groups": ok_cells,
        "resume_supported": True,
        "limitations": [
            "Labels are weak proxies (OSM buffers + spectral thresholds), not field truth.",
            "10 m pixels cannot resolve individual buildings or separate narrow rail corridors.",
            "Sampling is random within valid pixels, so class proportions reflect area not importance.",
        ],
    }
    (OUT / "manifest.json").write_text(json.dumps(meta, indent=2))
    print("\n=== DATASET BUILT ===")
    print(f"rows      : {rows_written}")
    print(f"cells ok  : {ok_cells}  failed: {failed}  empty: {empty}")
    print(f"classes   : {json.dumps(totals)}")
    print(f"wrote     : {CSV_PATH}")
    print(f"manifest  : {OUT/'manifest.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
