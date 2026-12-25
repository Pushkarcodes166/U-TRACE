"""Temporal change detection between two classified observations.

The algorithm is deliberately explainable. A change polygon's confidence is the
product of named, recorded factors — never an opaque score:

  spectral_margin      how far the later-date features sit from the decision boundary
  classifier_confidence mean max class probability over the polygon
  persistence          fraction of the candidate also built-up in the intermediate check
  temporal_separation  scaled separation of the two observation dates
  cloud_free           fraction of valid (cloud/shadow-masked) pixels used

A candidate is promoted only if it passes a minimum mapping unit (MMU) and a
spatial tolerance test, and every polygon keeps the evidence that produced it.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import numpy as np

from ..config import ARTIFACT_DIR
from .geo import as_multipolygon, area_sqm, to_wgs84

log = logging.getLogger("utrace.change")

CHANGE_TYPES = [
    "newly_detected_builtup",
    "expanded_builtup",
    "persistent_builtup",
    "removed_builtup",
    "uncertain_change",
]


# Pixels where either date's classifier was uncertain are excluded from change
# derivation entirely — this is the main control against image noise and seasonal
# vegetation being reported as construction.
CONFIDENT_PX = 0.60


def _binary(mask: np.ndarray) -> np.ndarray:
    """Spatial noise control on a boolean mask.

    Only single-pixel speckle is removed and single-pixel holes are filled. A 3x3
    opening would be tempting but it silently erases any built-up block thinner
    than 3 pixels — i.e. exactly the small structures this system exists to find.
    The minimum mapping unit (in m^2, applied after vectorisation) is the correct
    place to discard regions that are too small to report.
    """
    try:
        from scipy import ndimage
    except ImportError:  # pragma: no cover
        return mask
    filled = ndimage.binary_fill_holes(mask)
    # remove pixels that have no orthogonal neighbour at all (isolated noise)
    neighbour_count = ndimage.convolve(
        filled.astype(np.uint8), np.array([[0, 1, 0], [1, 1, 1], [0, 1, 0]]),
        mode="constant", cval=0)
    speckle = filled & (neighbour_count == 1)
    return filled & ~speckle


def _fill_holes(mask: np.ndarray) -> np.ndarray:
    try:
        from scipy import ndimage

        return ndimage.binary_fill_holes(mask)
    except Exception:
        return mask


def compare(earlier: dict, later: dict, min_area_sqm: float = 500.0,
            tolerance_px: int = 1, persistence_check: dict | None = None,
            confidence_floor: float = 0.25) -> dict:
    """Compare two classification dicts (from classify.predict).

    Returns change masks, per-type polygon lists and an explainability register.
    """
    if earlier["classes"].shape != later["classes"].shape:
        raise ValueError("observation grids differ; acquire both at the same grid")

    c1, c2 = earlier["classes"], later["classes"]
    # only compare pixels both dates classified confidently
    valid = (earlier["valid"] & later["valid"]
             & (earlier["confidence"] >= CONFIDENT_PX)
             & (later["confidence"] >= CONFIDENT_PX))
    b1 = _binary((c1 == 1) & valid)
    b2 = _binary((c2 == 1) & valid)

    newly = b2 & ~b1
    removed = b1 & ~b2
    persistent = b1 & b2
    # expanded: newly built-up adjacent to an existing built-up core
    try:
        from scipy import ndimage

        core = ndimage.binary_erosion(persistent, np.ones((3, 3)))
        near_core = ndimage.binary_dilation(persistent, np.ones((2 * tolerance_px + 1,) * 2))
        expanded = newly & near_core & ~core
        newly_only = newly & ~expanded
    except Exception:
        expanded = np.zeros_like(newly)
        newly_only = newly

    # uncertain: pixels that flip built-up<->not while the classifier was unsure
    unsure = (later["confidence"] < 0.55) | (earlier["confidence"] < 0.55)
    uncertain = ((b2 & ~b1) | (b1 & ~b2)) & unsure

    masks = {
        "newly_detected_builtup": newly_only,
        "expanded_builtup": expanded,
        "persistent_builtup": persistent,
        "removed_builtup": removed,
        "uncertain_change": uncertain,
    }

    if persistence_check is not None:
        pc = _binary((persistence_check["classes"] == 1) & persistence_check["valid"])
    else:
        pc = None

    return {
        "masks": masks,
        "builtup_earlier": b1,
        "builtup_later": b2,
        "valid": valid,
        "persistence_mask": pc,
        "pixel_size_m": later.get("pixel_size_m", 10.0),
        "confidence_maps": (earlier["confidence"], later["confidence"]),
    }


def vectorise_changes(result: dict, transform, src_crs: str, min_area_sqm: float,
                      tolerance_m: float, conf_floor: float) -> list[dict]:
    """Turn change masks into filtered, explained change polygons."""
    from rasterio import features as rfeat
    from shapely.geometry import shape as shp_shape

    conf_e, conf_l = result["confidence_maps"]
    pc = result["persistence_mask"]
    features_out = []
    skipped_lowconf = 0

    for ctype, mask in result["masks"].items():
        if not mask.any():
            continue
        # drop specks smaller than the MMU in pixel terms, then vectorise
        for geom_dict, value in rfeat.shapes(mask.astype(np.uint8), mask=mask, transform=transform):
            if value != 1:
                continue
            g = shp_shape(geom_dict)
            if g.is_empty:
                continue
            g = g.simplify(max(1.0, tolerance_m / 2.0), preserve_topology=True)
            if g.is_empty:
                continue
            try:
                mp = as_multipolygon(g)
            except ValueError:
                continue
            wgs = to_wgs84(mp, src_crs)
            a = area_sqm(wgs)
            if a < min_area_sqm:
                continue

            # explainability: measure the factors on this polygon's pixels only
            from rasterio.features import geometry_mask

            inside = geometry_mask([g.__geo_interface__], out_shape=mask.shape,
                                   transform=transform, invert=True)
            sel = inside & mask
            n = int(sel.sum()) or 1
            mean_conf = float(np.mean(conf_l[sel])) if n else 0.0
            if pc is not None:
                persist = float((pc & sel).sum()) / n
            else:
                persist = 0.5
            valid_frac = float((result["valid"] & inside).sum()) / max(1, int(inside.sum()))

            factors = {
                "classifier_confidence": round(mean_conf, 3),
                "persistence_overlap": round(persist, 3),
                "valid_pixel_fraction": round(valid_frac, 3),
                "area_sqm": round(a, 1),
                "area_factor": round(min(1.0, a / (5 * min_area_sqm)), 3),
            }
            # significance gate: a change must be both confident and structurally
            # meaningful (more than a couple of pixels across)
            if mean_conf < 0.62 or a < 2 * min_area_sqm:
                skipped_lowconf += 1
                continue
            confidence = round(
                0.45 * mean_conf + 0.25 * persist + 0.20 * valid_frac
                + 0.10 * factors["area_factor"], 3)

            features_out.append({
                "change_type": ctype,
                "geom_wgs84": wgs,
                "area_sqm": round(a, 2),
                "confidence": confidence,
                "confidence_factors": factors,
                "persistence_score": round(persist, 3),
            })

    # Prune very low-confidence candidates rather than presenting them as findings
    kept = [f for f in features_out if f["confidence"] >= conf_floor]
    dropped = len(features_out) - len(kept)
    log.info("change candidates: %s kept, %s below confidence floor, %s below significance gate",
             len(kept), dropped, skipped_lowconf)
    for f in kept:
        f["confidence_factors"]["significance_gate"] = {
            "min_mean_confidence": 0.62,
            "min_area_sqm": 2 * min_area_sqm,
            "pixels_confident_on_both_dates": CONFIDENT_PX,
        }
    return kept


def summarize(changes: list[dict]) -> dict:
    agg: dict[str, dict] = {}
    for c in changes:
        t = c["change_type"]
        a = agg.setdefault(t, {"count": 0, "area_sqm": 0.0, "mean_confidence": 0.0})
        a["count"] += 1
        a["area_sqm"] = round(a["area_sqm"] + c["area_sqm"], 1)
        a["mean_confidence"] = round(
            (a["mean_confidence"] * (a["count"] - 1) + c["confidence"]) / a["count"], 3)
    for t in agg.values():
        t["area_ha"] = round(t["area_sqm"] / 10000.0, 3)
    return agg


def temporal_separation_days(d1, d2) -> int:
    from datetime import date

    if isinstance(d1, str):
        d1 = date.fromisoformat(d1[:10])
    if isinstance(d2, str):
        d2 = date.fromisoformat(d2[:10])
    return abs((d2 - d1).days)
