# U-TRACE

**Urban Terrain, Remote-sensing and Encroachment Analysis & Change Evaluation System**

*AI-Powered Urban Land Monitoring and Spatial Encroachment Intelligence.*

U-TRACE is a working urban land-intelligence platform. It acquires the latest suitable
Sentinel-2 L2A scenes available from STAC, classifies land cover with the active model,
uses ESA WorldCover 2021 as a separate static reference, and reports possible
built-up conversion candidates for a selected or human-drawn AOI. Parcel overlap,
human verification and reporting remain separate workflow stages. It is an integrated
system — not a dashboard mock-up or a standalone detection script.

---

## What actually works right now

Everything listed here was executed end to end in this build. Nothing below is a stub.

| Capability | Status | Evidence |
|---|---|---|
| PostgreSQL 16 + PostGIS 3.4 database, 25 tables | working | `GET /health`, `tests/test_database.py` (12 tests) |
| Migration-based schema, idempotent re-apply | working | `test_migrations_are_idempotent` |
| Real Sentinel-2 L2A acquisition via STAC + COG windows | working | AOI #2 run completed on 2026-12-12; latest output grid 10.08 m, 99.98% valid coverage |
| Cloud/shadow masking from the SCL band | working | valid-pixel fraction recorded per prediction |
| Land-cover classification, 5 classes, saved model | working | **city-wide v3**: macro-F1 **0.7355**, accuracy 0.8148, κ 0.7340 |
| City-wide training set (whole Mumbai, real pixels) | working | 6,197 samples, 30 land cells, 5,819 train / 378 holdout |
| Human-drawn AOI (rectangle **and** polygon) | working | draw on the map → saved with metric area |
| AOI Intelligence: latest Sentinel-2 → ML classes → ESA baseline → candidate score | working | selected AOI ID is verified end-to-end; pixel-level candidates survive the 500 m² mapping threshold, with raw screen area and mapped-polygon area shown separately |
| ESA WorldCover 2021 tile reads | working | public AWS COG windows; tree/water/vegetation classes, no road class |
| Basemap tiles through our own origin | working | works in sandboxed preview (no external network) |
| Apparent built-up region vectorisation | working | dashboard currently reports 4,714 built-up regions |
| Temporal change detection, 5 change categories | working | dashboard currently reports 389 candidates / 9.58 ha |
| Cadastral parcel catalogue, resumable importer | working | 48 parcels, identifier search |
| Parcel × change-region overlap in PostGIS | working | current dashboard total 9,974.77 m² |
| Evidence register with quality weights | working | dashboard currently reports 408 records |
| Human verification with audit history | working | `potential_discrepancy → verified_overlap` |
| PDF parcel dossier + CSV registers | working | 41 reports present in the local demo database |
| AOI-scoped MCGM building footprints and public SAC values | working | Map overlays stay visible while the list is filtered; BUID/IPVS cross-check is separate from portal verification |
| React 18 frontend, 13 named routes, Leaflet GIS map | working | 46 frontend tests, production build passes with a large-chunk warning |
| Reproducible scripted demo, 18 steps | working | `scripts/run_demo.py` |

The Dadar/Parel result above is only one saved verification run—not the AOI default.
Both GIS Map and AOI Intelligence now start with **no AOI selected**; the user chooses or
draws one, and the run uses only that AOI ID and geometry.

### Honest limitations

These are real and are surfaced in the application, not hidden:

* **No authoritative Mumbai cadastral data.** No authorised Mumbai city-survey GIS
  extract could be obtained. Parcel analysis therefore runs on a clearly labelled
  **demonstration** parcel grid. Those geometries are synthetic; the areas and
  overlaps computed on them are genuine.
* **Model metrics are against weak-label proxy data.** Labels come from spectral
  indices plus OpenStreetMap road/rail buffers. They are not field-verified.
