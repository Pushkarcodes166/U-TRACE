"""Land parcel ingestion and parcel-level spatial analysis.

Two data classes live here and are never conflated:
  * DEMONSTRATION parcels — synthetic geometry subdividing a real AOI. Clearly
    flagged is_demonstration = TRUE and stored with source 'demo_parcels'.
  * Authoritative cadastral imports — go through the same importer but are labelled
    with their real data_class so the UI can distinguish them.

All area maths is done in PostGIS against a metric CRS (UTM 43N for Mumbai), never
from degrees.
"""
from __future__ import annotations

import json
import logging
import math
import random
from datetime import date
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, box
from shapely.ops import unary_union

from ..config import settings
from .geo import area_sqm, as_multipolygon, clean_geometry, to_wgs84

log = logging.getLogger("utrace.parcels")


# ---------------------------------------------------------------------------
# demonstration parcel generation
# ---------------------------------------------------------------------------
def generate_demo_parcels(bbox: list[float], rows: int = 6, cols: int = 8,
                          seed: int = 7, prefix: str = "DEMO") -> list[dict]:
    """Subdivide a bbox into irregular parcels.

    The subdivision is synthetic but the geometry is real: areas are computed with
    true projection maths, so every downstream overlap figure is genuinely calculated.
    """
    rng = random.Random(seed)
    minx, miny, maxx, maxy = bbox
    dx = (maxx - minx) / cols
    dy = (maxy - miny) / rows
    parcels = []
    seq = 0
    for r in range(rows):
        for c in range(cols):
            seq += 1
            x0, y0 = minx + c * dx, miny + r * dy
            x1, y1 = x0 + dx, y0 + dy
            # jitter interior corners only, so parcels tile without gaps
            jx0 = x0 + (rng.uniform(0.08, 0.25) * dx if c > 0 else 0)
            jy0 = y0 + (rng.uniform(0.08, 0.25) * dy if r > 0 else 0)
            jx1 = x1 - (rng.uniform(0.08, 0.25) * dx if c < cols - 1 else 0)
            jy1 = y1 - (rng.uniform(0.08, 0.25) * dy if r < rows - 1 else 0)
            poly = Polygon([(jx0, jy0), (jx1, jy0), (jx1, jy1), (jx0, jy1)])
            geom, quality, note = clean_geometry(poly)
            if geom is None:
                continue
            a = area_sqm(geom)
            # demonstration identifiers, deliberately shaped like real ones but
            # flagged as synthetic everywhere they surface
            parcels.append({
                "external_id": f"{prefix}-{seq:04d}",
                "identifiers": [
                    {"id_type": "survey_no", "id_value": f"D{seq:03d}/1", "is_primary": True,
                     "source_field": "synthetic"},
                    {"id_type": "cts_no", "id_value": f"CTS-D{seq:03d}", "is_primary": False,
                     "source_field": "synthetic"},
                ],
                "village": "Demonstration Village",
                "taluka": "Demonstration Taluka",
                "district": "Mumbai (demonstration)",
                "locality": f"Demo Block {chr(65 + r)}{c + 1}",
                "parcel_category": rng.choice(["residential", "commercial", "industrial",
                                               "open_land", "public_purpose"]),
                "area_sqm": round(a, 2),
                "geometry_quality": quality,
                "geometry_note": note,
                "geom": geom,
                "is_demonstration": True,
            })
    return parcels


