# U-TRACE Documentation

**Urban Terrain, Remote-sensing and Encroachment Analysis & Change Evaluation System**

Start here. Each document is written from the executed system, not from intent.

---

## Read in this order

| # | Document | Read it when |
|---|---|---|
| 1 | [../README.md](../README.md) | first — what works, what does not, how to run it |
| 2 | [SETUP_GUIDE.md](SETUP_GUIDE.md) | installing, configuring, troubleshooting |
| 3 | [DEMO_GUIDE.md](DEMO_GUIDE.md) | running the 18-step demonstration |
| 4 | [LIMITATIONS.md](LIMITATIONS.md) | **before believing any number the system produces** |

Then, by interest:

| Document | Contents |
|---|---|
| [PROJECT_ARCHITECTURE.md](PROJECT_ARCHITECTURE.md) | components, data flow, design decisions and their costs |
| [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) | all 25 tables, columns, constraints, indexes |
| [DATA_SOURCES.md](DATA_SOURCES.md) | every source, its licence, how it was obtained, what it cannot do |
| [**MODEL_CARD.md**](MODEL_CARD.md) | **active model, dataset, features, per-class metrics, version history** |
| [ML_METHODOLOGY.md](ML_METHODOLOGY.md) | features, weak labelling, spatial splits, measured metrics |
| [UTRACE_ALGORITHM.md](UTRACE_ALGORITHM.md) | the 14-stage parcel/change pipeline plus AOI conversion screen and score semantics |
| [API_DOCUMENTATION.md](API_DOCUMENTATION.md) | endpoint reference with real request/response examples |
| [TEST_REPORT.md](TEST_REPORT.md) | current verification — 81 backend tests, 43 frontend tests, production build, Playwright smoke test and per-AOI live API spot-check |
| [IMPLEMENTATION_PROGRESS.md](IMPLEMENTATION_PROGRESS.md) | build order, defects found and fixed, what remains open |

---

## The four numbers that matter

| Quantity | Value | Meaning |
|---|---|---|
| Spatial macro-F1 | **0.7355** | v3 city-wide model, agreement with weak labels on held-out cells |
| Built-up F1 | **0.855** | the class all change and encroachment analysis rests on |
| Railway F1 | **0.339** | weakest class (was 0.0625); displayed, never used for a conclusion |
| Training data | **6,197 rows** | whole-Mumbai 2.2 km grid, 30 land cells, real Sentinel-2 pixels |

Machine-derived candidates requiring human verification. Not legal determinations.

---

## Three things to know before reading any figure

1. **Parcel geometry is synthetic.** No authorised Mumbai cadastral extract exists.
   The 48-parcel grid is labelled `demonstration` in the database, in the UI and on
   every PDF. The overlap mathematics on it is real.
2. **Labels are weak proxies.** Road/rail proximity plus spectral indices, not field
   survey. Metrics measure self-consistency and relative ranking.
3. **An overlap is not an encroachment.** It means an area changed and a parcel covers
   it. Permitted work, boundary error and classification error are plausible alternative
   explanations; the map alone cannot establish legal status.
