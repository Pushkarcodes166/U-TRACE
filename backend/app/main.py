"""U-TRACE API — application entrypoint."""
from __future__ import annotations

import logging
import sys
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import settings
from .db import db_health
from .routers import (analysis, aoi, dashboard, encroachment, evidence, models_api,
                       tiles,
                      parcels, reports, satellite, system)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("utrace.api")

app = FastAPI(
    title="U-TRACE API",
    description=(
        "Urban Terrain, Remote-sensing and Encroachment Analysis & Change Evaluation System.\n\n"
        "AI-powered urban land monitoring and spatial encroachment intelligence.\n\n"
        "All findings are satellite-derived candidates requiring human verification. "
        "Demonstration data is explicitly flagged and is not real municipal records."
    ),
    version=settings.app_version,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_process_time(request: Request, call_next):
    started = datetime.now()
    try:
        response = await call_next(request)
    except Exception as exc:  # never leak a stack trace as HTML
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "internal error", "error": f"{type(exc).__name__}: {exc}",
                     "path": request.url.path},
        )
    response.headers["X-Process-Time-Ms"] = str(
        int((datetime.now() - started).total_seconds() * 1000))
    return response


for r in (system.router, aoi.router, satellite.router, analysis.router, parcels.router,
          encroachment.router, evidence.router, reports.router, dashboard.router,
          models_api.router, tiles.router):
    app.include_router(r)


@app.get("/health", tags=["System"])
def health():
    """Liveness + real dependency status. Reports what is actually reachable."""
    db = db_health()
    model_present = any((settings.app_name and True for _ in []))
    from .config import ARTIFACT_DIR

    models = list((ARTIFACT_DIR / "models").glob("*/metrics.json"))
    return {
        "status": "ok" if db.get("connected") else "degraded",
        "service": settings.app_name,
        "version": settings.app_version,
        "database": db,
        "model_artifacts": len(models),
        "offline_mode": settings.offline_mode,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }


@app.on_event("startup")
def _startup():
    db = db_health()
    if db.get("connected"):
        log.info("startup: PostGIS %s connected (%s tables)", db.get("postgis_version"),
                 db.get("table_count"))
    else:
        log.error("startup: DATABASE NOT REACHABLE — %s", db.get("error"))
    log.info("%s v%s ready", settings.app_name, settings.app_version)