# ---------------------------------------------------------------------------
# generic importer (GeoJSON / GeoPackage / Shapefile via geopandas if present)
# ---------------------------------------------------------------------------
def read_vector_file(path: Path) -> list[dict]:
    """Read features from GeoJSON. GPKG/SHP supported when geopandas is installed."""
    suffix = path.suffix.lower()
    if suffix in (".geojson", ".json"):
        data = json.loads(Path(path).read_text())
        feats = data.get("features", [data]) if data.get("type") == "FeatureCollection" else [data]
        out = []
        for i, f in enumerate(feats):
            geom = f.get("geometry")
            if not geom:
                continue
            out.append({"index": i, "geometry": geom,
                        "properties": f.get("properties", {})})
        return out
    try:
        import geopandas as gpd
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            f"{suffix} import needs geopandas; install it or supply GeoJSON"
        ) from exc
    gdf = gpd.read_file(path)
    if gdf.crs is None:
        raise RuntimeError("vector file has no CRS; refusing to guess")
    gdf = gdf.to_crs("EPSG:4326")
    out = []
    for i, row in gdf.iterrows():
        out.append({"index": i, "geometry": row.geometry.__geo_interface__,
                    "properties": {k: (v if not isinstance(v, (list, dict)) else str(v))
                                   for k, v in row.drop("geometry").items()}})
    return out


