"""AOI management: study area, user-drawn polygons, tile selection."""
from __future__ import annotations

import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import get_db
from ..schemas import AoiAnalysisRequest, AoiCreate
from ..services import aoi_analysis, buildings, pipeline, trainer
from ..services.geo import area_sqm, geojson_to_geom

router = APIRouter(prefix="/api/aoi", tags=["AOI"])


@router.get("")
def list_aois(db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT a.id, a.name, a.description, a.aoi_type, a.boundary_kind, a.parent_id,
               a.source_key, a.properties,
               ROUND(ST_Area(ST_Transform(a.geom, 32643))::numeric, 2) AS area_sqm,
               ST_AsGeoJSON(a.geom) AS gj, a.created_at,
               (SELECT count(*) FROM property_monitor.satellite_observations o
                 WHERE o.aoi_id = a.id) AS observation_count,
               (SELECT count(*) FROM property_monitor.change_regions c
                 WHERE c.aoi_id = a.id) AS change_region_count
          FROM property_monitor.aoi_regions a ORDER BY a.id""")).all()
    out = []
    for r in rows:
        d = dict(r._mapping)
        d["geometry"] = json.loads(d.pop("gj"))
        d["created_at"] = d["created_at"].isoformat()
        d["area_ha"] = round((d["area_sqm"] or 0) / 10000, 3)
        out.append(d)
    return {"aois": out, "count": len(out)}


@router.post("", status_code=201)
def create_aoi(payload: AoiCreate, db: Session = Depends(get_db)):
    try:
        geom = geojson_to_geom(payload.geometry)
    except Exception as exc:
        raise HTTPException(400, f"invalid geometry: {exc}")
    if geom is None or geom.is_empty:
        raise HTTPException(400, "geometry is empty; supply a Polygon or MultiPolygon ring")
    a = area_sqm(geom)
    if a <= 0:
        raise HTTPException(400, "geometry has zero area")
    if a > 5e9:
        raise HTTPException(400, "AOI too large for a single analysis (limit 5000 km²)")
    row = db.execute(text("""
        INSERT INTO property_monitor.aoi_regions
          (name, description, aoi_type, boundary_kind, source_key, parent_id, properties, geom)
        VALUES (:n,:d,:t,:bk,:sk,:p,CAST(:pr AS jsonb),
                ST_Multi(ST_GeomFromText(:w,4326)))
        RETURNING id"""),
        {"n": payload.name, "d": payload.description, "t": payload.aoi_type,
         "bk": payload.boundary_kind,
         "sk": payload.properties.get("source_key", "mumbai_boundary_gbopen"
                                      if payload.boundary_kind == "provisional" else None),
         "p": payload.parent_id, "pr": json.dumps(payload.properties),
         "w": geom.wkt}).scalar()
    db.commit()
    return {"id": int(row), "name": payload.name, "area_sqm": round(a, 2),
            "boundary_kind": payload.boundary_kind}


@router.get("/{aoi_id}")
def get_aoi(aoi_id: int, db: Session = Depends(get_db)):
    r = db.execute(text("""
        SELECT a.*, ST_AsGeoJSON(a.geom) AS gj,
               ROUND(ST_Area(ST_Transform(a.geom,32643))::numeric,2) AS area_sqm
          FROM property_monitor.aoi_regions a WHERE a.id=:i"""), {"i": aoi_id}).first()
    if not r:
        raise HTTPException(404, f"AOI {aoi_id} not found")
    d = dict(r._mapping)
    d["geometry"] = json.loads(d.pop("gj"))
    d.pop("geom", None)
    d["created_at"] = d["created_at"].isoformat()
    return d


@router.get("/{aoi_id}/geometry")
def get_aoi_geometry(aoi_id: int, db: Session = Depends(get_db)):
    gj = db.execute(text("SELECT ST_AsGeoJSON(geom) FROM property_monitor.aoi_regions WHERE id=:i"),
                    {"i": aoi_id}).scalar()
    if not gj:
        raise HTTPException(404, f"AOI {aoi_id} not found")
    return {"type": "Feature", "properties": {"aoi_id": aoi_id},
            "geometry": json.loads(gj)}


@router.get("/{aoi_id}/buildings")
def get_aoi_buildings(
    aoi_id: int,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=buildings.SOURCE_MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
):
    """List public SAC building records whose footprints intersect the selected AOI.

    Geometry is taken from the database, never accepted from the browser, so a request
    for one AOI cannot accidentally display another AOI's building results.
    """
    aoi_row = db.execute(
        text("""
            SELECT ST_AsGeoJSON(
                       ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3))
                   ) AS geometry_geojson,
                   NOT ST_IsValid(geom) AS geometry_repaired
              FROM property_monitor.aoi_regions WHERE id=:i
        """),
        {"i": aoi_id},
    ).mappings().first()
    if not aoi_row:
        raise HTTPException(404, f"AOI {aoi_id} not found")
    if not aoi_row["geometry_geojson"]:
        raise HTTPException(422, f"AOI {aoi_id} has no polygon geometry to query")
    try:
        result = buildings.query_aoi_buildings(
            aoi_id, json.loads(aoi_row["geometry_geojson"]), offset=offset, limit=limit
        )
        result["aoi_geometry_repaired"] = bool(aoi_row["geometry_repaired"])
        if result["aoi_geometry_repaired"]:
            result["limitations"] = [
                "The stored AOI boundary was invalid, so PostGIS repaired it for this source query only. Review the AOI boundary; the repair does not modify the saved AOI.",
                *result["limitations"],
            ]
        return result
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except buildings.BuildingSourceError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.delete("/{aoi_id}", status_code=200)
def delete_aoi(aoi_id: int, confirm: bool = False, db: Session = Depends(get_db)):
    """Destructive: requires ?confirm=true. Observations cascade."""
    if not confirm:
        raise HTTPException(400, "pass ?confirm=true to delete an AOI and its dependent observations")
    n = db.execute(text("SELECT count(*) FROM property_monitor.satellite_observations WHERE aoi_id=:i"),
                   {"i": aoi_id}).scalar()
    res = db.execute(text("DELETE FROM property_monitor.aoi_regions WHERE id=:i"), {"i": aoi_id})
    db.commit()
    if res.rowcount == 0:
        raise HTTPException(404, f"AOI {aoi_id} not found")
    return {"deleted": aoi_id, "cascaded_observations": int(n or 0)}


@router.post("/{aoi_id}/analysis/run", status_code=202)
def run_aoi_analysis(aoi_id: int, payload: AoiAnalysisRequest,
                     background: BackgroundTasks, db: Session = Depends(get_db)):
    """Run the latest-scene ML classification and ESA WorldCover comparison for an AOI."""
    exists = db.execute(text("SELECT 1 FROM property_monitor.aoi_regions WHERE id=:i"),
                        {"i": aoi_id}).scalar()
    if not exists:
        raise HTTPException(404, f"AOI {aoi_id} not found")
    try:
        model = trainer.load_active_model()
        model_version = model.get("metrics", {}).get("version_tag", "active model")
    except FileNotFoundError as exc:
        raise HTTPException(503, str(exc))

    params = {"aoi_id": aoi_id, **payload.model_dump(mode="json")}
    job_id = pipeline.create_job(db, "aoi_analysis", params)
    background.add_task(aoi_analysis.run, job_id, aoi_id, payload.model_dump(mode="json"))
    return {
        "job_id": job_id,
        "status": "running",
        "aoi_id": aoi_id,
        "model_version": model_version,
        "poll_url": f"/api/satellite/jobs/{job_id}",
        "message": "AOI analysis queued: latest Sentinel-2 classification, ESA WorldCover 2021 reference, and non-legal screening summary.",
    }


@router.get("/{aoi_id}/analysis/latest")
def latest_aoi_analysis(aoi_id: int, db: Session = Depends(get_db)):
    """Return the newest AOI analysis job/result, if one has been run."""
    if not db.execute(text("SELECT 1 FROM property_monitor.aoi_regions WHERE id=:i"),
                      {"i": aoi_id}).scalar():
        raise HTTPException(404, f"AOI {aoi_id} not found")
    row = db.execute(text("""
        SELECT id, job_ref, status, progress_pct, stage, error_detail, result,
               created_at, finished_at
          FROM property_monitor.analysis_jobs
         WHERE job_type='aoi_analysis' AND params->>'aoi_id'=:a
         ORDER BY id DESC LIMIT 1"""), {"a": str(aoi_id)}).first()
    if not row:
        return {"analysis": None}
    out = dict(row._mapping)
    for key in ("created_at", "finished_at"):
        out[key] = out[key].isoformat() if out.get(key) else None
    return {"analysis": out}

