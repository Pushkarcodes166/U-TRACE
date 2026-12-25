"""Create the provisional Mumbai study AOI from the real geoBoundaries district polygon,
plus a focus sub-AOI used by the demonstration workflow.

usage: python scripts/bootstrap_aoi.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shapely.geometry import shape, box
from shapely.ops import unary_union
from sqlalchemy import text

from app.config import REFERENCE_DIR
from app.db import engine
from app.services.geo import as_multipolygon, area_sqm

GB_URL = ("https://www.geoboundaries.org/data/snapshots/"
          "1c423398df24ddf6e730b116567d2181c9782778d0459c3f3b76ca2f9f12b6bc/"
          "gbOpen/IND/ADM2/geoBoundaries-IND-ADM2.geojson")


def load_mumbai():
    local = REFERENCE_DIR / "mumbai_district_gbopen.geojson"
    if local.exists():
        return json.loads(local.read_text())
    import httpx

    print("downloading geoBoundaries IND ADM2 ...")
    with httpx.Client(timeout=180, headers={"User-Agent": "UTrace/1.0"}) as c:
        r = c.get(GB_URL)
        r.raise_for_status()
    data = r.json()
    for f in data["features"]:
        if str(f["properties"].get("shapeName", "")).strip() == "Mumbai":
            REFERENCE_DIR.mkdir(parents=True, exist_ok=True)
            local.write_text(json.dumps(f))
            return f
    raise RuntimeError("Mumbai feature not found in geoBoundaries ADM2")


def main():
    feat = load_mumbai()
    geom = as_multipolygon(shape(feat["geometry"]))
    print(f"Mumbai district polygon: {area_sqm(geom)/1e6:,.1f} km², "
          f"{len(geom.geoms)} parts")

    with engine.begin() as conn:
        conn.execute(text("""
            DELETE FROM property_monitor.aoi_regions
             WHERE name IN ('Mumbai District — provisional study area',
                            'Mumbai Focus AOI — Dadar / Parel')"""))

        study_id = conn.execute(text("""
            INSERT INTO property_monitor.aoi_regions
              (name, description, aoi_type, boundary_kind, source_key, properties, geom)
            VALUES (:n,:d,'study_area','provisional','mumbai_boundary_gbopen',
                    CAST(:p AS jsonb), ST_Multi(ST_GeomFromText(:w,4326)))
            RETURNING id"""),
            {"n": "Mumbai District — provisional study area",
             "d": "District-level boundary from geoBoundaries gbOpen (ODbL). PROVISIONAL only: "
                  "this is not a legal BMC municipal boundary and not a cadastral layer.",
             "p": json.dumps({"source": "geoBoundaries gbOpen IND ADM2",
                              "license": "ODbL 1.0",
                              "shape_id": feat["properties"].get("shapeID"),
                              "is_legal_boundary": False}),
             "w": geom.wkt}).scalar()

        # Focus AOI: a real 3.4 x 2.8 km window over Dadar/Parel used for the demo workflow
        bbox = [72.8340, 19.0100, 72.8720, 19.0350]
        focus = as_multipolygon(box(*bbox))
        focus_id = conn.execute(text("""
            INSERT INTO property_monitor.aoi_regions
              (name, description, aoi_type, boundary_kind, source_key, parent_id, properties, geom)
            VALUES (:n,:d,'user_polygon','user_drawn','sentinel2_l2a',:par,CAST(:p AS jsonb),
                    ST_Multi(ST_GeomFromText(:w,4326)))
            RETURNING id"""),
            {"n": "Mumbai Focus AOI — Dadar / Parel",
             "d": "3.4 x 2.8 km analysis window over Dadar–Parel used by the demonstration "
                  "workflow. Rectangle drawn by the operator, not an administrative unit.",
             "par": study_id,
             "p": json.dumps({"bbox": bbox, "purpose": "demonstration analysis window"}),
             "w": focus.wkt}).scalar()

        print(f"study AOI id={study_id}  focus AOI id={focus_id} "
              f"({area_sqm(focus)/1e6:.2f} km²)")
        return study_id, focus_id


if __name__ == "__main__":
    main()