def import_parcels(session, path: Path, source_key: str, data_class: str,
                   field_map: dict | None = None, job_id: int | None = None,
                   batch_size: int = 500) -> dict:
    """Resumable, logged parcel import. Never silently drops a record."""
    from sqlalchemy import text

    from .geo import geojson_to_geom

    field_map = field_map or {}
    feats = read_vector_file(path)
    total = len(feats)
    summary = {"total": total, "inserted": 0, "updated": 0, "duplicates": 0,
               "invalid": 0, "repaired": 0, "errors": []}

    src_row = session.execute(
        text("SELECT id, data_class FROM property_monitor.parcel_sources WHERE source_key=:k"),
        {"k": source_key}).first()
    if src_row is None:
        raise ValueError(f"unknown parcel source '{source_key}'")
    source_id = src_row[0]

    start_index = 0
    if job_id:
        state = session.execute(
            text("SELECT resumable_state FROM property_monitor.parcel_import_jobs WHERE id=:i"),
            {"i": job_id}).scalar() or {}
        start_index = int(state.get("last_index", 0))

    for feat in feats[start_index:]:
        i = feat["index"]
        props = feat["properties"] or {}
        try:
            geom = geojson_to_geom(feat["geometry"])
        except Exception as exc:
            summary["invalid"] += 1
            summary["errors"].append({"index": i, "error": f"geometry parse: {exc}"})
            continue
        cleaned, quality, note = clean_geometry(geom)
        if cleaned is None:
            summary["invalid"] += 1
            summary["errors"].append({"index": i, "error": f"unrepairable: {note}"})
            continue
        if quality == "repaired":
            summary["repaired"] += 1

        ext = str(props.get(field_map.get("external_id", "external_id"))
                  or props.get("parcel_id") or f"{source_key}-{i}")
        attrs = {
            "district": props.get(field_map.get("district", "district")),
            "taluka": props.get(field_map.get("taluka", "taluka")),
            "village": props.get(field_map.get("village", "village")),
            "locality": props.get(field_map.get("locality", "locality")),
            "parcel_category": props.get(field_map.get("parcel_category", "category")),
        }
        a = area_sqm(cleaned)

        exists = session.execute(
            text("""SELECT id FROM property_monitor.land_parcels
                    WHERE parcel_source_id=:s AND external_id=:e"""),
            {"s": source_id, "e": ext}).scalar()
        row = {
            "s": source_id, "e": ext,
            "d": _s(attrs["district"]), "t": _s(attrs["taluka"]), "v": _s(attrs["village"]),
            "l": _s(attrs["locality"]), "c": _s(attrs["parcel_category"]),
            "a": round(a, 2),
            "gq": quality,
            "demo": data_class in ("demonstration",),
            "sd": _d(props.get(field_map.get("source_date", "source_date"))),
            "props": json.dumps({k: str(v) for k, v in props.items() if v is not None}),
            "wkt": cleaned.wkt,
        }
        if exists:
            session.execute(text("""
                UPDATE property_monitor.land_parcels
                   SET district=:d, taluka=:t, village=:v, locality=:l, parcel_category=:c,
                       area_sqm=:a, geometry_quality=:gq, properties=CAST(:props AS jsonb),
                       geom=ST_Multi(ST_GeomFromText(:wkt,4326))
                 WHERE id=:pid"""), {**row, "pid": exists})
            summary["updated"] += 1
            pid = exists
        else:
            pid = session.execute(text("""
                INSERT INTO property_monitor.land_parcels
                  (parcel_source_id, external_id, district, taluka, village, locality,
                   parcel_category, area_sqm, geometry_quality, is_demonstration,
                   source_date, properties, geom)
                VALUES (:s,:e,:d,:t,:v,:l,:c,:a,:gq,:demo,:sd,CAST(:props AS jsonb),
                        ST_Multi(ST_GeomFromText(:wkt,4326)))
                RETURNING id"""), row).scalar()
            summary["inserted"] += 1

        # identifiers from the source properties, only when actually present
        for id_type, key in (("survey_no", "survey_no"), ("cts_no", "cts_no"),
                             ("plot_no", "plot_no"), ("village_code", "village_code"),
                             ("ulpin", "ulpin"), ("mouza", "mouza")):
            val = props.get(field_map.get(id_type, key))
            if val not in (None, ""):
                val_str = str(val).strip()
                if not val_str:
                    continue
                dup = session.execute(text("""
                    SELECT 1 FROM property_monitor.parcel_identifiers
                     WHERE parcel_id=:p AND id_type=:t AND id_value=:v"""),
                    {"p": pid, "t": id_type, "v": val_str}).scalar()
                if not dup:
                    session.execute(text("""
                        INSERT INTO property_monitor.parcel_identifiers
                          (parcel_id, id_type, id_value, is_primary, source_field)
                        VALUES (:p,:t,:v,:pr,:sf)"""),
                        {"p": pid, "t": id_type, "v": val_str,
                         "pr": id_type in ("survey_no", "cts_no", "ulpin"),
                         "sf": id_type})

        session.execute(text("""
            INSERT INTO property_monitor.parcel_geometry_versions
              (parcel_id, version_no, geom, change_type, repair_note)
            VALUES (:p, COALESCE((SELECT max(version_no)+1 FROM property_monitor.parcel_geometry_versions WHERE parcel_id=:p),1),
                    ST_Multi(ST_GeomFromText(:wkt,4326)), :ct, :note)"""),
            {"p": pid, "wkt": cleaned.wkt,
             "ct": "repair" if quality == "repaired" else "import", "note": note})

        if job_id and (i - start_index) % batch_size == 0:
            session.execute(text("""
                UPDATE property_monitor.parcel_import_jobs
                   SET processed_records=:p, inserted_records=:i, updated_records=:u,
                       invalid_records=:iv, repaired_records=:r,
                       resumable_state=CAST(:st AS jsonb)
                 WHERE id=:j"""),
                {"p": i + 1, "i": summary["inserted"], "u": summary["updated"],
                 "iv": summary["invalid"], "r": summary["repaired"],
                 "st": json.dumps({"last_index": i + 1}), "j": job_id})
            session.commit()

    if job_id:
        session.execute(text("""
            UPDATE property_monitor.parcel_import_jobs
               SET status=:s, finished_at=now(), processed_records=:p,
                   inserted_records=:i, updated_records=:u, invalid_records=:iv,
                   repaired_records=:r, error_log=CAST(:el AS jsonb),
                   resumable_state=CAST(:st AS jsonb)
             WHERE id=:j"""),
            {"s": "partial" if summary["invalid"] else "completed", "p": total,
             "i": summary["inserted"], "u": summary["updated"], "iv": summary["invalid"],
             "r": summary["repaired"], "el": json.dumps(summary["errors"][:200]),
             "st": json.dumps({"last_index": total}), "j": job_id})
    session.commit()
    return summary


def _s(v):
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _d(v):
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except Exception:
        return None


