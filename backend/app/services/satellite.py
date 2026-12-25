"""Satellite acquisition.

Real data path:
  STAC (AWS Element84 Earth Search) -> Sentinel-2 L2A COG assets -> windowed read
  through rasterio /vsicurl.

No credentials are required. If the network is unavailable the service degrades to
records already cached on disk and says so, rather than fabricating pixels.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import httpx
import numpy as np

from ..config import CACHE_DIR, settings

log = logging.getLogger("utrace.satellite")

BANDS = {"B02": "blue", "B03": "green", "B04": "red", "B08": "nir"}
SCL_ASSET = "scl"
MAX_PIXELS = 400  # per axis — keeps demo reads fast and memory-bounded


# ---------------------------------------------------------------------------
# STAC discovery
# ---------------------------------------------------------------------------
def stac_search(bbox: list[float], start: date, end: date, max_cloud: float = 20.0,
                limit: int = 8, sort_direction: str = "asc") -> dict:
    if sort_direction not in ("asc", "desc"):
        raise ValueError("sort_direction must be 'asc' or 'desc'")
    payload = {
        "collections": [settings.stac_collection],
        "bbox": bbox,
        "datetime": f"{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z",
        "limit": limit,
        "query": {"eo:cloud_cover": {"lt": max_cloud}},
        "sortby": [{"field": "properties.datetime", "direction": sort_direction}],
    }
    url = f"{settings.stac_url}/search"
    last_err = None
    for attempt in range(settings.http_retries + 1):
        try:
            with httpx.Client(timeout=settings.http_timeout_s) as client:
                r = client.post(url, json=payload)
                r.raise_for_status()
                return r.json()
        except Exception as exc:  # network/HTTP failure
            last_err = exc
            log.warning("STAC search attempt %s failed: %s", attempt + 1, exc)
    raise RuntimeError(f"STAC search failed after retries: {last_err}")


def simplify_items(stac_json: dict) -> list[dict]:
    """Normalise STAC features into observation dicts, one per scene."""
    out = []
    for f in stac_json.get("features", []):
        p = f.get("properties", {})
        assets = f.get("assets", {})
        band_assets = {k: assets[v]["href"] for k, v in BANDS.items() if v in assets}
        scl = assets[SCL_ASSET]["href"] if SCL_ASSET in assets else None
        if len(band_assets) < 4:
            continue
        out.append(
            {
                "item_id": f["id"],
                "platform": p.get("platform"),
                "acquired_at": p.get("datetime"),
                "cloud_cover": p.get("eo:cloud_cover"),
                "tile": p.get("grid:code") or (f["id"].split("_")[1] if "_" in f["id"] else None),
                "bands": band_assets,
                "scl": scl,
                "footprint": f.get("geometry"),
                "bbox": f.get("bbox"),
                "collection": f.get("collection"),
                "mgs": p.get("s2:mgrs_tile"),
            }
        )
    return out


def _contains(bbox: list[float], footprint: dict | None) -> bool:
    """Does the scene footprint contain the bbox centre? Used to break ties when
    a bbox straddles two MGRS tiles."""
    if not footprint:
        return True
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    rings = []
    if footprint.get("type") == "Polygon":
        rings = [footprint["coordinates"][0]]
    elif footprint.get("type") == "MultiPolygon":
        rings = [p[0] for p in footprint["coordinates"]]
    for ring in rings:
        inside = False
        n = len(ring)
        for i in range(n):
            x1, y1 = ring[i]
            x2, y2 = ring[(i + 1) % n]
            if ((y1 > cy) != (y2 > cy)) and (cx < (x2 - x1) * (cy - y1) / (y2 - y1) + x1):
                inside = not inside
        if inside:
            return True
    return False


def pick_best_per_period(items: list[dict], n_periods: int = 2,
                         bbox: list[float] | None = None) -> list[dict]:
    """Group scenes by calendar month and keep the least-cloudy scene per month,
    so temporal comparison uses genuinely different observation windows.

    Ties inside a month are broken by footprint containment (MGRS tile overlap),
    then by cloud cover.
    """
    buckets: dict[str, dict] = {}
    for it in items:
        if not it.get("acquired_at"):
            continue
        month = it["acquired_at"][:7]
        cur = buckets.get(month)
        if cur is None:
            buckets[month] = it
            continue
        if bbox is not None:
            cur_in = _contains(bbox, cur.get("footprint"))
            new_in = _contains(bbox, it.get("footprint"))
            if new_in and not cur_in:
                buckets[month] = it
                continue
            if cur_in and not new_in:
                continue
        cc, cur_cc = it.get("cloud_cover"), cur.get("cloud_cover")
        if cc is not None and (cur_cc is None or cc < cur_cc):
            buckets[month] = it
    ordered = [buckets[m] for m in sorted(buckets)]
    if len(ordered) <= n_periods:
        return ordered
    # earliest and latest distinct months give the maximum change signal
    return [ordered[0], ordered[-1]]


# ---------------------------------------------------------------------------
# raster reading
# ---------------------------------------------------------------------------
def _window_for(bbox: list[float], path: str) -> dict:
    """Build a read window for the bbox and the transform that correctly describes
    the *output* grid, including any decimation.

    Getting this right matters: every square-metre figure in U-TRACE derives from
    this transform. The output pixel size is recomputed rather than assumed to be
    10 m, because a decimated read has larger pixels than the source scene.
    """
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.transform import Affine

    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif"):
        with rasterio.open(path) as ds:
            left, bottom, right, top = transform_bounds("EPSG:4326", ds.crs, *bbox, densify_pts=21)
            win = rasterio.windows.from_bounds(left, bottom, right, top, transform=ds.transform)
            win = win.intersection(rasterio.windows.Window(0, 0, ds.width, ds.height))
            if win.width <= 0 or win.height <= 0:
                return {}
            full_w, full_h = int(win.width), int(win.height)
            decim = max(1.0, max(full_w, full_h) / MAX_PIXELS)
            out_w = max(1, int(round(full_w / decim)))
            out_h = max(1, int(round(full_h / decim)))
            base = ds.window_transform(win)
            # scale the base transform so it describes the decimated grid exactly
            out_transform = base * Affine.scale(full_w / out_w, full_h / out_h)
            return {
                "ds_crs": str(ds.crs),
                "win": win,
                "out_shape": (out_h, out_w),
                "out_transform": out_transform,
                "bounds": (left, bottom, right, top),
                "src_pixel": abs(ds.transform.a),
                "out_pixel": abs(out_transform.a),
                "decimation": full_w / out_w,
            }


def read_scene(item: dict, bbox: list[float]) -> dict:
    """Read the 4 bands + SCL for the bbox. Returns arrays + georeferencing."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.warp import transform_bounds

    env = rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
        GDAL_HTTP_MAX_RETRY="3",
        GDAL_HTTP_RETRY_DELAY="2",
        VSI_CACHE="TRUE",
        VSI_CACHE_SIZE="33554432",
    )
    arrays = {}
    scl = None
    meta = {}
    with env:
        for name, href in item["bands"].items():
            w = _window_for(bbox, href)
            if not w:
                raise RuntimeError(f"bbox outside scene for {name}")
            with rasterio.open(href) as ds:
                arr = ds.read(1, window=w["win"], out_shape=w["out_shape"],
                              out_dtype="float32", resampling=Resampling.average)
                t = w["out_transform"]
                meta = {
                    "crs": str(ds.crs),
                    "transform": [t.a, t.b, t.c, t.d, t.e, t.f],
                    "width": int(arr.shape[1]),
                    "height": int(arr.shape[0]),
                    "src_pixel_m": w["src_pixel"],
                    "effective_pixel_m": w["out_pixel"],
                    "decimation": w["decimation"],
                }
            arrays[name] = arr
        if item.get("scl"):
            try:
                w = _window_for(bbox, item["scl"])
                if w:
                    with rasterio.open(item["scl"]) as ds:
                        scl = ds.read(1, window=w["win"], out_shape=w["out_shape"],
                                      out_dtype="uint8", resampling=Resampling.nearest)
            except Exception as exc:
                log.warning("SCL read failed (continuing without cloud mask): %s", exc)

    shapes = {k: v.shape for k, v in arrays.items()}
    if len(set(shapes.values())) > 1:
        raise RuntimeError(f"band shape mismatch: {shapes}")
    meta["shape"] = next(iter(shapes.values()))
    meta["scl_available"] = scl is not None
    return {"bands": arrays, "scl": scl, "meta": meta}