* **Railway is still the weakest class** (F1 0.34, up from 0.06 after city-wide
  training). A rail corridor is narrow and enclosed by built-up fabric, so at 10 m it is
  largely invisible. Built-up (**F1 0.855**) carries all change and encroachment
  analysis; Railway is displayed but never used to support a conclusion.
* **10 m imagery cannot resolve individual buildings.** Outputs are *apparent
  built-up regions*, never surveyed footprints.
* **No DP2034 planning/reservation layer.** The public material is PDF-only; it was
  not georeferenced, so no planning-conflict claim is made anywhere.
* **Google Earth Engine is not used.** The same Sentinel-2 L2A data is acquired
  through the open AWS Earth Search STAC catalogue, which needs no credentials.
* **ESA WorldCover is a 2021 baseline, not live imagery.** It supports a screening
  comparison only; it has no separate road class and is not a protected-land boundary.
* **The AOI “possible encroachment” score is not a legal probability.** It is the
  area-weighted mean uncalibrated classifier max-class score on candidate pixels (for a
  temporal pair, the lower score from the two dates is used per pixel). Without
  authoritative public-land / right-of-way / cadastral geometry, the system cannot
  determine whether an occupation is illegal.
* **A spatial overlap is a candidate, not a finding of illegal occupation.**

See [LIMITATIONS.md](docs/LIMITATIONS.md) for the complete register.

---

## The system

![U-TRACE map](docs/screenshots/map.png)

*GIS map — real Mumbai basemap, drawn AOI, and 389 change candidates. Tiles are served
through `/api/tiles` so the map renders even where external network is blocked.*

![U-TRACE dashboard](docs/screenshots/dashboard.png)

*Dashboard — every figure read from PostGIS at request time. The amber "Demonstration
parcel data in use" badge and the "metrics are against weak-label proxy data" note are
permanent, not dismissible.*

![Model performance](docs/screenshots/model-performance.png)

*Model performance — the Railway weakness (F1 0.339) is shown in red rather than hidden,
alongside the gap between training and spatial holdout.*

![Encroachment analysis](docs/screenshots/encroachment.png)

*Encroachment analysis — parcel × change-region overlaps with DEMO badges on every
synthetic parcel and an explicit "candidate, not a legal finding" caption.*

---

## Quick start

Two processes: the FastAPI backend and the Vite frontend. For a Windows PC setup with
Docker Desktop/PostGIS and PowerShell commands, follow [PC_SETUP.md](PC_SETUP.md).

```bash
# 1 ── database (creates the cluster if needed, then applies migrations)
cd backend
./scripts/setup_db.sh                 # or use your own PostgreSQL/PostGIS

# 2 ── python environment
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 3 ── backend (terminal 1)
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000

# 4 ── frontend (terminal 2)
cd ../frontend
npm install
npm run dev                           # http://localhost:5173
```

The frontend proxies `/api` to the backend, so the browser only ever talks to one
origin. No basemap API key is required.

### Run the demonstration

```bash
cd backend
python scripts/bootstrap_aoi.py       # provisional Mumbai AOI + focus window
python scripts/train_model.py v3.0.0-city --dataset v3  # only if no active model artifact exists
python scripts/run_demo.py            # the full 18-step workflow
```

First run downloads Sentinel-2 pixels (a few MB per scene) and caches them under
`backend/data/cache/`. Later runs are fast and work offline.

Interactive API documentation: <http://localhost:8000/docs>

---

## Architecture at a glance

