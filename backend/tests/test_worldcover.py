from app.services.worldcover import make_metric_grid, tile_name_for, tiles_for_bbox, tile_url
from shapely.geometry import Polygon


def test_worldcover_tile_grid_and_aws_path():
    assert tile_name_for(72.9, 19.1) == "N18E072"
    assert tiles_for_bbox([72.8, 18.8, 73.1, 19.1]) == ["N18E072"]
    assert tiles_for_bbox([72.9, 18.9, 75.1, 21.1]) == [
        "N18E072", "N18E075", "N21E072", "N21E075"
    ]
    assert tile_name_for(-74.2, -10.1) == "S12W075"
    assert tile_url("N18E072").endswith("ESA_WorldCover_10m_2021_v200_N18E072_Map.tif")


def test_worldcover_rejects_invalid_bbox_and_tile():
    import pytest
    from app.services.worldcover import tile_url

    with pytest.raises(ValueError):
        tiles_for_bbox([73, 19, 72, 20])
    with pytest.raises(ValueError):
        tile_url("N18E72")


def test_worldcover_metric_grid_is_bounded_and_uses_square_pixels():
    geom = Polygon([
        (72.83, 19.01), (72.87, 19.01), (72.87, 19.04),
        (72.83, 19.04), (72.83, 19.01),
    ])
    grid = make_metric_grid(geom)
    assert grid["crs"] == "EPSG:32643"
    assert grid["resolution_m"] >= 10
    assert grid["width"] <= 2048 and grid["height"] <= 2048
    assert grid["transform"][0] == grid["resolution_m"]
    assert grid["transform"][4] == -grid["resolution_m"]
