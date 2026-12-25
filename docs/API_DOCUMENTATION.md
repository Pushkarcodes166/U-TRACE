# API Documentation

Base URL `http://localhost:8000`. Interactive OpenAPI docs at `/docs`, schema at
`/openapi.json`.

Conventions:

* All responses are JSON except report downloads (`application/pdf`,
  `text/csv`) and cached raster reads.
* Errors are `{"detail": "..."}` with a meaningful status code. `409` means
  "prerequisite missing"; `404` means "no such record"; `410` means "record exists but
  its file is gone"; `400` means "your input was wrong".
* Areas are square metres in the metric CRS unless the field name says `_ha`.
* Long operations are asynchronous and return `{"job_id": …}`.

---

## Basemap tiles

Tiles are proxied so the map works inside sandboxed previews and behind network
policies. Same `{z}/{x}/{y}` scheme as any tile server, so Leaflet needs no special
handling.

### `GET /api/tiles/{provider}/{z}/{x}/{y}.png`
`provider` ∈ `osm` · `osm_hot` · `esri_imagery`. Responds with an image and
`X-Tile-Cache: hit|miss`. Cached on disk for 7 days.

| Status | Meaning |
|---|---|
| 200 | tile bytes |
| 400 | zoom outside 0–19 |
| 404 | unknown provider (lists the available ones) |
| 429 | per-client rate limit (60 tiles / 10 s) |
| 502 | upstream tile host unreachable — the UI then shows a "basemap tiles unavailable" notice |

### `GET /api/tiles/info`
Provider list, attribution strings, cache size, and the frontend URL template.

---

## Health and system

### `GET /health`
```json
{"status": "ok", "service": "U-TRACE", "version": "1.0.0",
 "database": {"connected": true, "database": "bmc_encroachment",
              "schema": "property_monitor", "postgis_version": "3.4.3",
              "table_count": 25},
 "model_artifacts": 3, "offline_mode": false}
```

### `GET /api/system/status`
Runtime configuration actually in force: metric CRS, default tolerance, MMU, STAC
endpoint, offline flag, cached scene count, active model, live row counts.

### `GET /api/dashboard/metrics`
```json
{"metrics": {"total_aois": 2, "study_area_ha": 9877.9, "parcels_loaded": 48,
             "demonstration_parcels": 48, "satellite_observations": 4,
             "observations_with_pixels": 4, "landcover_predictions": 10,
             "builtup_regions": 4714, "candidate_change_regions": 389,
             "candidate_builtup_change_ha": 9.58, "candidate_discrepancies": 2,
             "pending_verification": 2, "verified_overlaps": 1, "rejected": 0,
             "evidence_records": 408, "reports_generated": 41,
             "open_investigations": 0, "total_overlap_sqm": 9974.77},
 "model": {"version_tag": "v3.0.0-city", "algorithm": "gradient_boosting",
           "spatial_macro_f1": 0.7355, "spatial_accuracy": 0.8148,
           "is_proxy_label": true},
 "latest_job": {"job_type": "aoi_analysis", "status": "completed",
                "progress_pct": 100, "stage": "AOI analysis complete"},
 "observation_period": {"earliest": "2025-01-01", "latest": "2026-12-12"},
 "data_mode": "demonstration"}
```

These counts are a point-in-time snapshot of the local demonstration database and
change as observations, reviews or reports are added.

### `GET /api/dashboard/landcover-mix` · `GET /api/dashboard/change-trend`
Chart series: class distribution in hectares and share, change categories with counts
and areas.

### `GET /api/dashboard/activity`
Recent jobs, verifications and reports.

---

