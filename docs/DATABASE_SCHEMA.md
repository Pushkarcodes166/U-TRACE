# Database Schema

PostgreSQL 16 + PostGIS 3.4. Schema `property_monitor`. 25 tables.

**Every geometry column is `MultiPolygon, 4326`.** Storage is WGS84 because that is
what web mapping expects; all measurement happens after `ST_Transform(geom, 32643)`.
A `Polygon` is coerced to `MultiPolygon` on write — this was a real source of errors
in an earlier build and is now enforced by the column type itself.

## Entity relationships (abridged)

```
data_sources ──┐
               ├─▶ satellite_observations ──▶ landuse_predictions ──▶ builtup_regions
aoi_regions ───┘              │                                            │
                              └──────────────▶ change_regions ◀───────────┘
                                                     │
parcel_sources ──▶ land_parcels ─┬─▶ parcel_identifiers                 │
                      │          ├─▶ parcel_geometry_versions          │
                      │          └─▶ occupation_observations           │
                      │                                                │
                      └──────────▶ discrepancy_results ◀───────────────┘
                                        │        │
                                        │        └─▶ region_history / region_lineage
                                        ▼
                                     evidence ──▶ verification_history
                                        │
                                     investigation_records
                                        │
model_versions ──▶ landuse_predictions   generated_reports
```

---

## Reference and catalogue

### `data_sources` (11 rows)
Catalogue of every external dataset the system knows about.

| Column | Type | Notes |
|---|---|---|
| `source_key` | text UNIQUE | e.g. `sentinel2_l2a` |
| `display_name`, `provider`, `source_url` | text | |
| `license` | text | ODbL, CC-BY-4.0, Copernicus open |
| `resolution_m` | numeric | nominal ground sample distance |
| `reference_year` | int | |
| `is_verified_truth` | boolean | **false for every model-derived source** |
| `limitations` | text | shown verbatim on the Data Sources page |
| `retrieved_at` | timestamptz | |

`is_verified_truth = false` is the machine-readable form of the project's central
honesty rule; the UI reads this flag rather than a hardcoded list.

### `parcel_sources` (4 rows)
One row per parcel dataset, carrying its **data class**.

| Column | Type | Notes |
|---|---|---|
| `source_key` | text UNIQUE | `demo_parcels`, `authoritative_mumbai_cadastral`, `cadastral_test_nanded`, `osm_building_reference` |
| `authority` | text | who would own the data |
| `district`, `taluka`, `village` | text | |
| `data_class` | text | `demonstration` / `authoritative_cadastral` / `geometry_test` / `open_reference` |
| `license`, `source_date` | | |
| `record_count`, `geometry_count` | int | |
| `notes` | text | includes the explicit statement that authoritative Mumbai cadastral data is unavailable |

### `aoi_regions` (2 rows)
| Column | Type | Notes |
|---|---|---|
| `name`, `description` | text | |
| `aoi_type` | text | `district` / `user_polygon` |
| `boundary_kind` | text | `provisional` (geoBoundaries) / `user_drawn` |
| `source_key` | text | |
| `parent_id` | int → `aoi_regions.id` | study AOI → focus AOI |
| `properties` | jsonb | acquisition notes, provenance |
| `geom` | geometry(MultiPolygon,4326) | |

`boundary_kind = 'provisional'` is displayed in the UI so a geoBoundaries district
polygon is never mistaken for a legal municipal boundary.

### `model_versions` (2 rows)
| Column | Type | Notes |
|---|---|---|
| `version_tag` | text UNIQUE | `v2.0.0-weaklabel`, `v1.0.0-weaklabel` |
| `algorithm` | text | `random_forest` |
| `artifact_path` | text | path to `model.joblib` |
| `feature_schema` | jsonb | ordered feature names |
| `class_mapping` | jsonb | class id → name |
| `training_dataset`, `training_rows` | | |
| `is_proxy_label` | boolean | **true** — metrics are vs weak labels |
| `metrics` | jsonb | full evaluation incl. per-class and split strategy |
| `is_active` | boolean | exactly one true |

---

## Imagery

### `satellite_observations` (2 rows)
| Column | Type | Notes |
|---|---|---|
| `aoi_id` | int → `aoi_regions` | |
| `source_key` | text | `sentinel2_l2a` |
| `platform`, `item_id` | text | STAC item id, e.g. `S2C_42QZG_20250210_0_L2A` |
| `acquired_at` | timestamptz | |
| `observation_date` | date | the date used for temporal ordering |
| `cloud_cover_pct` | numeric | scene-level, from STAC |
| `bands_available` | jsonb | hrefs per band |
| `ingest_mode` | text | `stac_cog` / `cache` |
| `status` | text | `cached` / `failed` / `pending` |
| `pixel_size_m` | numeric | **re-derived from the read transform, not assumed** |
| `scene_path` | text | path to the `.npz` cache |
| `footprint` | geometry(MultiPolygon,4326) | |
| `metadata` | jsonb | bbox, transform, shape, valid fraction |
| `error_detail` | text | populated on failure |

