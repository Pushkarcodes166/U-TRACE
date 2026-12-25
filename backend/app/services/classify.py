"""Land-cover inference and built-up region extraction."""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

from ..config import ARTIFACT_DIR
from . import satellite as sat
from .geo import area_sqm, as_multipolygon, to_wgs84

log = logging.getLogger("utrace.classify")

CLASSES = {1: "Built-up", 2: "Road", 3: "Railway", 4: "Vegetation/Open Area", 5: "Water"}

# class -> decimal RGB for map/figure rendering
CLASS_COLORS = {
    1: "#d9534f",   # Built-up
    2: "#f0ad4e",   # Road
    3: "#8e44ad",   # Railway
    4: "#2e8b57",   # Vegetation/Open Area
    5: "#2f7fd1",   # Water
}


def _feature_stack(comp: dict, features: list[str]) -> tuple[np.ndarray, np.ndarray]:
    f = comp["features"]
    shape = f["_valid"].shape
    stack = np.stack([np.nan_to_num(f[name], nan=0.0) for name in features], axis=-1)
    flat = stack.reshape(-1, len(features))
    valid = f["_valid"].reshape(-1)
    return flat, valid


def aoi_pixel_mask(meta: dict, aoi_geom_wgs84) -> np.ndarray | None:
    """Rasterise the AOI polygon onto the prediction grid so that area figures cover
    the AOI itself rather than the bounding rectangle of the AOI."""
    if aoi_geom_wgs84 is None:
        return None
    from affine import Affine
    from pyproj import Transformer
    from rasterio.features import geometry_mask
    from shapely.ops import transform as shp_transform

    to_src = Transformer.from_crs("EPSG:4326", meta["crs"], always_xy=True)
    g = shp_transform(to_src.transform, aoi_geom_wgs84)
    shape = (int(meta["height"]), int(meta["width"]))
    return geometry_mask([g.__geo_interface__], out_shape=shape,
                         transform=Affine(*meta["transform"][:6]), invert=True)


def predict(comp: dict, model_payload: dict, aoi_geom_wgs84=None) -> dict:
    """Classify every valid pixel. Returns class grid + confidence grid.

    When an AOI geometry is supplied, pixels outside the AOI are marked invalid so
    every downstream area statistic is measured over the AOI itself.
    """
    model = model_payload["model"]
    features = model_payload["features"]
    flat, valid = _feature_stack(comp, features)
    shape = comp["features"]["_valid"].shape
    classes = np.zeros(flat.shape[0], dtype=np.uint8)
    proba = np.zeros(flat.shape[0], dtype=np.float32)
    if valid.any():
        X = flat[valid]
        pred = model.predict(X)
        classes[valid] = pred.astype(np.uint8)
        if hasattr(model, "predict_proba"):
            p = model.predict_proba(X)
            proba[valid] = p.max(axis=1).astype(np.float32)
        else:
            proba[valid] = 0.5
    valid_grid = comp["features"]["_valid"].copy()
    clipped = aoi_pixel_mask(comp["meta"], aoi_geom_wgs84)
    if clipped is not None:
        valid_grid = valid_grid & clipped
    return {
        "classes": classes.reshape(shape),
        "confidence": proba.reshape(shape),
        "valid": valid_grid,
        "pixel_size_m": float(comp["meta"].get("effective_pixel_m") or 10.0),
    }


def pixel_area_sqm(meta: dict) -> float:
    """Area of one output pixel in the projected CRS (metres), from the transform.
    The transform is in the source CRS; we assume the square pixel is metric when
    the scene CRS is projected (UTM), which is the Sentinel-2 case."""
    tr = meta.get("transform")
    if not tr:
        return 100.0
    px = abs(float(tr[0]))
    py = abs(float(tr[4]))
    return px * py


def class_summary(classes: np.ndarray, conf: np.ndarray, valid: np.ndarray, px_sqm: float) -> dict:
    out = {}
    total = int(valid.sum()) or 1
    for cid, name in CLASSES.items():
        n = int(((classes == cid) & valid).sum())
        if n == 0:
            continue
        confs = conf[valid & (classes == cid)]
        out[str(cid)] = {
            "name": name,
            "pixels": n,
            "area_sqm": round(n * px_sqm, 1),
            "area_ha": round(n * px_sqm / 10000.0, 3),
            "share_pct": round(100.0 * n / total, 2),
            "mean_confidence": round(float(confs.mean()) if confs.size else 0.0, 3),
        }
    return out


def mask_to_polygons(mask: np.ndarray, transform, src_crs: str, min_area_sqm: float,
                     conf: np.ndarray | None = None, simplify_m: float = 3.0) -> list[dict]:
    """Vectorise a boolean pixel mask into metric-filtered WGS84 polygons."""
    from rasterio import features as rfeat
    from shapely.geometry import shape as shp_shape
    from shapely.ops import transform as shp_transform
    from pyproj import Transformer

    if not mask.any():
        return []
    polys = []
    to_wgs = Transformer.from_crs(src_crs, "EPSG:4326", always_xy=True)
    for geom_dict, value in rfeat.shapes(mask.astype(np.uint8), mask=mask, transform=transform):
        if value != 1:
            continue
        g = shp_shape(geom_dict)
        if g.is_empty:
            continue
        if simplify_m:
            g = g.simplify(simplify_m, preserve_topology=True)
        if g.is_empty:
            continue
        try:
            mp = as_multipolygon(g)
        except ValueError:
            continue
        a = area_sqm(to_wgs84(mp, src_crs))
        if a < min_area_sqm:
            continue
        wgs = to_wgs84(mp, src_crs)
        item = {"geom_wgs84": wgs, "area_sqm": round(a, 2)}
        if conf is not None:
            from rasterio.features import geometry_mask

            inside = geometry_mask([g.__geo_interface__], out_shape=mask.shape,
                                   transform=transform, invert=True)
            samples = conf[inside & mask]
            item["mean_confidence"] = round(float(samples.mean()), 3) if samples.size else 0.0
        polys.append(item)
    return polys


def save_class_raster(path: Path, classes: np.ndarray, transform, crs: str) -> None:
    import rasterio

    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path, "w", driver="GTiff", height=classes.shape[0], width=classes.shape[1],
        count=1, dtype="uint8", crs=crs, transform=transform, compress="deflate",
    ) as ds:
        ds.write(classes.astype("uint8"), 1)
        ds.update_tags(**{"CLASS_MAP": json.dumps(CLASSES)})


def class_distribution_in_geometry(classes: np.ndarray, transform, src_crs: str, geom_wgs84,
                                   px_sqm: float) -> dict:
    """Land-cover shares inside an arbitrary WGS84 polygon (used for parcel detail)."""
    from rasterio.features import geometry_mask
    from pyproj import Transformer
    from shapely.ops import transform as shp_transform
    import shapely.geometry as sg

    to_src = Transformer.from_crs("EPSG:4326", src_crs, always_xy=True)
    g_src = shp_transform(to_src.transform, geom_wgs84)
    mask = geometry_mask([g_src.__geo_interface__], out_shape=classes.shape,
                         transform=transform, invert=True)
    total = int(mask.sum())
    if total == 0:
        return {"total_pixels": 0, "classes": {}}
    dist = {}
    for cid, name in CLASSES.items():
        n = int(((classes == cid) & mask).sum())
        if n:
            dist[str(cid)] = {"name": name, "pixels": n,
                              "area_sqm": round(n * px_sqm, 1),
                              "share_pct": round(100.0 * n / total, 2)}
    return {"total_pixels": total, "total_area_sqm": round(total * px_sqm, 1), "classes": dist}
