# Limitation Register

Every limitation that affected a design decision, with what it means in practice.
Nothing here is a formality; each item is visible somewhere in the running system.

---

## A. Data availability

### A1. No authoritative Mumbai cadastral parcels  *(most consequential)*
No authorised MCGM / Revenue Department parcel geometry was obtainable. Access is
licence-restricted and carries holder personal information.

**What this means.** Parcel-level analysis runs on a 48-parcel **demonstration grid**
with realistic identifiers and areas. The geometry is synthetic. The overlap maths on
it is real.

**How it is disclosed.** `parcel_sources.data_class = 'demonstration'`,
`land_parcels.is_demonstration = true`, amber UI banner, disclaimer on every PDF, an
explicit "what is not available" card on the Data Sources page.

**What it would take.** A data-sharing agreement for cadastral GIS extracts, or an
RTI-obtained extract processed through the existing importer (`data_class:
'authoritative_cadastral'`). The importer, schema and analysis all accept that class
unchanged — no code change would be needed.

### A2. No georeferenced DP2034 planning layer
The Mumbai development plan is PDF-only. `planning_zones` exists and is empty.
**No planning-conflict claim is made anywhere in the system.**

### A3. Google Earth Engine not used
Requires a registered project and service credentials. Sentinel-2 L2A is obtained from
the open AWS Earth Search STAC catalogue instead. Dynamic World remains catalogued as
`reference_only` and is explicitly marked as not queried by this deployment.

### A4. No parcel ownership, tenure or title data
By design and by policy. No personal, holder or taxpayer information exists in the
schema or any dataset.

---

## B. Remote sensing physics

### B1. 10 m resolution cannot resolve individual buildings
Each pixel carries a mixture of surfaces. Output is *apparent built-up regions*, never
surveyed footprints. No claim of a "building" is made — the wording is always
"region".

### B2. Railway remains the weakest class (v3 F1 0.339)
A rail corridor is narrow, linear and almost entirely enclosed by built-up fabric, so a
10 m pixel is dominated by the surrounding roofscape. The v3 spatial holdout has 34
Railway examples; Road F1 is 0.513. The model still cannot resolve many narrow linear
features.

**Mitigation.** The temporal change workflow relies on Built-up only (F1 0.855). The
AOI screen also uses the Built-up class; Railway is displayed but never used as
encroachment evidence. No claim is made about construction near a rail corridor.

### B3. Mixed pixels, shadows and seasonality
Pixels at an edge are mixtures. High-rise shadow depresses NDVI. Monsoon and dry-season
reflectance differ. Mitigation: viability gates, confidence weighting, and a
documented preference for same-season comparisons. Not eliminated.

### B4. Short/uneven observation history
The AOI Intelligence workflow selects the latest suitable scene in the requested
lookback window and uses a prior scene only when it is at least 30 days earlier. A pair
can still be too close, seasonally mismatched or incomplete to characterise urban
trajectories. Three or more dates and repeated seasonal composites would be needed for
robust growth/persistence analysis.

### B5. Scene seam across MGRS tiles
The AOI straddles tiles 42QZG and 43QBB; footprint containment is enforced to prevent a
tile-edge read. Residual radiometric differences between tiles are not corrected.

### B6. No atmospheric or BRDF correction beyond L2A
L2A provides surface reflectance. No additional harmonisation was applied across dates
or platforms (2A vs 2B vs 2C).

### B7. ESA WorldCover is a 2021 static baseline, not live truth
The AOI screen compares a newer Sentinel-2 Built-up prediction with the 2021 WorldCover
class. WorldCover's published 76.7% overall accuracy is global, not Mumbai-specific;
there is no local per-pixel certainty layer used in the candidate score. The map has no
separate Road class and is not a protected-land or cadastral boundary. Where the metric
working grid is coarser than 10 m, the UI reports its actual resolution.

---

## C. Model and labels

### C1. All labels are weak proxies, not verified truth
Labels come from NDVI/NDWI/NDBI thresholds plus OSM road/rail buffers. The active v3
spatial-holdout metrics (Built-up F1 0.855, macro-F1 0.7355, accuracy 0.8148) measure
agreement with those proxy labels. They are **not** accuracy against reality, and the
system says so.

### C2. Training data is one season, one city
30 Mumbai land cells, Jan–Mar 2025. Performance outside Mumbai, or in other seasons, is
unmeasured.

### C3. Class imbalance
The v3 dataset has 3,031 Water samples vs 240 Railway samples. Macro-F1 is reported
because overall accuracy flatters majority classes.

### C4. Spatial split used, small holdout
Validation holds out whole grid cells 28 and 29 from the 30-cell dataset, preventing
pixel-level leakage. The holdout has 378 samples / 2 cells, so metrics carry meaningful
variance.