def cache_scene(item: dict, bbox: list[float]) -> dict:
    """Read a scene and persist the arrays as .npz + metadata JSON."""
    slug = item["item_id"].replace("/", "_")[:120]
    key = f"{slug}_{abs(hash(tuple(round(b, 4) for b in bbox))) % 10**8}"
    npz_path = CACHE_DIR / f"{key}.npz"
    meta_path = CACHE_DIR / f"{key}.json"

    if npz_path.exists() and meta_path.exists():
        data = np.load(npz_path)
        meta = json.loads(meta_path.read_text())
        return {
            "bands": {k.replace("band_", ""): data[k] for k in data.files if k.startswith("band_")},
            "scl": data["scl"] if "scl" in data.files else None,
            "meta": {**meta, "from_cache": True},
            "cache_key": key,
            "npz_path": str(npz_path),
        }

    scene = read_scene(item, bbox)
    payload = {f"band_{k}": v for k, v in scene["bands"].items()}
    if scene["scl"] is not None:
        payload["scl"] = scene["scl"]
    np.savez_compressed(npz_path, **payload)
    meta_out = {
        **scene["meta"],
        "item_id": item["item_id"],
        "acquired_at": item["acquired_at"],
        "platform": item.get("platform"),
        "cloud_cover": item.get("cloud_cover"),
        "bbox": bbox,
        "source": settings.stac_collection,
    }
    meta_path.write_text(json.dumps(meta_out, indent=2))
    return {
        "bands": scene["bands"],
        "scl": scene["scl"],
        "meta": {**meta_out, "from_cache": False},
        "cache_key": key,
        "npz_path": str(npz_path),
    }


