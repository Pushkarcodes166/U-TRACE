# Model Card — U-TRACE Land-Cover Classifier v3.0.0-city

Everything on this page was read from the trained artifact (`artifacts/models/v3.0.0-city/metrics.json`)
and the dataset manifest (`artifacts/landuse/utrace_weaklabel_v3_city_dataset/manifest.json`).
No figure here is estimated.

---

## 1. Model at a glance

| Field | Value |
|---|---|
| **Version** | `v3.0.0-city` (active) |
| **Task** | 5-class per-pixel land-cover classification |
| **Algorithm** | **Gradient Boosting** (scikit-learn `GradientBoostingClassifier`) |
| **Input** | 7 features per 10 m Sentinel-2 pixel |
| **Training rows** | 5,819 |
| **Validation rows** | 378 (`spatial_group` holdout: cells **28, 29**) |
| **Spatial macro-F1** | **0.7355** |
| **Spatial accuracy** | **0.8148** |
| **Cohen's κ** | **0.7340** |
| **Split** | Spatial — whole grid cells held out, never random pixels |
| **Labels** | Weak proxies (OSM buffers + spectral rule). **Not field truth** |
| **Artifact** | `artifacts/models/v3.0.0-city/model.joblib` |
| **Trained** | 2026-12-12 |

### Version history

| Version | Algorithm | Rows | Train areas | Macro-F1 | Accuracy | Note |
|---|---|---|---|---|---|---|
| v1.0.0-weaklabel | Gradient Boosting | 1,826 | 6 | 0.6521 | 0.8113 | first working model |
| v2.0.0-weaklabel | Random Forest | 4,068 | 18 | 0.7132 | 0.8803 | +12 areas |
| **v3.0.0-city** | **Gradient Boosting** | **5,819** | **30 city cells** | **0.7355** | 0.8148 | **city-wide grid** |

v3 has the best macro-F1. Its accuracy is lower than v2 because the validation cells
are different (tidal mudflats and port industry, not Dadar) — the honest comparison is
macro-F1, which is what the selector uses.

---

## 2. Which model and why

Five algorithms were trained on **identical data and an identical spatial split**, then
ranked by macro-F1:

| Rank | Algorithm | Macro-F1 | Accuracy | Cohen's κ |
|---|---|---|---|---|
| **1** | **Gradient Boosting** ✅ | **0.7355** | **0.8148** | **0.7340** |
| 2 | Random Forest | 0.7341 | 0.8069 | 0.7234 |
| 3 | Decision Tree | 0.6818 | 0.7275 | 0.6202 |
| 4 | SVM (RBF) | 0.6413 | 0.7989 | 0.7033 |
| 5 | KNN (k = 7) | 0.5807 | 0.7593 | 0.6463 |

**Why macro-F1 and not accuracy:** the classes are imbalanced (Water 3,031 rows vs
Railway 240). Accuracy is dominated by the big classes; macro-F1 weights every class
equally, so a model that ignores Railway cannot win. That is exactly the failure we
needed the metric to expose.

**Gradient Boosting vs Random Forest:** 1.4 thousandths apart in macro-F1 — statistically
a tie. Gradient Boosting wins on this split and is the shipped model; the selection rule
is "highest macro-F1, ties broken by accuracy", recorded in code rather than hardcoded.
Boosting also handles the narrow Railway margin better because it fits sequentially on
residuals rather than averaging independent trees.

Why not deep learning: 5,819 labelled samples per-pixel with weak labels cannot support
a CNN. A U-Net or a temporal transformer would be the right tool with real labels and
more dates — documented as future work, not faked.

---

## 3. Which dataset

| Field | Value |
|---|---|
| **Name** | `utrace_weaklabel_v3_city` |
| **Rows** | 6,197 samples (5,819 train + 378 validation) |
| **Source** | Sentinel-2 L2A surface reflectance, AWS Earth Search STAC (open, no key) |
| **Extent** | Mumbai city bbox `72.77–73.02 E, 18.87–19.28 N` (~28 × 45 km) |
| **Grid** | 2.2 km cells, clipped to Mumbai land → **30 cells** that contained imagery |
| **Samples/cell** | ≤ 240, chosen at random from cloud-masked valid pixels only |
| **Period** | 1 Jan – 31 Mar 2025 (single season) |
| **Scenes used** | `S2A_42QZF_20250101_0_L2A`, `S2A_42QZG_20250101_0_L2A` (+ others per cell) |
| **CSV** | `artifacts/landuse/utrace_weaklabel_v3_city_dataset/samples.csv` |
| **Manifest** | `.../manifest.json` |

