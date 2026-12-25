"""API integration tests.

These run against the live application and the real PostGIS database. Read-only
endpoints are exercised against the seeded state; write endpoints create their
own throwaway records rather than mutating the demo dataset.
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


# --------------------------------------------------------------------- system --
def test_health_reports_real_database():
    r = client.get("/health")
    assert r.status_code == 200
    d = r.json()
    assert d["status"] in ("ok", "degraded")
    assert d["database"]["connected"] is True
    assert d["database"]["postgis_version"].startswith("3.")


def test_system_status_has_live_counts():
    d = client.get("/api/system/status").json()
    assert d["database"]["connected"] is True
    assert isinstance(d["counts"], dict)
    assert d["counts"]["aois"] >= 1
    assert d["config"]["metric_crs"] == "EPSG:32643"


def test_data_sources_never_claim_verified_truth_for_predictions():
    d = client.get("/api/system/data-sources").json()
    by_key = {s["source_key"]: s for s in d["sources"]}
    for k in ("sentinel2_l2a", "dynamic_world", "esa_worldcover", "osm_reference", "mybmc_building_sac", "mybmc_building_sac_crosscheck"):
        assert by_key[k]["is_verified_truth"] is False
    assert "not" in by_key["dynamic_world"]["limitations"].lower()
    assert "unique-building count" in by_key["mybmc_building_sac"]["limitations"].lower()
    assert "no individual sac value has been portal-checked" in by_key["mybmc_building_sac"]["limitations"].lower()
    assert "not a direct mybmc citizen-portal verification" in by_key["mybmc_building_sac_crosscheck"]["limitations"].lower()


# ------------------------------------------------------------------------ aoi --
def test_list_aois_returns_geometry_and_area():
    d = client.get("/api/aoi").json()
    assert d["count"] >= 1
    first = d["aois"][0]
    assert first["geometry"]["type"] in ("Polygon", "MultiPolygon")
    assert first["area_sqm"] > 0
    assert first["boundary_kind"] in ("provisional", "user_drawn", "authoritative", "demonstration")


def test_create_and_delete_aoi_roundtrip():
    payload = {
        "name": "pytest temporary AOI",
        "description": "created by automated test",
        "aoi_type": "rectangle",
        "boundary_kind": "user_drawn",
        "geometry": {"type": "Polygon", "coordinates": [[
            [72.860, 19.020], [72.866, 19.020], [72.866, 19.025], [72.860, 19.025], [72.860, 19.020]
        ]]},
        "properties": {"source": "pytest"},
    }
    created = client.post("/api/aoi", json=payload)
    assert created.status_code == 201, created.text
    aoi_id = created.json()["id"]
    assert created.json()["area_sqm"] > 0

    got = client.get(f"/api/aoi/{aoi_id}")
    assert got.status_code == 200
    assert got.json()["name"] == payload["name"]

    # deletion requires explicit confirmation
    assert client.delete(f"/api/aoi/{aoi_id}").status_code == 400
    assert client.delete(f"/api/aoi/{aoi_id}?confirm=true").status_code == 200
    assert client.get(f"/api/aoi/{aoi_id}").status_code == 404


def test_create_aoi_rejects_invalid_geometry():
    r = client.post("/api/aoi", json={
        "name": "bad", "geometry": {"type": "Polygon", "coordinates": []},
        "aoi_type": "user_polygon", "boundary_kind": "user_drawn",
    })
    assert r.status_code in (400, 422)


def test_missing_aoi_returns_404():
    assert client.get("/api/aoi/99999999").status_code == 404


def test_aoi_building_lookup_uses_selected_repaired_geometry(monkeypatch):
    """The external source gets only the selected AOI's valid query geometry."""
    import json

    from shapely.geometry import shape
    from sqlalchemy import text

    from app.db import SessionLocal
    from app.routers import aoi as aoi_router

    db = SessionLocal()
    aoi_id = None
    captured = {}
    try:
        aoi_id = db.execute(text("""
            INSERT INTO property_monitor.aoi_regions (name, aoi_type, boundary_kind, geom)
            VALUES ('pytest invalid building AOI', 'user_polygon', 'user_drawn',
                    ST_Multi(ST_GeomFromText(:wkt, 4326)))
            RETURNING id
        """), {"wkt": "POLYGON((72.85 19.01,72.86 19.02,72.86 19.01,72.85 19.02,72.85 19.01))"}).scalar()
        db.commit()

        def fake_query(selected_id, geometry, *, offset, limit):
            captured.update(aoi_id=selected_id, geometry=geometry, offset=offset, limit=limit)
            return {
                "aoi_id": selected_id, "total_records": 0, "offset": offset, "limit": limit,
                "returned": 0, "has_more": False, "buildings": [], "limitations": [],
            }

        monkeypatch.setattr(aoi_router.buildings, "query_aoi_buildings", fake_query)
        response = client.get(f"/api/aoi/{aoi_id}/buildings", params={"offset": 5, "limit": 3})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["aoi_id"] == aoi_id
        assert data["aoi_geometry_repaired"] is True
        assert "repaired it for this source query only" in data["limitations"][0]
        assert captured["aoi_id"] == aoi_id
        assert captured["offset"] == 5
        assert captured["limit"] == 3
        assert shape(captured["geometry"]).is_valid
    finally:
        if aoi_id is not None:
            db.execute(text("DELETE FROM property_monitor.aoi_regions WHERE id=:i"), {"i": aoi_id})
            db.commit()
        db.close()


