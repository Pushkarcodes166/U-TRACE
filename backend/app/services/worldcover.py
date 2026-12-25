"""On-demand ESA WorldCover 2021 reference extraction.

The product is served as 3x3-degree Cloud-Optimised GeoTIFFs in EPSG:4326 on
ESA's public AWS bucket. We read only the tiles/windows intersecting an AOI, warp
them to a bounded metric grid, and never download the global product.

WorldCover is a static 2021 reference map, not a current sensor observation and
not verified local truth. Its legend has no separate road class.
"""
from __future__ import annotations

import logging
import math

import numpy as np

log = logging.getLogger("utrace.worldcover")

PRODUCT_YEAR = 2021
PRODUCT_VERSION = "v200"
NATIVE_RESOLUTION_M = 10
AWS_ROOT = "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map"
MAX_GRID_AXIS = 2048

WORLD_COVER_CLASSES = {
    10: {"name": "Tree cover", "color": "#006400"},
    20: {"name": "Shrubland", "color": "#ffbb22"},
    30: {"name": "Grassland", "color": "#ffff4c"},
    40: {"name": "Cropland", "color": "#f096ff"},
    50: {"name": "Built-up", "color": "#fa0000"},
    60: {"name": "Bare / sparse vegetation", "color": "#b4b4b4"},
    70: {"name": "Snow and ice", "color": "#f0f0f0"},
    80: {"name": "Permanent water bodies", "color": "#0064c8"},
    90: {"name": "Herbaceous wetland", "color": "#0096a0"},
    95: {"name": "Mangroves", "color": "#00cf75"},
    100: {"name": "Moss and lichen", "color": "#fae6a0"},
}

# Reference classes whose 2021 non-built-up label is relevant to the conservative
# change screen. This is NOT a protected-land designation.
NON_BUILTUP_REFERENCE_CLASSES = (10, 20, 30, 40, 60, 80, 90, 95, 100)


def _tile_coord(value: float) -> int:
    return int(math.floor(float(value) / 3.0) * 3)


def tile_name_for(lon: float, lat: float) -> str:
    """Return the ESA 3-degree tile name containing a WGS84 point."""
    lon0, lat0 = _tile_coord(lon), _tile_coord(lat)
    return f"{'N' if lat0 >= 0 else 'S'}{abs(lat0):02d}{'E' if lon0 >= 0 else 'W'}{abs(lon0):03d}"


def tiles_for_bbox(bbox: tuple[float, float, float, float] | list[float]) -> list[str]:
    """List 3x3-degree tiles intersecting a (min_lon,min_lat,max_lon,max_lat) bbox.

    A tiny epsilon on the maximum edge prevents a bbox ending exactly at a tile
    boundary from causing a needless extra 125 MB COG metadata request.
    """
    min_lon, min_lat, max_lon, max_lat = map(float, bbox)
    if not (-180 <= min_lon <= max_lon <= 180 and -90 <= min_lat <= max_lat <= 90):
        raise ValueError("WorldCover bbox must be ordered WGS84 longitude/latitude")
    eps = 1e-10
    lon0 = _tile_coord(min_lon)
    lon1 = _tile_coord(max_lon if max_lon == min_lon else max_lon - eps)
    lat0 = _tile_coord(min_lat)
    lat1 = _tile_coord(max_lat if max_lat == min_lat else max_lat - eps)
    names = []
    for y in range(lat0, lat1 + 1, 3):
        for x in range(lon0, lon1 + 1, 3):
            names.append(f"{'N' if y >= 0 else 'S'}{abs(y):02d}{'E' if x >= 0 else 'W'}{abs(x):03d}")
    return names


def tile_url(tile_name: str) -> str:
    if len(tile_name) != 7 or tile_name[0] not in "NS" or tile_name[3] not in "EW":
        raise ValueError(f"invalid ESA WorldCover tile name: {tile_name}")
    filename = f"ESA_WorldCover_10m_2021_v200_{tile_name}_Map.tif"
    return f"{AWS_ROOT}/{filename}"


def _project_geometry(geometry, target_crs: str):
    from pyproj import Transformer
    from shapely.ops import transform as shapely_transform

    to_target = Transformer.from_crs("EPSG:4326", target_crs, always_xy=True)
    return shapely_transform(to_target.transform, geometry)


def make_metric_grid(geometry, target_crs: str = "EPSG:32643",
                     max_axis_pixels: int = MAX_GRID_AXIS) -> dict:
    """Make a bounded square-pixel metric grid for AOI statistics.

    At normal AOI sizes this uses WorldCover's nominal 10 m pixel size. Very large
    AOIs are sampled at a coarser, explicitly returned resolution to keep memory
    bounded; no output is ever labelled as finer than its working grid.
    """
    from affine import Affine

    if geometry is None or geometry.is_empty:
        raise ValueError("empty AOI geometry")
    if max_axis_pixels < 32:
        raise ValueError("max_axis_pixels must be at least 32")
    projected = _project_geometry(geometry, target_crs)
    minx, miny, maxx, maxy = projected.bounds
    width_m, height_m = maxx - minx, maxy - miny
    resolution = max(float(NATIVE_RESOLUTION_M), width_m / max_axis_pixels,
                     height_m / max_axis_pixels)
    # Snap upward to a whole metre so the actual working resolution is explicit.
    resolution = float(max(NATIVE_RESOLUTION_M, math.ceil(resolution)))
    left = math.floor(minx / resolution) * resolution
    top = math.ceil(maxy / resolution) * resolution
    width = max(1, int(math.ceil((maxx - left) / resolution)))
    height = max(1, int(math.ceil((top - miny) / resolution)))
    transform = Affine(resolution, 0, left, 0, -resolution, top)
    return {
        "crs": target_crs,
        "transform": [transform.a, transform.b, transform.c,
                      transform.d, transform.e, transform.f],
        "width": width,
        "height": height,
        "resolution_m": resolution,
        "native_resolution_m": NATIVE_RESOLUTION_M,
    }


