"""Model registry and performance endpoints."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import ARTIFACT_DIR
from ..db import get_db

router = APIRouter(prefix="/api/models", tags=["Model Performance"])


@router.get("")
def list_models(db: Session = Depends(get_db)):
    rows = db.execute(text("""
        SELECT id, version_tag, algorithm, training_dataset, training_rows, is_proxy_label,
               metrics, notes, created_at, is_active, feature_schema, class_mapping
          FROM property_monitor.model_versions ORDER BY id DESC""")).all()
    return {"models": [{**dict(r._mapping),
                        "created_at": r.created_at.isoformat() if r.created_at else None}
                       for r in rows]}


@router.get("/active/performance")
def active_performance():
    """Full evaluation report of the current model, including candidate comparison."""
    files = sorted((ARTIFACT_DIR / "models").glob("*/metrics.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        raise HTTPException(503, "No trained model artifact found. Run scripts/train_model.py")
    meta = json.loads(files[0].read_text())
    return {
        "version_tag": meta["version_tag"],
        "algorithm": meta["algorithm"],
        "split_strategy": meta["split_strategy"],
        "holdout_spatial_groups": meta["holdout_spatial_groups"],
        "training_rows": meta["training_rows"],
        "validation_rows": meta["validation_rows"],
        "spatial_holdout_metrics": meta["metrics_spatial_holdout"],
        "training_metrics": meta["metrics_training"],
        "candidate_comparison": meta["candidate_comparison"],
        "feature_importance": meta.get("feature_importance"),
        "dataset_quality": meta.get("dataset_quality"),
        "is_proxy_label": meta.get("is_proxy_label", True),
        "disclaimer": meta.get("disclaimer"),
        "class_mapping": meta["class_mapping"],
    }


@router.get("/{version_tag}")
def get_model(version_tag: str):
    f = ARTIFACT_DIR / "models" / version_tag / "metrics.json"
    if not f.exists():
        raise HTTPException(404, f"model version '{version_tag}' not found")
    return json.loads(f.read_text())


@router.post("/retrain", status_code=202)
def retrain():
    """Training is deliberately a CLI operation (scripts/train_model.py) so it can
    be scheduled and audited. This endpoint explains that rather than pretending."""
    return {
        "status": "manual_action_required",
        "message": "Model training runs out-of-process to keep the API responsive and "
                   "reproducible. Run: python scripts/train_model.py <version_tag>",
        "documented_in": "ML_METHODOLOGY.md",
    }