def insert_demo_parcels(session, parcels: list[dict], source_key: str = "demo_parcels") -> dict:
    from sqlalchemy import text

    source_id = session.execute(
        text("SELECT id FROM property_monitor.parcel_sources WHERE source_key=:k"),
        {"k": source_key}).scalar()
    if source_id is None:
        raise ValueError("demo_parcels source row missing; run migrations")

    inserted = 0
    for p in parcels:
        existing = session.execute(
            text("""SELECT id FROM property_monitor.land_parcels
                    WHERE parcel_source_id=:s AND external_id=:e"""),
            {"s": source_id, "e": p["external_id"]}).scalar()
        if existing:
            pid = existing
        else:
            pid = session.execute(text("""
                INSERT INTO property_monitor.land_parcels
                  (parcel_source_id, external_id, district, taluka, village, locality,
                   parcel_category, area_sqm, geometry_quality, is_demonstration,
                   properties, geom)
                VALUES (:s,:e,:d,:t,:v,:l,:c,:a,:gq,TRUE,CAST(:props AS jsonb),
                        ST_Multi(ST_GeomFromText(:wkt,4326)))
                RETURNING id"""),
                {"s": source_id, "e": p["external_id"], "d": p["district"], "t": p["taluka"],
                 "v": p["village"], "l": p["locality"], "c": p["parcel_category"],
                 "a": p["area_sqm"], "gq": p["geometry_quality"],
                 "props": json.dumps({"data_class": "demonstration",
                                      "note": "SYNTHETIC demonstration geometry — not a real BMC parcel",
                                      "geometry_note": p.get("geometry_note")}),
                 "wkt": p["geom"].wkt}).scalar()
            inserted += 1
        for ident in p["identifiers"]:
            dup = session.execute(text("""
                SELECT 1 FROM property_monitor.parcel_identifiers
                 WHERE parcel_id=:p AND id_type=:t AND id_value=:v"""),
                {"p": pid, "t": ident["id_type"], "v": ident["id_value"]}).scalar()
            if not dup:
                session.execute(text("""
                    INSERT INTO property_monitor.parcel_identifiers
                      (parcel_id, id_type, id_value, is_primary, source_field)
                    VALUES (:p,:t,:v,:pr,:sf)"""),
                    {"p": pid, "t": ident["id_type"], "v": ident["id_value"],
                     "pr": ident["is_primary"], "sf": ident["source_field"]})
        session.execute(text("""
            INSERT INTO property_monitor.parcel_geometry_versions
              (parcel_id, version_no, geom, change_type, repair_note)
            VALUES (:p, COALESCE((SELECT max(version_no)+1 FROM property_monitor.parcel_geometry_versions WHERE parcel_id=:p),1),
                    ST_Multi(ST_GeomFromText(:wkt,4326)), 'import', :note)"""),
            {"p": pid, "wkt": p["geom"].wkt, "note": p["geometry_quality"]})
    session.commit()
    return {"inserted": inserted, "total": len(parcels)}


# ---------------------------------------------------------------------------
# parcel-level encroachment analysis (PostGIS)
# ---------------------------------------------------------------------------
PUBLIC_PARCEL_CATEGORIES = frozenset({
    "government", "municipal", "railway", "forest", "collector_land", "public_purpose",
})


def is_public_parcel_category(category: str | None) -> bool:
    """Return True when a parcel belongs to a public/government land category."""
    if not category:
        return False
    return str(category).strip().lower() in PUBLIC_PARCEL_CATEGORIES


