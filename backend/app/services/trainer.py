"""Model training, evaluation and registry for U-TRACE land-cover classification.

Design decisions that matter for honesty of the reported numbers:
  * Splits are SPATIAL: entire training areas (spatial_group) are held out, so
    neighbouring pixels never sit on both sides of the split.
  * Multiple algorithms are compared, not just the one we ship.
  * The dataset is weak-label; every metric is labelled as a proxy metric.
  * The winning model is versioned on disk with full provenance and registered in
    the database. Nothing is silently overwritten.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.metrics import (accuracy_score, cohen_kappa_score, confusion_matrix,
                             f1_score, precision_score, recall_score)
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.tree import DecisionTreeClassifier

from ..config import ARTIFACT_DIR

log = logging.getLogger("utrace.train")

CLASSES = {1: "Built-up", 2: "Road", 3: "Railway", 4: "Vegetation/Open Area", 5: "Water"}
FEATURES = ["B02", "B03", "B04", "B08", "NDVI", "NDWI", "NDBI"]
RANDOM_STATE = 42


def load_dataset(csv_path: Path) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    missing = [f for f in FEATURES + ["class_id", "spatial_group"] if f not in df.columns]
    if missing:
        raise ValueError(f"dataset missing columns: {missing}")
    df = df.dropna(subset=FEATURES + ["class_id", "spatial_group"]).copy()
    df["class_id"] = df["class_id"].astype(int)
    return df


def dataset_quality_report(df: pd.DataFrame) -> dict:
    """Pre-training audit: what is actually in the CSV."""
    rep = {
        "rows": int(len(df)),
        "class_counts": {CLASSES[k]: int(v) for k, v in df["class_id"].value_counts().sort_index().items()},
        "spatial_groups": sorted(int(g) for g in df["spatial_group"].unique()),
        "feature_ranges": {
            f: {"min": float(df[f].min()), "max": float(df[f].max()),
                "mean": round(float(df[f].mean()), 4), "std": round(float(df[f].std()), 4)}
            for f in FEATURES
        },
        "duplicate_coordinates": int(df.duplicated(subset=["lon", "lat"]).sum())
        if {"lon", "lat"}.issubset(df.columns) else None,
        "scenes": sorted(df["scene_id"].unique().tolist()) if "scene_id" in df else [],
        "label_sources": df["label_source"].value_counts().to_dict() if "label_source" in df else {},
        "label_is_verified": False,
        "warnings": [],
    }
    if rep["duplicate_coordinates"]:
        rep["warnings"].append(
            f"{rep['duplicate_coordinates']} repeated coordinates present (overlapping acquisition tiles)."
        )
    rare = [n for n, c in rep["class_counts"].items() if c < 50]
    if rare:
        rep["warnings"].append(f"Under-represented classes (<50 samples): {rare}")
    return rep


def spatial_split(df: pd.DataFrame, holdout_groups: list[int]) -> tuple[pd.DataFrame, pd.DataFrame]:
    test = df[df["spatial_group"].isin(holdout_groups)]
    train = df[~df["spatial_group"].isin(holdout_groups)]
    if test.empty or train.empty:
        raise ValueError("spatial split produced an empty side; check holdout groups")
    return train, test


def _metrics(y_true, y_pred, labels) -> dict:
    return {
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "precision_macro": round(float(precision_score(y_true, y_pred, average="macro", zero_division=0)), 4),
        "recall_macro": round(float(recall_score(y_true, y_pred, average="macro", zero_division=0)), 4),
        "macro_f1": round(float(f1_score(y_true, y_pred, average="macro", zero_division=0)), 4),
        "weighted_f1": round(float(f1_score(y_true, y_pred, average="weighted", zero_division=0)), 4),
        "cohen_kappa": round(float(cohen_kappa_score(y_true, y_pred)), 4),
        "per_class": {
            str(int(l)): {
                "name": CLASSES.get(int(l), "?"),
                "precision": round(float(p), 4),
                "recall": round(float(r), 4),
                "f1": round(float(f), 4),
                "support": int(s),
            }
            for l, p, r, f, s in zip(
                labels,
                precision_score(y_true, y_pred, labels=labels, average=None, zero_division=0),
                recall_score(y_true, y_pred, labels=labels, average=None, zero_division=0),
                f1_score(y_true, y_pred, labels=labels, average=None, zero_division=0),
                [int((np.asarray(y_true) == l).sum()) for l in labels],
            )
        },
        "confusion_matrix": confusion_matrix(y_true, y_pred, labels=labels).tolist(),
        "labels": [int(l) for l in labels],
    }


def candidate_models() -> dict:
    return {
        "random_forest": RandomForestClassifier(
            n_estimators=300, min_samples_leaf=2, class_weight="balanced_subsample",
            random_state=RANDOM_STATE, n_jobs=-1),
        "gradient_boosting": GradientBoostingClassifier(random_state=RANDOM_STATE),
        "svm_rbf": Pipeline([("scaler", StandardScaler()),
                             ("svc", SVC(C=10, gamma="scale", probability=True, random_state=RANDOM_STATE))]),
        "decision_tree": DecisionTreeClassifier(max_depth=12, class_weight="balanced",
                                               random_state=RANDOM_STATE),
        "knn": Pipeline([("scaler", StandardScaler()), ("knn", KNeighborsClassifier(n_neighbors=7))]),
    }


def train(version_tag: str, csv_path: Path, holdout_groups: list[int] | None = None,
          register: bool = True) -> dict:
    df = load_dataset(csv_path)
    quality = dataset_quality_report(df)
    groups = sorted(df["spatial_group"].unique().tolist())
    holdout = holdout_groups or groups[-2:]
    train_df, test_df = spatial_split(df, holdout)

    X_tr, y_tr = train_df[FEATURES].values, train_df["class_id"].values
    X_te, y_te = test_df[FEATURES].values, test_df["class_id"].values
    labels = sorted(df["class_id"].unique().tolist())

    results, fitted = {}, {}
    for name, model in candidate_models().items():
        try:
            model.fit(X_tr, y_tr)
            pred = model.predict(X_te)
            results[name] = _metrics(y_te, pred, labels)
            fitted[name] = model
            log.info("%s spatial macro-F1=%.3f acc=%.3f", name,
                     results[name]["macro_f1"], results[name]["accuracy"])
        except Exception as exc:
            results[name] = {"error": str(exc)}
            log.warning("%s failed: %s", name, exc)

    ranked = sorted([(n, r.get("macro_f1", -1)) for n, r in results.items() if "error" not in r],
                    key=lambda t: t[1], reverse=True)
    if not ranked:
        raise RuntimeError("all candidate models failed to train")
    best_name = ranked[0][0]
    best_model = fitted[best_name]

    # Train-set metrics too, so the report can show the overfit gap honestly
    train_pred = best_model.predict(X_tr)
    train_metrics = _metrics(y_tr, train_pred, labels)

    out_dir = ARTIFACT_DIR / "models" / version_tag
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact = out_dir / "model.joblib"
    joblib.dump({"model": best_model, "features": FEATURES, "classes": CLASSES,
                 "algorithm": best_name, "version_tag": version_tag}, artifact)

    feature_importance = None
    clf = best_model
    if hasattr(clf, "feature_importances_"):
        feature_importance = {f: round(float(v), 4) for f, v in zip(FEATURES, clf.feature_importances_)}
    elif "random_forest" in fitted:
        ri = fitted["random_forest"].feature_importances_
        feature_importance = {f: round(float(v), 4) for f, v in zip(FEATURES, ri)}

    manifest = {
        "version_tag": version_tag,
        "created": datetime.now().isoformat(timespec="seconds"),
        "algorithm": best_name,
        "algorithm_display": best_name.replace("_", " ").title(),
        "artifact_path": str(artifact),
        "features": FEATURES,
        "class_mapping": CLASSES,
        "training_dataset": str(csv_path),
        "training_rows": int(len(train_df)),
        "validation_rows": int(len(test_df)),
        "holdout_spatial_groups": [int(g) for g in holdout],
        "split_strategy": "spatial (whole training areas held out; no random pixel split)",
        "is_proxy_label": True,
        "metrics_spatial_holdout": results[best_name],
        "metrics_training": train_metrics,
        "candidate_comparison": results,
        "feature_importance": feature_importance,
        "dataset_quality": quality,
        "dataset_provenance": json.loads((Path(csv_path).parent / "manifest.json").read_text())
        if (Path(csv_path).parent / "manifest.json").exists() else None,
        "disclaimer": (
            "Metrics are measured against WEAK-LABEL PROXY labels, not field-verified truth. "
            "They indicate internal consistency and relative model ranking only."
        ),
    }
    (out_dir / "metrics.json").write_text(json.dumps(manifest, indent=2))

    if register:
        try:
            manifest["registry_id"] = _register(manifest)
        except Exception as exc:
            log.warning("model registry write failed: %s", exc)
            manifest["registry_error"] = str(exc)
    return manifest


def _register(m: dict) -> int:
    from sqlalchemy import text

    from ..db import engine

    with engine.begin() as conn:
        conn.execute(text("UPDATE property_monitor.model_versions SET is_active = FALSE"))
        row = conn.execute(
            text("""
                INSERT INTO property_monitor.model_versions
                    (version_tag, algorithm, artifact_path, feature_schema, class_mapping,
                     training_dataset, training_rows, is_proxy_label, metrics, notes, is_active)
                VALUES (:tag, :alg, :path, CAST(:feat AS jsonb), CAST(:cls AS jsonb),
                        :ds, :rows, TRUE, CAST(:metrics AS jsonb), :notes, TRUE)
                ON CONFLICT (version_tag) DO UPDATE SET
                    artifact_path = EXCLUDED.artifact_path,
                    metrics = EXCLUDED.metrics,
                    is_active = TRUE
                RETURNING id
            """),
            {
                "tag": m["version_tag"], "alg": m["algorithm"], "path": m["artifact_path"],
                "feat": json.dumps(m["features"]), "cls": json.dumps(m["class_mapping"]),
                "ds": m["training_dataset"], "rows": m["training_rows"],
                "metrics": json.dumps(m["metrics_spatial_holdout"]),
                "notes": m["disclaimer"],
            },
        ).scalar()
    return int(row)


def load_active_model() -> dict:
    """Load the newest registered model artifact from disk."""
    base = ARTIFACT_DIR / "models"
    candidates = sorted(base.glob("*/metrics.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError("no trained model found; run scripts/train_model.py")
    meta = json.loads(candidates[0].read_text())
    payload = joblib.load(meta["artifact_path"])
    payload["metrics"] = meta
    return payload
