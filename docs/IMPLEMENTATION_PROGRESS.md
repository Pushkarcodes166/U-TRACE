# Implementation Progress

An honest build record: what was completed, what broke, and what remains open.

---

## Current status — updated for AOI Intelligence and AOI building lookup

| Area | State |
|---|---|
| Database schema + migrations | complete (25 tables; migrations 001–008) |
| Reference data seeding | complete (9 data sources, including SAC Buildings and BUID/IPVS provenance) |
| AOI bootstrap (provisional Mumbai + focus window) | complete |
| Sentinel-2 acquisition (STAC + COG windowing) | complete; AOI #2 latest run read the 2026-12-12 scene at 10.08 m output resolution |
| Cloud/shadow masking (SCL) | complete; coverage reported with every AOI result |
| City weak-label dataset | complete (6,197 rows across 30 land cells) |
| Active model | `v3.0.0-city`, Gradient Boosting; spatial macro-F1 0.7355, accuracy 0.8148 against proxy labels |
| AOI Intelligence | complete; each selected AOI loads only its own latest screen; raw candidate pixels and sub-500 m² patches remain visible separately from mapped-size polygons |
| AOI-scoped public building lookup | complete; loaded footprints, SAC values, list statuses and exact BUID/IPVS checks are scoped to the selected AOI |
| MyBMC citizen-portal verification | not configured; API reports `not_configured` / `not_performed` rather than treating GIS matches as portal verification |
| Land-cover classification + vectorisation | complete |
| Temporal change detection (5 categories) | complete |
| Confidence semantics | documented as uncalibrated classifier scores, not verified probabilities |
| Parcel catalogue + resumable importer | complete |
| PostGIS overlap analysis | complete |
| Evidence register and human review history | complete |
| PDF parcel dossier + CSV registers | complete |
| React frontend | complete (13 named routes, plus not-found route) |
| Backend test suite | complete (90 passing; AOI building cross-check states include complete, partial, unavailable and no-ID cases) |
| Frontend test suite | complete (46 passing; selected-AOI screens, map overlays, ID filtering, BUID/IPVS display and portal caveats) |
| Production build | passes; Vite reports a >500 kB JavaScript chunk warning |
| Live AOI screening spot-check | complete; all 6 listed AOIs return completed, AOI-matched screens; 5 have raw candidate pixels and AOI 30 has a true empty mask |
| Browser route verification | complete; Playwright smoke-tested AOI 31's sub-MMU candidates and AOI 30's true zero state in AOI Analysis and GIS Map, with no page/console errors |
| AOI 31 building-source check | live API returned 502 records; 388/388 SAC-bearing primary records matched BUID/IPVS by exact SAC and polygon geometry across 330 distinct IDs |
| MyBMC portal check | not performed; service endpoint was not reachable from this environment, so no individual value is portal-verified |
| Scripted 18-step parcel demo | historical v2 transcript retained; not rerun after v3/AOI changes |
| Demo reset with safety guarantees | complete |
| Region lineage / identity matching | **not implemented** (documented) |
| Planning-layer comparison | **not implemented** (no georeferenced layer obtainable) |

The build sequence below records earlier implementation milestones. Version-specific v2
figures are historical; the active model and current verification are described above.

---

## Build sequence

### Phase 1 — Foundation
PostgreSQL + PostGIS cluster; `001_core_schema.sql` with 25 tables, CHECK constraints,
GIST indexes and cascade rules. Reference data seeded. AOI bootstrap from
geoBoundaries (provisional, labelled as such).

### Phase 2 — Imagery
STAC integration against AWS Earth Search. Two bugs found and fixed here:

* **Tile seam.** The AOI bbox straddles MGRS tiles 42QZG/43QBB. "Least cloudy per
  month" without a footprint-containment test picked a tile covering the bbox only at
  its edge. Fixed by requiring containment of the AOI centre.
