# The U-TRACE Algorithms

U-TRACE now has two distinct workflows. The **14-stage temporal-change / parcel-review
pipeline** is documented below. The newer **AOI Intelligence screen** is described in
a separate section after it; that screen produces possible land-cover-conversion
candidates and does not create parcel discrepancies or legal findings.

Both paths expose source/model provenance and score definitions. Candidate areas and
model scores are not verified truth, and no output establishes legal encroachment.

---

## Stage map

| # | Stage | Implementation | Persisted to |
|---|---|---|---|
| 1 | Observation acquisition | `services/satellite.py` | `satellite_observations` |
| 2 | Land-cover prediction | `services/classify.py` | `landuse_predictions` |
| 3 | Temporal comparison | `services/change.py::compare` | (in memory) |
| 4 | Candidate region generation | `change.py::vectorise_changes` | (in memory) |
| 5 | Geometry validation | `geo.py::clean_geometry` | (with candidates) |
| 6 | Region identity matching | deferred — see §11 | — |
| 7 | Expansion / split / merge | partial — see §11 | — |
| 8 | Persistence calculation | `change.py`, intermediate date | `change_regions.persistence_score` |
| 9 | Confidence & uncertainty | `change.py` factors | `change_regions.confidence_factors` |
| 10 | Parcel & planning comparison | `services/parcels.py` | `discrepancy_results` |
| 11 | Evidence fusion | `routers/evidence.py` | `evidence` |
| 12 | Discrepancy classification | status rule, §7 | `discrepancy_results.status` |
| 13 | Human verification | `routers/evidence.py` | `verification_history` |
| 14 | Reporting | `services/reporting.py` | `generated_reports` |

---

## 1. Observation acquisition

```
bbox = AOI envelope
STAC POST /search  {collection: sentinel-2-l2a, bbox, datetime, eo:cloud_cover < N}
   → normalise items (id, platform, datetime, cloud, band hrefs, footprint)
   → group by calendar month
   → per month choose the scene whose footprint CONTAINS the AOI centre,
     tie-broken by cloud cover
   → keep earliest and latest month as the temporal pair
rasterio windowed read of B02,B03,B04,B08,SCL over the bbox, decimated to ≤400 px/axis
   → reflectances ÷ 10000
   → output transform RE-DERIVED for the decimated grid (not assumed to be 10 m)
   → cached as .npz + metadata JSON
```

This describes the satellite acquisition path. AOI Intelligence also searches its
selected lookback window, reports the latest suitable scene, and uses a prior scene
only when it is at least 30 days earlier; see the companion workflow below.

Why the footprint test matters: the bbox straddles two MGRS tiles (42QZG and 43QBB).
Taking the least-cloudy scene per month without the containment test selected a tile
covering the bbox only at its edge, which would have produced a partially empty read.

## 2. Land-cover prediction

```
features = {B02, B03, B04, B08, NDVI, NDWI, NDBI}
valid    = SCL ∉ {0,1,3,8,9,10,11}  ∧  pixel inside AOI polygon
classes  = model.predict(features[valid])
conf     = maximum predict_proba class score (uncalibrated)
area     = class_pixels × (true output pixel area)
```

Area sanity check: class totals are computed on the AOI mask using the actual output
pixel area and compared with the AOI's PostGIS metric area. The API returns a separate
distribution per observation; those totals are not additive across observations. AOI
Intelligence also reports scene/valid-pixel coverage so unobserved cells are not
silently treated as classified.

## 3. Temporal comparison

Only pixels that are **valid AND confident on both dates** participate:

```
valid = valid_earlier ∧ valid_later ∧ conf_earlier ≥ 0.60 ∧ conf_later ≥ 0.60
b1 = clean(earlier == Built-up ∧ valid)
b2 = clean(later   == Built-up ∧ valid)
```

`clean()` fills single-pixel holes and removes single-pixel speckle. It deliberately
does **not** apply a 3×3 morphological opening: that erases any built-up block
thinner than three pixels, which is exactly the small structure the system exists to
find. Discarding small regions is the job of the minimum mapping unit, in m², later.

Derived masks:

| Mask | Definition |
|---|---|
| `newly_detected_builtup` | b2 ∧ ¬b1, not adjacent to an existing built-up core |
| `expanded_builtup` | b2 ∧ ¬b1, within 2·tolerance px of a built-up core |
| `persistent_builtup` | b1 ∧ b2 (reported separately; never treated as a discrepancy) |
| `removed_builtup` | b1 ∧ ¬b2 |
| `uncertain_change` | class flip where either classifier was unsure (conf < 0.55) |

## 4–5. Vectorisation and geometry validation

```
per mask → rasterio.features.shapes → shapely polygon
        → simplify(tolerance_m / 2)
        → to MultiPolygon
        → ST_Area in the metric CRS
        → discard if area < minimum mapping unit (default 500 m²)
        → WGS84 for storage, metric for measurement
```

`clean_geometry` repairs invalid rings with `buffer(0)`, logs the original validity
error, and flags slivers below 1 m². Nothing is silently dropped: the repair note is
persisted.

## 8–9. Confidence and uncertainty

For each surviving polygon, factors are measured over that polygon's own pixels:

```
classifier_confidence   = mean(max-class model score, uncalibrated) over the polygon
persistence_overlap     = fraction of the polygon also built-up on an intermediate date
                          (0.5 neutral prior when no intermediate scene is used)
valid_pixel_fraction    = cloud-free fraction inside the polygon
area_factor             = min(1, area / (5 × MMU))

confidence = 0.45·classifier_confidence
           + 0.25·persistence_overlap
           + 0.20·valid_pixel_fraction
           + 0.10·area_factor
```

Significance gate, applied before scoring:

```
mean(classifier_confidence) ≥ 0.62   AND   area ≥ 2 × MMU
```

A candidate failing either test is discarded. The gate thresholds are stored inside
`confidence_factors` alongside the measured factors, so a reviewer can see both what was
measured and what standard it had to clear. Real stored example
(`change_regions.id = 2190`): `classifier_confidence` 0.798, `valid_pixel_fraction` 0.64,
`persistence_overlap` 0.5, `area_factor` 1.0, area 7,699.3 m².

Note the consequence of `valid_pixel_fraction` 0.64: over a third of this polygon was
cloud-affected, which pulls its confidence down to ~0.71 and is precisely why a mostly
cloudy scene produces candidates that rank lower rather than being silently trusted.

Why this shape: each term answers a distinct question — "was the classifier sure?",
"did the change persist?", "was the pixel actually observable?", "is it big enough to
mean anything?". A single blended number could not be defended under questioning.

## 10. Parcel and planning comparison

```sql
-- metric CRS from the parcel's location (EPSG:32643 for Mumbai)
WITH p AS (SELECT geom, ST_Transform(geom, 32643) AS gm FROM land_parcels WHERE id = :pid),
     c AS (SELECT id, ST_Transform(geom, 32643) AS gm FROM change_regions WHERE id = ANY(:ids))
SELECT ST_Area(ST_Intersection(p.gm, c.gm))                    AS overlap_sqm,
       ST_Area(ST_Intersection(p.gm, ST_Buffer(c.gm, :tol)))   AS overlap_tolerance_sqm,
       ST_Distance(p.gm, c.gm)                                 AS distance_m
  FROM p JOIN c ON ST_Intersects(p.gm, ST_Buffer(c.gm, :tol));
```

Only `newly_detected_builtup`, `expanded_builtup` and `uncertain_change` regions are
eligible. `persistent_builtup` is existing development and is **excluded** — an early
build wrongly reported 244 discrepancies against persistent built-up; that was a
semantic bug, not a maths bug, and is now prevented in code.

`affected_pct = 100 × overlap_area_sqm / parcel_area_sqm`, both in the same metric CRS.

Repeated analysis for the same parcel deletes its previous overlap rows first, so the
register is idempotent: re-running gives the same count, not duplicates.

## 12. Discrepancy classification

| Condition | Status |
|---|---|
| no intersect ≥ MMU | `no_detected_overlap` |
| overlap < MMU | `insufficient_data` |
| confidence ≥ 0.60 **and** affected ≥ 1.0 % | `potential_discrepancy` |
| otherwise | `pending_review` |