# ---------------------------------------------------------------------------
# masks & indices
# ---------------------------------------------------------------------------
# Sentinel-2 L2A Scene Classification values that are NOT usable ground
SCL_INVALID = {0, 1, 3, 8, 9, 10, 11}   # no-data, saturated, cloud shadow, cloud, cirrus, snow


def valid_mask(scl: np.ndarray | None, shape) -> np.ndarray:
    if scl is None:
        return np.ones(shape, dtype=bool)
    if scl.shape != shape:
        return np.ones(shape, dtype=bool)
    m = np.ones(shape, dtype=bool)
    for v in SCL_INVALID:
        m &= scl != v
    return m


def normalized_difference(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        out = (a.astype("float32") - b.astype("float32")) / (a.astype("float32") + b.astype("float32"))
    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)


def composite(scene: dict) -> dict:
    """Cloud-mask, scale to reflectance, compute features."""
    bands = scene["bands"]
    mask = valid_mask(scene.get("scl"), next(iter(bands.values())).shape)
    feats = {}
    for name, arr in bands.items():
        feats[name] = np.where(mask, arr / 10000.0, np.nan)
    ndvi = normalized_difference(feats["B08"], feats["B04"])
    ndwi = normalized_difference(feats["B03"], feats["B08"])
    ndbi = normalized_difference(feats["B04"], feats["B08"])
    feats.update({"NDVI": ndvi, "NDWI": ndwi, "NDBI": ndbi})
    feats["_valid"] = mask
    valid_frac = float(mask.mean()) if mask.size else 0.0
    return {"features": feats, "valid_fraction": valid_frac, "meta": scene["meta"]}