ANALYSIS_SQL = """
WITH p AS (
  SELECT id, external_id, is_demonstration, parcel_category,
         geom AS g4326,
         ST_Transform(geom, {srid}) AS gm,
         ST_Boundary(ST_Transform(geom, {srid})) AS bnd
    FROM property_monitor.land_parcels WHERE id = :parcel_id
), c AS (
  SELECT cr.id, cr.change_type, cr.confidence,
         ST_Transform(cr.geom, {srid}) AS gm
    FROM property_monitor.change_regions cr
   WHERE cr.id = ANY(:region_ids)
)
SELECT p.id AS parcel_id, p.external_id, p.is_demonstration, p.parcel_category,
       ST_Area(p.gm) AS parcel_area_sqm,
       c.id AS change_region_id, c.change_type, c.confidence,
       ST_Area(ST_Intersection(p.gm, c.gm)) AS overlap_sqm,
       ST_Area(ST_Intersection(p.gm, ST_Buffer(c.gm, :tolerance))) AS overlap_tolerance_sqm,
       ST_AsGeoJSON(ST_Transform(ST_Intersection(p.gm, c.gm), 4326)) AS overlap_geojson,
       ST_Distance(p.gm, c.gm) AS distance_m,
       ST_Distance(p.bnd, c.gm) AS boundary_distance_m,
       ST_Length(ST_Intersection(p.bnd, c.gm)) AS boundary_crossing_length_m,
       ST_DWithin(p.bnd, c.gm, :tolerance) AS touches_boundary
  FROM p JOIN c ON ST_Intersects(p.gm, ST_Buffer(c.gm, :tolerance))
 ORDER BY overlap_sqm DESC
"""


# Only these change types represent *new* development. Persistent built-up is
# existing development and must not be reported as a discrepancy candidate.
ENCROACHMENT_TYPES = ("newly_detected_builtup", "expanded_builtup", "uncertain_change")


def _upsert_public_investigation(session, parcel_id: int, external_id: str,
                                 parcel_category: str, discrepancy_id: int,
                                 change_type: str, overlap_sqm: float) -> str:
    """Create or update a high-priority investigation record for public-land overlap."""
    from sqlalchemy import text

    case_ref = f"PUB-{parcel_id}-{discrepancy_id}"
    title = (
        f"High-priority public-land ({parcel_category}) {change_type.replace('_', ' ')} "
        f"on {external_id} ({overlap_sqm:,.1f} m²)"
    )
    existing = session.execute(
        text("SELECT id FROM property_monitor.investigation_records WHERE case_ref=:r"),
        {"r": case_ref},
    ).scalar()
    if existing:
        session.execute(
            text("""
                UPDATE property_monitor.investigation_records
                   SET priority='high', title=:t
                 WHERE id=:i
            """),
            {"t": title, "i": existing},
        )
    else:
        session.execute(
            text("""
                INSERT INTO property_monitor.investigation_records
                  (case_ref, parcel_id, discrepancy_id, title, priority, status, assigned_to)
                VALUES (:r, :p, :d, :t, 'high', 'open', 'triage.system')
            """),
            {"r": case_ref, "p": parcel_id, "d": discrepancy_id, "t": title},
        )
    return case_ref


