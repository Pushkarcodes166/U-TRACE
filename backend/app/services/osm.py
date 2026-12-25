"""OpenStreetMap reference-layer acquisition (roads & railways).

The official OSM API (api.openstreetmap.org/api/0.6/map) is used because the
public Overpass instances reachable from this environment return empty stub
payloads. The API limit is 0.25 deg^2, so requests are chunked into tiles.

OSM centrelines are reference vectors. They are NOT cadastral boundaries and a
buffer around a road centreline is not a legal road width.
"""
from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone

import httpx
from shapely.geometry import LineString

from ..config import CACHE_DIR

log = logging.getLogger("utrace.osm")

OSM_API = "https://api.openstreetmap.org/api/0.6/map"
USER_AGENT = "UTrace-FinalYearProject/1.0 (academic land-monitoring research)"
ROAD_HIGHWAY = {"motorway", "trunk", "primary", "secondary", "tertiary"}
RAIL_RAILWAY = {"rail", "light_rail", "subway"}
MAX_TILE_DEG = 0.0125   # ~1.4 km, well inside the 0.25 deg^2 API limit


def _parse_osm(xml_text: str) -> dict:
    """Parse OSM XML from either `out body` (node refs) or `out geom` (inline coords).

    Both forms are in use: the tiled api/0.6/map endpoint returns <node> elements plus
    <nd ref>, while an Overpass `out geom` response puts lat/lon straight onto <nd>.
    Supporting only the first silently produced zero ways from Overpass.

    A non-OSM payload (several mirrors answer HTTP 200 with an HTML error page) is
    rejected rather than parsed into emptiness, because "0 roads" and "request failed"
    must not look the same to the caller.
    """
    head = xml_text.lstrip()[:400].lower()
    if "<html" in head or not xml_text.lstrip().startswith("<?xml"):
        raise ValueError("response is not OSM XML (likely an HTML error page)")

    root = ET.fromstring(xml_text)
    if root.tag != "osm":
        raise ValueError(f"unexpected XML root <{root.tag}>, expected <osm>")

    nodes = {}
    for n in root.findall("node"):
        try:
            nodes[n.get("id")] = (float(n.get("lon")), float(n.get("lat")))
        except (TypeError, ValueError):
            continue

    roads, rails = [], []
    for w in root.findall("way"):
        tags = {t.get("k"): t.get("v") for t in w.findall("tag")}
        coords = []
        for nd in w.findall("nd"):
            # `out geom` puts coordinates on the nd element itself
            lat, lon = nd.get("lat"), nd.get("lon")
            if lat is not None and lon is not None:
                try:
                    coords.append((float(lon), float(lat)))
                    continue
                except ValueError:
                    pass
            ref = nd.get("ref")
            if ref in nodes:
                coords.append(nodes[ref])
        if len(coords) < 2:
            continue
        hv, rv = tags.get("highway"), tags.get("railway")
        if hv in ROAD_HIGHWAY:
            roads.append({"osm_id": w.get("id"), "kind": hv, "coords": coords})
        elif rv in RAIL_RAILWAY:
            rails.append({"osm_id": w.get("id"), "kind": rv, "coords": coords})
    return {"roads": roads, "rails": rails}