### `landuse_predictions` (8 rows)
| Column | Type | Notes |
|---|---|---|
| `observation_id`, `model_version_id`, `aoi_id` | int | |
| `feature_set` | jsonb | features actually used |
| `raster_path`, `probability_path` | text | class grid + confidence grid |
| `raster_crs`, `raster_width`, `raster_height` | | |
| `pixel_size_m` | numeric | true output pixel size |
| `class_pixel_counts`, `class_area_ha` | jsonb | keyed by class id |
| `mean_confidence` | numeric | |
| `status`, `error_detail` | text | |

### `builtup_regions` (3,931 rows)
Vectorised apparent built-up polygons.

| Column | Type | Notes |
|---|---|---|
| `prediction_id`, `observation_id`, `aoi_id` | int | |
| `geom` | geometry(MultiPolygon,4326) | **apparent** built-up, not a surveyed footprint |
| `area_sqm` | numeric | metric CRS area |
| `mean_confidence` | numeric | |
| `class_id`, `label` | int, text | |

---

## Change

### `change_regions` (366 rows)
| Column | Type | Notes |
|---|---|---|
| `aoi_id`, `earlier_observation_id`, `later_observation_id` | int | |
| `change_type` | text CHECK | `newly_detected_builtup`, `expanded_builtup`, `removed_builtup`, `persistent_builtup`, `uncertain_change` |
| `geom` | geometry(MultiPolygon,4326) | |
| `area_sqm` | numeric | |
| `confidence` | numeric | 0–1 |
| `confidence_factors` | jsonb | the four weighted terms + the significance gate |
| `persistence_score` | numeric | |
| `min_area_sqm` | numeric | MMU applied |
| `status` | text | `candidate` → review states |

`confidence_factors` example:

```json
{"classifier_confidence": 0.798, "persistence_overlap": 0.5,
 "valid_pixel_fraction": 0.64, "area_factor": 1.0, "area_sqm": 7699.3,
 "significance_gate": {"min_mean_confidence": 0.62, "min_area_sqm": 1000.0,
                       "pixels_confident_on_both_dates": 0.6}}
```

Verbatim from `change_regions.id = 2190` in the running database. Each factor is
recomputable by a reviewer: `classifier_confidence` is the mean max-class probability
over the polygon's own pixels, `valid_pixel_fraction` is the cloud-free share,
`persistence_overlap` is the neutral 0.5 prior when no intermediate date is available.

### `region_history` (append-only)
`change_region_id`, `event_type` (`detected`, `status_change`, `verified`, …),
`detail` jsonb, `actor`, `created_at`.

### `region_lineage`
`parent_region_id`, `child_region_id`, `relation` (`split` / `merge` / `expansion`),
`overlap_ratio`. Present and indexed; see `UTRACE_ALGORITHM.md` §11 — the matcher that
would populate it is not implemented.

---

## Parcels

### `land_parcels` (48 rows, all demonstration)
| Column | Type | Notes |
|---|---|---|
| `parcel_source_id` | int → `parcel_sources` | decides the data class |
| `external_id` | text | `DEMO-0036` |
| `district`, `taluka`, `village`, `locality` | text | |
| `parcel_category` | text | `residential` / `industrial` / … |
| `area_sqm` | numeric | computed in the metric CRS on import |
| `geometry_quality` | text | `valid` / `repaired` / `sliver` / `invalid` |
| `is_demonstration` | boolean | redundant with the source's `data_class` **by design** — a single query can filter without a join |
| `verification_status` | text | `pending_review` / `potential_discrepancy` / `verified_overlap` / `no_detected_overlap` / `insufficient_data` / `rejected` |
| `source_date`, `imported_at` | | |
| `geom` | geometry(MultiPolygon,4326) | |
| `properties` | jsonb | original row, importer notes |

### `parcel_identifiers`
`parcel_id` (FK, ON DELETE CASCADE), `id_type` (`survey_no` / `cts_no` / `city_survey_no` /
`plot_no` / `gat_no` / `external_id`), `id_value`, `is_primary`, `source_field`.
Indexed for case-insensitive lookup — this is what makes "search by survey number" work.

