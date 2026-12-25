"""AOI-scoped lookup of public MCGM GIS SAC building records.

The browser-facing app never calls ArcGIS directly. We query the public SAC Buildings
Feature Layer from the server so arbitrary large AOI polygons can be POSTed safely and
only an explicitly paginated, privacy-filtered set of fields is returned.
"""
from __future__ import annotations

import json
import logging
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import httpx
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.geometry.polygon import orient

from ..config import settings

log = logging.getLogger("utrace.buildings")

MYBMC_PORTAL_URL = "https://mybmcid.mcgm.gov.in/portal/apps/MyBMCID_BMCcitizen/"
SOURCE_NAME = "SAC Buildings"
SOURCE_OWNER = "gis_it_mcgm"
ID_CHECK_SOURCE_NAME = "IPVS_Building_SAC (BUID/IPVS)"
ID_CHECK_BATCH_SIZE = 100
ID_CHECK_TIMEOUT_S = 12
# Large enough to draw every footprint for neighbourhood AOIs in one map batch,
# while staying below the layer's 2,000-record transfer limit.
SOURCE_MAX_PAGE_SIZE = 1000
SAC_ID_WHERE = "SAC_NUMBER IS NOT NULL AND SAC_NUMBER <> '' AND SAC_NUMBER <> ' '"

# These are public building-level attributes from the layer. Do not add the user,
# applicant, tax-payor, licence-holder or editor fields available in the source.
PUBLIC_FIELDS = (
    "OBJECTID",
    "SAC_NUMBER",
    "NAME",
    "ADDRESS",
    "WARD",
    "USAGE",
    "TYPE",
    "NO_OF_FLOO",
    "UNIT_CNT",
    "CONSTRUCTI",
    "AGE_BUILD",
    "PROPERTY_T",
)

LIMITATIONS = [
    "Results are source polygon records that intersect the selected AOI; a footprint may cross the AOI boundary.",
    "The count is a feature-record count, not a verified count of unique buildings. The live source may contain duplicate or incomplete records.",
    "Some records have no SAC_NUMBER. A blank source value is shown as unavailable, not inferred.",
    "BMC describes MyBMC ID as SAC-based, but the relationship between this specific GIS layer and the citizen portal was not confirmed; individual SAC values were not looked up in the portal.",
    "A separate public BUID/IPVS ArcGIS layer is queried for exact SAC_NUMBER and footprint-geometry matches. This is cross-layer consistency, not a citizen-portal verification; the layers may share upstream records.",
    "Attributes are transcribed from a public GIS layer, may be incomplete or stale, and are not legal title, ownership, safety, or compliance findings.",
    "Only public building-level fields are returned; applicant, taxpayer, account-holder, licence and editor/user details are excluded.",
]


class BuildingSourceError(RuntimeError):
    """Raised when the public ArcGIS building layer cannot answer the query."""


def _as_esri_polygon(geojson_geometry: dict[str, Any]) -> dict[str, Any]:
    """Convert a GeoJSON AOI polygon to ArcGIS JSON, orienting rings per Esri rules."""
    if not isinstance(geojson_geometry, dict):
        raise ValueError("AOI geometry is missing or invalid")
    try:
        geom = shape(geojson_geometry)
    except Exception as exc:
        raise ValueError("AOI geometry is not valid GeoJSON") from exc
    if geom.is_empty or not isinstance(geom, (Polygon, MultiPolygon)):
        raise ValueError("AOI must be a non-empty Polygon or MultiPolygon")
    if not geom.is_valid:
        raise ValueError("AOI geometry must be a valid Polygon or MultiPolygon")

    polygons = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
    rings: list[list[list[float]]] = []
    for polygon in polygons:
        # ArcGIS JSON uses clockwise exterior rings and counter-clockwise holes.
        polygon = orient(polygon, sign=-1.0)
        polygon_rings = [polygon.exterior, *polygon.interiors]
        for ring in polygon_rings:
            coords = [[float(point[0]), float(point[1])] for point in ring.coords]
            if len(coords) < 4:
                raise ValueError("AOI polygon contains a ring with fewer than four points")
            rings.append(coords)
    if not rings:
        raise ValueError("AOI has no polygon rings")
    return {"rings": rings, "spatialReference": {"wkid": 4326}}


