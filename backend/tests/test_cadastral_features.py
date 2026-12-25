"""Tests for cadastral parcel features: ULPIN/Mouza import, boundary metrics,
cross-parcel spillover detection, and public-land priority triage.
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import SessionLocal
from app.main import app
from app.services import parcels as parcel_svc

client = TestClient(app)


def _setup_fixture_data(tmp_path: Path):
    """Create two adjacent test parcels (1 municipal, 1 residential) and one
    newly_detected_builtup change_region that straddles their shared boundary.
    """
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "external_id": "PYTEST-PUB-01",
                    "district": "Mumbai",
                    "taluka": "TestTaluka",
                    "village": "TestVillage",
                    "category": "municipal",
                    "survey_no": "S-101",
                    "cts_no": "CTS-101",
                    "ulpin": "MH270001010101",
                    "mouza": "Parel-Test",
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[72.8500, 19.0200], [72.8510, 19.0200],
                                     [72.8510, 19.0210], [72.8500, 19.0210],
                                     [72.8500, 19.0200]]],
                },
            },
            {
                "type": "Feature",
                "properties": {
                    "external_id": "PYTEST-PRIV-02",
                    "district": "Mumbai",
                    "taluka": "TestTaluka",
                    "village": "TestVillage",
                    "category": "residential",
                    "survey_no": "S-102",
                    "cts_no": "CTS-102",
                    "ulpin": "MH270001010102",
                    "mouza": "Parel-Test",
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[72.8510, 19.0200], [72.8520, 19.0200],
                                     [72.8520, 19.0210], [72.8510, 19.0210],
                                     [72.8510, 19.0200]]],
                },
            },
        ],
    }
    gj_path = tmp_path / "test_cadastral.geojson"
    gj_path.write_text(json.dumps(geojson))

    db = SessionLocal()
    try:
        summary = parcel_svc.import_parcels(
            db, gj_path, source_key="authoritative_mumbai_cadastral",
            data_class="authoritative_cadastral",
        )
        # Re-import to verify identifier deduplication
        parcel_svc.import_parcels(
            db, gj_path, source_key="authoritative_mumbai_cadastral",
            data_class="authoritative_cadastral",
        )

        pub_id = db.execute(text(
            "SELECT id FROM property_monitor.land_parcels WHERE external_id='PYTEST-PUB-01'"
        )).scalar()
        priv_id = db.execute(text(
            "SELECT id FROM property_monitor.land_parcels WHERE external_id='PYTEST-PRIV-02'"
        )).scalar()

        obs_ids = [r[0] for r in db.execute(text(
            "SELECT id FROM property_monitor.satellite_observations ORDER BY id LIMIT 2"
        )).all()]
        assert len(obs_ids) >= 2, "need at least 2 observations in DB"

        # Change polygon straddling x = 72.8510 (the shared boundary between PUB-01 and PRIV-02)
        cr_wkt = (
            "POLYGON((72.8506 19.0202, 72.8514 19.0202, "
            "72.8514 19.0208, 72.8506 19.0208, 72.8506 19.0202))"
        )
        cr_id = db.execute(text("""
            INSERT INTO property_monitor.change_regions
              (earlier_observation_id, later_observation_id, change_type, geom,
               area_sqm, confidence, min_area_sqm, status)
            VALUES (:e, :l, 'newly_detected_builtup',
                    ST_GeomFromText(:w, 4326), 5500, 0.85, 500, 'candidate')
            RETURNING id
        """), {"e": obs_ids[0], "l": obs_ids[1], "w": cr_wkt}).scalar()
        db.commit()
        return summary, int(pub_id), int(priv_id), int(cr_id)
    finally:
        db.close()


def _cleanup_fixture_data(pub_id: int, priv_id: int, cr_id: int):
    db = SessionLocal()
    try:
        db.execute(text(
            "DELETE FROM property_monitor.investigation_records WHERE parcel_id = ANY(:pids)"
        ), {"pids": [pub_id, priv_id]})
        db.execute(text(
            "DELETE FROM property_monitor.discrepancy_results WHERE parcel_id = ANY(:pids)"
        ), {"pids": [pub_id, priv_id]})
        db.execute(text(
            "DELETE FROM property_monitor.change_regions WHERE id = :cid"
        ), {"cid": cr_id})
        db.execute(text(
            "DELETE FROM property_monitor.land_parcels WHERE id = ANY(:pids)"
        ), {"pids": [pub_id, priv_id]})
        db.commit()
    finally:
        db.close()


def test_cadastral_ulpin_boundary_spillover_and_public_triage(tmp_path):
    summary, pub_id, priv_id, cr_id = _setup_fixture_data(tmp_path)
    try:
        assert summary["inserted"] + summary["updated"] == 2

        # 1. Search by ULPIN and Mouza
        ulpin_hit = client.get("/api/parcels/search", params={"q": "MH270001010101"}).json()
        assert ulpin_hit["count"] == 1
        assert ulpin_hit["results"][0]["external_id"] == "PYTEST-PUB-01"
        assert "ulpin:MH270001010101" in ulpin_hit["results"][0]["identifiers"]
        assert "mouza:Parel-Test" in ulpin_hit["results"][0]["identifiers"]

        # Verify no duplicate identifiers on re-import
        db = SessionLocal()
        try:
            cnt = db.execute(text(
                "SELECT count(*) FROM property_monitor.parcel_identifiers "
                "WHERE parcel_id=:p AND id_type='ulpin'"
            ), {"p": pub_id}).scalar()
            assert cnt == 1
        finally:
            db.close()

        # 2. Real boundary & setback metrics + public-land triage
        pub_res = client.post("/api/encroachment/analyze-sync", json={
            "parcel_id": pub_id,
            "change_region_ids": [cr_id],
            "tolerance_m": 2.0,
        })
        assert pub_res.status_code == 200, pub_res.text
        pub_data = pub_res.json()
        assert pub_data["is_public_land"] is True
        assert pub_data["parcel_category"] == "municipal"
        assert len(pub_data["high_priority_investigations"]) == 1
        r0 = pub_data["results"][0]
        assert r0["overlap_area_sqm"] > 500
        assert r0["boundary_distance_m"] == 0.0
        assert r0["boundary_crossing_length_m"] > 0
        assert r0["touches_boundary"] is True
        assert r0["triage_priority"] == "high"

        # Private parcel should be normal priority and not open a high-priority investigation
        priv_res = client.post("/api/encroachment/analyze-sync", json={
            "parcel_id": priv_id,
            "change_region_ids": [cr_id],
            "tolerance_m": 2.0,
        })
        assert priv_res.status_code == 200, priv_res.text
        priv_data = priv_res.json()
        assert priv_data["is_public_land"] is False
        assert priv_data["high_priority_investigations"] == []
        assert priv_data["results"][0]["triage_priority"] == "normal"

        # 3. Cross-parcel spillover detection
        spill = client.get("/api/encroachment/spillovers", params={"min_parcels": 2}).json()
        match = next((s for s in spill["spillovers"] if s["change_region_id"] == cr_id), None)
        assert match is not None
        assert match["parcel_count"] == 2
        assert match["involves_public_land"] is True
        assert match["triage_priority"] == "high"
        ext_ids = {p["external_id"] for p in match["parcels"]}
        assert ext_ids == {"PYTEST-PUB-01", "PYTEST-PRIV-02"}

        # 4. Batch public-land triage endpoint + investigations list
        triage = client.post("/api/encroachment/triage-public").json()
        assert triage["parcels_analysed"] >= 1
        assert len(triage["high_priority_investigations"]) >= 1

        invs = client.get("/api/investigations").json()["investigations"]
        pub_inv = next((i for i in invs if i["parcel_id"] == pub_id), None)
        assert pub_inv is not None
        assert pub_inv["priority"] == "high"
    finally:
        _cleanup_fixture_data(pub_id, priv_id, cr_id)
