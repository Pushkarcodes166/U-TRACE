# Data Sources

Every source in this project is scored on two axes: what it *is*, and whether it is
**verified truth**. The second axis is the one that matters, and it is stored in the
database (`data_sources.is_verified_truth`) so the application can display it rather
than rely on documentation.

## Summary

| Source | Provider | Licence | Resolution | Access | Verified truth? | Status |
|---|---|---|---|---|---|---|
| Sentinel-2 L2A | ESA / Copernicus | Free, open (Copernicus) | 10 m (20/60 m bands) | STAC, no key | No — reflectance measurement | **used** |
| Sentinel-2 SCL | ESA / Copernicus | Free, open | 20 m | within L2A | No — algorithm output | **used** |
| OpenStreetMap roads & railways | OSM contributors | ODbL 1.0 | vector | Overpass / API | No — community mapped | **used** (weak labels) |
| geoBoundaries IND ADM2 | William & Mary | ODbL / CC-BY 4.0 | vector | REST + snapshot | No — approximated | **used** (provisional AOI) |
| ESA WorldCover 2021 | ESA | CC-BY-4.0 | 10 m native (AOI grid may be coarser) | public S3 COG, on demand | No — classified product | **used as static AOI reference** |
| Dynamic World | Google / WRI | CC-BY-4.0 | 10 m | GEE | No — model prediction | **reference_only (not queried)** |
| MyBMC Building ID — SAC Buildings | MCGM GIS IT (public ArcGIS layer) | not stated in layer metadata | vector | live AOI query | No — public source attributes, not title records | **used on demand** |
| Cadastral — Mumbai | MCGM / Revenue Dept | restricted | vector | portal / RTI | would be authoritative | **not available** |
| CTS / Property Card | Maharashtra IGR | restricted | — | paid | authoritative | **not available** |
| DP2034 development plan | MCGM | public PDF | — | PDF only | authoritative | **not available** (no georeferencing) |
| Navi Mumbai cadastral | CIDCO | restricted | vector | — | would be authoritative | **not available** |

---

## 1. Sentinel-2 Level-2A — the imagery backbone

**What it is.** Bottom-of-atmosphere reflectance from the twin Sentinel-2 satellites,
10 m for visible/NIR bands, ~5-day revisit with both satellites.

**How it is obtained.** No Google Earth Engine, no credentials. A STAC search against
AWS Earth Search:

```
POST https://earth-search.aws.element84.com/v1/search
{"collections": ["sentinel-2-l2a"],
 "bbox": [...], "datetime": "2025-01-01T00:00:00Z/2025-06-30T23:59:59Z",
 "query": {"eo:cloud_cover": {"lt": 25}}, "limit": 100}
```

Each item's band assets are Cloud-Optimised GeoTIFFs, so only the AOI window is read
with `rasterio` — a few MB instead of a full 100 km tile. Pixels are cached as `.npz`
under `backend/data/cache/`.

**Two things that had to be got right.**

*Temporal ordering* — a district-sized bbox straddles two MGRS tiles (42QZG, 43QBB).
Choosing the least-cloudy scene per month without checking footprint containment
picks a tile covering the bbox only at its edge. The acquisition step therefore
requires the footprint to contain the AOI centre.

*Pixel size* — decimated reads do not necessarily produce 10.00 m pixels. The output
transform is re-derived from the read window; AOI results report their actual effective
pixel size rather than assuming 10 m.

**What it cannot do.** Individual buildings are not resolvable. A 10 m pixel mixed
between roof and street cannot separate narrow linear classes reliably; see the
spatial-holdout results in `ML_METHODOLOGY.md`.

**Licence.** Copernicus data is free and open, including commercial reuse, with
attribution ("Contains modified Copernicus Sentinel data 2025").

---

## 2. Sentinel-2 SCL — cloud and shadow masking

