# Project Architecture

## Design intent

U-TRACE has two related but distinct workflows:

1. **AOI Intelligence:** for a saved or human-drawn area, acquire the latest suitable
   Sentinel-2 scenes, classify land cover, summarize ESA WorldCover 2021 separately,
   and map possible built-up conversion candidates.
2. **Parcel review:** compare persisted temporal-change regions with available parcel
   geometry, collect evidence and human review, and generate reports.

A candidate is never a legal verdict. There are no authoritative Mumbai cadastral,
public-land, protected-land or right-of-way boundaries in this deployment, and the
parcel grid is demonstration geometry.

Three rules shape the implementation:

1. **Measure in metres, store in degrees.** Geometry is stored in WGS84; area and
   distance calculations use a projected metric CRS (Mumbai: EPSG:32643).
2. **Keep provenance with derived results.** Scene IDs/dates, model version, source
   product/year, coverage and score definitions accompany AOI results.
3. **State the evidence class.** Model predictions and community-mapped references are
   not surveyed truth; missing legal boundaries cannot be inferred from imagery.

---

## Component map

```text
┌────────────────────────────────── frontend (React + Vite) ──────────────────────────┐
│ Dashboard · GIS Map · AOI Intelligence · Satellite · Land Cover · Change · Parcels  │
│ Encroachment · Review · Reports · Model · Data Sources · Settings                   │
│                                                                                     │
│ AOIAnalysis.jsx   job controls, progress, class/reference tables, candidate map      │
│ MapView.jsx       AOI, change/candidate polygons, parcels, basemap via same-origin   │
│ lib/api.js        API requests and job polling                                       │
└─────────────────────────────────────┬───────────────────────────────────────────────┘
                                      │ axios → /api (Vite proxy)
┌─────────────────────────────────────▼───────────────────────────────────────────────┐
│                                  backend (FastAPI)                                  │
│ routers/   aoi · satellite · landcover · change · parcels · encroachment · system   │
│ services/  aoi_analysis.py  asynchronous AOI workflow and persisted result          │
│            satellite.py     STAC search, scene reads, cache                          │
│            worldcover.py    ESA COG reads, metric grid, class summaries              │
│            classify.py      active model inference, scores, polygonisation           │
│            pipeline.py      prediction persistence, jobs and staged progress         │
│            change.py        temporal comparison and change-region persistence       │
│            geo.py            metric CRS, area, intersection, geometry repair          │
│            reporting.py      PDF dossiers and CSV registers                          │
└─────────────────────────────────────┬───────────────────────────────────────────────┘
                                      │ SQLAlchemy / PostGIS
┌─────────────────────────────────────▼───────────────────────────────────────────────┐
│                    PostgreSQL 16 + PostGIS 3.4, schema property_monitor              │
│                 25 tables · spatial indexes · geometry stored as WGS84               │
└─────────────────────────────────────────────────────────────────────────────────────┘
```

The map uses the same-origin `/api/tiles` proxy. The frontend does not request
third-party basemap tiles directly, so the map can render in the sandboxed preview.

---

## Active model and data

The active classifier is `v3.0.0-city`, a scikit-learn Gradient Boosting model with
seven Sentinel-2 features: B02, B03, B04, B08, NDVI, NDWI and NDBI. The v3 dataset has
6,197 weak-label sample rows across 30 land-containing cells. Validation holds out
whole cells 28 and 29 (378 samples); 5,819 rows are used for training.

| Metric / class | Spatial holdout result |
|---|---:|
| Macro-F1 | 0.7355 |
| Accuracy | 0.8148 |
| Cohen's κ | 0.7340 |
| Built-up F1 | 0.855 |
| Road F1 | 0.513 |
| Railway F1 | 0.339 |
| Vegetation/Open Area F1 | 0.971 |
| Water F1 | 1.000 |

Labels are generated from documented spectral rules and OSM road/rail buffers, not
field surveys. Metrics measure agreement with those weak proxy labels, not accuracy
against local ground truth. Railway is the weakest class; Road is also limited. Neither
is used as evidence in the AOI conversion screen.

The full methodology and model provenance are in [`ML_METHODOLOGY.md`](ML_METHODOLOGY.md)
and [`MODEL_CARD.md`](MODEL_CARD.md).

---

## Data flows

### AOI Intelligence — on demand

