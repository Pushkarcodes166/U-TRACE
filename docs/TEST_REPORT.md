# Verification Report — AOI Intelligence build

Verification snapshot recorded on 2026-12-12. Counts below are from executed commands
and the local live API; database counts are mutable demonstration data.

## Automated checks

### Backend

```text
Command: python3 -m pytest -q (from backend/)
Result:  90 passed, 34 warnings in 17.78s
```

The warnings are dependency deprecations (FastAPI/Starlette lifecycle/TestClient APIs
and Shapely transform calls). They did not fail the suite. Building-source tests cover
complete, unavailable, partial and no-SAC cross-check states, plus explicit
`portal_verification.state` / per-feature portal statuses.

### Frontend

```text
Command: npm test -- --reporter=dot
Result:  3 test files passed; 46 tests passed
```

### Production build

```text
Command: npm run build
Result:  passed; 750 modules transformed
Output:  950.49 kB JavaScript (273.45 kB gzip), 43.50 kB CSS (12.09 kB gzip)
```

Vite reports that the JavaScript chunk exceeds its 500 kB warning threshold. The build
is successful, but code-splitting is a known follow-up. The test run also prints Vite
and React Router deprecation/future-flag notices.

The frontend tests verify that neither GIS Map nor AOI Intelligence preselects Dadar,
that selected AOI IDs scope both latest-result lookup and analysis runs, and that the GIS
map renders the selected AOI's candidate features. They also verify AOI building
footprints remain on the map while the table is ID-filtered, display BUID/IPVS status,
and distinguish that check from portal verification. Raw candidate pixels stay visible
when all connected patches fall below the 500 m² mapping unit; tests also distinguish
genuine zero-candidate, legacy zero without raw pixel totals, not-assessable,
missing-screen and mismatched-AOI states.

### Browser smoke test

Playwright against the running Vite + API stack opened `/aoi-analysis?aoi=31` and
confirmed 1,700 m² of candidate pixels, 14 raw patches, and the below-500 m² notice. On
`/map` it selected AOI 31 and confirmed the same area and 14-feature candidate legend.
It then opened `/aoi-analysis?aoi=30` and `/map`, selected AOI 30, and confirmed a true
zero-candidate state. The browser reported no page errors or console errors. This was a
focused route smoke test, not a full cross-browser or end-to-end suite.

The live `/map` route was also exercised for AOI 31 through the Vite API proxy: 502/502
primary records loaded; the API reported 388/388 exact SAC-plus-footprint matches in
BUID/IPVS across 330 distinct IDs. The UI displayed the second-layer link and selected
record status. `portal_lookup_performed` remained false; this was not citizen-portal
verification.

## Per-AOI screening spot-check

For every AOI returned by `GET /api/aoi`, the current-code rerun completed and the
result's `aoi.id` matched the requested ID. The screen now distinguishes raw candidate
pixels from patches that pass the 500 m² minimum mapping unit (MMU):

| AOI ID | Candidate pixel area | Pixels | Raw patches | Area ≥ MMU | Patches ≥ MMU | Score* |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 695,158.4 m² | 336 | 265 | 695,157.6 m² | 265 | 71.4% |
| 2 | 51,649.4 m² | 509 | 203 | 27,701.9 m² | 14 | 75.0% |
| 28 | 5,600.0 m² | 56 | 29 | 2,500.0 m² | 4 | 72.5% |
| 29 | 5,900.0 m² | 59 | 48 | 0.0 m² | 0 | 74.5% |
| 30 | 0.0 m² | 0 | 0 | 0.0 m² | 0 | — |
| 31 | 1,700.0 m² | 17 | 14 | 0.0 m² | 0 | 68.7% |

*Uncalibrated classifier score, not accuracy or legal probability. AOI 31's original
job 67 had 17 candidate pixels (1,700 m²) but reported zero because each connected
patch was below 500 m² and the service calculated the total only after filtering. The
current job 75 preserves all 14 raw patches, shows their pixel area and map locations,
and separately reports 0 m² meeting the MMU. AOI 29 had the same issue: it now shows
5,900 m² across 48 below-MMU patches. Only AOI 30 has a genuinely empty candidate-pixel
mask in this rerun. None of these screens is a legal encroachment conclusion.

## AOI #2 current-code workflow

The latest rerun, job `71`, completed and was persisted through
`GET /api/aoi/2/analysis/latest`. It keeps raw pixel evidence separate from mapped-size
regions:

| Check | Observed value |
|---|---|
| AOI | Mumbai Focus AOI — Dadar / Parel; 1,107.5902 ha |
| Latest Sentinel-2 scene | `S2C_43QBB_20261212_0_L2A`, acquired 2026-12-12 |
| Earlier scene | 2026-01-26; 320-day separation |
| Active model | `v3.0.0-city`, Gradient Boosting |
| Output pixel size | 10.08 m |
| Valid Sentinel-2 coverage | 99.98% of AOI |
| ESA reference | WorldCover 2021 v200, tile `N18E072`, 100% coverage, 10 m analysis grid |
| Candidate pixel area | 51,649.4 m²; 509 pixels; 203 raw patches; 0.4663% of AOI |
| Patches meeting 500 m² MMU | 27,701.9 m² across 14 patches; 0.2501% of AOI |
| Below-MMU candidates | 23,947.05 m² across 189 patches; retained in the pixel screen and map |
| Model score | 75.0% uncalibrated mean score on candidate pixels |

The screen requires current Built-up predictions over WorldCover non-built-up labels
and a non-Built-up → Built-up transition in the Sentinel-2 pair. The score is not
verified accuracy or a probability of legal encroachment. No authoritative cadastral,
public-land or right-of-way boundaries are integrated; this remains a possible
land-cover conversion screen only.

## Issue found and resolved

The first AOI analysis job, `55`, failed because `ST_Transform` received the CRS string
`EPSG:32643` instead of an integer SRID. The AOI worker now extracts and passes integer
`32643`; Python compilation and the subsequent complete job `56` succeeded. Job `59`
was an earlier rerun before the sub-MMU correction.

The screenshot regression was a separate aggregation bug: the service summed only
polygons remaining after each connected component was filtered at 500 m². AOI 31's
candidate mask had 17 pixels (1,700 m²) across 14 sub-MMU patches, but the old response
reported 0. The current worker retains all pixel patches and their geometries, uses the
raster candidate-pixel area for `area_sqm`, and reports `mapped_area_sqm` separately for
patches meeting the MMU. Current job `75` for AOI 31 returns 1,700 m², 14 raw patches,
0 mapped-size patches, and 14 map features; AOI 29 similarly now exposes 5,900 m² in
48 below-MMU patches instead of a false zero.

## Scope of this verification

This report records backend unit/API tests, frontend unit/UI tests, a production build,
a focused Playwright route smoke test, and the live AOI API workflow. It does not claim
full cross-browser end-to-end coverage or field validation of the land-cover labels.
Model labels are weak proxies, model scores are uncalibrated, and the ESA baseline is a
static 2021 reference map.
