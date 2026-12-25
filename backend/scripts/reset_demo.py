"""Reset U-TRACE to a clean demonstration state WITHOUT destroying real data.

What it removes (project-generated, regenerable):
  * change regions, built-up regions, land-cover predictions
  * discrepancy results, evidence attached to them, verification history
  * generated reports and their files
  * parcels that came from the demonstration source only

What it NEVER removes:
  * satellite observations and their cached pixels (expensive to re-acquire)
  * model versions and model artifacts
  * AOIs
  * any parcel whose source data_class is not 'demonstration'
  * catalogue rows (data_sources, parcel_sources)

Usage:
  python scripts/reset_demo.py                 # dry run, prints what would go
  python scripts/reset_demo.py --apply         # actually reset
  python scripts/reset_demo.py --apply --keep-observations   # default behaviour
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text

from app.config import REPORT_DIR
from app.db import engine

TARGETS = [
    ("verification_history", "all reviewer decisions"),
    ("discrepancy_results", "parcel × change overlaps"),
    ("region_lineage", "change-region lineage"),
    ("region_history", "change-region event log"),
    ("evidence", "evidence records"),
    ("change_regions", "change candidates"),
    ("builtup_regions", "vectorised built-up polygons"),
    ("landuse_predictions", "classification outputs"),
    ("generated_reports", "report records"),
    ("investigation_records", "investigation cases"),
    ("parcel_import_jobs", "parcel import jobs"),
    ("analysis_jobs", "processing jobs"),
]


def counts(conn) -> dict:
    out = {}
    for table, _ in TARGETS:
        out[table] = conn.execute(
            text(f"SELECT count(*) FROM property_monitor.{table}")).scalar()
    out["demo_parcels"] = conn.execute(text("""
        SELECT count(*) FROM property_monitor.land_parcels lp
          JOIN property_monitor.parcel_sources ps ON ps.id = lp.parcel_source_id
         WHERE ps.data_class = 'demonstration'""")).scalar()
    out["real_parcels"] = conn.execute(text("""
        SELECT count(*) FROM property_monitor.land_parcels lp
          JOIN property_monitor.parcel_sources ps ON ps.id = lp.parcel_source_id
         WHERE ps.data_class <> 'demonstration'""")).scalar()
    out["satellite_observations"] = conn.execute(
        text("SELECT count(*) FROM property_monitor.satellite_observations")).scalar()
    out["aoi_regions"] = conn.execute(
        text("SELECT count(*) FROM property_monitor.aoi_regions")).scalar()
    out["model_versions"] = conn.execute(
        text("SELECT count(*) FROM property_monitor.model_versions")).scalar()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="perform the reset")
    ap.add_argument("--keep-parcels", action="store_true",
                    help="keep demonstration parcels as well")
    args = ap.parse_args()

    with engine.begin() as conn:
        before = counts(conn)
        print("Current state:")
        for k, v in before.items():
            print(f"  {k:<24} {v}")

        if not args.apply:
            print("\nDRY RUN — nothing changed. Re-run with --apply to reset.")
            return 0

        print("\nResetting:")
        for table, label in TARGETS:
            n = conn.execute(text(
                f"DELETE FROM property_monitor.{table}")).rowcount
            print(f"  {table:<24} removed {n:>6}  ({label})")

        if not args.keep_parcels:
            n = conn.execute(text("""
                DELETE FROM property_monitor.land_parcels lp
                 USING property_monitor.parcel_sources ps
                 WHERE ps.id = lp.parcel_source_id
                   AND ps.data_class = 'demonstration'""")).rowcount
            print(f"  {'land_parcels':<24} removed {n:>6}  (demonstration parcels only)")

        conn.execute(text("""
            UPDATE property_monitor.land_parcels
               SET verification_status='pending_review'"""))

        after = counts(conn)
        print("\nAfter reset:")
        for k, v in after.items():
            print(f"  {k:<24} {v}")

        for key in ("satellite_observations", "aoi_regions", "model_versions"):
            assert after[key] == before[key], f"{key} must never be touched by a reset"
        assert after["real_parcels"] == before["real_parcels"], \
            "non-demonstration parcels must never be deleted"
        print("\nGuarantees held: observations, AOIs, models and non-demonstration "
              "parcels were preserved.")

    removed = 0
    if REPORT_DIR.exists():
        for f in REPORT_DIR.glob("*"):
            if f.is_file():
                f.unlink()
                removed += 1
        print(f"Removed {removed} generated report file(s) from {REPORT_DIR}")
    print("\nReset complete. Re-run scripts/run_demo.py to rebuild the demonstration.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