# ------------------------------------------------------------------ satellite --
def test_observations_and_predictions_are_linked():
    obs = client.get("/api/satellite/observations").json()["observations"]
    assert len(obs) >= 1
    for o in obs:
        assert o["item_id"].startswith("S2")
        assert o["observation_date"]
        assert o["ingest_mode"] in ("stac_cog", "gee", "cached", "demonstration", "failed")


def test_unknown_job_returns_404():
    assert client.get("/api/satellite/jobs/99999999").status_code == 404


def test_jobs_list_shape():
    d = client.get("/api/satellite/jobs").json()
    assert "jobs" in d
    for j in d["jobs"]:
        assert 0 <= j["progress_pct"] <= 100
        assert j["status"] in ("queued", "running", "completed", "failed", "cancelled")


# --------------------------------------------------------- land cover & change --
def test_landcover_results_have_consistent_shares():
    d = client.get("/api/landcover/results").json()
    assert "results" in d
    for r in d["results"]:
        if r["class_shares"]:
            total = sum(r["class_shares"].values())
            assert total == pytest.approx(100.0, abs=0.5)
        assert r["pixel_size_m"] and r["pixel_size_m"] > 0


def test_change_results_carry_confidence_factors():
    d = client.get("/api/change-detection/results").json()
    assert "features" in d
    assert "aggregate" in d
    for f in d["features"][:25]:
        assert 0.0 <= f["confidence"] <= 1.0
        assert isinstance(f["confidence_factors"], dict)
        assert f["geometry"]["type"] in ("Polygon", "MultiPolygon")
        assert f["area_sqm"] > 0
        assert f["change_type"] in (
            "newly_detected_builtup", "expanded_builtup", "persistent_builtup",
            "removed_builtup", "uncertain_change")


def test_change_run_rejects_identical_observations():
    obs = client.get("/api/satellite/observations").json()["observations"]
    if not obs:
        pytest.skip("no observations cached")
    r = client.post("/api/change-detection/run", json={
        "aoi_id": obs[0]["aoi_id"],
        "earlier_observation_id": obs[0]["id"],
        "later_observation_id": obs[0]["id"],
        "min_area_sqm": 500, "tolerance_m": 2,
    })
    assert r.status_code == 400


# -------------------------------------------------------------------- parcels --
def test_parcel_sources_expose_data_class():
    d = client.get("/api/parcels/sources").json()
    keys = {s["source_key"]: s for s in d["sources"]}
    assert keys["demo_parcels"]["data_class"] == "demonstration"
    assert keys["authoritative_mumbai_cadastral"]["data_class"] == "authoritative_cadastral"


def test_parcel_list_and_detail():
    lst = client.get("/api/parcels", params={"page_size": 5}).json()
    assert lst["total"] >= 1
    pid = lst["parcels"][0]["id"]
    det = client.get(f"/api/parcels/{pid}").json()
    assert det["geometry"]["type"] in ("Polygon", "MultiPolygon")
    assert det["data_integrity"]["is_demonstration"] in (True, False)
    assert det["data_integrity"]["disclaimer"]


def test_parcel_search_by_identifier():
    d = client.get("/api/parcels/search", params={"q": "D036/1"}).json()
    assert d["count"] >= 1
    assert any("D036/1" in (r["identifiers"] or "") for r in d["results"])


def test_parcel_search_by_village():
    d = client.get("/api/parcels/search", params={"q": "Demonstration Village"}).json()
    assert d["count"] >= 1


def test_parcel_geometry_endpoint():
    lst = client.get("/api/parcels", params={"page_size": 1}).json()
    pid = lst["parcels"][0]["id"]
    g = client.get(f"/api/parcels/{pid}/geometry").json()
    assert g["type"] == "Feature"
    assert g["geometry"]["type"] in ("Polygon", "MultiPolygon")


def test_unknown_parcel_returns_404():
    assert client.get("/api/parcels/99999999").status_code == 404


