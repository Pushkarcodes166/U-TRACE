"""Schema, migration idempotency and PostGIS capability tests.

These assert the properties the analysis depends on: geometry types, spatial
indexes, cascade behaviour and correct metric-CRS transforms at the database
level (not just in Python).
"""
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db import engine

MIGRATIONS = sorted((Path(__file__).resolve().parent.parent / "migrations").glob("*.sql"))


def q(sql, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).all()


def test_postgis_available_with_expected_version():
    v = q("SELECT postgis_lib_version()")[0][0]
    major = int(str(v).split(".")[0])
    assert major >= 3


def test_all_expected_tables_exist():
    expected = {
        "data_sources", "model_versions", "aoi_regions", "satellite_observations",
        "landuse_predictions", "builtup_regions", "change_regions", "region_history",
        "region_lineage", "planning_zones", "parcel_sources", "land_parcels",
        "parcel_identifiers", "parcel_geometry_versions", "parcel_import_jobs",
        "discrepancy_results", "occupation_observations", "evidence",
        "investigation_records", "verification_history", "analysis_jobs",
        "generated_reports", "roles", "users", "audit_log",
    }
    rows = {r[0] for r in q(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='property_monitor'")}
    assert expected.issubset(rows), f"missing: {expected - rows}"


def test_geometry_columns_are_multipolygon_and_srid_4326():
    rows = q("""
        SELECT f_table_name, type, srid FROM geometry_columns
         WHERE f_table_schema='property_monitor'
           AND f_table_name IN ('aoi_regions','land_parcels','change_regions','builtup_regions')""")
    assert len(rows) == 4
    for name, typ, srid in rows:
        assert typ == "MULTIPOLYGON", f"{name} is {typ}"
        assert srid == 4326


def test_spatial_indexes_exist():
    rows = q("""
        SELECT tablename, indexname FROM pg_indexes
         WHERE schemaname='property_monitor' AND indexdef ILIKE '%USING gist%'""")
    indexed = {r[0] for r in rows}
    for table in ("land_parcels", "change_regions", "aoi_regions", "builtup_regions",
                  "planning_zones", "evidence"):
        assert table in indexed, f"no GIST index on {table}"


def test_identifier_lookup_index_exists():
    rows = q("""SELECT indexname FROM pg_indexes
                 WHERE schemaname='property_monitor' AND tablename='parcel_identifiers'""")
    names = {r[0] for r in rows}
    assert any("lookup" in n for n in names)


def test_metric_area_differs_from_degree_area_at_database_level():
    """PostGIS must be asked for a projected area; the raw 4326 area is meaningless."""
    row = q("""
        SELECT ST_Area(geom) AS degree_area,
               ST_Area(ST_Transform(geom, 32643)) AS metre_area
          FROM property_monitor.land_parcels LIMIT 1""")
    assert row, "need at least one parcel"
    degree_area, metre_area = float(row[0][0]), float(row[0][1])
    assert metre_area > 1000
    assert metre_area != pytest.approx(degree_area, rel=0.01)


def test_parcel_identifiers_cascade_on_delete():
    rows = q("""
        SELECT confdeltype FROM pg_constraint
         WHERE conrelid = 'property_monitor.parcel_identifiers'::regclass
           AND contype='f'""")
    assert rows and any(r[0] == "c" for r in rows), "parcel_identifiers should ON DELETE CASCADE"


def test_uniqueness_guards_exist():
    """Re-running an import must not duplicate a parcel from the same source."""
    rows = q("""
        SELECT indexdef FROM pg_indexes
         WHERE schemaname='property_monitor' AND tablename='land_parcels'""")
    assert any("UNIQUE" in r[0] for r in rows)


def test_migrations_are_idempotent():
    """Re-applying every migration must not error and must not change row counts."""
    before = {
        t: q(f"SELECT count(*) FROM property_monitor.{t}")[0][0]
        for t in ("land_parcels", "data_sources", "parcel_sources", "aoi_regions")
    }
    import os

    env = dict(os.environ)
    for m in MIGRATIONS:
        r = subprocess.run(
            ["psql", "-h", env.get("DB_HOST", "127.0.0.1"), "-U", env.get("DB_USER", "postgres"),
             "-d", env.get("DB_NAME", "bmc_encroachment"), "-v", "ON_ERROR_STOP=1",
             "-q", "-f", str(m)],
            capture_output=True, text=True, env=env)
        assert r.returncode == 0, f"{m.name} failed on re-apply:\n{r.stderr}"
    after = {
        t: q(f"SELECT count(*) FROM property_monitor.{t}")[0][0]
        for t in ("land_parcels", "data_sources", "parcel_sources", "aoi_regions")
    }
    assert before == after, f"row counts changed: {before} -> {after}"


def test_analysis_jobs_progress_is_constrained():
    with engine.begin() as c:
        with pytest.raises(Exception):
            c.execute(text("""
                INSERT INTO property_monitor.analysis_jobs (job_ref, job_type, progress_pct)
                VALUES ('pytest-bad-progress','change_detection', 150)"""))


def test_change_region_type_is_constrained():
    with engine.begin() as c:
        with pytest.raises(Exception):
            c.execute(text("""
                INSERT INTO property_monitor.change_regions
                  (earlier_observation_id, later_observation_id, change_type, geom,
                   area_sqm, confidence)
                VALUES (1,1,'not_a_real_type',
                        ST_Multi(ST_GeomFromText('POLYGON((72.8 19.0,72.9 19.0,72.9 19.1,72.8 19.0))',4326)),
                        1000, 0.5)"""))


def test_point_and_intersects_work_on_real_crs():
    """ST_DWithin in a metric CRS must be usable for tolerance tests."""
    row = q("""
        SELECT ST_DWithin(
                 ST_Transform(ST_SetSRID(ST_Point(72.85,19.01),4326),32643),
                 ST_Transform(ST_SetSRID(ST_Point(72.8502,19.01),4326),32643),
                 30)""")
    assert row[0][0] is True   # ~20 m apart, within 30 m
    row2 = q("""
        SELECT ST_DWithin(
                 ST_Transform(ST_SetSRID(ST_Point(72.85,19.01),4326),32643),
                 ST_Transform(ST_SetSRID(ST_Point(72.86,19.01),4326),32643),
                 30)""")
    assert row2[0][0] is False  # ~1 km apart


def test_change_regions_have_no_duplicate_observation_pair_sets():
    """A given pair of observations may only hold ONE set of candidates.

    Re-running change detection (or running it in the reverse direction) must replace
    the previous candidates rather than stacking a second set beside them. A duplicate
    set double-counts every region and lets overlap analysis attach to stale geometry.
    """
    rows = q("""
        SELECT earlier_observation_id, later_observation_id, count(*)
          FROM property_monitor.change_regions
         GROUP BY 1, 2
        HAVING count(*) > 0""")
    pairs = {(r[0], r[1]) for r in rows}
    for e, l in pairs:
        assert (l, e) not in pairs or (e, l) == (l, e), (
            f"observation pair ({e},{l}) and its reverse both hold candidates")


def test_evidence_never_references_a_missing_change_region():
    """Deleting candidates must remove their evidence; otherwise the register inflates."""
    n = q("""
        SELECT count(*) FROM property_monitor.evidence e
         WHERE e.evidence_type = 'change_region'
           AND NOT EXISTS (SELECT 1 FROM property_monitor.change_regions c
                            WHERE c.id = e.change_region_id)""")[0][0]
    assert n == 0, f"{n} evidence rows reference a change region that no longer exists"


def test_candidate_evidence_matches_region_count():
    """One evidence row per candidate region — the register is not double-fed."""
    regions = q("SELECT count(*) FROM property_monitor.change_regions")[0][0]
    ev = q("""SELECT count(*) FROM property_monitor.evidence
               WHERE evidence_type = 'change_region'""")[0][0]
    assert ev == regions, f"{regions} regions but {ev} candidate evidence rows"
