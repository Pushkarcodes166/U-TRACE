# U-TRACE Demonstration Guide

Two ways to run the demonstration:

* **Scripted** — `python scripts/run_demo.py`. Runs all 18 steps against the live API
  and prints a readable transcript. This is the reproducible, examiner-friendly path.
* **Manual** — drive the browser UI. Use this when you need to show the interface.

Both perform real database and API work. Neither uses mocked responses.

---

## Prerequisites

```bash
cd backend
./scripts/setup_db.sh                          # database + migrations
python scripts/bootstrap_aoi.py                # provisional Mumbai AOI + focus window
python scripts/train_model.py v3.0.0-city --dataset v3 # only if no active model artifact exists
uvicorn app.main:app --host 0.0.0.0 --port 8000 &
cd ../frontend && npm run dev
```

Check `curl localhost:8000/health` returns `"database": {"connected": true}` and a
non-zero `model_artifacts` count.

---

## Evidence model used in this demo

| Data | Class | Shown in the UI as |
|---|---|---|
| Sentinel-2 imagery | real, open, machine-read | observation dates + scene IDs |
| ESA WorldCover 2021 | static classified reference | separate class table, year and coverage |
| Land cover / change | model output on real pixels | "candidate", with uncalibrated model scores |
| Parcels | **synthetic demonstration grid** | amber `DEMO` badge + disclaimer |
| Planning zones | **not available** | stated explicitly on the Data Sources page |
| Reviewer decisions | real user actions | verification history |

The demonstration never claims a synthetic parcel is a BMC property, and never
claims an overlap is an encroachment.

---

## Scripted demonstration

```bash
cd backend
python scripts/run_demo.py               # first run: downloads imagery
python scripts/run_demo.py --offline     # subsequent runs: uses the cache
```

**Archived transcript from the earlier `v2.0.0-weaklabel` model build.** It records a
previous execution of `python scripts/run_demo.py --offline`; the results below are
historical, not the current model metrics or current AOI #2 analysis. The active model
is now `v3.0.0-city`. The current executed AOI analysis is recorded in the next section.
Progress-bar lines have been removed from the archived output.