## Areas of interest

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/aoi` | list AOIs with observation counts |
| `POST` | `/api/aoi` | create from GeoJSON |
| `GET` | `/api/aoi/{id}` | detail incl. area in hectares |
| `GET` | `/api/aoi/{id}/buildings?offset=0&limit=1000` | selected-AOI public SAC footprint records and cross-check statuses |
| `DELETE` | `/api/aoi/{id}` | delete (409 if observations reference it) |

### AOI building lookup

The building endpoint takes the AOI geometry from PostGIS (never from the request),
queries public MCGM SAC Buildings polygons with spatial relation `intersects`, and
returns an explicitly paginated page. `limit` is 1–1000. Only allow-listed public
building fields are returned; applicant, taxpayer, account-holder, permit and editor
fields are excluded.

Each feature has an `id_crosscheck_status`: `matched_geometry` means the exact
`SAC_NUMBER` and topological footprint also occur in the public BUID/IPVS layer;
`id_match_geometry_mismatch` means the identifier occurs there but its footprint
isn't equal; `not_found` means the complete secondary query returned no such ID;
`unavailable` / `not_checked_format` means no conclusion is available; and
`no_source_id` means the primary record has a blank SAC value. The page-level
`id_crosscheck` object summarizes checked, matched, not-found, partial and unavailable
records/IDs for the returned page (not the full AOI if there are further pages). This
is public-layer consistency—not independent ground truth.

The separate top-level `portal_verification` object (counts scoped to this returned
page) and per-feature `portal_verification_status` are deliberately explicit: the
current response reports `state: "not_configured"`, `records_verified: 0`, and
`not_performed` for ID-bearing features. No public GIS value should be presented as a
MyBMC citizen-portal verified ID. See [DATA_SOURCES.md](DATA_SOURCES.md) for source
provenance and limitations.

```http
GET /api/aoi/31/buildings?offset=0&limit=1000
```

```json
{
  "aoi_id": 31,
  "total_records": 502,
  "records_with_sac_id": 388,
  "records_without_sac_id": 114,
  "returned": 502,
  "has_more": false,
  "id_crosscheck": {
    "state": "complete",
    "records_matched_geometry": 388,
    "distinct_ids_matched_geometry": 330,
    "portal_lookup_performed": false
  },
  "portal_verification": {
    "state": "not_configured",
    "records_verified": 0,
    "records_not_performed": 388
  },
  "buildings": [
    {
      "id": 28819,
      "id_crosscheck_status": "matched_geometry",
      "portal_verification_status": "not_performed",
      "properties": {"SAC_NUMBER": "EX1701330180000"}
    }
  ]
}
```

```http
POST /api/aoi
{"name": "Parel pilot", "aoi_type": "user_polygon", "boundary_kind": "user_drawn",
 "geometry": {"type": "Polygon", "coordinates": [[[72.83,19.00],[72.86,19.00],
                                                   [72.86,19.02],[72.83,19.02],
                                                   [72.83,19.00]]]}}