def _aoi_mask(geometry, grid: dict) -> np.ndarray:
    from affine import Affine
    from rasterio.features import geometry_mask

    projected = _project_geometry(geometry, grid["crs"])
    shape = (int(grid["height"]), int(grid["width"]))
    return geometry_mask([projected.__geo_interface__], out_shape=shape,
                         transform=Affine(*grid["transform"]), invert=True)


def read_on_grid(geometry, grid: dict) -> dict:
    """Read the intersecting public COG tiles into `grid`; zero means no data."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.vrt import WarpedVRT

    tiles = tiles_for_bbox(geometry.bounds)
    if len(tiles) > 16:
        raise ValueError(
            f"AOI touches {len(tiles)} ESA WorldCover tiles; split this AOI into smaller regions"
        )
    output = np.zeros((int(grid["height"]), int(grid["width"])), dtype=np.uint8)
    errors = []
    opened = []
    from affine import Affine

    target_transform = Affine(*grid["transform"])
    # Rasterio/GDAL uses HTTP byte ranges against the COG; it does not download
    # whole 3x3-degree tiles for ordinary small AOIs.
    env = rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
        GDAL_HTTP_MAX_RETRY="3",
        GDAL_HTTP_RETRY_DELAY="1",
        VSI_CACHE="TRUE",
        VSI_CACHE_SIZE="33554432",
    )
    with env:
        for name in tiles:
            try:
                with rasterio.open(f"/vsicurl/{tile_url(name)}") as source:
                    with WarpedVRT(
                        source,
                        crs=grid["crs"],
                        transform=target_transform,
                        width=int(grid["width"]),
                        height=int(grid["height"]),
                        src_nodata=0,
                        nodata=0,
                        resampling=Resampling.nearest,
                    ) as warped:
                        values = warped.read(1, out_dtype="uint8")
                available = (values != 0) & (output == 0)
                output[available] = values[available]
                if available.any():
                    opened.append(name)
                else:
                    errors.append({"tile": name, "detail": "no valid cells in target grid"})
            except Exception as exc:  # remote source is optional; keep the failure visible
                log.warning("WorldCover tile %s unavailable: %s", name, exc)
                errors.append({"tile": name, "detail": f"{type(exc).__name__}: {exc}"})

    mask = _aoi_mask(geometry, grid)
    valid = mask & (output != 0)
    denominator = int(mask.sum())
    coverage_pct = round(100.0 * int(valid.sum()) / denominator, 2) if denominator else 0.0
    return {
        "available": bool(valid.any()),
        "classes_grid": output,
        "aoi_mask": mask,
        "valid_mask": valid,
        "tiles": opened,
        "requested_tiles": tiles,
        "errors": errors,
        "coverage_pct": coverage_pct,
    }


def summarize_aoi(geometry, grid: dict) -> dict:
    """Compute class areas/shares on the bounded metric grid."""
    data = read_on_grid(geometry, grid)
    classes_grid = data["classes_grid"]
    valid = data["valid_mask"]
    total_pixels = int(valid.sum())
    pixel_area_sqm = float(grid["resolution_m"]) ** 2
    class_rows = []
    if total_pixels:
        for class_id, info in WORLD_COVER_CLASSES.items():
            count = int(((classes_grid == class_id) & valid).sum())
            if not count:
                continue
            area = count * pixel_area_sqm
            class_rows.append({
                "class_id": class_id,
                "name": info["name"],
                "color": info["color"],
                "pixels": count,
                "area_sqm": round(area, 1),
                "area_ha": round(area / 10000.0, 4),
                "share_pct": round(100.0 * count / total_pixels, 2),
            })
    class_rows.sort(key=lambda row: row["area_sqm"], reverse=True)
    return {
        "available": data["available"],
        "product": "ESA WorldCover 10 m 2021 v200",
        "reference_year": PRODUCT_YEAR,
        "native_resolution_m": NATIVE_RESOLUTION_M,
        "analysis_resolution_m": grid["resolution_m"],
        "coverage_pct": data["coverage_pct"],
        "tiles": data["tiles"],
        "requested_tiles": data["requested_tiles"],
        "errors": data["errors"],
        "valid_pixels": total_pixels,
        "classified_area_sqm": round(total_pixels * pixel_area_sqm, 1),
        "classes": class_rows,
        "license": "CC BY 4.0",
        "attribution": (
            "© ESA WorldCover project / Contains modified Copernicus Sentinel data "
            "(2021) processed by ESA WorldCover consortium"
        ),
        "_classes_grid": classes_grid,
        "_aoi_mask": data["aoi_mask"],
        "_valid_mask": data["valid_mask"],
        "_grid": grid,
    }


def warp_to_grid(source: np.ndarray, source_grid: dict, target_meta: dict,
                 target_shape: tuple[int, int], *, resampling: str = "nearest",
                 src_nodata=0, dst_nodata=0) -> np.ndarray:
    """Reproject an in-memory WorldCover/model grid to another georeferenced grid."""
    from affine import Affine
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    method = Resampling.nearest if resampling == "nearest" else Resampling.bilinear
    dest = np.zeros(target_shape, dtype=source.dtype)
    reproject(
        source=source,
        destination=dest,
        src_transform=Affine(*source_grid["transform"][:6]),
        src_crs=source_grid["crs"],
        src_nodata=src_nodata,
        dst_transform=Affine(*target_meta["transform"][:6]),
        dst_crs=target_meta["crs"],
        dst_nodata=dst_nodata,
        resampling=method,
        init_dest_nodata=True,
    )
    return dest