def analyse_parcel(session, parcel_id: int, region_ids: list[int],
                   tolerance_m: float | None = None,
                   metric_crs: str | None = None,
                   change_types: tuple = ENCROACHMENT_TYPES) -> dict:
    """PostGIS intersection of a parcel with candidate change regions.

    Uses a metric CRS chosen from the parcel's own location (never degrees).
    Writes one discrepancy_results row per intersecting region plus a rollup,
    and automatically opens high-priority investigations for public-land parcels.
    """
    from sqlalchemy import text

    tolerance_m = settings.default_tolerance_m if tolerance_m is None else float(tolerance_m)
    row = session.execute(text("""
        SELECT external_id, is_demonstration, parcel_category,
               ST_SRID(geom) AS srid,
               ST_Centroid(ST_Transform(geom,4326)) AS c
          FROM property_monitor.land_parcels WHERE id=:pid"""), {"pid": parcel_id}).first()
    if row is None:
        raise ValueError(f"parcel {parcel_id} not found")

    is_public_land = is_public_parcel_category(row.parcel_category)
    crs = metric_crs or settings.metric_crs
    srid = int(crs.split(":")[1])
    if not region_ids:
        # default: every *new-development* candidate still open for review
        region_ids = [r[0] for r in session.execute(text("""
            SELECT id FROM property_monitor.change_regions
             WHERE status IN ('candidate','pending_review')
               AND change_type = ANY(:types)
             ORDER BY confidence DESC LIMIT 500"""),
            {"types": list(change_types)}).all()]

    # Clear prior overlap results for this parcel so repeated runs are idempotent and
    # a candidate that no longer qualifies cannot linger in the register.
    session.execute(text("""
        DELETE FROM property_monitor.discrepancy_results
         WHERE parcel_id=:pid AND analysis_type IN
               ('parcel_change_overlap','parcel_builtup_overlap')"""), {"pid": parcel_id})

    sql = ANALYSIS_SQL.format(srid=srid)
    rows = session.execute(text(sql), {"parcel_id": parcel_id, "region_ids": region_ids,
                                       "tolerance": tolerance_m}).all()

    results = []
    total_overlap = 0.0
    high_priority_cases = []
    for r in rows:
        overlap = float(r.overlap_sqm or 0.0)
        overlap_tol = float(r.overlap_tolerance_sqm or 0.0)
        beyond = round(max(0.0, overlap_tol - overlap), 2)  # area added by tolerance ring
        if overlap <= 0:
            continue
        parcel_area = float(r.parcel_area_sqm or 0.0)
        affected_pct = round(100.0 * overlap / parcel_area, 2) if parcel_area else 0.0
        boundary_dist = round(float(r.boundary_distance_m or 0.0), 2)
        boundary_cross = round(float(r.boundary_crossing_length_m or 0.0), 2)
        touches_bnd = bool(r.touches_boundary)

        # Transparent status rule — documented in UTRACE_ALGORITHM.md
        if overlap < settings.min_mapping_unit_sqm:
            status = "insufficient_data"
        elif r.confidence >= 0.6 and affected_pct >= 1.0:
            status = "potential_discrepancy"
        else:
            status = "pending_review"

        triage_priority = (
            "high"
            if is_public_land
            and r.change_type in ("newly_detected_builtup", "expanded_builtup")
            and status in ("potential_discrepancy", "pending_review")
            else "normal"
        )

        provenance = {
            "metric_crs": crs,
            "operation": "ST_Intersection(parcel, change_region) with ST_Area in metric CRS",
            "tolerance_m": tolerance_m,
            "distance_m": round(float(r.distance_m or 0), 2),
            "boundary_distance_m": boundary_dist,
            "boundary_crossing_length_m": boundary_cross,
            "touches_boundary": touches_bnd,
            "parcel_category": r.parcel_category,
            "is_public_land": is_public_land,
            "triage_priority": triage_priority,
            "confidence_inputs": {"change_region_confidence": float(r.confidence)},
            "formula": "affected_pct = 100 * overlap_area_sqm / parcel_area_sqm",
        }
        did = session.execute(text("""
            INSERT INTO property_monitor.discrepancy_results
              (parcel_id, change_region_id, analysis_type, metric_crs, tolerance_m,
               parcel_area_sqm, overlap_area_sqm, beyond_tolerance_sqm, affected_pct,
               method, provenance, status)
            VALUES (:pid,:rid,'parcel_change_overlap',:crs,:tol,:pa,:ov,:bt,:pct,:m,
                    CAST(:prov AS jsonb),:st)
            RETURNING id"""),
            {"pid": parcel_id, "rid": r.change_region_id, "crs": crs, "tol": tolerance_m,
             "pa": round(parcel_area, 2), "ov": round(overlap, 2), "bt": beyond,
             "pct": affected_pct, "m": "PostGIS ST_Intersection + ST_Area (metric CRS)",
             "prov": json.dumps(provenance), "st": status}).scalar()

        if triage_priority == "high":
            case_ref = _upsert_public_investigation(
                session, parcel_id, row.external_id,
                row.parcel_category or "public_purpose",
                int(did), r.change_type, round(overlap, 2),
            )
            high_priority_cases.append(case_ref)

        results.append({
            "discrepancy_id": did,
            "change_region_id": int(r.change_region_id),
            "change_type": r.change_type,
            "confidence": float(r.confidence),
            "overlap_area_sqm": round(overlap, 2),
            "overlap_with_tolerance_sqm": round(overlap_tol, 2),
            "beyond_tolerance_sqm": beyond,
            "affected_pct": affected_pct,
            "distance_m": round(float(r.distance_m or 0), 2),
            "boundary_distance_m": boundary_dist,
            "boundary_crossing_length_m": boundary_cross,
            "touches_boundary": touches_bnd,
            "parcel_category": r.parcel_category,
            "is_public_land": is_public_land,
            "triage_priority": triage_priority,
            "parcel_area_sqm": round(parcel_area, 2),
            "overlap_geojson": json.loads(r.overlap_geojson) if r.overlap_geojson else None,
            "status": status,
            "metric_crs": crs,
            "tolerance_m": tolerance_m,
        })
        total_overlap += overlap

    # rollup status on the parcel itself
    if not results:
        parcel_status = "no_detected_overlap"
    elif any(x["status"] == "potential_discrepancy" for x in results):
        parcel_status = "potential_discrepancy"
    else:
        parcel_status = "pending_review"

    session.execute(text("""UPDATE property_monitor.land_parcels
                               SET verification_status=:s WHERE id=:p"""),
                    {"s": parcel_status, "p": parcel_id})
    session.commit()

    return {
        "parcel_id": parcel_id,
        "parcel_external_id": row.external_id,
        "parcel_category": row.parcel_category,
        "is_public_land": is_public_land,
        "is_demonstration": bool(row.is_demonstration),
        "metric_crs": crs,
        "tolerance_m": tolerance_m,
        "intersecting_regions": len(results),
        "total_overlap_sqm": round(total_overlap, 2),
        "parcel_status": parcel_status,
        "high_priority_investigations": high_priority_cases,
        "results": results,
        "limitations": [
            "An overlap is a spatial candidate, not proof of illegal occupation.",
            "Sentinel-2 at 10 m cannot resolve individual buildings.",
            "Demonstration parcels are synthetic geometry, not legal boundaries.",
        ],
    }


