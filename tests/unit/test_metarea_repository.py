"""Tests for FileSystemMetareaRepository — which sea file is served, and caching."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from shapely.geometry import box, mapping

from adapters.metarea_repository import FileSystemMetareaRepository
from domain.models import MetareaLayerUnavailableError

VERSION = "a6acb0786efd"


def _write_sea(path: Path, codes: list[str]) -> None:
    features = [
        {
            "type": "Feature",
            "properties": {"code": code},
            "geometry": mapping(box(i, 0, i + 1, 1)),
        }
        for i, code in enumerate(codes)
    ]
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))


def _sea_name(level: int, date: str, version: str = VERSION) -> str:
    return f"metarea_mar_L{level}_V{version}_{date}.geojson"


@pytest.fixture(name="dirs")
def fixture_dirs(tmp_path) -> tuple[Path, Path]:
    data, resources = tmp_path / "data", tmp_path / "resources"
    data.mkdir()
    resources.mkdir()
    zones = {"type": "FeatureCollection", "version": VERSION, "features": []}
    (resources / "metarea_vi_zonas.geojson").write_text(json.dumps(zones))
    (data / "pais_simple_L5_T0p01_20260601.geojson").touch()
    return data, resources


def _repo(dirs, ttl_s: float = 1800.0) -> FileSystemMetareaRepository:
    data, resources = dirs
    return FileSystemMetareaRepository(str(data), str(resources), MagicMock(), ttl_s)


async def test_serves_the_sea_built_against_the_current_country_layer(dirs):
    data, _ = dirs
    _write_sea(data / _sea_name(5, "20260601"), ["A", "B"])

    sea = await _repo(dirs).get_sea_zones(5)

    assert list(sea["code"]) == ["A", "B"]


async def test_reports_a_sea_file_not_built_yet(dirs):
    with pytest.raises(MetareaLayerUnavailableError, match="not been built"):
        await _repo(dirs).get_sea_zones(5)


async def test_never_serves_sea_built_against_an_older_country_layer(dirs):
    data, _ = dirs
    _write_sea(data / _sea_name(5, "20260601"), ["A"])
    (data / "pais_simple_L5_T0p01_20260608.geojson").touch()  # weekly refresh

    with pytest.raises(MetareaLayerUnavailableError):
        await _repo(dirs).get_sea_zones(5)


async def test_switches_to_the_new_file_once_it_is_built(dirs):
    data, _ = dirs
    repo = _repo(dirs)
    _write_sea(data / _sea_name(5, "20260601"), ["A"])
    assert list((await repo.get_sea_zones(5))["code"]) == ["A"]

    (data / "pais_simple_L5_T0p01_20260608.geojson").touch()
    _write_sea(data / _sea_name(5, "20260608"), ["A", "B"])

    assert list((await repo.get_sea_zones(5))["code"]) == ["A", "B"]


async def test_reads_each_level_once_while_its_file_is_unchanged(dirs):
    data, _ = dirs
    _write_sea(data / _sea_name(5, "20260601"), ["A"])
    repo = _repo(dirs)

    assert await repo.get_sea_zones(5) is await repo.get_sea_zones(5)


async def test_reloads_an_entry_idle_past_its_ttl(dirs):
    data, _ = dirs
    _write_sea(data / _sea_name(5, "20260601"), ["A"])
    repo = _repo(dirs, ttl_s=0.0)

    assert await repo.get_sea_zones(5) is not await repo.get_sea_zones(5)


async def test_a_level_without_country_layer_is_unavailable(dirs):
    with pytest.raises(MetareaLayerUnavailableError, match="no country layer"):
        await _repo(dirs).get_sea_zones(3)


async def test_version_comes_from_the_committed_zones(dirs):
    assert await _repo(dirs).get_version() == VERSION


async def test_unreadable_zones_make_the_layer_unavailable(dirs):
    _, resources = dirs
    (resources / "metarea_vi_zonas.geojson").unlink()

    with pytest.raises(MetareaLayerUnavailableError):
        await _repo(dirs).get_version()
