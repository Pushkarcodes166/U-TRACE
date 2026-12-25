"""Unit tests for the public, AOI-scoped MCGM SAC building lookup."""
from __future__ import annotations

import json

import pytest

from app.services import buildings


POLYGON = {
    "type": "Polygon",
    "coordinates": [[[72.85, 19.01], [72.86, 19.01], [72.86, 19.02],
                      [72.85, 19.02], [72.85, 19.01]]],
}


def test_esri_geometry_accepts_multipolygons_and_preserves_holes():
    geometry = {
        "type": "MultiPolygon",
        "coordinates": [
            [
                [[72.85, 19.01], [72.86, 19.01], [72.86, 19.02],
                 [72.85, 19.02], [72.85, 19.01]],
                [[72.852, 19.012], [72.853, 19.012], [72.853, 19.013],
                 [72.852, 19.013], [72.852, 19.012]],
            ],
            [[[72.87, 19.01], [72.88, 19.01], [72.88, 19.02],
              [72.87, 19.02], [72.87, 19.01]]],
        ],
    }
    result = buildings._as_esri_polygon(geometry)
    assert result["spatialReference"] == {"wkid": 4326}
    assert len(result["rings"]) == 3
    assert all(ring[0] == ring[-1] for ring in result["rings"])


def test_feature_normalization_drops_private_fields_and_empty_values():
    feature = {
        "type": "Feature",
        "id": 7,
        "geometry": {"type": "Polygon", "coordinates": []},
        "properties": {
            "OBJECTID": 7,
            "SAC_NUMBER": "   ",
            "NAME": " Unknown ",
            "ADDRESS": " Main Road ",
            "UNIT_CNT": 0,
            "APPLICANT_NAME": "must not be returned",
            "USERID": "private-editor-id",
            "TAXPAYOR_CATG": "private-tax-detail",
        },
    }
    result = buildings._normalise_feature(feature)
    assert result is not None
    assert result["id"] == 7
    assert result["properties"]["SAC_NUMBER"] is None
    assert result["properties"]["NAME"] == "Unknown"
    assert result["properties"]["ADDRESS"] == "Main Road"
    assert result["properties"]["UNIT_CNT"] == 0
    assert "APPLICANT_NAME" not in result["properties"]
    assert "USERID" not in result["properties"]
    assert "TAXPAYOR_CATG" not in result["properties"]


def test_aoi_query_is_paginated_and_uses_only_allowlisted_fields(monkeypatch):
    calls = []

    def fake_query(params):
        calls.append(params)
        if params.get("returnCountOnly") == "true":
            return {"count": 2 if params.get("where") == buildings.SAC_ID_WHERE else 3}
        return {"features": [{
            "type": "Feature",
            "id": 22,
            "geometry": POLYGON,
            "properties": {
                "OBJECTID": 22, "SAC_NUMBER": "EX1701330180000", "NAME": "Harbour House",
                "ADDRESS": "Sewri, Mumbai", "WARD": "E", "USAGE": "Residential",
                "TYPE": "Chawl", "NO_OF_FLOO": "G+1", "UNIT_CNT": 4,
                "CONSTRUCTI": "RCC", "AGE_BUILD": "Old", "PROPERTY_T": "Private",
                "APPLICANT_NAME": "must not leak",
            },
        }]}

    crosscheck_calls = []

    def fake_crosscheck(layer_url, params, *, timeout_s=None):
        crosscheck_calls.append((layer_url, params, timeout_s))
        return {"features": [{
            "type": "Feature",
            "geometry": POLYGON,
            "properties": {"SAC_NUMBER": "EX1701330180000"},
        }]}

    monkeypatch.setattr(buildings, "_arcgis_query", fake_query)
    monkeypatch.setattr(buildings, "_arcgis_query_at", fake_crosscheck)
    result = buildings.query_aoi_buildings(19, POLYGON, offset=1, limit=1)

    assert result["aoi_id"] == 19
    assert result["total_records"] == 3
    assert result["records_with_sac_id"] == 2
    assert result["records_without_sac_id"] == 1
    assert result["offset"] == 1
    assert result["returned"] == 1
    assert result["has_more"] is True
    assert any("individual SAC values were not looked up" in item for item in result["limitations"])
    assert result["buildings"][0]["properties"]["SAC_NUMBER"] == "EX1701330180000"
    assert result["buildings"][0]["id_crosscheck_status"] == "matched_geometry"
    assert result["buildings"][0]["portal_verification_status"] == "not_performed"
    assert result["portal_verification"]["state"] == "not_configured"
    assert result["portal_verification"]["records_verified"] == 0
    assert result["id_crosscheck"]["state"] == "complete"
    assert result["id_crosscheck"]["records_matched_geometry"] == 1
    assert result["id_crosscheck"]["distinct_ids_matched_geometry"] == 1
    assert result["id_crosscheck"]["portal_lookup_performed"] is False
    assert len(crosscheck_calls) == 1
    assert crosscheck_calls[0][1]["outFields"] == "SAC_NUMBER"
    assert crosscheck_calls[0][1]["returnGeometry"] == "true"
    assert "APPLICANT_NAME" not in result["buildings"][0]["properties"]
    assert calls[0]["spatialRel"] == "esriSpatialRelIntersects"
    assert json.loads(calls[0]["geometry"])["spatialReference"]["wkid"] == 4326
    assert calls[1]["where"] == buildings.SAC_ID_WHERE
    assert calls[2]["resultOffset"] == "1"
    assert calls[2]["resultRecordCount"] == "1"
    assert calls[2]["orderByFields"] == "OBJECTID ASC"
    assert calls[2]["outFields"].split(",") == list(buildings.PUBLIC_FIELDS)
    assert "APPLICANT_NAME" not in calls[2]["outFields"]