def detect_cross_parcel_spillovers(
    session,
    aoi_id: int | None = None,
    min_parcels: int = 2,
    public_only: bool = False,
    metric_crs: str | None = None,
    change_types: tuple = ENCROACHMENT_TYPES,
) -> dict:
    """Detect change regions that straddle two or more adjacent parcels in metric CRS."""
    from sqlalchemy import text

    crs = metric_crs or settings.metric_crs
    srid = int(crs.split(":")[1])
    clauses = [
        "cr.status IN ('candidate','pending_review')",
        "cr.change_type = ANY(:types)",
    ]
    params: dict = {"types": list(change_types), "min_parcels": int(min_parcels)}
    if aoi_id is not None:
        clauses.append("cr.aoi_id = :aoi_id")
        params["aoi_id"] = int(aoi_id)
    where = " AND ".join(clauses)

    rows = session.execute(text(f"""
        WITH parcel_overlaps AS (
          SELECT cr.id AS change_region_id,
                 cr.aoi_id,
                 cr.change_type,
                 cr.area_sqm AS region_area_sqm,
                 cr.confidence,
                 ST_AsGeoJSON(cr.geom) AS region_geojson,
                 lp.id AS parcel_id,
                 lp.external_id,
                 lp.parcel_category,
                 lp.is_demonstration,
                 ST_Area(ST_Transform(lp.geom, {srid})) AS parcel_area_sqm,
                 ST_Area(ST_Intersection(ST_Transform(lp.geom, {srid}), ST_Transform(cr.geom, {srid}))) AS overlap_sqm,
                 ST_Length(ST_Intersection(ST_Boundary(ST_Transform(lp.geom, {srid})), ST_Transform(cr.geom, {srid}))) AS boundary_crossing_length_m
            FROM property_monitor.change_regions cr
            JOIN property_monitor.land_parcels lp
              ON ST_Intersects(lp.geom, cr.geom)
           WHERE {where}
        )
        SELECT * FROM parcel_overlaps
         WHERE overlap_sqm > 0
         ORDER BY change_region_id, overlap_sqm DESC
    """), params).all()

    grouped: dict[int, dict] = {}
    for r in rows:
        rid = int(r.change_region_id)
        entry = grouped.setdefault(rid, {
            "change_region_id": rid,
            "aoi_id": r.aoi_id,
            "change_type": r.change_type,
            "region_area_sqm": round(float(r.region_area_sqm or 0.0), 2),
            "confidence": float(r.confidence),
            "geometry": json.loads(r.region_geojson) if r.region_geojson else None,
            "parcels": [],
        })
        p_area = float(r.parcel_area_sqm or 0.0)
        ov_area = float(r.overlap_sqm or 0.0)
        is_pub = is_public_parcel_category(r.parcel_category)
        entry["parcels"].append({
            "parcel_id": int(r.parcel_id),
            "external_id": r.external_id,
            "parcel_category": r.parcel_category,
            "is_public_land": is_pub,
            "is_demonstration": bool(r.is_demonstration),
            "overlap_area_sqm": round(ov_area, 2),
            "affected_pct": round(100.0 * ov_area / p_area, 2) if p_area else 0.0,
            "boundary_crossing_length_m": round(float(r.boundary_crossing_length_m or 0.0), 2),
        })

    spillovers = []
    for item in grouped.values():
        if len(item["parcels"]) < min_parcels:
            continue
        involves_public = any(p["is_public_land"] for p in item["parcels"])
        if public_only and not involves_public:
            continue
        item["parcel_count"] = len(item["parcels"])
        item["involves_public_land"] = involves_public
        item["triage_priority"] = "high" if involves_public else "normal"
        item["total_parcel_overlap_sqm"] = round(
            sum(p["overlap_area_sqm"] for p in item["parcels"]), 2
        )
        spillovers.append(item)

    spillovers.sort(
        key=lambda x: (x["triage_priority"] != "high", -x["parcel_count"], -x["total_parcel_overlap_sqm"])
    )
    return {
        "metric_crs": crs,
        "min_parcels": min_parcels,
        "count": len(spillovers),
        "high_priority_count": sum(1 for s in spillovers if s["triage_priority"] == "high"),
        "spillovers": spillovers,
    }