```
 Sentinel-2 L2A  ──STAC──┐
 (AWS Earth Search,      │   ┌──────────────┐   ┌───────────────┐
  no credentials)        ├──▶│  acquisition │──▶│  .npz cache   │
                         │   └──────────────┘   └───────┬───────┘
 OSM roads/rail ─────────┘                              │
                                                        ▼
   ┌───────────────┐   features    ┌────────────────┐  ┌──────────────┐
   │ weak-label    │──────────────▶│ Gradient       │◀─│ composite +  │
   │ training set  │               │ Boosting model │  │ NDVI/NDWI/   │
   └───────────────┘               └──────┬─────────┘  │ NDBI + SCL   │
                                          │            └──────────────┘
                                          ▼
   ESA WorldCover 2021 ───────────▶ AOI conversion screen (non-legal candidate)
                                          │
                                          ▼
                              ┌───────────────────────┐
                              │ built-up vectoriser   │
                              └──────────┬────────────┘
                                         ▼
                              ┌───────────────────────┐
                              │ temporal comparison   │──▶ change_regions
                              └──────────┬────────────┘     (+ factors)
                                         ▼
   ┌────────────────┐            ┌───────────────────┐
   │ land_parcels   │───────────▶│ PostGIS overlay   │──▶ discrepancy_results
   │ (cadastral /   │            │ ST_Intersection   │     (+ provenance)
   │  demonstration)│            │ in EPSG:32643     │
   └────────────────┘            └─────────┬─────────┘
                                           ▼
                              ┌───────────────────────┐
                              │ evidence + review +   │──▶ verification_history
                              │ PDF/CSV reporting     │     generated_reports
                              └───────────────────────┘
```

Full detail: [PROJECT_ARCHITECTURE.md](docs/PROJECT_ARCHITECTURE.md).

---

## Documentation

| Document | Contents |
|---|---|
| [SETUP_GUIDE.md](docs/SETUP_GUIDE.md) | Installation, migrations, troubleshooting |
| [DEMO_GUIDE.md](docs/DEMO_GUIDE.md) | The 18-step demonstration, scripted and manual |
| [PROJECT_ARCHITECTURE.md](docs/PROJECT_ARCHITECTURE.md) | Components, data flow, design decisions |
| [DATABASE_SCHEMA.md](docs/DATABASE_SCHEMA.md) | Every table, column, constraint and index |
| [DATA_SOURCES.md](docs/DATA_SOURCES.md) | Sources, licences, acquisition methods, caveats |
| [**MODEL_CARD.md**](docs/MODEL_CARD.md) | **Which model, which dataset, which features — and why** |
| [ML_METHODOLOGY.md](docs/ML_METHODOLOGY.md) | Features, labelling, spatial splits, metrics |
| [UTRACE_ALGORITHM.md](docs/UTRACE_ALGORITHM.md) | The 14-stage algorithm and confidence model |
| [API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md) | Endpoint reference with examples |
| [TEST_REPORT.md](docs/TEST_REPORT.md) | Executed test results |
| [LIMITATIONS.md](docs/LIMITATIONS.md) | Complete limitation register |
| [IMPLEMENTATION_PROGRESS.md](docs/IMPLEMENTATION_PROGRESS.md) | What was built, in what order |

---

## Stack

**Backend** Python 3.13 · FastAPI · SQLAlchemy · Pydantic · GeoAlchemy2 · Shapely ·
PyProj · Rasterio · NumPy · SciPy · scikit-learn · ReportLab · httpx · pytest

**Database** PostgreSQL 16 · PostGIS 3.4 · GIST indexes · migration SQL

**Frontend** React 18 · Vite · React Router · Leaflet / React-Leaflet · Recharts ·
Tailwind CSS · Axios · Vitest

**Data** Sentinel-2 L2A (Copernicus, open) · OpenStreetMap (ODbL) ·
geoBoundaries (ODbL)

---

## Project status

Latest automated verification: **90 backend tests** and **46 frontend tests** pass;
the production build succeeds with a documented large-JavaScript-chunk warning. The
AOI-scoped building endpoint returns public SAC records plus per-feature BUID/IPVS
consistency statuses. On AOI 31, the live cross-check matched all 388 of 388
SAC-bearing primary features across 330 distinct IDs; none of those values was checked
in the MyBMC citizen portal. The AOI #2 workflow completed against the live STAC
catalogue and persisted its result; the scripted parcel demonstration is a separate
workflow and its archived transcript below uses the earlier v2 model.

Findings produced by this system are machine-derived candidates that require human
verification. They are not legal determinations of ownership, title or encroachment.