### Class distribution (as sampled)

| Class | id | Rows | Share |
|---|---|---|---|
| Water | 5 | 3,031 | 48.9 % |
| Vegetation / Open Area | 4 | 1,267 | 20.4 % |
| Built-up | 1 | 1,171 | 18.9 % |
| Road | 2 | 488 | 7.9 % |
| Railway | 3 | 240 | 3.9 % |

Water dominates because Mumbai is a coastal city with creeks, mudflats and harbour.
This is *sampled area proportion*, not importance — and it is why macro-F1 is reported.

### How the grid was built

```
city bbox
  → 2.2 km grid (252 cells)
  → clip to the Mumbai district AOI, keep cells with >2% land  (30 cells)
  → per cell: 1 least-cloudy scene from the period, footprint must contain the cell
  → windowed COG read of B02/B03/B04/B08 + SCL at 10 m
  → SCL mask (drop cloud, shadow, cirrus, snow, no-data)
  → random sample of ≤240 valid pixels per cell
  → weak-label each pixel → write row
```

Clipping to land matters: a raw bbox grid over Mumbai is roughly half Arabian Sea, so
222 of 252 cells were open water and would have wasted downloads while flooding the
dataset with trivial Water pixels.

---

## 4. Which features — and why each one

Seven features per pixel. Raw bands are divided by 10,000 to give reflectance in [0, 1].

| # | Feature | Formula / band | Why it is there | v3 importance |
|---|---|---|---|---|
| 1 | **NDWI** | (B03 − B08) / (B03 + B08) | Separates water from everything. Creeks, mudflats and harbour water dominate Mumbai's outline. | **0.462** |
| 2 | **NDBI** | (B04 − B08) / (B04 + B08) | The primary built-up signal: SWIR-free proxy using red vs NIR, rises on concrete and roof. | **0.282** |
| 3 | **B04** | red reflectance | Bare soil, fresh concrete and dark roofs; disambiguates Built-up vs Vegetation where indices cancel. | **0.129** |
| 4 | **NDVI** | (B08 − B04) / (B08 + B04) | Vegetation, parks, mangroves, open ground. | **0.091** |
| 5 | **B08** | NIR reflectance | Absolute brightness; separates dry open land from shadowed built-up. | **0.021** |
| 6 | **B02** | blue reflectance | Haze/water turbidity and shadow behaviour. | **0.009** |
| 7 | **B03** | green reflectance | Turbid water and vegetation vigour; completes the NDWI denominator. | **0.007** |

**Why these and not more:** every feature is computable from a single Sentinel-2 L2A
scene with no external dependency, so inference never breaks because a third-party
index is missing. Nothing is imputed — cloudy pixels are dropped, never filled.

**What is missing and why:** SWIR (`B11`/`B12` at 20 m) would improve the built-up/soil
split, but mixing 10 m and 20 m grids introduces resampling error that costs more than
it gains at this scope. Sentinel-1 SAR would see through monsoon cloud — the correct
next addition, listed as future work.

### Feature importance, read honestly

NDWI + NDBI + B04 carry **87 %** of the model's decisions. That is consistent with what
Mumbai looks like from orbit: water, built-up and bare/red surfaces are the three things
that actually separate at 10 m.

The raw visible bands contribute almost nothing (B02 0.009, B03 0.007) *because* the
normalised indices already encode them as ratios — the indices absorb the band
information and are invariant to illumination, which is what makes the model transfer
between scenes.

---

## 5. Per-class performance (spatial holdout)

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| **Built-up** | 0.779 | **0.948** | **0.855** | 115 |
| Road | 0.630 | 0.433 | 0.513 | 67 |
| Railway | 0.400 | 0.294 | **0.339** | 34 |
| Vegetation / Open Area | 0.955 | 0.987 | 0.971 | 150 |
| Water | 1.000 | 1.000 | **1.000** | 12 |