def fetch_bbox_overpass(bbox: list[float], timeout_s: int = 240) -> dict:
    """Fetch roads & railways for a large bbox in ONE Overpass query.

    The tiled api.openstreetmap.org/map endpoint is capped at ~0.25 deg^2, so a
    city-wide bbox becomes hundreds of requests (Mumbai: 693) and takes many minutes
    while hammering a volunteer service. Overpass accepts a whole city bbox in a
    single request and returns only the highways/railways we ask for.

    Falls back to the tiled API if Overpass is unreachable, so a network restriction
    degrades to "slow" rather than "broken".
    """
    minx, miny, maxx, maxy = bbox
    bbox_str = f"{miny:.6f},{minx:.6f},{maxy:.6f},{maxx:.6f}"   # Overpass: S,W,N,E
    query = f"""[out:xml][timeout:{timeout_s}];
(
  way["highway"~"^(motorway|trunk|primary|secondary|tertiary|residential|unclassified|service|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link)$"]({bbox_str});
  way["railway"~"^(rail|light_rail|subway)$"]({bbox_str});
);
out geom;"""
    # overpass-api.de is the reference instance and honours `out geom`. Two mirrors
    # were observed answering HTTP 200 with an HTML error page, so they are tried only
    # as fallbacks and their payloads are validated by _parse_osm.
    endpoints = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.osm.ch/api/interpreter",
    ]
    last_err = None
    for url in endpoints:
        try:
            with httpx.Client(timeout=timeout_s + 60,
                              headers={"User-Agent": USER_AGENT}) as c:
                r = c.post(url, data={"data": query})
            if r.status_code in (429, 502, 503, 504):
                # Overpass throttles hard. One slow retry beats failing a long build.
                time.sleep(45)
                with httpx.Client(timeout=timeout_s + 60,
                                  headers={"User-Agent": USER_AGENT}) as c:
                    r = c.post(url, data={"data": query})
            if r.status_code != 200:
                last_err = f"{url} -> HTTP {r.status_code}: {r.text[:120]}"
                continue
            parsed = _parse_osm(r.text)
            if parsed["roads"] or parsed["rails"]:
                return {
                    "available": True,
                    "roads": parsed["roads"],
                    "rails": parsed["rails"],
                    "errors": [],
                    "source": f"OpenStreetMap via {url} (single city-wide Overpass query)",
                    "license": "ODbL 1.0",
                    "attribution": "© OpenStreetMap contributors",
                    "retrieved": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                }
            last_err = f"{url} returned no features"
        except Exception as exc:
            last_err = f"{url}: {type(exc).__name__}: {exc}"
    log.warning("overpass failed (%s); falling back to tiled API", last_err)
    out = fetch_bbox(bbox)
    out["errors"] = (out.get("errors") or []) + [{"overpass": last_err}]
    return out


def fetch_bbox(bbox: list[float], sleep_s: float = 1.0) -> dict:
    """Fetch roads & railways for a bbox, tiled to respect OSM API limits."""
    minx, miny, maxx, maxy = bbox
    nx = max(1, int(abs(maxx - minx) / MAX_TILE_DEG) + 1)
    ny = max(1, int(abs(maxy - miny) / MAX_TILE_DEG) + 1)
    dx, dy = (maxx - minx) / nx, (maxy - miny) / ny

    roads, rails, errors = [], [], []
    seen_way = set()
    for i in range(nx):
        for j in range(ny):
            b = [minx + i * dx, miny + j * dy, minx + (i + 1) * dx, miny + (j + 1) * dy]
            url = f"{OSM_API}?bbox={b[0]:.6f},{b[1]:.6f},{b[2]:.6f},{b[3]:.6f}"
            try:
                with httpx.Client(timeout=90, headers={"User-Agent": USER_AGENT}) as c:
                    r = c.get(url)
                if r.status_code != 200:
                    errors.append({"tile": b, "status": r.status_code,
                                   "detail": r.text[:200]})
                    continue
                parsed = _parse_osm(r.text)
                for w in parsed["roads"]:
                    if w["osm_id"] not in seen_way:
                        seen_way.add(w["osm_id"])
                        roads.append(w)
                for w in parsed["rails"]:
                    if w["osm_id"] not in seen_way:
                        seen_way.add(w["osm_id"])
                        rails.append(w)
            except Exception as exc:
                errors.append({"tile": b, "error": str(exc)})
            time.sleep(sleep_s)

    return {
        "available": bool(roads or rails),
        "roads": roads,
        "rails": rails,
        "errors": errors,
        "source": "OpenStreetMap via api.openstreetmap.org/api/0.6/map",
        "license": "ODbL 1.0",
        "attribution": "© OpenStreetMap contributors",
        "retrieved": date.today().isoformat(),
        "bbox": bbox,
        "caveat": "Centrelines only. Not cadastral boundaries; buffers are analytical, not legal widths.",
    }


def as_lines(items: list[dict]) -> list[LineString]:
    return [LineString(it["coords"]) for it in items if len(it.get("coords", [])) >= 2]


def cached_fetch(bbox: list[float], tag: str = "roads") -> dict:
    """Fetch with an on-disk cache keyed by bbox, so demos are repeatable offline."""
    key = f"osm_{tag}_{abs(hash(tuple(round(b, 4) for b in bbox))) % 10**8}"
    path = CACHE_DIR / f"{key}.json"
    if path.exists():
        import json

        data = json.loads(path.read_text())
        data["from_cache"] = True
        return data
    # A single huge bbox is faster and gentler than hundreds of tiled requests.
    big = (abs(bbox[2] - bbox[0]) * abs(bbox[3] - bbox[1])) > 0.05
    data = fetch_bbox_overpass(bbox) if big else fetch_bbox(bbox)
    if data["available"]:
        import json

        path.write_text(json.dumps(data))
    return data
