"""Change-detection logic tests using synthetic class grids.

These are unit tests of the algorithm, not of the satellite service: they feed
known class grids in and assert the derived masks and filtering behave correctly.
"""
import numpy as np
import pytest

from app.services import change as change_svc


def make_classification(classes, confidence=0.9, valid=None):
    c = np.array(classes, dtype=np.uint8)
    conf = np.full(c.shape, confidence, dtype=np.float32) if np.isscalar(confidence) else np.array(confidence, dtype=np.float32)
    v = np.ones(c.shape, dtype=bool) if valid is None else np.array(valid, dtype=bool)
    return {"classes": c, "confidence": conf, "valid": v, "pixel_size_m": 10.0}


def test_newly_detected_builtup_detected():
    """A newly built-up block must be reported as a new candidate."""
    before = make_classification(np.full((5, 5), 4))
    after = make_classification(np.full((5, 5), 4))
    after["classes"][1:4, 1:4] = 1          # 3x3 new built-up block
    res = change_svc.compare(before, after, min_area_sqm=0)
    newly = res["masks"]["newly_detected_builtup"] | res["masks"]["expanded_builtup"]
    assert newly.sum() >= 8


def test_isolated_single_pixel_is_treated_as_noise():
    """One lone pixel flipping class is image noise, not a construction event."""
    before = make_classification(np.full((5, 5), 4))
    after = make_classification(np.full((5, 5), 4))
    after["classes"][2, 2] = 1
    res = change_svc.compare(before, after, min_area_sqm=0)
    assert res["masks"]["newly_detected_builtup"].sum() == 0


def test_no_change_produces_no_new_area():
    same = make_classification([[1, 1, 4], [1, 1, 4], [4, 4, 4]])
    res = change_svc.compare(same, same, min_area_sqm=0)
    assert res["masks"]["newly_detected_builtup"].sum() == 0
    assert res["masks"]["removed_builtup"].sum() == 0
    assert res["masks"]["persistent_builtup"].sum() == 4   # the 2x2 built-up block


def test_removed_builtup_detected():
    before = make_classification([[1, 1, 1], [1, 1, 1], [1, 1, 1]])
    after = make_classification([[4, 4, 4], [4, 4, 4], [4, 4, 4]])
    res = change_svc.compare(before, after, min_area_sqm=0)
    assert res["masks"]["removed_builtup"].sum() == 9


def test_low_confidence_pixels_excluded_from_comparison():
    """A pixel the classifier was unsure about must not create a change."""
    before = make_classification([[4, 4], [4, 4]], confidence=0.9)
    after = make_classification([[1, 4], [4, 4]], confidence=[[0.30, 0.9], [0.9, 0.9]])
    res = change_svc.compare(before, after, min_area_sqm=0)
    assert res["valid"][0, 0] is np.False_ or not res["valid"][0, 0]
    assert res["masks"]["newly_detected_builtup"].sum() == 0


def test_invalid_mask_from_clouds_excluded():
    before = make_classification([[4, 4], [4, 4]])
    after = make_classification([[1, 4], [4, 4]], valid=[[False, True], [True, True]])
    res = change_svc.compare(before, after, min_area_sqm=0)
    assert res["masks"]["newly_detected_builtup"].sum() == 0


def test_grid_mismatch_raises():
    a = make_classification([[1, 1], [1, 1]])
    b = make_classification([[1, 1, 1], [1, 1, 1]])
    with pytest.raises(ValueError):
        change_svc.compare(a, b)


def test_summarize_aggregates_area_and_confidence():
    changes = [
        {"change_type": "newly_detected_builtup", "area_sqm": 1000.0, "confidence": 0.6},
        {"change_type": "newly_detected_builtup", "area_sqm": 500.0, "confidence": 0.8},
        {"change_type": "removed_builtup", "area_sqm": 400.0, "confidence": 0.5},
    ]
    s = change_svc.summarize(changes)
    assert s["newly_detected_builtup"]["count"] == 2
    assert s["newly_detected_builtup"]["area_sqm"] == 1500.0
    assert s["newly_detected_builtup"]["mean_confidence"] == pytest.approx(0.7, abs=1e-6)
    assert s["removed_builtup"]["area_ha"] == 0.04


def test_temporal_separation_days():
    assert change_svc.temporal_separation_days("2025-01-01", "2025-02-10") == 40
    assert change_svc.temporal_separation_days("2025-03-01", "2025-01-01") == 59


def test_vectorise_filters_below_minimum_mapping_unit():
    """A single 10 m pixel is 100 m^2 and must be discarded by a 500 m^2 MMU."""
    from rasterio.transform import Affine

    before = make_classification(np.full((10, 10), 4))
    after = make_classification(np.full((10, 10), 4))
    after["classes"][5, 5] = 1
    res = change_svc.compare(before, after, min_area_sqm=500)
    tr = Affine(10.0, 0.0, 500000.0, 0.0, -10.0, 2100000.0)
    polys = change_svc.vectorise_changes(res, tr, "EPSG:32643", min_area_sqm=500,
                                         tolerance_m=0.0, conf_floor=0.0)
    assert polys == []


def test_vectorise_keeps_large_enough_region():
    from rasterio.transform import Affine

    before = make_classification(np.full((20, 20), 4))
    after = make_classification(np.full((20, 20), 4))
    after["classes"][2:12, 2:12] = 1     # 100 pixels x 100 m^2 = 10,000 m^2
    res = change_svc.compare(before, after, min_area_sqm=500)
    tr = Affine(10.0, 0.0, 500000.0, 0.0, -10.0, 2100000.0)
    polys = change_svc.vectorise_changes(res, tr, "EPSG:32643", min_area_sqm=500,
                                         tolerance_m=0.0, conf_floor=0.0)
    assert len(polys) >= 1
    total = sum(p["area_sqm"] for p in polys)
    assert total == pytest.approx(10000, rel=0.10)
    for p in polys:
        assert 0.0 <= p["confidence"] <= 1.0
        assert "classifier_confidence" in p["confidence_factors"]
