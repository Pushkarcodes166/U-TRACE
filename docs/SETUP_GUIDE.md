# Setup Guide

Verified on Linux with Python 3.13, Node 20, PostgreSQL 16 + PostGIS 3.4. For a
Windows PC, see the root-level [PC_SETUP.md](../PC_SETUP.md), which uses Docker Desktop
for PostGIS and PowerShell for migrations.

---

## 1. Prerequisites

| Requirement | Minimum | Check |
|---|---|---|
| Python | 3.11 | `python3 --version` |
| Node.js | 18 | `node --version` |
| PostgreSQL | 14 | `psql --version` |
| PostGIS | 3.0 | `psql -c "SELECT postgis_lib_version()"` |

No Google Earth Engine account, no map API key and no paid service is required.

If you do not have PostgreSQL with PostGIS, the bundled script can create a local
cluster using a conda-forge or system PostgreSQL install:

```bash
export PGBIN=/path/to/postgres/bin     # directory containing initdb/pg_ctl/psql
```

---

## 2. Database

```bash
cd backend
./scripts/setup_db.sh
```

The script:

1. initialises a cluster at `$PGDATA` (default `/tmp/utrace_pg`) if absent,
2. starts it on `127.0.0.1:5432` with trust auth,
3. creates the `bmc_encroachment` database if absent,
4. enables PostGIS,
5. applies `migrations/*.sql` in order,
6. prints the resulting table count (expect **25**).

Safety: it never drops a database, never truncates a table, and every migration is
idempotent — re-running is always safe. `pytest tests/test_database.py` proves this.

To use an existing server instead, create the database yourself and enable PostGIS:

```sql
CREATE DATABASE bmc_encroachment;
\c bmc_encroachment
CREATE EXTENSION IF NOT EXISTS postgis;
```
then set `DB_*` in `backend/.env` and apply the migrations manually.

### Migrations, in order

| File | Purpose |
|---|---|
| `001_core_schema.sql` | 25 tables, constraints, GIST indexes |
| `002_seed_reference.sql` | data sources, roles |
| `003_geom_type_fix.sql` | geometry columns to `MultiPolygon` |
| `004_seed_parcel_sources.sql` | 4 parcel datasets with data classes |
| `005_aoi_analysis_job.sql` | AOI analysis job tracking |
| `006_worldcover_reference_status.sql` | WorldCover source status metadata |
| `007_mybmc_building_sac_source.sql` | public SAC Buildings provenance and limitations |
| `008_mybmc_buid_ipvs_crosscheck_source.sql` | public BUID/IPVS cross-check provenance |

---

## 3. Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env      # adjust DB_* if your server differs
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Verify:

```bash
curl -s localhost:8000/health | python -m json.tool
```

Expect `"database": {"connected": true, ... "table_count": 25}`.

Open <http://localhost:8000/docs> for the interactive API.

### Configuration (`backend/.env`)

| Variable | Default | Meaning |
|---|---|---|
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD` | `127.0.0.1` / `5432` / `bmc_encroachment` / `postgres` / *(empty)* | database |
| `DB_SCHEMA` | `property_monitor` | schema name |
| `METRIC_CRS` | `EPSG:32643` | projected CRS for all area maths (UTM 43N) |
| `DEFAULT_TOLERANCE_M` | `2.0` | overlay tolerance in metres |
| `MIN_MAPPING_UNIT_SQM` | `500` | smallest reportable change region |
| `STAC_URL` | `https://earth-search.aws.element84.com/v1` | catalogue |
| `STAC_COLLECTION` | `sentinel-2-l2a` | collection id |
| `HTTP_TIMEOUT_S` / `HTTP_RETRIES` | `45` / `2` | network resilience |
| `OFFLINE_MODE` | `false` | `true` = cached scenes only |
| `CORS_ORIGINS` | `*` | tighten in production |

---

## 4. Initialise the study area and model

```bash
cd backend
python scripts/bootstrap_aoi.py
```

Creates the provisional district AOI (`boundary_kind = 'provisional'`) and the focus
AOI over Dadar/Parel with a 2-period observation window (11.08 km²). Requires network
on first run.

The trained model ships under `backend/artifacts/models/`. If it is missing:

```bash
python scripts/train_model.py v3.0.0-city --dataset v3
```

The active v3 artifact was trained on 6,197 weak-label samples across 30 land cells
(5,819 train / 378 spatial-holdout rows); its spatial macro-F1 is 0.7355. Metrics are
agreement with proxy labels, not field-verified accuracy.

---

## 5. Frontend

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173
```

Vite proxies `/api` and `/health` to `localhost:8000`, so the browser uses one origin.

Production build:

```bash
npm run build      # → dist/
npm run preview
```

Serve `dist/` behind any static server, with `/api` reverse-proxied to the backend.

---

## 6. First demonstration

```bash
cd backend
python scripts/run_demo.py       # ~2 min first run (downloads imagery)
python scripts/run_demo.py --offline   # ~40 s afterwards
```

Then open <http://localhost:5173>. See [DEMO_GUIDE.md](DEMO_GUIDE.md).

---

## 7. Tests

```bash
cd backend && python -m pytest -q                 # 81 passed
cd frontend && npm test -- --reporter=dot         # 43 passed
cd frontend && npm run build                      # passes; large-chunk warning
```

The backend tests need the database running and seeded; they create and clean up their
own AOIs and evidence rows.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `could not connect to server` | PostgreSQL not running | `pg_ctl -D $PGDATA start`, or run `setup_db.sh` |
| `type "geometry" does not exist` | PostGIS not enabled | `CREATE EXTENSION postgis;` in the database |
| `No module named app` | wrong working directory | run uvicorn/pytest from `backend/` |
| `No active model version` | no artifact | `python scripts/train_model.py v3.0.0-city --dataset v3` |
| Dashboard shows zeros | empty database | run `scripts/run_demo.py` |
| Acquisition fails with STAC error | catalogue down or blocked | retry, or `--offline` with cached pixels |
| `no scenes for the window` | cloud threshold too strict | widen dates or raise `max_cloud_pct` |
| Map is blank / grey | tile host blocked | basemaps fall back to OSM; check browser console |
| Frontend 404s on `/api` | backend down or wrong port | check the Vite proxy target |
| Report download 410 | file deleted from disk | regenerate the report |
| Areas look ~4 % too large | stale cache from an older transform | delete `backend/data/cache/` and re-acquire |

### Resetting safely

```bash
python scripts/reset_demo.py            # dry run
python scripts/reset_demo.py --apply    # clear demo outputs only
```

Never touches satellite observations, AOIs, model versions or non-demonstration
parcels — it asserts these guarantees before finishing.

---

## Deployment notes

* Bind the API to `0.0.0.0` behind a reverse proxy; terminate TLS there.
* Set `CORS_ORIGINS` to your real origin instead of `*`.
* Serve `dist/` as static files; proxy `/api` and `/health` to the backend.
* Put the database on persistent storage — `data/cache/` and `artifacts/` are also
  worth persisting, since re-acquiring imagery is the slowest step.
* There is **no authentication layer**; do not expose this deployment publicly as-is.