### C5. Confidence scores are not calibrated probabilities
The classifier's `predict_proba` maxima are not calibration-tested. The AOI screen's
confidence is the area-weighted mean max-class score over mapped candidate pixels; if
a temporal pair is used, the score for each pixel is the lower max-class score from the
two dates. A displayed "0.72" means a 0.72 model score, not "72% likely correct" and
certainly not a 72% probability of illegal occupation. Temporal change confidence
factors are also heuristic, not calibrated.

---

## D. Geometry and measurement

### D1. Area must be computed in a projected CRS
`ST_Area` in EPSG:4326 returns square degrees. Every area in this system uses
`ST_Transform(..., 32643)`. Enforced in code and asserted by
`tests/test_database.py::test_metric_area_differs_from_degree_area_at_database_level`.

### D2. 2 m tolerance is a buffer, not a survey allowance
It absorbs georeferencing and raster-edge error between a change polygon and a parcel
edge. It is **not** a legal setback, easement or margin.

### D3. Simplified boundaries
Change polygons are simplified by tolerance/2 to reduce vertex count, which slightly
alters small-region area. Documented in the vectorisation stage.

### D4. AOI boundary is provisional
geoBoundaries ADM2 is crowd-derived, not the legal municipal limit. No area statistic
is presented as an official municipal figure.

---

## E. Algorithmic scope

### E1. Region identity matching and lineage are incomplete
`region_lineage` exists and is indexed, but no matcher currently links a region across
three or more dates. The system answers "what changed between A and B" and tracks review
history, but not "this is the same structure, now expanded".

### E2. No change-trajectory or growth model
No forecasting, no rate estimation, no time-series decomposition.

### E3. Demonstrations less obvious in dense fabric
Dense low-rise settlements change subtly at 10 m. Under-representation of such change in
the candidate register is a known behaviour, not a modelling choice.

### E4. AOI screen detects conversion candidates, not encroachment
The new AOI screen measures current Built-up pixels over ESA WorldCover 2021
non-built-up reference classes. With a suitable prior Sentinel-2 scene it further
requires a recent non-built-up → Built-up model transition. The result is labelled a
possible conversion candidate, not an encroachment finding. The parcel workflow remains
a separate intersection against available parcel geometry (currently demonstration
parcels only); neither workflow can determine illegality.

---

## F. Legal and procedural

### F1. A spatial overlap is not a finding of illegal occupation
Overlap of a change candidate with a parcel means *this mapped area changed and that
parcel geometry covers it*. Possible explanations include permitted construction,
boundary error, classification error, mapping offset, or a change on a neighbouring
plot. The overlap alone cannot establish ownership, authority or illegality.

### F2. `verified_overlap` is an internal reviewer state
It records that a human confirmed an overlap **on screen**. It is not a legal
determination, not a title finding and not an enforcement notice.

### F3. No legal cadastral authority
Areas and boundaries are computed for analysis only. They are not a cadastral survey and
carry no legal weight.

---

## G. Operational

### G1. No authentication
Single-analyst deployment. Every write records an `actor` string; there is no
authentication or authorisation.

### G2. Report files are on local disk
`generated_reports.file_path` points at the local filesystem. Deleting the files
produces `410 Gone` on download. No object storage.

### G3. Third-party dependency
Acquisition depends on the AWS Earth Search STAC API, OSM for labels, and keyless tile
hosts for basemaps. All can fail or rate-limit; failures are surfaced with messages but
cannot be prevented.

### G4. Tested at 11 km²
District-scale (100 km²+) throughput and memory behaviour are unmeasured.

### G5. Chromium-only browser testing
No Firefox, Safari or mobile verification.

### G6. No accessibility audit
No screen-reader, contrast or keyboard-navigation audit was performed.

---

## How limitations are surfaced in the product

| Limitation | Where the user sees it |
|---|---|
| Synthetic parcels | amber banner, `DEMO` badge, PDF footer, API `data_class` |
| Proxy labels | dashboard note, model page, `is_proxy_label` flag in the API |
| Weak Railway / Road classes | model page and AOI Intelligence warnings |
| WorldCover baseline year/classes | AOI Intelligence provenance and reference table |
| Uncalibrated screening score | permanent AOI warning and score definition |
| No planning layer | "What is NOT available" card |
| Provisional AOI | label on the AOI selector |
| Not a legal finding | report header/footer, review page, change page |
| Incomplete lineage | stated in this document and in `UTRACE_ALGORITHM.md` §11 |

Nothing in this register is disclosed only in documentation. Each item is also visible
in the running application, and several are enforced by tests.