def triage_public_land_parcels(
    session,
    tolerance_m: float | None = None,
    metric_crs: str | None = None,
) -> dict:
    """Analyse all public-land parcels and open high-priority investigations for overlaps."""
    from sqlalchemy import text

    rows = session.execute(text("""
        SELECT DISTINCT lp.id
          FROM property_monitor.land_parcels lp
          JOIN property_monitor.change_regions cr
            ON ST_Intersects(lp.geom, cr.geom)
         WHERE lower(trim(coalesce(lp.parcel_category, ''))) = ANY(:cats)
           AND cr.status IN ('candidate','pending_review')
           AND cr.change_type IN ('newly_detected_builtup','expanded_builtup','uncertain_change')
         ORDER BY lp.id
    """), {"cats": sorted(PUBLIC_PARCEL_CATEGORIES)}).all()

    analysed = 0
    overlaps_found = 0
    cases: list[str] = []
    for (pid,) in rows:
        res = analyse_parcel(session, int(pid), [], tolerance_m=tolerance_m, metric_crs=metric_crs)
        analysed += 1
        overlaps_found += res["intersecting_regions"]
        cases.extend(res.get("high_priority_investigations") or [])

    return {
        "public_categories": sorted(PUBLIC_PARCEL_CATEGORIES),
        "parcels_analysed": analysed,
        "discrepancies_recorded": overlaps_found,
        "high_priority_investigations": sorted(set(cases)),
    }
