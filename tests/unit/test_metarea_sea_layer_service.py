"""Tests for MetareaSeaLayerService — one sea file per level, kept in step."""

import json
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ports.geo_layer_processor import IGeoLayerProcessor
from ports.object_storage import IObjectStorage, StorageUnavailableError
from services.metarea_sea_layer_service import MetareaSeaLayerService

VERSION = "a6acb0786efd"
LEVELS = {1: 0.2, 7: 0.005}


@pytest.fixture(name="data_dir")
def fixture_data_dir(tmp_path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    for level, tolerance in LEVELS.items():
        tol = str(tolerance).replace(".", "p")
        (data / f"pais_simple_L{level}_T{tol}_20260601.geojson").touch()
    return data


@pytest.fixture(name="resources_dir")
def fixture_resources_dir(tmp_path) -> Path:
    resources = tmp_path / "resources"
    resources.mkdir()
    zones = {"type": "FeatureCollection", "version": VERSION, "features": []}
    (resources / "metarea_vi_zonas.geojson").write_text(json.dumps(zones))
    (resources / "tierra_vecinos.geojson").write_text("{}")
    return resources


@pytest.fixture(name="storage")
def fixture_storage():
    storage = AsyncMock(spec=IObjectStorage)
    storage.list_keys.return_value = []
    storage.download.return_value = False
    return storage


@pytest.fixture(name="processor")
def fixture_processor():
    processor = AsyncMock(spec=IGeoLayerProcessor)

    async def build(_zones, _country, _neighbours, out_path):
        Path(out_path).write_text("{}")

    processor.build_metarea_sea.side_effect = build
    return processor


@pytest.fixture(name="service")
def fixture_service(data_dir, resources_dir, storage, processor):
    settings = MagicMock()
    settings.data_dir = str(data_dir)
    settings.metarea_resources_dir = str(resources_dir)
    settings.detail_level_tolerances = LEVELS
    return MetareaSeaLayerService(settings, storage, processor, MagicMock())


def _sea(level: int, date: str = "20260601", version: str = VERSION) -> str:
    return f"metarea_mar_L{level}_V{version}_{date}.geojson"


async def test_builds_every_missing_level_from_its_country_layer(
    service, processor, storage, data_dir
):
    assert await service.ensure(use_s3=True) is True

    assert sorted(p.name for p in data_dir.glob("metarea_mar_*")) == [_sea(1), _sea(7)]
    countries = [call.args[1] for call in processor.build_metarea_sea.await_args_list]
    assert [Path(c).name for c in countries] == [
        "pais_simple_L1_T0p2_20260601.geojson",
        "pais_simple_L7_T0p005_20260601.geojson",
    ]
    assert {call.args[1] for call in storage.upload.await_args_list} == {
        _sea(1),
        _sea(7),
    }


async def test_keeps_present_files_without_rebuilding(
    service, processor, storage, data_dir
):
    for level in LEVELS:
        (data_dir / _sea(level)).write_text("{}")
    storage.list_keys.side_effect = lambda prefix: (
        [prefix]
        if prefix.startswith("metarea_mar_L") and prefix.endswith(".geojson")
        else []
    )

    assert await service.ensure(use_s3=True) is True

    processor.build_metarea_sea.assert_not_awaited()
    storage.upload.assert_not_awaited()  # S3 already had them


async def test_restores_from_s3_instead_of_rebuilding(service, processor, storage):
    async def download(key, path):
        Path(path).write_text("{}")
        return True

    storage.download.side_effect = download

    assert await service.ensure(use_s3=True) is True

    processor.build_metarea_sea.assert_not_awaited()


async def test_a_newer_country_layer_replaces_the_stale_sea_file(
    service, processor, storage, data_dir
):
    (data_dir / _sea(1)).write_text("{}")  # built against the previous country
    (data_dir / "pais_simple_L1_T0p2_20260608.geojson").touch()  # weekly refresh
    storage.list_keys.side_effect = lambda prefix: (
        [_sea(1)] if prefix == "metarea_mar_L1_" else []
    )

    assert await service.ensure(use_s3=True) is True

    assert (data_dir / _sea(1, date="20260608")).exists()
    assert not (data_dir / _sea(1)).exists()
    storage.delete.assert_any_await(_sea(1))
    built = [Path(c.args[1]).name for c in processor.build_metarea_sea.await_args_list]
    assert "pais_simple_L1_T0p2_20260608.geojson" in built


async def test_a_new_zone_version_rebuilds_every_level(
    service, processor, resources_dir, data_dir
):
    for level in LEVELS:
        (data_dir / _sea(level)).write_text("{}")
    zones = {"type": "FeatureCollection", "version": "0123456789ab", "features": []}
    (resources_dir / "metarea_vi_zonas.geojson").write_text(json.dumps(zones))

    assert await service.ensure(use_s3=False) is True

    assert processor.build_metarea_sea.await_count == len(LEVELS)
    assert sorted(p.name for p in data_dir.glob("metarea_mar_*")) == [
        _sea(1, version="0123456789ab"),
        _sea(7, version="0123456789ab"),
    ]


async def test_a_level_without_country_layer_fails_but_others_are_built(
    service, data_dir
):
    (data_dir / "pais_simple_L7_T0p005_20260601.geojson").unlink()

    assert await service.ensure(use_s3=False) is False

    assert (data_dir / _sea(1)).exists()


async def test_a_failed_build_is_reported_not_raised(service, processor, data_dir):
    processor.build_metarea_sea.side_effect = subprocess.CalledProcessError(1, "worker")

    assert await service.ensure(use_s3=False) is False

    assert not list(data_dir.glob("metarea_mar_*"))


async def test_unreachable_s3_builds_locally_and_skips_the_backup(
    service, storage, data_dir
):
    storage.list_keys.side_effect = StorageUnavailableError("down")

    assert await service.ensure(use_s3=True) is True

    assert sorted(p.name for p in data_dir.glob("metarea_mar_*")) == [_sea(1), _sea(7)]
    storage.upload.assert_not_awaited()


async def test_without_s3_nothing_touches_storage(service, storage):
    assert await service.ensure(use_s3=False) is True

    storage.list_keys.assert_not_awaited()
    storage.download.assert_not_awaited()
    storage.upload.assert_not_awaited()


async def test_unreadable_zones_file_fails_the_layer(service, resources_dir, processor):
    (resources_dir / "metarea_vi_zonas.geojson").unlink()

    assert await service.ensure(use_s3=False) is False

    processor.build_metarea_sea.assert_not_awaited()