```

Invalid or empty geometry → `400 {"detail": "geometry is empty; supply a Polygon or
MultiPolygon ring"}`, not a 500.

### One-click AOI intelligence

```http
POST /api/aoi/2/analysis/run
Content-Type: application/json

{"lookback_days": 365, "max_cloud_pct": 35,
 "confidence_threshold": 0.60, "min_candidate_area_sqm": 500}
```

Returns a background `job_id`; poll `GET /api/satellite/jobs/{job_id}` for server-side
progress and the final result. The job searches for the latest suitable Sentinel-2 L2A
scene(s), classifies the latest scene with the active model, reads only the ESA
WorldCover 2021 COG tile(s) intersecting the AOI, and compares the two sources. If a
prior Sentinel-2 scene at least 30 days earlier is available, the screen is restricted
to recent built-up transitions as well as the WorldCover non-built-up reference.

```http
GET /api/aoi/2/analysis/latest
```

Returns the newest job/result for that AOI, or `{"analysis": null}` before the first
run. The result includes `current_landcover.classes` (five model classes with area,
share and mean classifier score), `reference_landcover.classes` (ESA's separate tree,
water, vegetation and other classes), source dates, coverage, model version, candidate
GeoJSON regions and an `encroachment_screen` summary.

`encroachment_screen.area_sqm` and `share_of_aoi_pct` are **possible conversion
candidate-pixel totals only**: current Built-up predictions over ESA 2021 non-built-up
labels and, when a temporal pair is available, pixels also classed as newly Built-up
since the earlier Sentinel scene. `candidate_pixel_count` is the analysis-grid cell
count; `confidence_pct` is the uncalibrated mean max-class score on those candidate
pixels, using the lower of the two scene scores when a temporal pair exists. These are
not verified accuracy or the probability of an encroachment.

The minimum mapping unit does not erase smaller candidate signals. `candidate_region_count`
and `candidate_features` retain raw connected candidate patches, including patches
below `minimum_mapping_unit_sqm`; each feature says whether it meets the mapping unit.
`mapped_area_sqm` and `mapped_region_count` separately report only regions meeting that
threshold, while `below_minimum_mapping_unit_area_sqm` and
`below_minimum_mapping_unit_region_count` report smaller pixel-level patches. The map
may show the largest 400 candidate geometries, with below-threshold patches styled as
preliminary. This distinction prevents a non-empty raster candidate mask from appearing
as a false zero merely because every individual patch is smaller than 500 m².

A completed assessed screen with candidate-pixel area/count `0` is a valid zero-candidate
result; show it as “no candidates detected.” `area_sqm: null` or
`status: "not_assessable"` means required inputs were unavailable and must not be
presented as zero. A legacy saved payload that lacks `candidate_pixel_area_sqm` does
not preserve the full pixel screen: earlier versions filtered each patch at the MMU
before summing. Its positive total may be only mapped-size area, and a reported zero may
be false. Mark its raw pixel area as unavailable, treat a zero as unverifiable, and rerun
that same AOI before presenting current totals. No legal result can be produced without authoritative
public-land/cadastral/right-of-way geometry and human field verification. WorldCover is
static 2021 and has no separate road class; road/rail area comes from the U-TRACE model,
while OSM centerline length is a distinct reference-only metric.

The client displays a result only when `result.aoi.id` matches the currently selected
AOI. The GIS map reads that AOI's own `/api/aoi/{id}/analysis/latest` result, not another
AOI's stored screen or the separate legacy change-detection list.

---

## Satellite imagery

### `GET /api/satellite/search`
Query params: `aoi_id` (required), `start_date`, `end_date`, `max_cloud_pct`.

```json
{"available_scenes": 25,
 "scenes": [{"item_id": "S2A_42QZG_20250101_0_L2A", "acquired_at": "2025-01-01T05:42:11Z",
             "cloud_cover": 0.0, "platform": "sentinel-2a", "contains_aoi_center": true}],
 "recommended_pair": [ … two scenes … ]}
```

### `POST /api/satellite/acquire`
```json
{"aoi_id": 2, "start_date": "2025-01-01", "end_date": "2025-06-30",
 "n_periods": 2, "max_cloud_pct": 25}
```
→ `{"job_id": 41}`. Progress via `GET /api/satellite/jobs/{job_id}`:
`status`, `progress_pct`, `stage` ("reading scene 2/2"), `result`.

### `GET /api/satellite/observations?aoi_id=2`
Stored observations with `status`, `pixel_size_m`, `observation_date`, `item_id`.

### `GET /api/satellite/jobs` · `GET /api/satellite/jobs/{id}`
Job history and single-job state; `error_detail` carries the failure reason.

---

## Land cover

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/landcover/classify` | `{"observation_id": 1}` → job |
| `GET` | `/api/landcover/summary?aoi_id=2` | per-observation class distribution |
| `GET` | `/api/landcover/results?aoi_id=2` | prediction rows with pixel size and confidence |

Class summary element:
```json
{"class_id": 1, "name": "Built-up", "area_ha": 328.6, "share_pct": 29.6,
 "pixel_count": 31921, "mean_confidence": 0.756}
```

This build does **not** expose a standalone `GET /api/landcover/builtup` route; it is not
registered in the live OpenAPI schema. `/api/landcover/results` returns prediction
summaries, not built-up polygon geometries. AOI-specific possible-conversion geometries
are instead returned in `/api/aoi/{id}/analysis/latest` under
`encroachment_screen.candidate_features`.

---

## Change detection

### `POST /api/change-detection/run`
```json
{"aoi_id": 2, "earlier_observation_id": 1, "later_observation_id": 2,
 "min_area_sqm": 500, "tolerance_m": 2.0}
```
→ job. Result:
```json
{"temporal_separation_days": 40, "min_mapping_unit_sqm": 500, "tolerance_m": 2.0,
 "change_summary": {"newly_detected_builtup": {"count": 5, "area_ha": 1.17,
                                               "mean_confidence": 0.713}, …},
 "regions_written": 366}
```

### `GET /api/change-detection/results?aoi_id=2&change_type=…`
GeoJSON FeatureCollection; each feature carries `area_sqm`, `confidence`,
`confidence_factors`, `status`, the two observation dates.

### `GET /api/change-detection/{region_id}`
Single region with full factor breakdown and `region_history`.

---

## Parcels

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/parcels?page=1&page_size=25&village=…&data_class=…` | paged list |
| `GET` | `/api/parcels/search?q=D036/1` | identifier search (survey, CTS, plot, external id) |
| `GET` | `/api/parcels/{id}` | detail: geometry, area, quality, identifiers |
| `GET` | `/api/parcels/sources` | parcel datasets with `data_class` and counts |
| `POST` | `/api/parcels/import` | GeoJSON / CSV / demo-grid import → job |
| `GET` | `/api/parcels/import/jobs` | import history with per-stage counters |

```http
POST /api/parcels/import
{"source_key": "demo_parcels", "data_class": "demonstration",
 "generate_demo": true, "rows": 6, "cols": 8}
```

Import response counters: `total`, `processed`, `inserted`, `updated`, `duplicate`,
`invalid`, `repaired`. A resumed import continues from `resumable_state`.

---

## Encroachment analysis

### `POST /api/encroachment/analyze`
Asynchronous overlap analysis for a list of parcels → job.

### `POST /api/encroachment/analyze-sync`
Synchronous, for a single parcel. Idempotent: previous overlap rows for that parcel
are removed inside the same transaction, so repeat calls do not duplicate results.

```json
{"parcel_id": 36, "tolerance_m": 2.0}
```

```json
{"parcel_id": 36, "parcel_external_id": "DEMO-0036", "is_demonstration": true,
 "metric_crs": "EPSG:32643", "tolerance_m": 2.0,
 "intersecting_regions": 3, "total_overlap_sqm": 8078.43,
 "parcel_status": "potential_discrepancy",
 "results": [{"discrepancy_id": 361, "change_region_id": 2190,
              "change_type": "expanded_builtup", "confidence": 0.712,
              "overlap_area_sqm": 4355.71,
              "overlap_with_tolerance_sqm": 5780.24,
              "beyond_tolerance_sqm": 1424.53,
              "affected_pct": 4.09, "distance_m": 0.0,
              "parcel_area_sqm": 106414.96,
              "status": "potential_discrepancy",
              "metric_crs": "EPSG:32643", "tolerance_m": 2.0,
              "overlap_geojson": {…}}],
 "limitations": ["An overlap is a spatial candidate, not proof of illegal occupation.",
                 "Sentinel-2 at 10 m cannot resolve individual buildings.",
                 "Demonstration parcels are synthetic geometry, not legal boundaries."]}
```

Two details worth noticing:

* `overlap_area_sqm` is the raw geometric intersection. `overlap_with_tolerance_sqm`
  is the intersection with the change region buffered by the tolerance, and
  `beyond_tolerance_sqm` is the difference — how much of the apparent overlap lies
  inside the positional-error allowance. `beyond_tolerance_sqm` is the number a reviewer
  should actually weigh (here 1,424.53 m² of 4,355.71 m²).
* `limitations` travels with the payload. A client cannot display these figures without
  also receiving the caveats that qualify them.

### `GET /api/encroachment/results?aoi_id=…&status=…`
Candidate register, paginated, with parcel and region context.

### `GET /api/encroachment/{discrepancy_id}`
Single result with `provenance`, `confidence_factors`, attached evidence and
verification history.

`409` when no change regions exist: `"No candidate change regions exist yet — run
change detection first."`

---

## Evidence and verification

### `POST /api/evidence`
```json
{"evidence_type": "reviewer_note", "title": "…", "description": "…",
 "parcel_id": 36, "discrepancy_id": 281, "change_region_id": 2190,
 "source_key": "sentinel2_l2a", "quality_weight": 0.7, "created_by": "demo.analyst"}
```

### `GET /api/evidence?parcel_id=36` · `GET /api/evidence/{id}`

### `POST /api/verification`
```json
{"entity_type": "discrepancy", "entity_id": 281, "decision": "verified_overlap",
 "reviewer": "demo.reviewer", "notes": "…"}
```
```json
{"previous_status": "potential_discrepancy", "new_status": "verified_overlap",
 "reviewer": "demo.reviewer", "decided_at": "2026-12-12T15:29:34+00:00"}
```

Valid decisions: `verified_overlap`, `no_overlap`, `insufficient_evidence`,
`rejected`, `request_investigation`. Every call appends to `verification_history`;
nothing is overwritten.

### `GET /api/review-queue`
`{"discrepancies_awaiting_review": [...], "change_regions_awaiting_review": [...]}`
Sorted by overlap area descending.

### `GET /api/verification/history?entity_type=discrepancy&entity_id=281`

---

## Reports

### `POST /api/reports/generate`
```json
{"report_type": "parcel", "parcel_id": 36, "file_format": "pdf",
 "generated_by": "demo.analyst"}
```
`report_type` ∈ `parcel` | `aoi` | `system`. `file_format` ∈ `pdf` | `csv`.

```json
{"id": 13, "report_ref": "RPT-PARCEL-36-20261212152934", "file_format": "pdf",
 "file_size": 6753, "download_url": "/api/reports/13/download",
 "summary": {"sections": 8}}
```

### `GET /api/reports/{report_id}/download`
Returns the file with `Content-Disposition`. `410` if the record exists but the file
was removed from disk.

### `GET /api/reports` · `GET /api/reports/{report_id}`
Register with size, type, generator, timestamp and content summary. Report ids are
integers; the human-readable `report_ref` is carried inside each record.

---

## Models

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/models` | registry: all versions, which is active |
| `GET` | `/api/models/active/performance` | per-class metrics, candidate comparison, feature importance, dataset quality, disclaimer |
| `GET` | `/api/models/{version_tag}` | one version with manifest and metrics |
| `POST` | `/api/models/retrain` | **202, refuses** — see below |

Training is a CLI operation (`scripts/train_model.py`). `POST /api/models/retrain`
exists so a caller that expects a training endpoint gets a clear answer rather than a
404; it returns:

```json
{"status": "manual_action_required",
 "message": "Model training runs out-of-process to keep the API responsive and reproducible. Run: python scripts/train_model.py <version_tag>",
 "documented_in": "ML_METHODOLOGY.md"}
```

No request can trigger an unauditable retrain.

---

## Data sources

### `GET /api/system/data-sources`
The catalogue with per-source status:
```json
{"sources": [{"source_key": "sentinel2_l2a", "is_verified_truth": false,
  "limitations": "Surface reflectance; requires cloud masking; 10 m limits small-feature detection.",
  "status": {"state": "connected", "detail": "4/4 observations with cached pixels"}}],
 "note": "is_verified_truth = FALSE means the layer is a model prediction, proxy label or reference vector — not surveyed ground truth."}
```
`state` is `connected`, `populated`, `partial`, `reference_only`, `empty`, `error` or
`unknown`. WorldCover and Dynamic World are both reported as `reference_only`; the
former is read on demand for AOI screening and the latter is catalogued but not queried.

---

## Error reference

| Code | Meaning | Example |
|---|---|---|
| 400 | invalid input | empty geometry, unknown class id |
| 404 | no such record | unknown parcel id |
| 409 | prerequisite missing | overlap analysis before change detection |
| 410 | artifact gone | report file deleted from disk |
| 422 | schema violation | pydantic validation, missing required field |
| 500 | unexpected failure | always includes the exception text, never a bare "error" |