```
STEP 1: Start the application and show the system dashboard
  ✓ API online, v1.0.0
  ✓ PostGIS 3.4.3 on bmc_encroachment (25 tables)
  ✓ model artifacts: 2
  ✓ dashboard before: 2 observations · 366 change candidates · 48 parcels

STEP 2: Select the Mumbai study area
  ✓ study AOI #1: Mumbai District — provisional study area (8,770.4 ha)
  ! boundary is PROVISIONAL (geoBoundaries gbOpen), not a legal municipal boundary

STEP 3: Select the analysis AOI
  ✓ analysis AOI #2: Mumbai Focus AOI — Dadar / Parel (1,107.59 ha)

STEP 4: Display available satellite imagery and observation periods
  ✓ 25 Sentinel-2 scenes in the catalogue for this window
  ✓ recommended S2A_42QZG_20250101_0_L2A  2025-01-01  cloud 0.00%
  ✓ recommended S2B_43QBB_20250307_0_L2A  2025-03-07  cloud 0.00%
  ✓ offline mode: reusing 2 cached observations
  ✓ temporal pair: 2025-01-01 → 2025-02-10

STEP 5: Run land-cover classification on both observations
  ✓ obs #1 classified with model v2.0.0-weaklabel; 507 built-up regions
      Built-up                   328.6 ha   29.6%  conf 0.755
      Road                       373.0 ha   33.6%  conf 0.683
      Railway                     68.4 ha    6.2%  conf 0.583
      Vegetation/Open Area       309.6 ha   27.9%  conf 0.929
      Water                       30.9 ha    2.8%  conf 0.971
  ✓ obs #2 classified with model v2.0.0-weaklabel; 490 built-up regions
      Built-up                   339.8 ha   30.6%  conf 0.752
      Road                       374.3 ha   33.7%  conf 0.663
      Railway                    102.3 ha    9.2%  conf 0.585
      Vegetation/Open Area       265.7 ha   23.9%  conf 0.918
      Water                       28.4 ha    2.5%  conf 0.979

STEP 6: Show the five-class land-cover result available on the map
      Road                       374.3 ha   33.7%
      Built-up                   339.8 ha   30.6%
      Vegetation/Open Area       265.7 ha   23.9%
      Railway                    102.3 ha    9.2%
      Water                       28.4 ha    2.5%
  ! Railway is the weak class at 10 m (F1 0.06); built-up is reliable; see ML_METHODOLOGY.md

STEP 7: Compare the two observation periods
  ✓ temporal separation 40 days · MMU 500.0 m² · tolerance 2.0 m

STEP 8: Display newly detected and expanded built-up candidates
      removed_builtup            15 regions      3.70 ha  mean confidence 0.626
      expanded_builtup           18 regions      3.76 ha  mean confidence 0.636
      uncertain_change            1 regions      0.11 ha  mean confidence 0.454
      persistent_builtup        327 regions    178.45 ha  mean confidence 0.757
      newly_detected_builtup      5 regions      1.17 ha  mean confidence 0.713

STEP 9: Open land parcel intelligence
  ✓ 48 parcels loaded
      demo_parcels                       demonstration              48 parcels
      cadastral_test_nanded              geometry_test              0 parcels
      authoritative_mumbai_cadastral     authoritative_cadastral    0 parcels
      osm_building_reference             open_reference             0 parcels
  ! authoritative Mumbai cadastral data is not available; the grid is labelled demonstration

STEP 10: Search a parcel by its survey identifier
  ✓ search 'D036/1' → 1 match(es); using DEMO-0036 (id 36)
  ✓ identifiers: survey_no:D036/1 | cts_no:CTS-D036

STEP 11: Display parcel geometry and metadata
  ✓ DEMO-0036 · 106,414.96 m² · Demonstration Village / Demonstration Taluka
  ✓ geometry type MultiPolygon · quality valid
  ! DEMONSTRATION GEOMETRY — synthetic, not a legal parcel boundary

STEP 12: Analyse candidate built-up polygons intersecting the parcel

STEP 13: Parcel-level spatial overlap analysis
  ✓ metric CRS EPSG:32643 (never degrees)
  ✓ 3 intersecting candidate region(s); total overlap 8,078.43 m²

STEP 14: Show overlap area, affected percentage, tolerance and evidence
      region #5128   expanded_builtup         overlap   4,355.71 m²  affected  4.09%  tol 2.0 m  potential_discrepancy
      region #5117   newly_detected_builtup   overlap   2,182.86 m²  affected  2.05%  tol 2.0 m  potential_discrepancy
      region #5126   expanded_builtup         overlap   1,539.86 m²  affected  1.45%  tol 2.0 m  potential_discrepancy
  ✓ provenance: PostGIS ST_Intersection + ST_Area (metric CRS)
  ✓ confidence inputs: {"area_sqm": 7699.3, "area_factor": 1.0, "significance_gate": {"min_area_sqm": 1000.0, "min_mean_confidence": 0.62, "pixels_confident_on_both_dates": 0.6}, "per

STEP 15: Attach evidence and open the discrepancy review
  ✓ evidence #5490 attached

STEP 16: Record a verification decision
  ✓ status potential_discrepancy → verified_overlap by demo.reviewer

STEP 17: Generate and download the parcel-level PDF report
  ✓ RPT-PARCEL-36-20261212160312 · 6.7 KB
  ✓ downloaded to /tmp/RPT-PARCEL-36-20261212160312.pdf (6875 bytes, magic b'%PDF')
  ✓ AOI CSV register RPT-AOI-2-20261212160312 · 2.8 KB · rows 50

STEP 18: Return to the dashboard and confirm updated metrics
      satellite_observations       2 → 2
      landcover_predictions        2 → 4
      candidate_change_regions     366 → 366
      candidate_discrepancies      2 → 2
      verified_overlaps            1 → 1
      evidence_records             378 → 378
      reports_generated            23 → 25

==============================================================================
 DEMONSTRATION COMPLETE
==============================================================================
  • Sentinel-2 imagery is real and was read from the public STAC catalogue.
  • Parcel geometry is DEMONSTRATION data, not Mumbai cadastral records.
  • A verified_overlap status records a reviewer decision on a candidate; it is
  • not a legal finding of encroachment.
```

---

## Manual demonstration — click by click

### 1. Dashboard

![Dashboard](screenshots/dashboard.png)

Open <http://localhost:5173>. Point out:
* KPI tiles read live from PostGIS.
* Amber banner **"Demonstration parcel data in use"**.
* Active model card with `spatial macro-F1 0.7355` for `v3.0.0-city` and the note that
  metrics are against weak-label proxy data.