A 20 m classification band shipped with L2A, carrying a scene classification per
pixel. Values `0, 1, 3, 8, 9, 10, 11` (no-data, saturated, cloud shadow, cloud,
cirrus, snow) are excluded from sampling and inference. AOI Intelligence reports the
valid-pixel coverage and warns when it is low. It does not silently extrapolate those
pixels or claim a calibrated score adjustment from the cloud fraction.

Alternative considered: an independent cloud mask (s2cloudless). Rejected for this
build because SCL ships with the same item, eliminating any alignment problem.

---

## 3. OpenStreetMap — roads and railways

**What it is.** Volunteered geographic information under ODbL 1.0. It generates
**weak training labels**: pixels near a road centreline are labelled Road, and near a
railway are labelled Railway. When a cached city extract is available, AOI Intelligence
also clips OSM road centrelines and reports their total length separately from the
Sentinel-derived Road area.

**How it is obtained.** Overpass queries for `highway=*` (excluding footpaths and
steps) and `railway=rail` within the Mumbai bbox; `nominatim` for the city relation
geometry (OSM relation 7888990).

**Buffers used.** 18 m for roads, 22 m for railways. Chosen to approximate typical
carriageway/track-bed width plus positional error in OSM centrelines.

**The honest caveat.** OSM centrelines are not surveyed road edges. The buffer is an
analytical convenience; it is not a legal width, right-of-way or road boundary. Every
label row records `label_source = osm_rule_v1` and `label_is_verified = false`.

---

## 4. geoBoundaries — the provisional study boundary

`geoBoundaries IND ADM2` (ODbL) provides district polygons for Mumbai and Mumbai
Suburban. Requested with a browser user-agent (the API 403s without one) and stored as
a snapshot.

**Why provisional.** A district polygon assembled from crowd-sourced boundaries is
not the legal municipal limit of Greater Mumbai. It is used as a study-area envelope
and stamped `boundary_kind = 'provisional'`, which the UI displays. No area statistic
in this system is presented as an official municipal figure.

---

## 5. ESA WorldCover 2021 — on-demand static AOI reference

The AOI Intelligence workflow reads the intersecting 3 × 3 degree ESA WorldCover
2021 v200 Cloud-Optimised GeoTIFF tile(s) from the public AWS bucket, using HTTP byte
ranges rather than downloading the global product. The Mumbai tile (`N18E072`) was
verified reachable and an AOI read returned the official class codes. The data is
reprojected to a bounded metric grid (10 m where AOI dimensions permit; the actual
working resolution is returned) for class-area summaries and aligned to the latest
Sentinel-2 prediction grid for the conversion screen.

WorldCover provides eleven classes, including **Tree cover**, shrubland, grassland,
cropland, built-up, bare/sparse vegetation, permanent water bodies, wetlands and
mangroves. It does **not** have a separate road class. U-TRACE road/rail areas come from
the Sentinel-2 classifier; optional OSM centerline length is reported separately and
is never converted into a legal road-width area.

WorldCover is used only as a **2021 reference baseline**, not as live imagery, a
protected-land boundary, or verified local truth. The app compares current Sentinel-2
Built-up predictions with WorldCover's non-built-up reference classes to identify
possible land-cover conversion candidates. A candidate is not a legal encroachment
finding; cadastral/public-land/right-of-way boundaries and field verification are
still required. The source remains `is_verified_truth = false` and is shown as
`reference_only` in the Data Sources page because it is a classified reference map.

**Attribution:** © ESA WorldCover project / Contains modified Copernicus Sentinel data
(2021) processed by ESA WorldCover consortium. **Licence:** CC BY 4.0. The published
76.7 % overall accuracy is a *global* validation figure; it is not a Mumbai-specific
per-pixel confidence and is not applied as one in the AOI score.

---

## 6. Dynamic World — catalogued, not queried

Google/WRI's 10 m near-real-time land-cover product is catalogued as an optional
independent cross-check. It is not queried by this deployment because its Earth Engine
access requires a registered project and service credentials, which are not configured
here. The runtime source state is `reference_only` and explicitly says that it was not
queried; no Dynamic World pixels are used in the AOI screen.