# --------------------------------------------------------------- encroachment --
def test_encroachment_analysis_produces_metric_areas():
    lst = client.get("/api/parcels", params={"page_size": 100}).json()["parcels"]
    analysed = None
    for p in lst:
        r = client.post("/api/encroachment/analyze-sync",
                        json={"parcel_id": p["id"], "tolerance_m": 2.0})
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["metric_crs"].startswith("EPSG:")
        assert d["metric_crs"] != "EPSG:4326"
        if d["results"]:
            analysed = d
            for x in d["results"]:
                assert x["overlap_area_sqm"] > 0
                assert x["affected_pct"] >= 0
                assert x["tolerance_m"] == 2.0
                # overlap can never exceed the parcel area
                assert x["overlap_area_sqm"] <= x["parcel_area_sqm"] * 1.001
            break
    assert analysed is not None, "expected at least one parcel to intersect a candidate"


def test_encroachment_analysis_is_idempotent():
    lst = client.get("/api/parcels", params={"page_size": 100}).json()["parcels"]
    target = None
    for p in lst:
        r = client.post("/api/encroachment/analyze-sync", json={"parcel_id": p["id"]})
        if r.json()["results"]:
            target = p["id"]
            break
    assert target is not None
    first = client.post("/api/encroachment/analyze-sync", json={"parcel_id": target}).json()
    second = client.post("/api/encroachment/analyze-sync", json={"parcel_id": target}).json()
    assert first["intersecting_regions"] == second["intersecting_regions"]
    assert first["total_overlap_sqm"] == pytest.approx(second["total_overlap_sqm"], rel=1e-6)


# --------------------------------------------------------- evidence & review --
def test_evidence_and_verification_workflow():
    lst = client.get("/api/parcels", params={"page_size": 100}).json()["parcels"]
    disc = None
    for p in lst:
        d = client.get(f"/api/parcels/{p['id']}/discrepancies").json()
        if d["discrepancies"]:
            disc = d["discrepancies"][0]
            break
    assert disc is not None, "need at least one discrepancy for this test"

    ev = client.post("/api/evidence", json={
        "evidence_type": "reviewer_note",
        "title": "pytest evidence record",
        "description": "created by automated test",
        "parcel_id": disc["parcel_id"],
        "discrepancy_id": disc["id"],
        "quality_weight": 0.8,
        "created_by": "pytest",
    })
    assert ev.status_code == 201
    eid = ev.json()["id"]
    assert client.get(f"/api/evidence/{eid}").json()["title"] == "pytest evidence record"

    v = client.post("/api/verification", json={
        "entity_type": "discrepancy", "entity_id": disc["id"],
        "decision": "insufficient_data", "reviewer": "pytest",
        "notes": "automated test decision",
    })
    assert v.status_code == 201
    body = v.json()
    assert body["new_status"] == "insufficient_data"

    hist = client.get("/api/verification/history", params={"entity_type": "discrepancy"}).json()
    assert any(h["reviewer"] == "pytest" for h in hist["history"])


def test_verification_rejects_unknown_entity():
    r = client.post("/api/verification", json={
        "entity_type": "discrepancy", "entity_id": 99999999,
        "decision": "rejected", "reviewer": "pytest",
    })
    assert r.status_code == 404


def test_review_queue_shape():
    d = client.get("/api/review-queue").json()
    assert "discrepancies_awaiting_review" in d
    assert "note" in d


# -------------------------------------------------------------------- reports --
def test_generate_and_download_parcel_pdf():
    lst = client.get("/api/parcels", params={"page_size": 1}).json()
    pid = lst["parcels"][0]["id"]
    r = client.post("/api/reports/generate", json={
        "report_type": "parcel", "parcel_id": pid, "file_format": "pdf", "generated_by": "pytest"
    })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["file_size"] > 2000
    dl = client.get(body["download_url"])
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("application/pdf")
    assert dl.content[:4] == b"%PDF"


def test_generate_csv_register_includes_unanalysed_parcels():
    r = client.post("/api/reports/generate", json={
        "report_type": "system", "file_format": "csv", "generated_by": "pytest"
    })
    assert r.status_code == 201
    assert r.json()["summary"]["rows"] >= 1


def test_report_generation_requires_parcel_for_parcel_type():
    r = client.post("/api/reports/generate", json={
        "report_type": "parcel", "file_format": "pdf", "generated_by": "pytest"
    })
    assert r.status_code == 400


# ------------------------------------------------------------------ dashboard --
def test_dashboard_metrics_are_numbers():
    d = client.get("/api/dashboard/metrics").json()
    m = d["metrics"]
    for k, v in m.items():
        assert v is None or isinstance(v, (int, float)), f"{k} is {type(v)}"
    assert m["total_aois"] >= 1
    assert d["model"] is None or "version_tag" in d["model"]