* **Pixel size.** The decimated window read does not yield 10.00 m pixels, but 10 m was
  assumed. Every area was ~4 % too large. Fixed by re-deriving the transform from the
  read window; the correct value (10.15 m) is now stored per observation, and stale
  caches must be deleted after such a change.

### Phase 3 — Labels and training (historical v2 milestone)
The initial v2 build used 18 spatially separate areas and 4,519 weak-labelled samples.
On that earlier spatial split, Random Forest had macro-F1 0.7132 and was registered as
v2 active. The current active v3 model instead uses 30 land cells / 6,197 samples and
Gradient Boosting (spatial macro-F1 0.7355); see the status table and model card.

### Phase 4 — Classification and change
Classification respects the AOI polygon (not its bounding box) and records the true
pixel size. Class areas sum to within 0.26 % of the AOI's PostGIS area — the check that
validates the whole raster pipeline.

Change detection compares only pixels valid and confident on both dates, applies a
significance gate, then a minimum mapping unit in m². Five categories persisted with
decomposable confidence factors.

### Phase 5 — Parcels, overlap and review
Resumable importer with per-stage counters (`inserted`/`updated`/`duplicate`/
`invalid`/`repaired`) and `resumable_state`. Overlap analysis runs
`ST_Intersection`/`ST_Area` in EPSG:32643 with a 2 m tolerance and writes full
provenance. Evidence carries a `quality_weight`; verification appends to
`verification_history` and never edits.

Two semantic bugs fixed:

* **Persistent built-up counted as a discrepancy.** Existing development was being
  reported as an overlap candidate (244 false candidates). Encroachment is now
  restricted to `newly_detected_builtup`, `expanded_builtup`, `uncertain_change`.
* **Duplicate results on re-analysis.** Re-running `analyze-sync` duplicated rows. Now
  the parcel's previous rows are deleted inside the same transaction — the operation is
  idempotent and covered by a test.

### Phase 6 — Frontend
The original frontend build covered 12 routes. AOI Intelligence has since added one;
the current router has 13 named routes plus a wildcard not-found route. All page data
uses the API. Three real bugs in the earlier build were found by inspecting rendered
output rather than relying on status codes:

* **StrictMode loading hang.** A `useAsync` `alive` ref was cleared on React's dev
  double-mount and never re-armed → every page stuck on "Loading…" with **zero console
  errors**.
* **CARTO watermark.** Tiles returned 200 but the image was an "API KEY REQUIRED"
  graphic. Replaced with OSM + CSS invert for dark mode.
* **Default AOI behavior (revised).** The initial fix opened on the AOI with most
  observations. That later surfaced as an unintended Dadar default; the current map and
  AOI Intelligence pages require an explicit selection or a saved user-drawn AOI.

Footer of this phase: Leaflet basemap switching, overlap highlighting, draw mode,
per-route smoke tests in Chromium.

### Phase 7 — Testing
`test_geo` (12), `test_change` (11), `test_api` (30), `test_database` (15) = **68**.
Two defects found by tests rather than by inspection:

* **Over-aggressive morphological opening** erased small built-up blocks — the exact
  thing the system must find. Replaced with single-pixel speckle/hole handling.
* **Invalid geometry returned 500.** Now 400 with an actionable message.

Frontend: `format` (11), `components` (10), `pages` (13) = **34**, including assertions
that the demonstration banner, the proxy-metric note and the weak-class warning are
present — honesty enforced by test.

### Phase 7b — Defects found by the scripted demonstration
Scripting the demo surfaced two more real defects, both invisible in the UI:

* **Reversed temporal pair in offline mode.** The offline branch of `run_demo.py`
  reused cached observations without sorting them, so `earlier` and `later` could be
  swapped — which inverts `newly_detected_builtup` against `removed_builtup` and would
  report demolition where construction had occurred. Fixed by sorting on
  `observation_date` on every path, plus an assertion in the script.