def test_ipvs_crosscheck_failure_keeps_primary_buildings_and_marks_unavailable(monkeypatch):
    def fake_primary(params):
        if params.get("returnCountOnly") == "true":
            return {"count": 1}
        return {"features": [{
            "type": "Feature", "id": 5, "geometry": POLYGON,
            "properties": {"OBJECTID": 5, "SAC_NUMBER": "EX1701330180000"},
        }]}

    def failing_crosscheck(*args, **kwargs):
        raise buildings.BuildingSourceError("cross-check service unavailable")

    monkeypatch.setattr(buildings, "_arcgis_query", fake_primary)
    monkeypatch.setattr(buildings, "_arcgis_query_at", failing_crosscheck)
    result = buildings.query_aoi_buildings(19, POLYGON, limit=10)

    assert result["total_records"] == 1
    assert result["returned"] == 1
    assert result["buildings"][0]["id_crosscheck_status"] == "unavailable"
    assert result["id_crosscheck"]["state"] == "unavailable"
    assert result["id_crosscheck"]["portal_lookup_performed"] is False


def test_ipvs_crosscheck_reports_partial_results_per_id_batch(monkeypatch):
    monkeypatch.setattr(buildings, "ID_CHECK_BATCH_SIZE", 1)
    calls = []
    first_id = "EX1701330180000"
    second_id = "EX1701330180001"

    def fake_crosscheck(layer_url, params, *, timeout_s=None):
        calls.append(params["where"])
        if second_id in params["where"]:
            raise buildings.BuildingSourceError("second batch is unavailable")
        return {"features": [{
            "type": "Feature", "geometry": POLYGON,
            "properties": {"SAC_NUMBER": first_id},
        }]}

    monkeypatch.setattr(buildings, "_arcgis_query_at", fake_crosscheck)
    records = [
        {"geometry": POLYGON, "properties": {"SAC_NUMBER": first_id}},
        {"geometry": POLYGON, "properties": {"SAC_NUMBER": second_id}},
    ]

    result = buildings._crosscheck_ids_against_ipvs(records)

    assert len(calls) == 2
    assert result["state"] == "partial"
    assert result["records_checked"] == 1
    assert result["records_matched_geometry"] == 1
    assert result["records_unavailable"] == 1
    assert result["distinct_ids_checked"] == 1
    assert result["distinct_ids_unavailable"] == 1
    assert records[0]["id_crosscheck_status"] == "matched_geometry"
    assert records[1]["id_crosscheck_status"] == "unavailable"


def test_ipvs_crosscheck_skips_query_when_page_has_no_source_ids(monkeypatch):
    def unexpected_query(*args, **kwargs):
        raise AssertionError("No cross-check request is needed without SAC values")

    monkeypatch.setattr(buildings, "_arcgis_query_at", unexpected_query)
    records = [{"geometry": POLYGON, "properties": {"SAC_NUMBER": None}}]

    result = buildings._crosscheck_ids_against_ipvs(records)

    assert result["state"] == "not_needed"
    assert result["records_with_source_id"] == 0
    assert result["records_unavailable"] == 0
    assert records[0]["id_crosscheck_status"] == "no_source_id"
    assert records[0]["portal_verification_status"] == "no_source_id"


def test_buildings_response_marks_portal_check_not_needed_without_ids(monkeypatch):
    def fake_primary(params):
        if params.get("returnCountOnly") == "true":
            return {"count": 0 if params.get("where") == buildings.SAC_ID_WHERE else 1}
        return {"features": [{
            "type": "Feature", "id": 8, "geometry": POLYGON,
            "properties": {"OBJECTID": 8, "SAC_NUMBER": None},
        }]}

    def unexpected_crosscheck(*args, **kwargs):
        raise AssertionError("No secondary query is needed without a SAC value")

    monkeypatch.setattr(buildings, "_arcgis_query", fake_primary)
    monkeypatch.setattr(buildings, "_arcgis_query_at", unexpected_crosscheck)

    result = buildings.query_aoi_buildings(19, POLYGON, limit=10)

    assert result["portal_verification"]["state"] == "not_needed"
    assert result["portal_verification"]["records_verified"] == 0
    assert result["buildings"][0]["portal_verification_status"] == "no_source_id"


def test_building_query_rejects_unbounded_page_sizes():
    with pytest.raises(ValueError, match="limit"):
        buildings.query_aoi_buildings(1, POLYGON, limit=buildings.SOURCE_MAX_PAGE_SIZE + 1)
    with pytest.raises(ValueError, match="offset"):
        buildings.query_aoi_buildings(1, POLYGON, offset=-1)
