# U-TRACE — Cadastral Parcel Encroachment Features & Dataset Register

This document records the **Official Cadastral / City Survey Parcels (CTS / Survey / ULPIN)** encroachment-detection features implemented in U-TRACE, along with an exact register of the datasets currently used.

---

## 1. What Was Implemented

### A. Cadastral Identifier & Bulk Import Support (`backend/app/services/parcels.py`)
- Extended `import_parcels()` to extract **`ulpin`** and **`mouza`** alongside `survey_no`, `cts_no`, `plot_no`, and `village_code` into `property_monitor.parcel_identifiers`.
- Added idempotent deduplication on re-import so repeated imports of the same file do not duplicate rows in `parcel_identifiers`.
- Preserved `parcel_sources.data_class` separation (`authoritative_cadastral` vs. `demonstration`) and `parcel_category` (`government`, `municipal`, `railway`, `forest`, `collector_land`, `public_purpose`, `residential`, etc.).

### B. Real Boundary & Setback Encroachment (`EPSG:32643`)
- Extended `ANALYSIS_SQL` and `analyse_parcel()` in `backend/app/services/parcels.py` to compute parcel-boundary metrics in UTM 43N (`EPSG:32643`):
  - `overlap_area_sqm` — exact `ST_Area(ST_Intersection(parcel, change_region))`
  - `beyond_tolerance_sqm` — area added by the `tolerance_m` buffer (`ST_Buffer(..., tolerance_m)`)
  - `affected_pct` — percentage of parcel area affected
  - `distance_m` — minimum distance between parcel and change region
  - `boundary_distance_m` — `ST_Distance(ST_Boundary(parcel), change_region)` (`0.0` when straddling)
  - `boundary_crossing_length_m` — `ST_Length(ST_Intersection(ST_Boundary(parcel), change_region))`
  - `touches_boundary` — boolean (`ST_DWithin(ST_Boundary(parcel), change_region, tolerance_m)`)
- Recorded these parameters in `discrepancy_results.provenance` and surfaced them in `GET /api/encroachment/{discrepancy_id}` and the **Encroachment Analysis** detail panel (`frontend/src/pages/Encroachment.jsx`).

### C. Cross-Parcel Spillover Detection
- Added `detect_cross_parcel_spillovers()` in `backend/app/services/parcels.py` and `GET /api/encroachment/spillovers` in `backend/app/routers/encroachment.py`.
- Identifies any open `newly_detected_builtup`, `expanded_builtup`, or `uncertain_change` region that intersects **2 or more** distinct parcels in `EPSG:32643`.
- Reports straddled parcel IDs, per-parcel overlap area (`m²`), `affected_pct`, `boundary_crossing_length_m`, `involves_public_land`, and `triage_priority` (`high` when any straddled parcel is public land).
- Added the **Cross-parcel spillovers** table in `frontend/src/pages/Encroachment.jsx`.

### D. Public-Land vs. Private-Land Priority Triage
- Defined `PUBLIC_PARCEL_CATEGORIES = {"government", "municipal", "railway", "forest", "collector_land", "public_purpose"}` and `is_public_parcel_category()` in `backend/app/services/parcels.py`.
- When `analyse_parcel()` detects `newly_detected_builtup` or `expanded_builtup` on a public-land parcel (with status `potential_discrepancy` or `pending_review`), it automatically creates/updates a **`high`-priority** case (`PUB-{parcel_id}-{discrepancy_id}`) in `property_monitor.investigation_records`.
- Added batch triage endpoint `POST /api/encroachment/triage-public` in `backend/app/routers/encroachment.py`.
- Updated `GET /api/encroachment/results`, `GET /api/review-queue`, and `GET /api/investigations` (`backend/app/routers/evidence.py`) to expose `parcel_category`, `is_public_land`, and `triage_priority`, sorting high-priority public-land items first.
- Updated `frontend/src/pages/Encroachment.jsx` (with a **Triage public land** button and `public · high` badges) and `frontend/src/pages/Review.jsx` (with `public · high` queue badges and an **Investigations** table).

---

## 2. Datasets Used

| Layer / Table | Dataset Currently Loaded | Status & Notes |
|---|---|---|
| **Land Parcels (`land_parcels`)** | **U-TRACE Demonstration Parcel Grid** (`demo_parcels`, 48 synthetic parcels over Dadar/Parel AOI #2) | `data_class = 'demonstration'`, `is_demonstration = TRUE`. Geometry is synthetic; overlap/boundary math in `EPSG:32643` is real. |
| **Authoritative Cadastral (`authoritative_mumbai_cadastral`)** | Placeholder catalogue entry only (not bundled) | No authorised Mumbai City Survey / Mahabhulekh GIS extract was supplied. Automated tests (`tests/test_cadastral_features.py`) exercise this import path with temporary GeoJSON fixtures and clean up afterward. |
| **Satellite Imagery (`satellite_observations`)** | **Sentinel-2 L2A** via AWS Earth Search STAC (`S2A_42QZG_20250101_0_L2A`, `S2C_42QZG_20250210_0_L2A`) | Real 10 m surface reflectance scenes cached for AOI #2 (`1,107.59 ha`). |
| **Land-Cover Model (`model_versions`)** | `v3.0.0-city` (Gradient Boosting on `utrace_weaklabel_v3_city_dataset`, 6,197 samples) | Weak-label proxy dataset (`is_proxy_label = TRUE`); Built-up F1 `0.8549`, spatial macro-F1 `0.7355`. |
| **Change Candidates (`change_regions`)** | 389 change regions from AOI #2 (`2025-01-01` → `2025-02-10`) | Generated by `scripts/run_demo.py`. |

---

## 3. Importing an Official Bulk Cadastral Dataset

Once you obtain an official GeoJSON (or GeoPackage/Shapefile with `geopandas` installed) containing CTS/Survey/ULPIN parcel polygons and `parcel_category` attributes, import it into `authoritative_mumbai_cadastral` via `POST /api/parcels/import`:

```json
{
  "source_key": "authoritative_mumbai_cadastral",
  "data_class": "authoritative_cadastral",
  "file_path": "C:/path/to/mumbai_cadastral_parcels.geojson",
  "field_map": {
    "external_id": "CTS_ID",
    "district": "DISTRICT",
    "taluka": "TALUKA",
    "village": "VILLAGE",
    "parcel_category": "LAND_CLASS",
    "survey_no": "SURVEY_NO",
    "cts_no": "CTS_NO",
    "ulpin": "ULPIN",
    "mouza": "MOUZA"
  }
}
```

Then run:
- `POST /api/encroachment/triage-public` to automatically analyse all public-land parcels (`government`, `municipal`, `railway`, `forest`, `collector_land`, `public_purpose`) and open `high`-priority investigations.
- `GET /api/encroachment/spillovers` to inspect any change regions straddling two or more adjacent parcels.