def _clean_attribute(value: Any) -> Any:
    """Normalize whitespace-only strings and non-finite numbers to missing values."""
    if isinstance(value, str):
        value = value.strip()
        return value or None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _normalise_feature(feature: dict[str, Any]) -> dict[str, Any] | None:
    """Return just the allow-listed public attributes and the GeoJSON geometry."""
    attributes = feature.get("properties") or feature.get("attributes") or {}
    properties = {name: _clean_attribute(attributes.get(name)) for name in PUBLIC_FIELDS}
    record_id = properties.get("OBJECTID")
    # A missing OID cannot be paged or selected reliably, so do not expose that row.
    if record_id is None:
        return None
    return {
        "type": "Feature",
        "id": record_id,
        "geometry": feature.get("geometry"),
        "properties": properties,
    }


def _arcgis_query_at(
    layer_url: str,
    params: dict[str, Any],
    *,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """POST one ArcGIS REST query to a configured layer and translate service errors."""
    url = f"{layer_url.rstrip('/')}/query"
    try:
        with httpx.Client(
            timeout=timeout_s or settings.http_timeout_s,
            follow_redirects=True,
            headers={"User-Agent": "U-TRACE/1.0 (AOI-scoped public building lookup)"},
        ) as client:
            response = client.post(url, data=params)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("Public ArcGIS building query failed for configured layer: %s", exc)
        raise BuildingSourceError("A public ArcGIS building layer could not be reached.") from exc

    service_error = payload.get("error") if isinstance(payload, dict) else None
    if service_error:
        message = str(service_error.get("message") or "ArcGIS query failed")
        log.warning("Public ArcGIS building service error: %s", message[:300])
        raise BuildingSourceError("A public ArcGIS building layer rejected the query.")
    if not isinstance(payload, dict):
        raise BuildingSourceError("A public ArcGIS building layer returned an invalid response.")
    return payload


def _arcgis_query(params: dict[str, Any]) -> dict[str, Any]:
    """Query the primary MCGM GIS SAC Buildings layer."""
    return _arcgis_query_at(settings.bmc_buildings_layer_url, params)


def _crosscheck_ids_against_ipvs(buildings: list[dict[str, Any]]) -> dict[str, Any]:
    """Cross-check returned SAC values and polygons against the public BUID/IPVS layer.

    This is a second public GIS layer, not a direct MyBMC citizen-portal lookup. Only
    SAC_NUMBER and geometry are requested from it; user, tax and permit attributes are
    never queried. Positive status requires both an exact SAC value and equal polygon
    geometry. A missing match is reported only when that ID's query completed fully.
    """
    layer_url = settings.bmc_buildings_id_check_layer_url.strip()
    for building in buildings:
        sac_id = _clean_attribute((building.get("properties") or {}).get("SAC_NUMBER"))
        building["id_crosscheck_status"] = "no_source_id" if not sac_id else "unavailable"
        building["portal_verification_status"] = "no_source_id" if not sac_id else "not_performed"

    ids = sorted({
        str(_clean_attribute((building.get("properties") or {}).get("SAC_NUMBER")))
        for building in buildings
        if _clean_attribute((building.get("properties") or {}).get("SAC_NUMBER")) is not None
    })
    base_result = {
        "source_name": ID_CHECK_SOURCE_NAME,
        "service_url": layer_url or None,
        "method": "Exact SAC_NUMBER equality plus topological polygon equality; both geometries queried in EPSG:4326.",
        "portal_lookup_performed": False,
        "records_with_source_id": len([
            building for building in buildings
            if _clean_attribute((building.get("properties") or {}).get("SAC_NUMBER")) is not None
        ]),
        "records_checked": 0,
        "records_matched_geometry": 0,
        "records_id_match_geometry_mismatch": 0,
        "records_not_found": 0,
        "records_unavailable": 0,
        "distinct_ids_checked": 0,
        "distinct_ids_matched_geometry": 0,
        "distinct_ids_id_match_geometry_mismatch": 0,
        "distinct_ids_not_found": 0,
        "distinct_ids_unavailable": 0,
    }
    if not ids:
        base_result["state"] = "not_needed"
        return base_result
    if not layer_url:
        base_result["state"] = "unavailable"
        base_result["records_unavailable"] = base_result["records_with_source_id"]
        base_result["distinct_ids_unavailable"] = len(ids)
        return base_result

    # SAC_NUMBER is a short public identifier field. Restrict values to the observed
    # 15-character alphanumeric format before placing them in a SQL IN clause.
    queryable_ids = [value for value in ids if re.fullmatch(r"[A-Za-z0-9]{1,15}", value)]
    invalid_ids = set(ids) - set(queryable_ids)
    id_query_template = {
        "outFields": "SAC_NUMBER",
        "returnGeometry": "true",
        "outSR": "4326",
        "resultRecordCount": "2000",
        "f": "geojson",
    }
    remote_features: list[dict[str, Any]] = []
    checked_ids: set[str] = set()
    service_failed = False

    def query_ids(values: list[str]) -> None:
        """Fetch one safe ID group, recursively splitting transfer-limited groups."""
        nonlocal service_failed
        if not values:
            return
        if service_failed:
            return
        where = "SAC_NUMBER IN (" + ",".join(f"'{value}'" for value in values) + ")"
        try:
            payload = _arcgis_query_at(
                layer_url,
                {**id_query_template, "where": where},
                timeout_s=min(ID_CHECK_TIMEOUT_S, float(settings.http_timeout_s)),
            )
        except BuildingSourceError as exc:
            log.info("BUID/IPVS SAC cross-check unavailable for an ID batch: %s", exc)
            service_failed = True
            return
        features = payload.get("features") if isinstance(payload, dict) else None
        if not isinstance(features, list):
            log.info("BUID/IPVS SAC cross-check returned no feature set for an ID batch.")
            service_failed = True
            return
        if payload.get("exceededTransferLimit"):
            if len(values) > 1:
                midpoint = max(1, len(values) // 2)
                query_ids(values[:midpoint])
                query_ids(values[midpoint:])
            # A single highly duplicated ID exceeded the service limit. Do not
            # misreport it as absent; leave its cross-check status unavailable.
            return
        remote_features.extend(features)
        checked_ids.update(values)

    for start in range(0, len(queryable_ids), ID_CHECK_BATCH_SIZE):
        query_ids(queryable_ids[start:start + ID_CHECK_BATCH_SIZE])
        if service_failed:
            break

    secondary_ids: set[str] = set()
    secondary_geometries: dict[str, list[Any]] = defaultdict(list)
    for feature in remote_features:
        properties = feature.get("properties") or feature.get("attributes") or {}
        sac_id = _clean_attribute(properties.get("SAC_NUMBER"))
        if sac_id is None:
            continue
        sac_id = str(sac_id)
        secondary_ids.add(sac_id)
        geometry = feature.get("geometry")
        if not geometry:
            continue
        try:
            candidate = shape(geometry)
            if not candidate.is_empty:
                secondary_geometries[sac_id].append(candidate)
        except Exception:
            continue

    def _geometry_matches(primary_geometry: Any, candidates: list[Any]) -> bool:
        if not primary_geometry or not candidates:
            return False
        try:
            primary_shape = shape(primary_geometry)
            return not primary_shape.is_empty and any(primary_shape.equals(candidate) for candidate in candidates)
        except Exception:
            return False

    for building in buildings:
        raw_id = _clean_attribute((building.get("properties") or {}).get("SAC_NUMBER"))
        if raw_id is None:
            building["id_crosscheck_status"] = "no_source_id"
            continue
        sac_id = str(raw_id)
        if sac_id not in checked_ids:
            building["id_crosscheck_status"] = "not_checked_format" if sac_id in invalid_ids else "unavailable"
            continue
        if _geometry_matches(building.get("geometry"), secondary_geometries.get(sac_id, [])):
            building["id_crosscheck_status"] = "matched_geometry"
        elif sac_id in secondary_ids:
            building["id_crosscheck_status"] = "id_match_geometry_mismatch"
        else:
            building["id_crosscheck_status"] = "not_found"

    records_checked = [
        building for building in buildings
        if building.get("id_crosscheck_status") in {
            "matched_geometry", "id_match_geometry_mismatch", "not_found"
        }
    ]
    records_unavailable = sum(
        building.get("id_crosscheck_status") in {"unavailable", "not_checked_format"}
        for building in buildings
    )
    matched_ids = {
        str((building.get("properties") or {}).get("SAC_NUMBER"))
        for building in buildings if building.get("id_crosscheck_status") == "matched_geometry"
    }
    mismatch_ids = {
        str((building.get("properties") or {}).get("SAC_NUMBER"))
        for building in buildings if building.get("id_crosscheck_status") == "id_match_geometry_mismatch"
    } - matched_ids
    not_found_ids = {
        str((building.get("properties") or {}).get("SAC_NUMBER"))
        for building in buildings if building.get("id_crosscheck_status") == "not_found"
    } - matched_ids - mismatch_ids
    unavailable_ids = set(ids) - checked_ids
    base_result.update({
        "state": (
            "complete" if records_unavailable == 0
            else "partial" if records_checked
            else "unavailable"
        ),
        "records_checked": len(records_checked),
        "records_matched_geometry": sum(
            building.get("id_crosscheck_status") == "matched_geometry" for building in buildings
        ),
        "records_id_match_geometry_mismatch": sum(
            building.get("id_crosscheck_status") == "id_match_geometry_mismatch" for building in buildings
        ),
        "records_not_found": sum(
            building.get("id_crosscheck_status") == "not_found" for building in buildings
        ),
        "records_unavailable": records_unavailable,
        "distinct_ids_checked": len(checked_ids),
        "distinct_ids_matched_geometry": len(matched_ids),
        "distinct_ids_id_match_geometry_mismatch": len(mismatch_ids),
        "distinct_ids_not_found": len(not_found_ids),
        "distinct_ids_unavailable": len(unavailable_ids),
    })
    return base_result


def query_aoi_buildings(
    aoi_id: int,
    geojson_geometry: dict[str, Any],
    *,
    offset: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    """Return one paginated page of SAC footprint records intersecting one AOI."""
    if offset < 0:
        raise ValueError("offset must be zero or greater")
    if limit < 1 or limit > SOURCE_MAX_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {SOURCE_MAX_PAGE_SIZE}")

    esri_geometry = _as_esri_polygon(geojson_geometry)
    common = {
        "where": "1=1",
        "geometry": json.dumps(esri_geometry, separators=(",", ":")),
        "geometryType": "esriGeometryPolygon",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
    }

    count_response = _arcgis_query({**common, "returnCountOnly": "true", "f": "json"})
    sac_count_response = _arcgis_query({
        **common,
        "where": SAC_ID_WHERE,
        "returnCountOnly": "true",
        "f": "json",
    })
    try:
        total_records = int(count_response["count"])
        records_with_sac_id = int(sac_count_response["count"])
    except (KeyError, TypeError, ValueError) as exc:
        raise BuildingSourceError("The public SAC Buildings service returned no AOI record count.") from exc

    feature_response = _arcgis_query({
        **common,
        "outFields": ",".join(PUBLIC_FIELDS),
        "returnGeometry": "true",
        "outSR": "4326",
        "orderByFields": "OBJECTID ASC",
        "resultOffset": str(offset),
        "resultRecordCount": str(limit),
        "f": "geojson",
    })
    raw_features = feature_response.get("features")
    if not isinstance(raw_features, list):
        raise BuildingSourceError("The public SAC Buildings service returned no feature page.")

    buildings = [
        normalized
        for feature in raw_features
        if (normalized := _normalise_feature(feature)) is not None
    ]
    id_crosscheck = _crosscheck_ids_against_ipvs(buildings)
    return {
        "aoi_id": aoi_id,
        "total_records": total_records,
        "records_with_sac_id": records_with_sac_id,
        "records_without_sac_id": max(0, total_records - records_with_sac_id),
        "offset": offset,
        "limit": limit,
        "returned": len(buildings),
        "has_more": offset + len(raw_features) < total_records,
        "spatial_relation": "intersects",
        "buildings": buildings,
        "id_crosscheck": id_crosscheck,
        "portal_verification": {
            "provider": "MyBMC citizen portal",
            "portal_url": MYBMC_PORTAL_URL,
            "state": "not_needed" if id_crosscheck["records_with_source_id"] == 0 else "not_configured",
            "records_with_source_id": id_crosscheck["records_with_source_id"],
            "records_verified": 0,
            "records_not_performed": id_crosscheck["records_with_source_id"],
            "message": "No record-level MyBMC citizen-portal verification is configured or performed; public GIS values remain unverified in that portal.",
        },
        "source": {
            "name": SOURCE_NAME,
            "provider": f"MCGM GIS public ArcGIS layer (item owner: {SOURCE_OWNER})",
            "service_url": settings.bmc_buildings_layer_url,
            "citizen_portal_url": MYBMC_PORTAL_URL,
            "licence": "No explicit licence statement was present in the public layer metadata.",
            "queried_at": datetime.now(timezone.utc).isoformat(),
        },
        "limitations": list(LIMITATIONS),
    }
