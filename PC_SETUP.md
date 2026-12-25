# Run U-TRACE on a Windows PC

This is the quickest local setup for the project ZIP. It runs PostgreSQL/PostGIS in
Docker Desktop and the API/frontend as normal local processes.

## 1. Install the prerequisites

Install and open:

- **Docker Desktop** (with Linux containers enabled)
- **Python 3.13** (enable the Python Launcher, so `py` works in PowerShell)
- **Node.js 20 LTS** (includes `npm`)

The first setup downloads Python packages, Node packages, and a PostGIS image; allow a
few minutes and keep an internet connection available.

## 2. Extract the project and set up the database

Extract the ZIP to a simple path, for example `C:\U-TRACE`, then open PowerShell in
that folder. Run:

```powershell
powershell -ExecutionPolicy Bypass -File .\backend\scripts\setup_docker_db.ps1
```

This starts the local PostGIS database and applies every SQL migration. The database
uses port `5432` and the **local-development-only** password `utrace_local`.

If port 5432 is already occupied, stop the other PostgreSQL service before running the
script. Alternatively, change the host side of the `ports` entry in `compose.yaml` to
`5433:5432`, then set `DB_PORT=5433` in `backend/.env` in the next step.

## 3. Configure and start the API

Still from the project root:

```powershell
Copy-Item .\backend\.env.example .\backend\.env
notepad .\backend\.env
```

In Notepad, set the database line to:

```text
DB_PASSWORD=utrace_local
```

Save the file. Then install/run the backend:

```powershell
Set-Location .\backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\scripts\bootstrap_aoi.py
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Keep this PowerShell window open. `bootstrap_aoi.py` loads the bundled Mumbai boundary
and creates starter AOIs. If you see a database connection error, confirm Docker
Desktop is running and the DB settings in `backend/.env` match `compose.yaml`.

## 4. Start the frontend

Open a **second** PowerShell window in the project folder and run:

```powershell
Set-Location .\frontend
npm ci
npm run dev -- --host 0.0.0.0 --port 5173
```

Keep this window open too. Open **http://localhost:5173** in your browser. API health is
at **http://localhost:8000/health** and interactive API docs are at
**http://localhost:8000/docs**.

## 5. Use and stop the app

The map starts with no AOI selected: choose a starter AOI or draw one on the map.
Building footprints and SAC values use public GIS services, so those lookups need
internet access. Public GIS cross-checks are not individual MyBMC citizen-portal
verification; the API intentionally labels portal checks as not performed.

To stop, press `Ctrl+C` in both app windows. From the project root, `docker compose
down` stops the database without deleting its saved local data. Use `docker compose
down -v` only if you also want to delete that database volume.

For macOS/Linux, see the Quick Start in `README.md` and `docs/SETUP_GUIDE.md`.