*Why it matters:* no number on this page is hardcoded.

### 2–3. Study area and map — and drawing your own AOI

The AOI is **drawn by the operator**, not pre-scripted. Two tools are on the map toolbar:

| Tool | How to use it | Result |
|---|---|---|
| **▭ Draw AOI** | click one corner, then the opposite corner | a rectangle AOI in one step |
| **⬠ Polygon** | click each vertex, then press **✓ Finish** (needs ≥3 points) | any shape AOI |

After drawing, the *"New AOI from drawing"* panel appears: name it and press **Save AOI**.
The API computes the area in the metric CRS (EPSG:32643), so the panel shows a real
hectare figure, not square degrees. The new AOI is selected immediately and appears in
the AOI dropdown.

*Why it matters:* the analysis window is the operator's choice. Nothing about the
workflow assumes a fixed boundary — the study AOI is only a starting envelope.

### 4. Map layers
Go to **GIS Map**. No AOI is preselected: choose an AOI from the selector or draw a
new rectangle/polygon. The analysis button always passes that selected AOI's ID. Show:
* dashed blue AOI boundary (the selected analysis window),
* change polygons coloured by category,
* the legend with per-category counts,
* basemap switcher (Dark OSM / OpenStreetMap / Satellite imagery).

Toggle **Built-up** on to show the classified regions. Select an AOI and press
**Analyse selected AOI** to open the end-to-end AOI Intelligence page for that exact
saved geometry.

### AOI Intelligence — land cover and possible conversion screen

1. Select the drawn or saved AOI. Use the **Scene lookback** and **Max scene cloud %**
   controls, then press **Run full AOI analysis**.
2. Watch the actual job stages: latest Sentinel-2 STAC search, scene read/cache, ML
   classification, ESA WorldCover 2021 reference read, then candidate measurement.
3. Inspect the latest scene date, cloud cover, model version, valid-pixel coverage and
   working pixel size. The model table reports Built-up, Road, Railway,
   Vegetation/Open Area and Water, including area, share and mean model score.
4. Inspect the separate ESA reference table. It distinguishes Tree cover, grassland,
   water, mangroves, wetlands and other WorldCover labels. ESA WorldCover **does not
   have a Road class**; road area is from the U-TRACE classifier and OSM centerline
   length is shown separately as a reference.
5. Read the potential-conversion summary: mapped area, AOI share, candidate-region
   count and the area-weighted mean uncalibrated classifier max-class score. For a
   temporal pair, each candidate pixel uses the lower of the two dates' max-class
   scores. Candidate polygons are drawn on the AOI map alongside coverage details.

The warning is intentionally permanent: these are candidate land-cover conversions,
**not legal findings**. WorldCover is a static 2021 reference, the model is trained on
weak-label proxies, and no authoritative cadastral/public-land/right-of-way boundary
is available. A score is not a probability of illegality; an authorised officer must
verify against official records and in the field. The app labels the Sentinel result as
the latest suitable scene available in the selected date window, not live video.

#### Verified AOI #2 run

The completed AOI #2 result was fetched from `/api/aoi/2/analysis/latest` after the
current-code rerun, job 71, reached `completed`; it persisted raw candidate pixels and
candidate geometries. This is one point-in-time example for the Dadar/Parel AOI
(1,107.5902 ha), not a default or hard-coded analysis target and not a general accuracy
claim. The UI now requires an explicit AOI selection:

| Output | Verified result |
|---|---|
| Latest Sentinel-2 scene | `S2C_43QBB_20261212_0_L2A`, 2026-12-12; 10.08 m output grid |
| Earlier scene used for comparison | 2026-01-26; 320-day separation |
| Valid Sentinel-2 coverage / WorldCover coverage | 99.98% / 100% |
| Active model | `v3.0.0-city`, Gradient Boosting |
| Current model classes | Road 384.63 ha; Vegetation/Open Area 377.964 ha; Built-up 252.26 ha; Railway 61.512 ha; Water 31.04 ha |
| WorldCover 2021 reference | Tile `N18E072`; Tree cover 268.47 ha, permanent water 38.69 ha, cropland 23.17 ha, bare/sparse vegetation 20.31 ha, grassland 17.16 ha, mangroves 13.30 ha |
| Candidate-pixel screen | 51,649.4 m² (5.1649 ha), 509 pixels / 203 raw patches, 0.4663% of AOI; 100% comparison coverage |
| Mapped-size patches | 27,701.9 m² across 14 patches meeting the 500 m² MMU; 0.2501% of AOI |
| Below-MMU candidates | 23,947.05 m² across 189 patches; shown as preliminary pixel-level candidates |
| Candidate score | 75.0% uncalibrated mean classifier score on candidate pixels; not verified accuracy or legal probability |
| OSM reference | 86.058 km across 489 intersecting road ways; centerline length only, not road area or right-of-way |

