"""Geometry, projection and area tests.

The point of these tests is that U-TRACE never measures area in degrees.
"""
import math

import pytest
from shapely.geometry import Polygon, box

from app.services.geo import (area_sqm, as_multipolygon, clean_geometry,
                              geojson_to_geom, intersection_area_sqm,
                              metric_crs_for_geom, to_metric)


def square(lon, lat, side_deg):
    return box(lon, lat, lon + side_deg, lat + side_deg)


def test_area_is_metric_not_degrees():
    """A 0.01 deg square near Mumbai is ~1.1 km x 1.1 km, i.e. ~1.2e6 m^2."""
    g = square(72.85, 19.01, 0.01)
    a = area_sqm(g)
    assert 1.0e6 < a < 1.4e6, a
    # sanity: it must NOT be anywhere near the raw degree area
    assert a != pytest.approx(g.area, rel=1e-3)


def test_area_scales_with_latitude_correctly():
    """Degree-based area overstates size; metric area must shrink as latitude rises."""
    a_low = area_sqm(square(72.85, 19.00, 0.01))
    a_high = area_sqm(square(72.85, 19.20, 0.01))
    assert a_high < a_low
    # cos(lat) scaling: ratio should track cos(19.2)/cos(19.0) within a percent
    expected = math.cos(math.radians(19.2)) / math.cos(math.radians(19.0))
    assert a_high / a_low == pytest.approx(expected, rel=0.01)


def test_metric_crs_selected_for_mumbai():
    assert metric_crs_for_geom(square(72.85, 19.01, 0.01)) == "EPSG:32643"


def test_metric_crs_falls_back_for_other_longitudes():
    # Delhi is UTM 43N too; check a zone-44 location instead (Kolkata ~88.4E)
    assert metric_crs_for_geom(square(88.36, 22.57, 0.01)) == "EPSG:32645"


def test_intersection_area_and_geometry():
    a = square(72.850, 19.010, 0.01)
    b = square(72.855, 19.010, 0.01)  # overlaps right half of a
    res = intersection_area_sqm(a, b)
    assert res["overlap_sqm"] > 0
    assert res["geometry_wgs84"] is not None
    # overlap should be roughly half of a, allowing for equirectangular drift
    assert res["overlap_sqm"] == pytest.approx(area_sqm(a) / 2, rel=0.05)


def test_intersection_disjoint_returns_zero():
    a = square(72.850, 19.010, 0.005)
    b = square(73.100, 19.300, 0.005)
    res = intersection_area_sqm(a, b)
    assert res["overlap_sqm"] == 0.0
    assert res["geometry_wgs84"] is None


def test_clean_geometry_repairs_bowtie():
    bowtie = Polygon([(72.85, 19.01), (72.86, 19.02), (72.86, 19.01), (72.85, 19.02)])
    assert not bowtie.is_valid
    geom, quality, note = clean_geometry(bowtie)
    assert geom is not None
    assert quality == "repaired"
    assert geom.is_valid
    assert "buffer(0)" in note


def test_clean_geometry_accepts_valid_polygon():
    geom, quality, _ = clean_geometry(square(72.85, 19.01, 0.01))
    assert quality == "valid"
    assert geom.geom_type == "MultiPolygon"


def test_sliver_flagged():
    """A polygon under one square metre cannot be a real parcel and must be flagged."""
    # ~1 cm wide x ~1 m tall near Mumbai => well under 1 m^2
    thin = Polygon([(72.850, 19.010), (72.850001, 19.010),
                    (72.850001, 19.01001), (72.850, 19.01001)])
    assert area_sqm(thin) < 1.0
    geom, quality, note = clean_geometry(thin)
    assert quality == "sliver", note


def test_geojson_roundtrip():
    g = as_multipolygon(square(72.85, 19.01, 0.01))
    back = geojson_to_geom(g.__geo_interface__)
    assert area_sqm(back) == pytest.approx(area_sqm(g), rel=1e-6)


def test_as_multipolygon_rejects_points():
    from shapely.geometry import Point

    with pytest.raises(ValueError):
        as_multipolygon(Point(72.85, 19.01))


def test_projected_area_is_stable_within_utm_zone():
    """Two parcels of identical degree extent in Mumbai must have near-identical
    metric area in UTM 43N."""
    a = area_sqm(square(72.83, 19.00, 0.005))
    b = area_sqm(square(72.90, 19.15, 0.005))
    assert a == pytest.approx(b, rel=0.02)
