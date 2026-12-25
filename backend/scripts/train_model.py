"""Train and register the U-TRACE land-cover model.

usage:
  python scripts/train_model.py v3.0.0-city --dataset v3
  python scripts/train_model.py v2.0.1 --dataset v2      # the older 18-area set

The dataset is selectable because the city-wide (v3) and the original 18-area (v2)
datasets coexist; hardcoding one path made the other unreachable.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.services import trainer
from app.config import ARTIFACT_DIR

DATASETS = {
    "v2": ARTIFACT_DIR / "landuse" / "utrace_weaklabel_v2_dataset" / "samples.csv",
    "v3": ARTIFACT_DIR / "landuse" / "utrace_weaklabel_v3_city_dataset" / "samples.csv",
}

tag = sys.argv[1] if len(sys.argv) > 1 else "v1.0.0-weaklabel"
which = "v2"
if "--dataset" in sys.argv:
    which = sys.argv[sys.argv.index("--dataset") + 1]
csv = DATASETS[which]
if not csv.exists():
    raise SystemExit(f"dataset {which} not found at {csv}\n"
                     f"build it with: python scripts/build_city_dataset.py")
print(f"dataset : {which}  ({csv})")
print(f"rows    : {sum(1 for _ in csv.open()) - 1}")
m = trainer.train(tag, csv)
print("BEST:", m["algorithm"], "| spatial macro-F1:", m["metrics_spatial_holdout"]["macro_f1"],
      "| acc:", m["metrics_spatial_holdout"]["accuracy"], "| rows:", m["training_rows"])
print("comparison:", {k: v.get("macro_f1") for k, v in m["candidate_comparison"].items()})
print("registry_id:", m.get("registry_id"))