### `parcel_geometry_versions`
`parcel_id` (FK), `version_no`, `geom`, `change_type`, `repair_note`. Every geometry
revision is retained; nothing is overwritten in place.

### `parcel_import_jobs` (resumable)
`job_ref`, `source_key`, `file_name`, `file_format`, `data_class`, `status`,
`total/processed/inserted/updated/duplicate/invalid/repaired_records`, `source_crs`,
`resumable_state` jsonb, `error_log` jsonb.
Counters are persisted as the import proceeds, so an interrupted import resumes from
`resumable_state` rather than restarting.

### `occupation_observations`
Per-parcel, per-date land-cover percentages (`builtup_pct`, `vegetation_pct`,
`water_pct`, `bare_pct`) plus a `detail` jsonb. This is the parcel-level time series.

### `planning_zones` (empty)
`zone_code`, `zone_name`, `zone_type`, `source_key`, `designations` jsonb, `geom`.
Deliberately empty — no georeferenced DP2034 layer was obtainable. No planning-conflict
claim is made.

---

## Overlap, evidence and review

### `discrepancy_results` (29 rows)
| Column | Type | Notes |
|---|---|---|
| `parcel_id`, `aoi_id`, `change_region_id`, `builtup_region_id` | | |
| `analysis_type` | text | `parcel_change_overlap` |
| `metric_crs` | text | **`EPSG:32643` recorded with every row** |
| `tolerance_m` | numeric | 2.0 |
| `parcel_area_sqm`, `overlap_area_sqm`, `beyond_tolerance_sqm` | numeric | |
| `affected_pct` | numeric | `100 × overlap / parcel_area` |
| `method` | text | `PostGIS ST_Intersection + ST_Area (metric CRS)` |
| `provenance` | jsonb | observations, dates, tolerance, CRS, model version |
| `status` | text | see review states |
| `created_at` | | |

`provenance` makes a result defensible: it records which two scenes, which model
version, which CRS and which tolerance produced the number.

### `evidence` (2,548 rows)
`evidence_type`, `title`, `description`, `parcel_id`, `change_region_id`,
`discrepancy_id`, `observation_id`, `source_key`, `quality_weight` (0–1),
`payload` jsonb, `geom`, `created_by`.

`quality_weight` is what evidence fusion reads: a field observation outranks a
classifier probability.

### `verification_history` (append-only)
`entity_type` (`discrepancy` / `parcel` / `change_region`), `entity_id`,
`previous_status`, `new_status`, `decision`, `reviewer`, `notes`, `decided_at`.
Rows are never updated or deleted. `previous_status → new_status` is the audit trail.

### `investigation_records`
`case_ref`, `parcel_id`, `discrepancy_id`, `title`, `priority`, `status`,
`assigned_to`, `created_at`, `updated_at`.

### `generated_reports`
`report_ref` (`RPT-PARCEL-36-20261212152934`), `report_type`, `parcel_id`, `aoi_id`,
`file_format`, `file_path`, `file_size`, `content_summary` jsonb, `generated_by`.

---

## Operations

### `analysis_jobs` (append-only)
`job_ref`, `job_type`, `status`, `progress_pct` (CHECK 0–100), `stage`, `params`,
`result`, `error_detail`, timestamps.
`stage` is a human sentence written by the worker, which is why the progress bar
reports something meaningful rather than an opaque percentage.

### `roles`, `users`
`roles`: `role_key`, `label`, `permissions` jsonb. `users`: `username`, `display_name`,
`role_id`, `is_active`. **No passwords or personal data are stored** — authentication is
out of scope by design, and every write records the responsible `actor` string instead.

### `audit_log`
`actor`, `action`, `entity`, `entity_id`, `detail` jsonb, `created_at`.

---

## Constraints, indexes and safety properties

| Property | Enforcement |
|---|---|
| Geometry type | column type `geometry(MultiPolygon,4326)` |
| Change type vocabulary | CHECK constraint |
| Job progress range | CHECK `0 ≤ progress_pct ≤ 100` |
| Parcel identity per source | UNIQUE (`parcel_source_id`, `external_id`) |
| Child rows on parcel delete | `ON DELETE CASCADE` on identifiers and geometry versions |
| Spatial query speed | GIST index on every geometry column |
| Identifier search | index on `lower(id_value)` |
| Migration re-run | all migrations are idempotent (`IF NOT EXISTS`, `ON CONFLICT DO NOTHING`) — asserted by `tests/test_database.py::test_migrations_are_idempotent` |

Measurement rule, enforced in code and tested against the database:
`ST_Area(geom)` in 4326 returns **square degrees** and is never used. Every area comes
from `ST_Area(ST_Transform(geom, 32643))`.
