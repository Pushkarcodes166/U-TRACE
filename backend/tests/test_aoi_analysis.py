"""AOI screen regressions for candidate pixels below the mapping-unit threshold."""
import numpy as np
import pytest
from affine import Affine

from app.services.aoi_analysis import _vectorize_candidate_regions


def test_sub_mmu_candidate_pixels_are_retained_as_screen_regions():
    """The MMU filters mapped-size patches, not the underlying candidate signal."""
    mask = np.zeros((10, 10), dtype=bool)
    mask[0, 0] = True       # one ~100 m² pixel
    mask[2, 2:4] = True     # two ~100 m² pixels
    mask[5:7, 5:8] = True   # six ~100 m² pixels: one >=500 m² mapped patch
    confidence = np.full(mask.shape, 0.75, dtype=np.float32)
    transform = Affine.translation(500000, 2100000) @ Affine.scale(10, -10)

    all_regions, mapped_regions, below_mmu = _vectorize_candidate_regions(
        mask, transform, "EPSG:32643", 500.0, confidence, simplify_m=0.0
    )

    assert int(mask.sum()) == 9
    assert len(all_regions) == 3
    assert len(mapped_regions) == 1
    assert len(below_mmu) == 2
    assert sum(p["area_sqm"] for p in all_regions) == pytest.approx(900, rel=0.02)
    assert sum(p["area_sqm"] for p in mapped_regions) == pytest.approx(600, rel=0.02)
    assert sum(p["area_sqm"] for p in below_mmu) == pytest.approx(300, rel=0.02)
    assert all(p["mean_confidence"] == 0.75 for p in all_regions)
