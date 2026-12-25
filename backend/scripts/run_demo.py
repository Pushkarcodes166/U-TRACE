"""Run the complete U-TRACE demonstration workflow end to end against the live API.

This is the scripted version of DEMO_GUIDE.md. It performs real work: it searches
the Sentinel-2 catalogue, downloads and caches pixels, trains nothing (the model
must already exist), classifies, detects change, analyses parcel overlaps, records
a review decision and produces a PDF report.

Usage:
  python scripts/run_demo.py                 # full workflow (needs network first run)
  python scripts/run_demo.py --offline       # reuse anything already cached
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
STEP = 0


def say(msg: str = ""):
    print(msg, flush=True)


def step(title: str):
    global STEP
    STEP += 1
    say()
    say(f"\033[1mSTEP {STEP}: {title}\033[0m")


def ok(msg: str):
    say(f"  \033[32m✓\033[0m {msg}")


def warn(msg: str):
    say(f"  \033[33m!\033[0m {msg}")


def fail(msg: str):
    say(f"  \033[31m✗\033[0m {msg}")


def get(path, **params):
    r = httpx.get(BASE + path, params=params, timeout=180)
    r.raise_for_status()
    return r.json()


def post(path, body):
    r = httpx.post(BASE + path, json=body, timeout=180)
    if r.status_code >= 400:
        raise RuntimeError(f"{path} -> {r.status_code}: {r.text[:400]}")
    return r.json()


def wait_job(job_id: int, label: str, timeout: int = 1200) -> dict:
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        j = get(f"/api/satellite/jobs/{job_id}")
        cur = (j["status"], j["progress_pct"], j.get("stage"))
        if cur != last:
            say(f"    {j['status']:<10} {j['progress_pct']:>3}%  {j.get('stage') or ''}")
            last = cur
        if j["status"] in ("completed", "failed", "cancelled"):
            if j["status"] == "failed":
                raise RuntimeError(f"{label} failed:\n{(j.get('error_detail') or '')[:1200]}")
            return j
        time.sleep(1.5)
    raise RuntimeError(f"{label} timed out")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true",
                    help="skip acquisition if observations are already cached")
    ap.add_argument("--aoi-id", type=int, default=None)
    ap.add_argument("--start", default="2025-01-01")
    ap.add_argument("--end", default="2025-06-30")
    args = ap.parse_args()

    say("=" * 78)
    say(" U-TRACE — end-to-end demonstration")
    say(" Urban Terrain, Remote-sensing and Encroachment Analysis & Change Evaluation")
    say("=" * 78)

    # ---------------------------------------------------------------- step 1 --
    step("Start the application and show the system dashboard")
    h = get("/health")
    ok(f"API online, v{h['version']}")
    ok(f"PostGIS {h['database']['postgis_version']} on {h['database']['database']} "
       f"({h['database']['table_count']} tables)")
    ok(f"model artifacts: {h['model_artifacts']}")
    m0 = get("/api/dashboard/metrics")["metrics"]
    ok(f"dashboard before: {m0['satellite_observations']} observations · "
       f"{m0['candidate_change_regions']} change candidates · "
       f"{m0['parcels_loaded']} parcels")

    # ---------------------------------------------------------------- step 2 --
    step("Select the Mumbai study area")
    aois = get("/api/aoi")["aois"]
    study = next((a for a in aois if a["boundary_kind"] == "provisional"), None)
    if study:
        ok(f"study AOI #{study['id']}: {study['name']} ({study['area_ha']:,.1f} ha)")
        warn("boundary is PROVISIONAL (geoBoundaries gbOpen), not a legal municipal boundary")

    # ---------------------------------------------------------------- step 3 --
    step("Select the analysis AOI")
    focus_id = args.aoi_id or next(
        (a["id"] for a in sorted(aois, key=lambda x: -(x.get("observation_count") or 0))
         if a["aoi_type"] == "user_polygon"), None)
    if focus_id is None:
        focus_id = aois[0]["id"]
    focus = get(f"/api/aoi/{focus_id}")
    ok(f"analysis AOI #{focus['id']}: {focus['name']} "
       f"({focus['area_sqm']/10000:,.2f} ha)")

    # ---------------------------------------------------------------- step 4 --
    step("Display available satellite imagery and observation periods")
    cat = get("/api/satellite/search", aoi_id=focus_id, start_date=args.start,
              end_date=args.end, max_cloud_pct=25)
    ok(f"{cat['available_scenes']} Sentinel-2 scenes in the catalogue for this window")
    for s in cat["recommended_pair"]:
        ok(f"recommended {s['item_id']}  {s['acquired_at'][:10]}  "
           f"cloud {s['cloud_cover']:.2f}%")

    obs = get("/api/satellite/observations", aoi_id=focus_id)["observations"]
    cached = sorted([o for o in obs if o["status"] == "cached"],
                    key=lambda o: o["observation_date"])
    if args.offline and len(cached) >= 2:
        ok(f"offline mode: reusing {len(cached)} cached observations")
    else:
        step("Acquire and cache Sentinel-2 pixels (STAC + windowed COG read)")
        job = post("/api/satellite/acquire", {
            "aoi_id": focus_id, "start_date": args.start, "end_date": args.end,
            "n_periods": 2, "max_cloud_pct": 25,
        })
        j = wait_job(job["job_id"], "acquisition")
        for o in j["result"]["observations"]:
            if o["status"] == "cached":
                ok(f"observation #{o['observation_id']}  {o['date']}  {o['item_id']}  "
                   f"{o['pixel_size_m']:.2f} m/px")
            else:
                fail(f"observation #{o['observation_id']} {o['status']}: {o.get('error')}")
        obs = get("/api/satellite/observations", aoi_id=focus_id)["observations"]
        cached = sorted([o for o in obs if o["status"] == "cached"],
                        key=lambda o: o["observation_date"])

    if len(cached) < 2:
        fail("need two cached observations to compare")
        return 1

    earlier, later = cached[0], cached[-1]
    assert earlier["observation_date"] < later["observation_date"], (
        f"observations must be date-ordered; got {earlier['observation_date']} then "
        f"{later['observation_date']}")
    ok(f"temporal pair: {earlier['observation_date']} → {later['observation_date']}")

    # ---------------------------------------------------------------- step 5 --
    step("Run land-cover classification on both observations")
    for o in (earlier, later):
        job = post("/api/landcover/classify", {"observation_id": o["id"]})
        j = wait_job(job["job_id"], f"classify {o['id']}")
        res = j["result"]
        ok(f"obs #{o['id']} classified with model {job['model']}; "
           f"{res['builtup_polygons']} built-up regions")
        for cid, v in (res["class_summary"] or {}).items():
            say(f"      {v['name']:<22} {v['area_ha']:>9,.1f} ha  {v['share_pct']:>5.1f}%  "
                f"conf {v['mean_confidence']}")

    # ---------------------------------------------------------------- step 6 --
    step("Show the five-class land-cover result available on the map")
    lc = get("/api/landcover/summary", aoi_id=focus_id)["summaries"]
    if lc:
        for d in lc[0]["distribution"]:
            say(f"      {d['name']:<22} {d['area_ha']:>9,.1f} ha  {d['share_pct']:>5.1f}%")
        warn("Railway is the weak class at 10 m (F1 0.06); built-up is reliable; see ML_METHODOLOGY.md")

    # ---------------------------------------------------------------- step 7 --
    step("Compare the two observation periods")
    job = post("/api/change-detection/run", {
        "aoi_id": focus_id,
        "earlier_observation_id": earlier["id"],
        "later_observation_id": later["id"],
        "min_area_sqm": 500, "tolerance_m": 2.0,
    })
    j = wait_job(job["job_id"], "change detection")
    res = j["result"]
    ok(f"temporal separation {res['temporal_separation_days']} days · "
       f"MMU {res['min_mapping_unit_sqm']} m² · tolerance {res['tolerance_m']} m")

    # ---------------------------------------------------------------- step 8 --
    step("Display newly detected and expanded built-up candidates")
    for t, v in res["change_summary"].items():
        say(f"      {t:<24} {v['count']:>4} regions  {v['area_ha']:>8.2f} ha  "
            f"mean confidence {v['mean_confidence']}")

    # ---------------------------------------------------------------- step 9 --
    step("Open land parcel intelligence")
    srcs = get("/api/parcels/sources")["sources"]
    total = get("/api/parcels", page_size=1)["total"]
    if total == 0:
        warn("no parcels loaded — creating the demonstration parcel grid")
        job = post("/api/parcels/import", {
            "source_key": "demo_parcels", "data_class": "demonstration",
            "generate_demo": True, "rows": 6, "cols": 8,
        })
        time.sleep(3)
        total = get("/api/parcels", page_size=1)["total"]
    ok(f"{total} parcels loaded")
    for s in srcs:
        say(f"      {s['source_key']:<34} {s['data_class']:<26} {s.get('parcel_count', 0)} parcels")
    warn("authoritative Mumbai cadastral data is not available; the grid is labelled demonstration")

    # --------------------------------------------------------------- step 10 --
    step("Search a parcel by its survey identifier")
    found = get("/api/parcels/search", q="D036/1")
    if not found["results"]:
        found = get("/api/parcels/search", q="DEMO")
    target = found["results"][0]
    ok(f"search 'D036/1' → {found['count']} match(es); using {target['external_id']} "
       f"(id {target['id']})")
    ok(f"identifiers: {target.get('identifiers') or 'none recorded'}")

    # --------------------------------------------------------------- step 11 --
    step("Display parcel geometry and metadata")
    det = get(f"/api/parcels/{target['id']}")
    ok(f"{det['external_id']} · {det['area_sqm']:,.2f} m² · "
       f"{det.get('village')} / {det.get('taluka')}")
    ok(f"geometry type {det['geometry']['type']} · quality {det['geometry_quality']}")
    if det["is_demonstration"]:
        warn("DEMONSTRATION GEOMETRY — synthetic, not a legal parcel boundary")

    # --------------------------------------------------------------- step 12 --
    step("Analyse candidate built-up polygons intersecting the parcel")
    analysis = post("/api/encroachment/analyze-sync",
                    {"parcel_id": target["id"], "tolerance_m": 2.0})

    # --------------------------------------------------------------- step 13 --
    step("Parcel-level spatial overlap analysis")
    ok(f"metric CRS {analysis['metric_crs']} (never degrees)")
    ok(f"{analysis['intersecting_regions']} intersecting candidate region(s); "
       f"total overlap {analysis['total_overlap_sqm']:,.2f} m²")

    # --------------------------------------------------------------- step 14 --
    step("Show overlap area, affected percentage, tolerance and evidence")
    if not analysis["results"]:
        fail("no candidate intersects this parcel — pick another parcel")
        return 1
    for r in analysis["results"]:
        say(f"      region #{r['change_region_id']:<6} {r['change_type']:<24} "
            f"overlap {r['overlap_area_sqm']:>10,.2f} m²  affected {r['affected_pct']:>5.2f}%  "
            f"tol {r['tolerance_m']} m  {r['status']}")
    top = analysis["results"][0]
    detail = get(f"/api/encroachment/{top['discrepancy_id']}")
    ok(f"provenance: {detail['method']}")
    ok(f"confidence inputs: {json.dumps(detail.get('confidence_factors') or {})[:160]}")

    # --------------------------------------------------------------- step 15 --
    step("Attach evidence and open the discrepancy review")
    ev = post("/api/evidence", {
        "evidence_type": "reviewer_note",
        "title": "Demonstration review — overlap geometry inspected",
        "description": (f"Overlap of {top['overlap_area_sqm']:.2f} m² on parcel "
                        f"{det['external_id']} inspected against Sentinel-2 composites "
                        f"of {earlier['observation_date']} and {later['observation_date']}."),
        "parcel_id": target["id"], "discrepancy_id": top["discrepancy_id"],
        "change_region_id": top["change_region_id"],
        "source_key": "sentinel2_l2a", "quality_weight": 0.7,
        "created_by": "demo.analyst",
    })
    ok(f"evidence #{ev['id']} attached")

    # --------------------------------------------------------------- step 16 --
    step("Record a verification decision")
    v = post("/api/verification", {
        "entity_type": "discrepancy", "entity_id": top["discrepancy_id"],
        "decision": "verified_overlap", "reviewer": "demo.reviewer",
        "notes": ("Demonstration workflow: overlap geometry confirmed on screen. "
                  "Field verification by an authorised officer is still required."),
    })
    ok(f"status {v['previous_status']} → {v['new_status']} by {v['reviewer']}")

    # --------------------------------------------------------------- step 17 --
    step("Generate and download the parcel-level PDF report")
    rep = post("/api/reports/generate", {
        "report_type": "parcel", "parcel_id": target["id"],
        "file_format": "pdf", "generated_by": "demo.analyst",
    })
    ok(f"{rep['report_ref']} · {rep['file_size']/1024:.1f} KB")
    out = Path(tempfile.gettempdir()) / f"{rep['report_ref']}.pdf"
    with httpx.stream("GET", BASE + rep["download_url"], timeout=120) as r:
        r.raise_for_status()
        with out.open("wb") as fh:
            for chunk in r.iter_bytes():
                fh.write(chunk)
    ok(f"downloaded to {out} ({out.stat().st_size} bytes, "
       f"magic {out.read_bytes()[:4]!r})")

    rep2 = post("/api/reports/generate", {
        "report_type": "aoi", "aoi_id": focus_id, "file_format": "csv",
        "generated_by": "demo.analyst",
    })
    ok(f"AOI CSV register {rep2['report_ref']} · {rep2['file_size']/1024:.1f} KB · "
       f"rows {rep2['summary'].get('rows')}")

    # --------------------------------------------------------------- step 18 --
    step("Return to the dashboard and confirm updated metrics")
    m1 = get("/api/dashboard/metrics")["metrics"]
    for k in ("satellite_observations", "landcover_predictions", "candidate_change_regions",
              "candidate_discrepancies", "verified_overlaps", "evidence_records",
              "reports_generated"):
        before, after = m0.get(k), m1.get(k)
        arrow = "→"
        say(f"      {k:<28} {before} {arrow} {after}")

    say()
    say("=" * 78)
    say(" DEMONSTRATION COMPLETE")
    say("=" * 78)
    for note in [
        "Sentinel-2 imagery is real and was read from the public STAC catalogue.",
        "Parcel geometry is DEMONSTRATION data, not Mumbai cadastral records.",
        "A verified_overlap status records a reviewer decision on a candidate; it is",
        "not a legal finding of encroachment.",
    ]:
        say("  • " + note)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