If GEE credentials were supplied, Dynamic World would be a genuine upgrade for the
Road/Built-up separation problem, since it is trained on far more labelled data than
this project could assemble.

---

## 7. Cadastral and planning data — the real gap

**Mumbai cadastral parcels.** Held by MCGM and the Revenue Department. Access is
through an authorised portal or RTI, is licence-restricted, and carries personal
information on holders. **Not obtained, and deliberately not simulated as if real.**

What the system does instead: it ships a 48-parcel **demonstration grid** with
realistic identifiers (`D036/1`, `CTS-D036`), realistic areas (1–18 ha) and realistic
geometry, stored under `parcel_sources.data_class = 'demonstration'` with
`is_demonstration = true` on every row. Every PDF prints this disclaimer; the UI shows
an amber banner; the API exposes `data_class` on every parcel.

**Why this is the right choice.** A parcel-overlap analysis needs parcel geometry to
be meaningful, and no lawful Mumbai parcel geometry was available. Using a labelled
synthetic grid demonstrates the *method* — real PostGIS intersection maths on real
change polygons — without asserting anything false about a real property. The
alternative (using OSM building footprints and calling them parcels) would have been
quietly misleading.

**Nanded cadastral sample.** A small public Maharashtra cadastral sample is retained
as `data_class = 'geometry_test'` purely as an importer test fixture for non-Mumbai
CRS handling. It is never used for Mumbai analysis and holds no personal data.

**DP2034.** The Mumbai development plan is published as a PDF. No georeferenced
vector layer is publicly obtainable. `planning_zones` therefore exists but is empty,
and **no planning-conflict claim is made anywhere in the system**. Georeferencing the
DP sheet-by-sheet is a legitimate but substantial separate project.

---

## 8. MyBMC Building ID — public SAC Buildings layer

