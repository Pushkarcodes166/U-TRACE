# U-TRACE — GitHub Clone, Setup & Run Guide

Complete step-by-step instructions to clone/pull U-TRACE from GitHub (`https://github.com/Pushkarcodes166/U-TRACE.git`), place the optional database dump, set up PostgreSQL/PostGIS, and run both the backend and frontend.

---

## 1. Clone or Pull from GitHub

**First-time clone:**
```powershell
git clone https://github.com/Pushkarcodes166/U-TRACE.git
Set-Location U-TRACE
```
*(If your repo has a nested `utrace/` folder, `Set-Location utrace` after cloning so you are in the folder containing `backend/`, `frontend/`, and `compose.yaml`.)*

**Update an existing clone:**
```powershell
git pull origin main
```

---

## 2. Where to Place `bmc_encroachment.dump`

Place `bmc_encroachment.dump` inside:
```text
backend/data/dumps/bmc_encroachment.dump
```

> [!IMPORTANT]
> `bmc_encroachment.dump` is **~481 MB**, which exceeds GitHub's 100 MB single-file limit. Both `backend/data/dumps/` and `*.dump` are listed in `.gitignore` so it is **not** committed to Git. Share the dump separately (e.g., Google Drive / GitHub Release) and have teammates copy it into `backend/data/dumps/bmc_encroachment.dump`.

---

## 3. Prerequisites

Install on Windows:
- **Git**
- **Python 3.13+** (ensure `python` or `py` is in `PATH`)
- **Node.js 20 LTS+** (includes `npm`)
- **PostgreSQL 16+ with PostGIS 3.4+** (either **Docker Desktop** OR local **PostgreSQL + PostGIS** installed via EnterpriseDB/StackBuilder)

---

## 4. Database Setup (PostgreSQL + PostGIS)

Choose **either** Option A (Docker Desktop) **or** Option B (Local PostgreSQL).

### Option A — Using Docker Desktop (Recommended if Docker is installed)
From the project root:
```powershell
powershell -ExecutionPolicy Bypass -File .\backend\scripts\setup_docker_db.ps1
```
This starts `postgis/postgis:16-3.4` on port `5432` (password `utrace_local`) and applies all SQL migrations.

### Option B — Using Local PostgreSQL + PostGIS (No Docker)
1. **Initialize a local cluster (one-time):**
   ```powershell
   & "C:\Program Files\PostgreSQL\19\bin\initdb.exe" -D "C:\utrace_pgdata" -U postgres --auth=trust -E UTF8 --locale=C
   ```
   *(Adjust `19` if you installed PostgreSQL 16/17/18.)*

2. **Start PostgreSQL:**
   ```powershell
   & "C:\Program Files\PostgreSQL\19\bin\pg_ctl.exe" -D "C:\utrace_pgdata" -l "C:\utrace_pgdata\postgres.log" -o "-h 127.0.0.1 -p 5432" start
   ```

3. **Create the `bmc_encroachment` database, enable PostGIS, and apply migrations:**
   ```powershell
   $psql = "C:\Program Files\PostgreSQL\19\bin\psql.exe"
   & $psql -h 127.0.0.1 -p 5432 -U postgres -d postgres -c "CREATE DATABASE bmc_encroachment"
   & $psql -h 127.0.0.1 -p 5432 -U postgres -d bmc_encroachment -v ON_ERROR_STOP=1 -c "CREATE EXTENSION IF NOT EXISTS postgis"
   Get-ChildItem ".\backend\migrations\*.sql" | Sort-Object Name | ForEach-Object {
     & $psql -h 127.0.0.1 -p 5432 -U postgres -d bmc_encroachment -v ON_ERROR_STOP=1 -q -f $_.FullName
   }
   ```

### (Optional) Restore `bmc_encroachment.dump`
If you placed the dump at `backend/data/dumps/bmc_encroachment.dump`, restore only its `app` and `raw` schemas so it does not conflict with U-TRACE's `property_monitor` schema or `public.spatial_ref_sys`:
```powershell
& "C:\Program Files\PostgreSQL\19\bin\pg_restore.exe" `
  --no-owner --no-privileges --schema=app --schema=raw `
  -h 127.0.0.1 -p 5432 -U postgres -d bmc_encroachment `
  ".\backend\data\dumps\bmc_encroachment.dump"
```

---

## 5. Backend Setup & Run

1. **Create `backend/.env`:**
   ```powershell
   Copy-Item .\backend\.env.example .\backend\.env
   ```
   Open `backend/.env` and set `DB_PASSWORD=utrace_local` (if using Docker) or leave empty/set your local DB password.

2. **Create virtual environment and install packages:**
   ```powershell
   Set-Location .\backend
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --upgrade pip
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. **Seed starter Mumbai AOIs and register the ML model (one-time):**
   ```powershell
   .\.venv\Scripts\python.exe scripts\bootstrap_aoi.py
   .\.venv\Scripts\python.exe scripts\train_model.py v3.0.0-city --dataset v3
   ```

4. **Start the FastAPI backend (Terminal 1):**
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```
   - Health check: http://localhost:8000/health
   - Swagger API docs: http://localhost:8000/docs

---

## 6. Frontend Setup & Run (Terminal 2)

Open a **new** PowerShell terminal in the project root:
```powershell
Set-Location .\frontend
npm ci
npm run dev -- --host 0.0.0.0 --port 5173
```
Open **http://localhost:5173** in your browser.

---

## 7. Populate Demo Data & Run Tests (Optional)

With PostgreSQL and the Backend API running:

**Run the 18-step end-to-end demo (acquires Sentinel-2 scenes, classifies, detects change, loads 48 demo parcels, runs overlap & reports):**
```powershell
Set-Location .\backend
.\.venv\Scripts\python.exe scripts\run_demo.py
```
*(Use `--offline` on later runs to reuse cached imagery.)*

**Run Backend Tests (`pytest`):**
```powershell
Set-Location .\backend
.\.venv\Scripts\python.exe -m pytest -v
```

**Run Frontend Tests & Build (`vitest` + `vite`):**
```powershell
Set-Location .\frontend
npm test
npm run build
```

---

## 8. Stopping Everything

- Press `Ctrl+C` in the Backend and Frontend terminals.
- Stop PostgreSQL:
  - **Docker:** `docker compose down`
  - **Local PostgreSQL:** `& "C:\Program Files\PostgreSQL\19\bin\pg_ctl.exe" -D "C:\utrace_pgdata" stop`
