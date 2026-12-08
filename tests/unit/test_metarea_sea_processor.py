"""Tests for building the METAREA VI sea layer in the geo worker subprocess.

These run the real worker (geo_processing_worker.py) through the adapter, with
small hand-made layers whose expected result is obvious, and once with the
committed zone and neighbour files.
"""

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import geopandas as gpd
import pytest
from shapely.geometry import Point, box, mapping

from adapters.geo_layer_processor import GeoLayerProcessor
from ports.geo_layer_processor import IGeoLayerProcessor

_RESOURCES = Path(__file__).resolve().parents[2] / "resources" / "metarea_vi"


def _write_layer(path: Path, geometries, properties=None) -> str:
    properties = properties or [{} for _ in geometries]
    features = [
        {"type": "Feature", "properties": props, "geometry": mapping(geometry)}
        for geometry, props in zip(geometries, properties)
    ]
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return str(path)


def _zones(path: Path, boxes: dict) -> str:
    return _write_layer(
        path,
        list(boxes.values()),
        [
            {"code": code, "label": code, "name": code, "kind": "coastal"}
            for code in boxes
        ],
    )


async def _build(tmp_path: Path, zones: str, country: str, neighbours: str) -> Path:
    out = tmp_path / "metarea_mar.geojson"
    await GeoLayerProcessor(MagicMock()).build_metarea_sea(
        zones, country, neighbours, str(out)
    )
    return out


async def test_sea_is_each_zone_minus_country_and_neighbour_land(tmp_path):
    zones = _zones(tmp_path / "zones.geojson", {"A": box(0, 0, 10, 10)})
    country = _write_layer(tmp_path / "country.geojson", [box(0, 0, 4, 10)])
    neighbours = _write_layer(tmp_path / "neighbours.geojson", [box(8, 8, 10, 10)])

    out = await _build(tmp_path, zones, country, neighbours)

    sea = gpd.read_file(out).iloc[0]
    assert sea["code"] == "A" and sea["label"] == "A"
    assert sea.geometry.area == pytest.approx(100 - 40 - 4)
    assert not sea.geometry.contains(Point(2, 5))  # country
    assert not sea.geometry.contains(Point(9, 9))  # neighbour
    assert sea.geometry.contains(Point(6, 5))
    assert not (tmp_path / "metarea_mar.tmp.geojson").exists()


async def test_isolated_pieces_of_sea_are_kept(tmp_path):
    # A strip of land cuts the zone in two; both halves stay the zone's sea.
    zones = _zones(tmp_path / "zones.geojson", {"B": box(0, 0, 10, 10)})
    country = _write_layer(tmp_path / "country.geojson", [box(4, 0, 6, 10)])
    neighbours = _write_layer(tmp_path / "neighbours.geojson", [box(20, 20, 21, 21)])

    out = await _build(tmp_path, zones, country, neighbours)

    sea = gpd.read_file(out).iloc[0].geometry
    assert sea.geom_type == "MultiPolygon"
    assert len(sea.geoms) == 2
    assert sea.area == pytest.approx(80)


async def test_a_zone_left_without_sea_fails_and_writes_nothing(tmp_path):
    zones = _zones(
        tmp_path / "zones.geojson", {"A": box(0, 0, 10, 10), "C": box(20, 0, 30, 10)}
    )
    country = _write_layer(tmp_path / "country.geojson", [box(19, -1, 31, 11)])
    neighbours = _write_layer(tmp_path / "neighbours.geojson", [box(40, 40, 41, 41)])

    with pytest.raises(subprocess.CalledProcessError) as error:
        await _build(tmp_path, zones, country, neighbours)

    # _run_worker passes the worker's stderr as CalledProcessError's third
    # positional argument, which is `output`; accept either attribute.
    assert b"['C']" in (error.value.stderr or error.value.output)
    assert not (tmp_path / "metarea_mar.geojson").exists()


async def test_committed_zones_and_neighbours_build_every_zone(tmp_path):
    # Stand-in for the IGN country layer: a block of the Buenos Aires coast.
    country = _write_layer(tmp_path / "country.geojson", [box(-62, -40, -56, -34)])

    out = await _build(
        tmp_path,
        str(_RESOURCES / "metarea_vi_zonas.geojson"),
        country,
        str(_RESOURCES / "tierra_vecinos.geojson"),
    )

    sea = gpd.read_file(out).set_index("code")
    expected_codes = [
        f["properties"]["code"]
        for f in json.loads((_RESOURCES / "metarea_vi_zonas.geojson").read_text())[
            "features"
        ]
    ]
    assert list(sea.index) == expected_codes
    assert sea.geometry.is_valid.all()
    assert not sea.loc["A"].geometry.contains(Point(-57.5, -37.5))  # the stand-in land
    assert sea.loc["A"].geometry.contains(Point(-55.0, -37.5))
    assert not sea.loc["RIO_DE_LA_PLATA"].geometry.contains(
        Point(-55.5, -34.3)
    )  # Uruguay


def test_sea_layer_filename_carries_level_version_and_country_date():
    key = IGeoLayerProcessor.metarea_sea_key(5, "a6acb0786efd", "20260601")

    assert key == "metarea_mar_L5_Va6acb0786efd_20260601.geojson"