### The Railway story, before and after

| | v2 (18 hand-picked areas) | v3 (30 city-wide cells) |
|---|---|---|
| Railway F1 | **0.0625** | **0.339** |
| Railway training rows | 197 | 240 |
| Railway support | 26 | 34 |
| Built-up F1 | 0.8426 | 0.855 |

A 5.4× improvement in Railway F1 came from a 22 % increase in Railway samples — because
those extra samples are drawn from the whole city, including the actual rail corridors
at Wadala, Kurla, Thane and the harbour line, instead of two hand-placed windows.

**Railway is still the weakest class (F1 0.34).** A rail corridor is narrow, linear and
surrounded by built-up fabric; at 10 m the pixel is dominated by the neighbouring roofs.
It is displayed with a low-confidence label and **is never used** to support a change or
encroachment conclusion. All analysis rests on **Built-up (F1 0.855)**.

Road also improved (F1 0.51 → presented as a middle-confidence class), which is the
expected benefit of sampling arterial carriageways across the entire city rather than
a few neighbourhoods.

---

## 6. Labelling — the honest caveat

No field-verified labels were available. Each pixel is labelled by a **deterministic,
documented rule**, applied in this order:

```
1. within 22 m of an OSM railway centreline        → Railway  (3)
2. within 18 m of an OSM road centreline
   AND NDVI < 0.35 AND NDWI ≤ 0.10                 → Road     (2)
3. NDWI > 0.10                                     → Water    (5)
4. NDVI > 0.35 AND NDBI < 0.00                     → Vegetation (4)
5. NDBI > 0.00 OR NDVI < 0.15                      → Built-up (1)
6. otherwise                                       → ambiguous, dropped
```

Every row carries `label_source`, `label_is_verified = false` and a `label_caveat`
string. The dataset manifest carries `label_is_verified_truth: false`.

**Therefore:** 0.7355 macro-F1 means *the model reproduces the labelling rule on unseen
ground*, i.e. internal consistency and relative ranking. It is **not** agreement with
reality. A model can score 0.90 against a rule and still be wrong about the city.

OSM data: © OpenStreetMap contributors, ODbL 1.0 — 11,473 road centrelines and 2,106
rail centrelines fetched in **one** city-wide Overpass query (not 693 tiled requests).

---

## 7. Splitting — why spatial

`spatial_group` = the grid cell. Validation holds out **two whole cells (28, 29)**.

A random 80/20 pixel split would put pixels from the same street corner in both halves.
Sentinel-2 pixels are strongly autocorrelated, so that leaks information and inflates
every metric — the classic way to report a 0.98 that cannot survive a new neighbourhood.
Holding out whole cells makes the reported number an actual generalisation estimate, and
causes the honest drop you see between training and holdout.

---

## 8. Reproducing

```bash
cd backend

# 1. rebuild the city-wide dataset (resumable; ~30 min from scratch, cached after)
python scripts/build_city_dataset.py --per-cell 240
#    quick subset:  python scripts/build_city_dataset.py --cells 8 --per-cell 120

# 2. train, compare 5 algorithms, register and activate
python scripts/train_model.py v3.0.0-city --dataset v3

# 3. inspect
curl -s localhost:8000/api/models/active/performance | python -m json.tool
```

Training is deliberately a **CLI operation**, never an API endpoint. `POST
/api/models/retrain` returns 202 with instructions rather than training in-process, so
every model on record was produced by an auditable, reproducible command.

---

## 9. Limitations of this model

1. **Weak labels, not truth.** The number to trust is the *relative ranking*, and the
   per-class breakdown — not the headline.
2. **One season.** Jan–Mar 2025. Monsoon and post-monsoon reflectance are unmeasured.
3. **One city.** Trained on Mumbai; using it on another city is out of scope.
4. **10 m resolution.** Cannot resolve individual buildings. Output is *apparent
   built-up regions*, never footprints.
5. **Railway remains weak (0.34).** Displayed, never load-bearing.
6. **Small holdout.** 378 validation rows / 2 cells → the metric carries real variance.
7. **Water dominance.** 49 % of samples are water; macro-F1 compensates but the model is
   optimised on a class that is easy to get right.
8. **No SWIR, no SAR.** Both would help materially; neither is included.