These are **review states**, not verdicts. No rule in this pipeline produces
"encroachment" as a status.

## 13. Human verification

A reviewer records a decision through `/api/verification`. The system:

1. reads the current status,
2. writes the new status,
3. appends to `verification_history` (previous → new, decision, reviewer, notes, time),
4. appends to `region_history` for change regions,
5. opens an investigation case if the decision is `request_investigation`,
6. writes an `audit_log` row.

History is append-only. A decision is never edited or deleted.

## 14. Reporting

Reports are generated from live queries, not from cached values, so a report always
reflects the database at generation time. They separate:

* machine-derived candidates (section 4),
* evidence with quality weights (section 5),
* human verification (section 6) — and if there is none, they say so explicitly.

---

## AOI Intelligence — separate conversion-screen workflow

The AOI page uses a dedicated async worker rather than the parcel discrepancy stages:

```text
POST /api/aoi/{aoi_id}/analysis/run
  → select latest suitable Sentinel-2 L2A scene(s) from STAC
  → classify latest and, if available, a prior scene ≥30 days earlier
  → read intersecting ESA WorldCover 2021 v200 COG tile(s)
  → current Built-up ∩ WorldCover non-built-up
  → if the pair exists, additionally require prior model class != Built-up
  → retain candidate pixels, polygonise all connected patches, tag the 500 m² MMU, save the full screen in job JSON
GET /api/satellite/jobs/{job_id}
GET /api/aoi/{aoi_id}/analysis/latest
```

Default classifier-score threshold is 0.60 and the mapped-size minimum is 500 m².
Candidate pixel area and connected patches below that threshold remain in the screen and
map; the response reports mapped-area totals separately. When WorldCover is unavailable
but a usable temporal pair exists, the worker can report
a Sentinel-only recent-change screen with a warning. When neither reference nor a
usable pair exists, it reports `not_assessable` rather than fabricating a baseline.
WorldCover is a static 2021 reference and has no standalone Road class; road/rail areas
come from the Sentinel classifier, while optional OSM centerline length is reported
separately.

The candidate score is the area-weighted mean of the classifier's uncalibrated
max-class score on candidate pixels. With a temporal pair, each pixel uses the lower of
the latest and earlier max-class scores. The model uses weak-label proxy training data;
this value is not field-validated accuracy or a probability of legal encroachment.
Candidate geometries remain in the AOI job result and are not written as parcel
`discrepancy_results`.

Verified current-code AOI #2 run (job 71): the latest scene was
`S2C_43QBB_20261212_0_L2A` (2026-12-12), valid Sentinel coverage 99.98%, WorldCover
coverage 100%, and comparison coverage 100%. It returned 51,649.4 m² across 509
candidate pixels / 203 raw patches; 27,701.9 m² across 14 patches met the 500 m² MMU,
while 23,947.05 m² across 189 sub-MMU patches remained visible. The mean uncalibrated
score on candidate pixels was 75.0%. This is a reproducible screen snapshot, not an
accuracy or legal finding.

---

## 15. Deferred stages — stated honestly

**Region identity matching (stage 6) and split/merge lineage (stage 7) are
incomplete.** The schema supports them (`region_lineage`, `region_history` with
`split`/`merge`/`expansion` relations) and `region_history` is written on detection
and status change, but no matcher currently links a region across three or more
observation dates.

What this means in practice: the system correctly answers "what changed between date
A and date B", and it tracks a candidate's review history. It does not yet answer
"this polygon is the same physical structure it was in the previous epoch, which has
since expanded".

Implementing it requires an overlapping-area matcher over ≥3 dates plus a persistence
trajectory — a well-scoped next milestone, not a hidden gap.

Planning-layer comparison (the second half of stage 10) is likewise **not active**,
because no georeferenced DP2034 zone layer could be obtained. `planning_zones` exists
and is empty; no planning-conflict claim is made anywhere in the system.

---

## Determinism

Given the same cached scenes, the same model artifact and the same parameters, the
pipeline is deterministic: no random sampling in inference, no wall-clock dependence
in the scoring, and all thresholds live in configuration or documented constants.