```text
Saved/drawn AOI
    │
    ├─▶ STAC search: latest suitable Sentinel-2 L2A item(s) in requested window
    │       └─▶ COG AOI-window read/cache ─▶ SCL mask ─▶ v3 classification
    │                                        └─ optional prior scene ≥30 days earlier
    │
    ├─▶ ESA WorldCover 2021 v200 COG tile(s) intersecting AOI
    │       └─▶ bounded metric grid ─▶ separate eleven-class reference summary
    │
    └─▶ Built-up predictions ∩ WorldCover non-built-up classes
            └─ when a temporal pair exists, require recent non-Built-up → Built-up
                └─ MMU filter and polygonisation
                    └─ persist result/geometry in AOI analysis job JSON
                        └─ frontend tables, provenance, warnings and candidate map
```

The user explicitly starts this job. “Latest” means the latest suitable scene returned
by STAC in the requested window; Sentinel-2 is not live video. The workflow reports the
actual scene date, item ID, cloud metadata, output pixel size, valid-pixel coverage,
model version and reference coverage. It records progress and failures in the job row.

ESA WorldCover is a **static 2021 reference**, not a current scene, protected-land
boundary, local survey or verified truth. It has no separate Road class. Road/Railway
areas come from the Sentinel classifier; optional OSM centerline length is reported as
a separate line metric, never converted into surface area or legal right-of-way width.

The possible-conversion mask is current model Built-up over ESA 2021 non-built-up
classes. If a prior Sentinel scene at least 30 days earlier is usable, it is further
restricted to pixels newly classified as Built-up. The default confidence threshold is
0.60 and the default minimum mapped region is 500 m². Candidate geometries and result
metadata are persisted with the job for `GET /api/aoi/{id}/analysis/latest`.

### Existing land-change and parcel-review workflow

```text
Sentinel observations ─▶ classify.py ─▶ landcover predictions / built-up regions
                                               │
                                               ▼
                         earlier vs later ─▶ change.py ─▶ change_regions
                                                              │
                                                parcel geometry│
                                                              ▼
                                             PostGIS intersection
                                                              │
                                                              ▼
                                    discrepancy result + provenance
                                                              │
                                  evidence ─▶ human verification ─▶ PDF/CSV
```

Parcel overlap is a separate workflow from AOI conversion screening. The local 48-parcel
set is synthetic demonstration geometry, clearly labelled as such. An overlap describes
spatial coincidence only; reviewers still need authoritative boundaries and field
verification before any legal or enforcement decision.

---

## Confidence and area semantics

* Classifier `predict_proba` maxima are shown as **uncalibrated model scores**, not
  probabilities of correct classification.
* AOI candidate score is the area-weighted mean of those max-class scores over mapped
  candidate pixels. With a temporal pair, each pixel uses the lower of the latest and
  earlier max-class scores. It is neither calibrated accuracy nor a legal probability.
* Sentinel and WorldCover class areas use their actual output transforms/resolutions
  and the AOI mask. Invalid/cloud-masked pixels are excluded; scene and comparison
  coverage are reported instead of silently filling gaps.
* Parcel overlap uses PostGIS intersection and area in the configured metric CRS.
  Positional tolerance is an analytical buffer, not a legal setback or survey allowance.

---

## Key design decisions

### STAC and COG windows instead of Google Earth Engine
The deployment uses AWS Earth Search and reads only the intersecting scene windows.
This needs no GEE account, but scene selection, footprint checks, raster alignment and
cache handling remain the application's responsibility.

### Weak labels, stated plainly
No field-verified label set was available. The model card records the data construction,
spatial split, per-class metrics and proxy-label caveat. No model score is described as
verified truth.

### WorldCover as a reference, not a replacement for current imagery
WorldCover gives a static 2021 land-cover baseline. It is shown separately from the
newer Sentinel prediction; it is not presented as live imagery and is not used as a
road class or legal boundary.

### Asynchronous jobs with real progress
Long operations persist `analysis_jobs` rows and update named stages, progress and error
details. The UI polls the server-side job and does not simulate progress.

### Leaflet with keyless, proxied tiles
Tiles are fetched by the backend through the same-origin tile proxy. The browser does
not call external tile hosts directly, preserving map rendering in sandboxed previews.

---

## Security and data protection posture

* No title-holder, taxpayer or ownership personal data is included.
* There is no authentication; the deployment is a single-analyst demonstration and
  must not be exposed publicly as-is.
* The application reads external STAC/OSM/ESA sources; it does not write data back to
  those providers.
* Destructive demo reset is opt-in and protects AOIs, observations, models and
  non-demonstration parcels.

## Deliberate non-goals

Automated enforcement · ownership determination · legal encroachment adjudication ·
planning-permission adjudication · live streaming · mobile app · multi-tenant auth ·
3D or dense temporal-cube rendering · retraining during analysis.

These boundaries keep product claims inside what the data can support.
