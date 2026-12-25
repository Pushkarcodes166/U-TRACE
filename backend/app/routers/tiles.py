"""Basemap tile proxy.

Why this exists
---------------
The frontend cannot load basemap tiles straight from OSM / Esri when it is served
inside a sandboxed preview iframe (no external network) or behind a restrictive
network policy. The symptom is a black rectangle where the map should be, while the
overlays still draw — which looks like a broken map component but is actually a
blocked tile request.

Routing tiles through this API means the browser only ever talks to one origin, the
same way it already talks to /api. Tiles are cached on disk, so panning is fast and
repeat views cost nothing.

Design notes
------------
* Upstream requests carry a proper User-Agent: OSM's tile policy rejects the default
  python client string, and it *requires* a genuine identifier for bulk use.
* Requests are rate-limited per client to stay inside OSM's acceptable-use policy
  rather than hammering a volunteer-funded service. If you deploy this at any real
  volume, point BASEMAP_TILE_UPSTREAM at a paid tile provider.
* Cache keys include the upstream, so switching providers never serves stale tiles.
"""
from __future__ import annotations

import hashlib
import time
from collections import deque
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request, Response

router = APIRouter(prefix="/api/tiles", tags=["tiles"])

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "cache" / "tiles"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

UA = "U-TRACE/1.0 (urban land intelligence; +https://github.com/utrace) python-httpx"

# provider -> (url template, attribution)
PROVIDERS = {
    "osm": ("https://tile.openstreetmap.org/{z}/{x}/{y}.png", "© OpenStreetMap contributors"),
    "esri_imagery": (
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "Imagery © Esri, Maxar, Earthstar Geographics, GIS User Community",
    ),
    "osm_hot": (
        "https://tile-a.openstreetmap.fr/hot/{z}/{x}/{y}.png",
        "© OpenStreetMap contributors, Humanitarian style © HOT",
    ),
}

MAX_ZOOM = 19
# 60 tiles / 10 s / client — comfortable for panning, far below OSM's bulk limits
RATE_LIMIT = 60
RATE_WINDOW = 10.0
_hits: dict[str, deque] = {}


def _rate_limited(client: str) -> bool:
    now = time.monotonic()
    q = _hits.setdefault(client, deque())
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return True
    q.append(now)
    return False


def _cache_path(provider: str, z: int, x: int, y: int, ext: str) -> Path:
    key = hashlib.sha1(f"{provider}/{z}/{x}/{y}".encode()).hexdigest()[:2]
    d = CACHE_DIR / provider / str(z) / key
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{x}_{y}.{ext}"


@router.get("/{provider}/{z}/{x}/{y}.png")
def tile(provider: str, z: int, x: int, y: int, request: Request):
    if provider not in PROVIDERS:
        raise HTTPException(404, f"unknown basemap '{provider}'; "
                                 f"available: {', '.join(PROVIDERS)}")
    if not (0 <= z <= MAX_ZOOM):
        raise HTTPException(400, f"zoom {z} outside 0..{MAX_ZOOM}")

    ext = "jpg" if "Imagery" in PROVIDERS[provider][0] else "png"
    # Esri also serves .png paths; keep the extension the client asked for but store
    # by content type so caching stays correct.
    cached = _cache_path(provider, z, x, y, ext)
    if cached.exists() and cached.stat().st_size > 0:
        return Response(cached.read_bytes(),
                        media_type="image/jpeg" if ext == "jpg" else "image/png",
                        headers={"Cache-Control": "public, max-age=604800",
                                 "X-Tile-Cache": "hit"})

    client = request.client.host if request.client else "unknown"
    if _rate_limited(client):
        raise HTTPException(429, "tile rate limit reached for this client; slow down")

    template = PROVIDERS[provider][0]
    url = template.format(z=z, x=x, y=y)
    try:
        r = httpx.get(url, headers={"User-Agent": UA}, timeout=25, follow_redirects=True)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"upstream tile fetch failed: {type(exc).__name__}")

    if r.status_code != 200 or not r.content:
        raise HTTPException(502, f"upstream returned {r.status_code} for {provider} "
                                 f"z{z} x{x} y{y}")

    if ext == "png" and r.headers.get("content-type", "").startswith("image/jpeg"):
        ext = "jpg"
        cached = _cache_path(provider, z, x, y, ext)

    cached.write_bytes(r.content)
    return Response(r.content,
                    media_type=r.headers.get("content-type", "image/png"),
                    headers={"Cache-Control": "public, max-age=604800",
                             "X-Tile-Cache": "miss"})


@router.get("/info")
def info():
    return {
        "providers": {k: {"attribution": v[1], "template": v[0]} for k, v in PROVIDERS.items()},
        "frontend_url_template": "/api/tiles/{provider}/{z}/{x}/{y}.png",
        "max_zoom": MAX_ZOOM,
        "cache_dir": str(CACHE_DIR),
        "cached_bytes": sum(f.stat().st_size for f in CACHE_DIR.rglob("*") if f.is_file()),
        "note": ("Tiles are proxied through this API so the map works inside sandboxed "
                 "previews and behind network policies. For high-volume deployment use a "
                 "commercial tile provider; OSM tile usage policy forbids bulk scraping."),
    }