The map's building lookup uses the publicly accessible MCGM GIS ArcGIS Feature Layer
[`SAC Buildings`](https://services8.arcgis.com/r6MmJtuWAzMawmJ8/ArcGIS/rest/services/SAC_Buildings/FeatureServer/0)
(item owner `gis_it_mcgm`). The citizen-facing entry point is the
[MyBMC Building ID portal](https://mybmcid.mcgm.gov.in/portal/apps/MyBMCID_BMCcitizen/).
The public layer contains polygon records and a `SAC_NUMBER` field, plus source fields
for name, address, ward, use/type, floors, unit count, construction, age and property
class. The public item does not state a data licence. The API requests one AOI page at
a time through the backend; it does not scrape the browser app or expose the source
layer's applicant, taxpayer, account-holder, licence-holder or editor/user fields.

**AOI semantics and limitations.** The selected AOI geometry comes from U-TRACE's
PostGIS record. Invalid polygon geometry is repaired with PostGIS `ST_MakeValid` for
the query only; the stored boundary is unchanged and the UI warns the operator. The
source query uses polygon `intersects`: a building footprint that crosses the AOI edge
is included. Pagination is explicit. Counts are raw source feature records, not a
verified unique-building total; some records have a blank SAC number,
and not every building or detail is necessarily covered. Values are source-reported,
may be incomplete or stale, and are not legal title, ownership, safety or compliance
findings. The layer is not a cadastral parcel map, and its attributes are not joined to
unit-level departmental permissions or tax accounts. No result is substituted from a
different AOI.

BMC's [official MyBMC Building ID explainer](https://portal.mcgm.gov.in/irj/portal/anonymous/MyBMC-Building-ID?guest_user=english)
describes MyBMC IDs as SAC-based; its [BUID note](https://portal.mcgm.gov.in/irj/go/km/docs/documents/Director%20IT/Upcoming%20Initiatives/BMC%20ID%20(BUID).pdf)
describes the 15-character SAC structure. As a second public GIS check, the API queries
[`IPVS_Building_SAC`](https://services8.arcgis.com/r6MmJtuWAzMawmJ8/ArcGIS/rest/services/IPVS_Building_SAC/FeatureServer/1),
a public layer tagged/snippeted “BUID/IPVS”. Its ArcGIS owner is also the owner of the
public [MCGM Property Lookup for ISarita app](https://mcgm.maps.arcgis.com/apps/webappviewer/index.html?id=3a5c0a98a75341b985c10700dec6c4b8),
whose web-map config exposes a Buildings query by the 11-character `SAC11` building
identifier. U-TRACE queries only `SAC_NUMBER` and polygon geometry from the IPVS layer,
then flags a feature only when both the full SAC value and polygon geometry match.

For AOI 31, all 388 SAC-bearing primary-layer features matched by SAC and exact polygon
geometry in IPVS; these features contained 330 distinct SAC values. This is useful
cross-layer consistency evidence, but the two services may share upstream records and
it is not an independent ground-truth check. It does **not** establish that either
layer is the MyBMC citizen app's backing service or that an individual value resolves
in that app. The citizen app endpoint could not be reached from this environment, so
the UI labels these as “BUID/IPVS match · portal not checked”. The buildings API now
also returns a top-level `portal_verification` object and per-feature
`portal_verification_status`; these explicitly report `not_configured` / `not_performed`
until a reachable, validated official portal endpoint is available. Both public items
omit an explicit licence; deployments should revalidate layer mapping and licence
before operational or bulk use.

---

## 9. Basemap tiles

Basemap imagery is **not analysis data** — it is a visual reference for the operator,
and nothing derived from it enters the database.

| Provider | Style | Licence | How it is served |
|---|---|---|---|
| OpenStreetMap standard | street map | ODbL 1.0 | `/api/tiles/osm/…` |
| OSM Humanitarian | street map | ODbL 1.0 | `/api/tiles/osm_hot/…` |
| Esri World Imagery | satellite | Esri/Maxar ToS | `/api/tiles/esri_imagery/…` |

Tiles are proxied through our own API rather than requested directly from the browser.
That is a deliberate engineering decision, not a convenience:

* A sandboxed preview iframe has **no external network**. Direct tile requests fail, and
  the failure is silent — the vector overlays still draw, so the page looks healthy
  while the user sees a black rectangle. Proxying removes the dependency entirely.
* The backend sends a correct `User-Agent`, which OSM's tile policy requires.
* Tiles are cached on disk, so panning is fast and repeat views cost nothing.
* A per-client rate limit (60 tiles / 10 s) keeps usage inside OSM's acceptable-use
  policy. **For real deployment, point the proxy at a commercial tile provider** — OSM's
  tile policy forbids bulk use of the volunteer-funded servers.

CARTO's dark style was removed: it returns HTTP 200 with an "API KEY REQUIRED"
watermark image, which a status-code check cannot detect. The dark basemap is OSM
raster inverted in CSS, so no key is required.

## Provenance rules applied throughout

1. **Every derived row points at its source.** Change regions reference two
   observation ids; discrepancies record the metric CRS, tolerance and model version
   used; reports reference the parcels and regions they describe.
2. **`is_verified_truth` is stored, not implied.** Any consumer can filter to
   authoritative data and will get nothing but the empty cadastral source.
3. **Missing data is labelled, not approximated.** No source is replaced by a guess
   and then presented as that source.
4. **Licences travel with the data.** ODbL attribution for OSM and geoBoundaries,
   Copernicus attribution for Sentinel-2, CC-BY for WorldCover — all displayed on the
   Data Sources page.
5. **No holder or account-owner data is stored.** The live MyBMC building lookup may
   display the public layer's building name, address and SAC number for the selected
   AOI, but these results are not persisted in U-TRACE and do not include taxpayer,
   account-holder, applicant, licence-holder or editor/user details.