The screen required current Built-up predictions over non-built-up WorldCover classes
and a non-Built-up → Built-up change in the Sentinel-2 pair. It is a land-cover
conversion candidate list, not evidence of unlawful occupation. The score is a model
output trained against weak-label proxies; no cadastral/public-land/right-of-way
boundary was present for this run.

### 4. Satellite monitoring
Go to **Satellite Monitoring**. Set a date window, press **Search catalogue** to show
catalogue availability without downloading anything, then **Acquire & cache 2
periods**. Watch the job progress bar advance through real server stages
(`searching STAC catalogue` → `reading scene 1/2` → `done`).

*Why it matters:* the catalogue search is a live STAC query; the progress bar polls
the backend's own job row.

### 5–6. Land cover
Go to **Land Cover & Detection**, pick an observation, **Classify observation**. Show
the class cards with hectares and mean confidence, then admit Railway remains the
weakest class (spatial-holdout F1 0.339) and Road is also limited (F1 0.513).

### 7–8. Change detection
Go to **Change Detection**, select the two observations, run. Show:
* the three summary tiles per category,
* the candidate register table,
* click a polygon → **Confidence factors** panel showing `classifier_confidence`,
  `persistence_overlap`, `valid_pixel_fraction`, and the significance gate.

*Why it matters:* the score is decomposable, not an opaque number.

### 9–11. Parcel intelligence
Go to **Land Parcel Intelligence**. Search `D036/1` (or `DEMO-0036`). Click the row.
Show identifiers, geometry quality, computed area in EPSG:32643, and the amber
demonstration disclaimer.

### 12–14. Overlap analysis
Press **Run overlap analysis**. Show intersecting candidates, total overlap, metric
CRS and tolerance, then the per-region table.

*Why it matters:* every figure is `ST_Area(ST_Intersection(parcel, region))` computed
in a projected CRS.

### Screenshot references

Rendered from the running system into `docs/screenshots/`:

| File | Page |
|---|---|
| `dashboard.png` | live KPIs, pipeline state, land-cover mix, change categories |
| `model-performance.png` | algorithm comparison, per-class table, overfit gap, dataset audit |
| `encroachment.png` | parcel × region overlap register with DEMO badges |

### 15–16. Review
Go to **Evidence & Verification**. Select the queue item, choose
**Verified spatial overlap**, enter a reviewer name and note, **Record decision**.
The status badge changes; the decision appears in the history table.

### 17. Report
Go to **Reports**, select the parcel, **Generate parcel report**, then **Download**.
Open the PDF: eight sections, a demonstration banner, methodology, and a clear
statement that no human verification existed at generation time (or a record of one
if you completed step 16 first).

### 18. Back to the dashboard
Confirmed metrics have moved: verified overlaps increments, reports counter
increments.

---

## Reset and repeat

```bash
cd backend
python scripts/reset_demo.py             # dry run — shows what would be removed
python scripts/reset_demo.py --apply     # actually reset
python scripts/run_demo.py --offline     # rebuild in ~40 seconds
```

`reset_demo.py` refuses to touch satellite observations, AOIs, model versions, or any
non-demonstration parcel, and asserts those guarantees before finishing.

---

## If something is unavailable

| Symptom | Cause | What to do |
|---|---|---|
| Acquisition job fails with a STAC error | catalogue or network down | rerun later, or `run_demo.py --offline` if pixels are cached |
| `no scenes` for the date window | all scenes above the cloud threshold | widen dates or raise `max_cloud_pct` |
| Overlap analysis returns 409 | no change candidates exist yet | run change detection first |
| PDF download 410 | report file deleted from disk | regenerate the report |
| Dashboard shows zeros | database empty or unreachable | check `/health`, then re-run the demo |

All failure modes surface a message in the UI. None of them silently return success.