* **Change candidates duplicated per orientation.** Change detection cleared previous
  candidates for the observation pair in one direction only, so a reversed run appended
  a second set (366 → 735 candidates) and attached overlap results to both. Dependent
  evidence, history, lineage and overlap rows are now deleted for either orientation
  before insert. Three database tests lock the invariant.

Both were found by *reading real output* rather than by any test that existed at the
time — which is the argument for running the demo as part of the test plan.

### Phase 8 — Demonstration and documentation
`scripts/run_demo.py` executes all 18 steps against the live stack and was run
successfully. `scripts/reset_demo.py` restores a clean demo state, dry-run by default,
asserting that observations, AOIs, models and non-demonstration parcels are preserved.
Twelve documents written from the executed system, not from intent.

### Phase 9 — Map repair, AOI drawing, city-wide retraining
Triggered by the map failing to render in the sandboxed preview and by a request to
train on the whole city.

**Defects found and fixed**

* **Basemap black in sandboxed previews.** Tiles were requested straight from OSM/Esri.
  A sandboxed iframe has no external network, so every tile failed — silently. The
  vector overlays still drew, so the page looked healthy while the user saw a black
  rectangle. Fixed with a server-side tile proxy (`/api/tiles/…`) with disk caching, a
  per-client rate limit, a correct User-Agent, and a visible "basemap unavailable"
  notice so this failure mode can never look like a broken app again.
* **Polygon AOI had no way to finish.** The tool added a vertex per click and never
  closed the ring — a dead end. Added a Finish control (enabled at ≥3 points), a live
  vertex counter, and Cancel.
* **OSM city-wide fetch took 693 requests.** The loader tiles a bbox to 0.0125°, so the
  full-city extent became 21×33 requests at ~1 s each plus a 90 s timeout per failure.
  Replaced with a single Overpass query (11,473 roads + 2,106 rails in ~30 s), with the
  tiled API kept as fallback.
* **Overpass `out geom` parsed to zero features.** The parser only read `<node>` refs,
  but `out geom` puts lat/lon inline on `<nd>`. It also accepted HTML error pages served
  with HTTP 200 from two mirrors. Both now handled/rejected explicitly.

**City-wide training.** New `scripts/build_city_dataset.py` tiles the whole Mumbai bbox
on a 2.2 km grid, clips to land (30 of 252 cells), and samples 240 cloud-free pixels per
cell. Result: **6,197 samples**, and a retrained **v3.0.0-city** (Gradient Boosting) with
macro-F1 **0.7355** and Railway F1 up from 0.0625 to **0.339**. v1 and v2 artifacts are
untouched and remain registered.

---

## What remains open

| Item | Reason | Effort |
|---|---|---|
| Region identity matching / lineage across ≥3 dates | schema ready, matcher not written | medium |
| Planning-layer comparison | no georeferenced DP2034 layer obtainable | high (georeferencing) |
| Authoritative Mumbai parcels | licence-restricted access | external dependency |
| Railway class improvement | needs <3 m imagery or far more labels | high |
| Bundle code-splitting (903 kB) | works, not optimised | low |
| Authentication / roles enforcement | deliberate scope | medium |
| District-scale performance testing | tested at 11 km² | medium |
| Accessibility audit | not performed | low |

None of these blocks the demonstration. The two that a reviewer is most likely to ask
about — lineage and planning — are stated openly rather than glossed over.

---

## Effort profile

The work divided roughly as: data and imagery integration (largest — provider quirks,
tiling, transforms), then classification and change detection, then the parcel/overlap/
review chain, then frontend, then testing and documentation. Debugging cost concentrated
in three places: pixel-size arithmetic, spatial tiling, and frontend state that failed
silently.

The pattern worth recording: **every expensive bug was silent**. Areas 4 % too large, a
page stuck on a loading state, a tile that was a watermark, built-up that was never a
candidate. Each was found by an assertion about a *value* or a *rendered pixel*, never by
a status code.