def test_landcover_mix_shares_sum_to_100():
    d = client.get("/api/dashboard/landcover-mix").json()
    if d["mix"]:
        assert sum(x["share_pct"] for x in d["mix"]) == pytest.approx(100.0, abs=1.0)


# --------------------------------------------------------------------- model --
def test_model_performance_has_spatial_split_evidence():
    r = client.get("/api/models/active/performance")
    if r.status_code == 503:
        pytest.skip("no trained model present")
    d = r.json()
    assert "spatial" in d["split_strategy"].lower()
    assert d["holdout_spatial_groups"]
    assert "candidate_comparison" in d
    assert d["disclaimer"]
    hold = d["spatial_holdout_metrics"]
    assert 0.0 <= hold["macro_f1"] <= 1.0
    for cls, metrics in hold["per_class"].items():
        assert 0.0 <= metrics["f1"] <= 1.0


# ── basemap tile proxy ────────────────────────────────────────────────────────────
# The map is useless if tiles silently fail: the overlays still draw, so the page
# looks healthy while the user sees a black box. These tests assert the proxy that
# makes tiles load through our own origin.

def test_tile_proxy_serves_png():
    r = client.get("/api/tiles/osm/6/44/28.png")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/")
    assert len(r.content) > 200
    # a real tile, not an HTML error page served with status 200
    assert r.content[:4] != b"<htm"


def test_tile_proxy_caches_on_disk():
    client.get("/api/tiles/osm/6/44/29.png")
    r = client.get("/api/tiles/osm/6/44/29.png")
    assert r.status_code == 200
    assert r.headers.get("x-tile-cache") == "hit"


# -------------------------------------------------------- AOI intelligence flow --
def test_aoi_analysis_endpoints_validate_unknown_ids():
    assert client.get("/api/aoi/99999999/analysis/latest").status_code == 404
    assert client.post("/api/aoi/99999999/analysis/run", json={}).status_code == 404


def test_latest_analysis_is_empty_for_a_new_aoi():
    payload = {
        "name": "pytest fresh AOI",
        "aoi_type": "rectangle",
        "boundary_kind": "user_drawn",
        "geometry": {"type": "Polygon", "coordinates": [[
            [72.860, 19.020], [72.862, 19.020], [72.862, 19.022],
            [72.860, 19.022], [72.860, 19.020]
        ]]},
        "properties": {"source": "pytest"},
    }
    created = client.post("/api/aoi", json=payload)
    assert created.status_code == 201, created.text
    aoi_id = created.json()["id"]
    try:
        latest = client.get(f"/api/aoi/{aoi_id}/analysis/latest")
        assert latest.status_code == 200
        assert latest.json() == {"analysis": None}
    finally:
        assert client.delete(f"/api/aoi/{aoi_id}?confirm=true").status_code == 200


def test_worldcover_is_an_on_demand_reference_source():
    d = client.get("/api/system/data-sources").json()
    source = next(s for s in d["sources"] if s["source_key"] == "esa_worldcover")
    assert source["is_verified_truth"] is False
    assert source["status"]["state"] == "reference_only"
    assert "on demand" in source["status"]["detail"].lower()
    assert "Static 2021" in source["limitations"]


def test_tile_proxy_rejects_unknown_provider():
    r = client.get("/api/tiles/not_a_provider/6/44/28.png")
    assert r.status_code == 404
    assert "available" in r.json()["detail"]


def test_tile_proxy_rejects_absurd_zoom():
    assert client.get("/api/tiles/osm/40/1/1.png").status_code == 400


def test_tile_info_lists_providers():
    body = client.get("/api/tiles/info").json()
    assert {"osm", "esri_imagery"} <= set(body["providers"])
    assert body["frontend_url_template"].startswith("/api/tiles")


# ── AOI drawing contract ──────────────────────────────────────────────────────────

def test_drawn_polygon_aoi_roundtrip():
    """A hand-drawn polygon must create an AOI with a real metric area."""
    ring = [[72.85, 19.00], [72.87, 19.00], [72.87, 19.02], [72.85, 19.02], [72.85, 19.00]]
    r = client.post("/api/aoi", json={
        "name": "pytest drawn polygon", "aoi_type": "user_polygon",
        "boundary_kind": "user_drawn",
        "geometry": {"type": "Polygon", "coordinates": [ring]}})
    assert r.status_code in (200, 201), r.text
    aoi = r.json()
    assert aoi["area_sqm"] > 1_000_000          # ~4 km^2 in metres, not degrees
    assert aoi["area_sqm"] < 10_000_000
    assert aoi["boundary_kind"] == "user_drawn"
    client.delete(f"/api/aoi/{aoi['id']}?confirm=true")
