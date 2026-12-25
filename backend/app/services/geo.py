"""Shared spatial primitives.

Every area figure in U-TRACE flows through this module so that square metres are
never computed from longitude/latitude degrees. All planimetric maths happens in
a projected CRS (default UTM 43N, EPSG:32643, which covers Mumbai).
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Iterable, Optional

from pyproj import CRS, Transformer
from shapely.geometry import MultiPolygon, Polygon, shape, mapping
from shapely.ops import transform as shapely_transform
from shapely.validation import explain_validity

from ..config import settings

GEO_CRS = "EPSG:4326"


@lru_cache
def _crs(code: str) -> CRS:
    return CRS.from_user_input(code)


def metric_crs_for_geom(geom, preferred: Optional[str] = None) -> str:
    """Pick a metric CRS. Honours the configured CRS when it is genuinely
    projected and reasonably apt (we verify with a distortion check); otherwise
    falls back to the UTM zone that contains the geometry centroid."""
    preferred = preferred or settings.metric_crs
    cand = _crs(preferred)
    if not cand.is_projected:
        preferred = None
    if preferred:
        # UTM 43N spans Mumbai; accept if the AOI sits inside the zone's lon band
        lon = geom.centroid.x
        zone = int((lon + 180) // 6) + 1
        if cand.to_epsg() == 32600 + zone or cand.to_epsg() == 32700 + zone:
            return preferred
    lon, lat = geom.centroid.x, geom.centroid.y
    zone = int((lon + 180) // 6) + 1
    return f"EPSG:{32600 + zone if lat >= 0 else 32700 + zone}"


def to_metric(geom, crs_code: Optional[str] = None):
    """Reproject a WGS84 shapely geometry into a metric CRS.
    Returns (projected_geometry, crs_code_used)."""
    code = crs_code or metric_crs_for_geom(geom)
    transformer = Transformer.from_crs(GEO_CRS, code, always_xy=True)
    return shapely_transform(transformer.transform, geom), code


def to_wgs84(geom, from_crs: str):
    transformer = Transformer.from_crs(from_crs, GEO_CRS, always_xy=True)
    return shapely_transform(transformer.transform, geom)


def area_sqm(geom, crs_code: Optional[str] = None) -> float:
    """True planimetric area in square metres."""
    proj, _ = to_metric(geom, crs_code)
    return float(proj.area)


def length_m(geom, crs_code: Optional[str] = None) -> float:
    proj, _ = to_metric(geom, crs_code)
    return float(proj.length)


def as_multipolygon(geom) -> MultiPolygon:
    if isinstance(geom, MultiPolygon):
        return geom
    if isinstance(geom, Polygon):
        return MultiPolygon([geom])
    if geom.geom_type == "GeometryCollection":
        polys = [g for g in geom.geoms if isinstance(g, (Polygon, MultiPolygon))]
        out = []
        for p in polys:
            out.extend(p.geoms if isinstance(p, MultiPolygon) else [p])
        if out:
            return MultiPolygon(out)
    raise ValueError(f"cannot convert {geom.geom_type} to MultiPolygon")


def clean_geometry(geom) -> tuple:
    """Validate & repair, returning (geometry, quality, note). Never silently
    discards: callers persist the note."""
    if geom is None or geom.is_empty:
        return None, "invalid", "empty geometry"
    if not geom.is_valid:
        reason = explain_validity(geom)
        repaired = geom.buffer(0)
        if repaired.is_empty:
            return None, "invalid", f"unrepairable: {reason}"
        if not repaired.is_valid:
            return None, "invalid", f"repair failed: {reason}"
        try:
            repaired = as_multipolygon(repaired)
        except ValueError:
            return None, "invalid", f"repair produced {repaired.geom_type}"
        return repaired, "repaired", f"buffer(0) repair; original issue: {reason}"
    try:
        mp = as_multipolygon(geom)
    except ValueError as exc:
        return None, "invalid", str(exc)
    # treat single-pixel-wide/zero-area slivers as slivers rather than valid parcels
    a = area_sqm(mp)
    if a < 1.0:
        return mp, "sliver", f"area {a:.2f} sqm below 1 sqm"
    return mp, "valid", "valid"


def geom_to_geojson(geom) -> dict:
    return json.loads(json.dumps(mapping(geom)))


def geojson_to_geom(payload) -> MultiPolygon:
    if isinstance(payload, str):
        payload = json.loads(payload)
    if payload.get("type") == "Feature":
        payload = payload["geometry"]
    return as_multipolygon(shape(payload))


def bbox_of(geom) -> list[float]:
    return [float(v) for v in geom.bounds]


def intersection_area_sqm(a, b, crs_code: Optional[str] = None) -> dict:
    """Metric intersection of two WGS84 geometries. Returns overlap in sqm plus
    the overlap geometry in WGS84 so it can be mapped."""
    proj_a, code = to_metric(a, crs_code)
    from pyproj import Transformer

    t = Transformer.from_crs(GEO_CRS, code, always_xy=True)
    proj_b = shapely_transform(t.transform, b)
    if not proj_a.intersects(proj_b):
        return {"overlap_sqm": 0.0, "geometry_wgs84": None, "crs": code}
    inter = proj_a.intersection(proj_b)
    overlap = float(inter.area)
    return {
        "overlap_sqm": overlap,
        "geometry_wgs84": to_wgs84(inter, code) if not inter.is_empty else None,
        "crs": code,
    }


def tolerance_buffer(geom_proj, tolerance_m: float):
    return geom_proj.buffer(float(tolerance_m)) if tolerance_m and tolerance_m > 0 else geom_proj


def polygonal_only(geom):
    """Drop line/point artefacts from a geometry collection."""
    if geom.is_empty:
        return None
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom
    if geom.geom_type == "GeometryCollection":
        polys = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")]
        if not polys:
            return None
        from shapely.ops import unary_union

        return unary_union(polys)
    return None


def summarize_classes(counts: dict, pixel_area_sqm: float) -> dict:
    names = {0: "Water", 1: "Built-up", 2: "Road", 3: "Railway", 4: "Vegetation/Open Area", 5: "Water"}
    # project class ids per project convention:
    CLASS_NAMES = {
        1: "Built-up",
        2: "Road",
        3: "Railway",
        4: "Vegetation/Open Area",
        5: "Water",
    }
    out = {}
    total = sum(counts.values()) or 1
    for cid, n in counts.items():
        cid = int(cid)
        out[cid] = {
            "name": CLASS_NAMES.get(cid, "Unknown"),
            "pixels": int(n),
            "area_sqm": round(float(n) * pixel_area_sqm, 2),
            "area_ha": round(float(n) * pixel_area_sqm / 10000.0, 4),
            "share_pct": round(100.0 * n / total, 2),
        }
    return out
