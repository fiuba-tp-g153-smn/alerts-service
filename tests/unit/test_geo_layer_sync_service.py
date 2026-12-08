"""Tests for GeoLayerSyncService — local ↔ S3 consistency and stale file cleanup."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from ports.derived_layer import IDerivedLayer
from ports.geo_layer_processor import IGeoLayerProcessor
from ports.object_storage import IObjectStorage, StorageUnavailableError
from services.geo_layer_sync_service import GeoLayerSyncService


@pytest.fixture
def mock_settings(tmp_path):
    settings = MagicMock()
    settings.data_dir = str(tmp_path)
    settings.s3_bucket_name = "test-bucket"
    settings.detail_level_tolerances = {1: 0.001, 2: 0.01}
    settings.departments_simplify_tolerance = 0.005
    return settings


@pytest.fixture
def mock_storage():
    storage = AsyncMock(spec=IObjectStorage)
    storage.list_keys.return_value = []
    storage.download.return_value = False
    return storage


@pytest.fixture
def mock_logger():
    return MagicMock()


@pytest.fixture
def mock_processor():
    return AsyncMock(spec=IGeoLayerProcessor)


@pytest.fixture
def service(mock_settings, mock_storage, mock_processor, mock_logger):
    return GeoLayerSyncService(mock_settings, mock_storage, mock_processor, mock_logger)


# ── ensure_all ────────────────────────────────────────────────────────────────


async def test_ensure_all_returns_empty_when_all_files_present(
    service, mock_settings, tmp_path
):
    for level, tol_str in [(1, "0p001"), (2, "0p01")]:
        (tmp_path / f"pais_simple_L{level}_T{tol_str}_20260322.geojson").touch()
    (tmp_path / "departamentos_simple_T0p005_20260322.geojson").touch()

    result = await service.ensure_all()

    assert result == []


async def test_ensure_all_returns_layer_when_simplified_missing(
    service, mock_settings, tmp_path
):
    # Nothing present locally — both layers missing all their levels
    result = await service.ensure_all()

    assert len(result) == 2
    for layer, missing_levels in result:
        if layer["simplified_stem"] == "departamentos_simple":
            assert len(missing_levels) == 1  # single department level
        else:
            assert len(missing_levels) == 2  # both country levels missing


# ── stale file cleanup ────────────────────────────────────────────────────────


async def test_reconcile_simplified_purges_wrong_tolerance_local_file(
    service, mock_settings, tmp_path
):
    wrong_tol_file = tmp_path / "pais_simple_L1_T0p05_20260322.geojson"
    wrong_tol_file.touch()

    await service._reconcile_simplified(
        {"simplified_stem": "pais_simple"},
        level=1,
        tolerance=0.001,  # correct tolerance is 0p001, file has 0p05
    )

    assert not wrong_tol_file.exists()


async def test_reconcile_simplified_purges_old_date_local_file(
    service, mock_settings, tmp_path
):
    old_file = tmp_path / "pais_simple_L1_T0p001_20240101.geojson"
    new_file = tmp_path / "pais_simple_L1_T0p001_20260322.geojson"
    old_file.touch()
    new_file.touch()

    result = await service._reconcile_simplified(
        {"simplified_stem": "pais_simple"},
        level=1,
        tolerance=0.001,
    )

    assert result is True
    assert not old_file.exists()
    assert new_file.exists()


async def test_reconcile_simplified_purges_stale_s3_keys(
    service, mock_settings, mock_storage, tmp_path
):
    (tmp_path / "pais_simple_L1_T0p001_20260322.geojson").touch()

    mock_storage.list_keys.side_effect = lambda prefix: (
        [
            "pais_simple_L1_T0p05_20240101.geojson",
            "pais_simple_L1_T0p001_20260322.geojson",
        ]
        if "pais_simple_L1_" in prefix
        else []
    )

    await service._reconcile_simplified(
        {"simplified_stem": "pais_simple"},
        level=1,
        tolerance=0.001,
    )

    mock_storage.delete.assert_called_once_with("pais_simple_L1_T0p05_20240101.geojson")


# ── download / upload sync ────────────────────────────────────────────────────


async def test_reconcile_simplified_downloads_from_s3_when_local_missing(
    service, mock_settings, mock_storage, tmp_path
):
    mock_storage.list_keys.side_effect = lambda prefix: (
        ["pais_simple_L1_T0p001_20260322.geojson"]
        if prefix == "pais_simple_L1_T0p001_"
        else []
    )
    mock_storage.download.return_value = True

    result = await service._reconcile_simplified(
        {"simplified_stem": "pais_simple"},
        level=1,
        tolerance=0.001,
    )

    mock_storage.download.assert_called_once()
    assert result is True


async def test_reconcile_simplified_returns_false_when_s3_download_fails(
    service, mock_settings, mock_storage, tmp_path
):
    mock_storage.list_keys.side_effect = lambda prefix: (
        ["pais_simple_L1_T0p001_20260322.geojson"]
        if prefix == "pais_simple_L1_T0p001_"
        else []
    )
    mock_storage.download.return_value = False

    result = await service._reconcile_simplified(
        {"simplified_stem": "pais_simple"},
        level=1,
        tolerance=0.001,
    )

    assert result is False


async def test_reconcile_simplified_uploads_to_s3_when_s3_missing(
    service, mock_settings, mock_storage, tmp_path
):
    (tmp_path / "pais_simple_L1_T0p001_20260322.geojson").touch()
    # S3 has nothing
    mock_storage.list_keys.return_value = []

    await service._reconcile_simplified(
        {"simplified_stem": "pais_simple"},
        level=1,
        tolerance=0.001,
    )

    mock_storage.upload.assert_called_once()
    assert "pais_simple_L1_T0p001" in mock_storage.upload.call_args.args[1]


async def test_reconcile_simplified_returns_false_when_nothing_exists(
    service, mock_settings, mock_storage, tmp_path
):
    mock_storage.list_keys.return_value = []

    result = await service._reconcile_simplified(
        {"simplified_stem": "pais_simple"},
        level=1,
        tolerance=0.001,
    )

    assert result is False


# ── no S3 configured ─────────────────────────────────────────────────────────


async def test_reconcile_simplified_skips_s3_when_no_bucket(
    service, mock_settings, mock_storage, tmp_path
):
    mock_settings.s3_bucket_name = ""
    (tmp_path / "pais_simple_L1_T0p001_20260322.geojson").touch()

    await service._reconcile_simplified(
        {"simplified_stem": "pais_simple"},
        level=1,
        tolerance=0.001,
    )

    mock_storage.list_keys.assert_not_called()
    mock_storage.upload.assert_not_called()


# ── regenerate cleanup ────────────────────────────────────────────────────────


async def test_regenerate_removes_raw_tmp_on_success(
    service, mock_settings, mock_processor, tmp_path
):
    raw_tmp = tmp_path / "pais_raw_tmp.geojson"
    layer = {
        "simplified_stem": "pais_simple",
        "url_attr": "country_geojson_url",
        "raw_tmp": "pais_raw_tmp.geojson",
    }
    mock_settings.country_geojson_url = "http://example.com/country.geojson"
    mock_settings.s3_bucket_name = ""

    async def fake_download(url, path):
        Path(path).touch()

    mock_processor.download.side_effect = fake_download
    service._needs_regen = [(layer, [(1, 0.001)])]

    await service.regenerate()

    assert not raw_tmp.exists()


async def test_regenerate_skips_layer_and_removes_raw_tmp_on_simplify_failure(
    service, mock_settings, mock_processor, tmp_path
):
    # BUG-03: a per-layer failure must NOT propagate (aborting startup); it is
    # logged and skipped, and raw_tmp is still cleaned up.
    raw_tmp = tmp_path / "pais_raw_tmp.geojson"
    layer = {
        "simplified_stem": "pais_simple",
        "url_attr": "country_geojson_url",
        "raw_tmp": "pais_raw_tmp.geojson",
    }
    mock_settings.country_geojson_url = "http://example.com/country.geojson"
    mock_settings.s3_bucket_name = ""

    async def fake_download(url, path):
        Path(path).touch()

    mock_processor.download.side_effect = fake_download
    mock_processor.simplify.side_effect = RuntimeError("simplify failed")
    service._needs_regen = [(layer, [(1, 0.001)])]

    await service.regenerate()  # does not raise

    assert not raw_tmp.exists()
    service.logger.error.assert_called()


async def test_regenerate_retries_download_then_succeeds(
    service, mock_settings, mock_processor, tmp_path
):
    # BUG-03: a transient download failure is retried with backoff.
    service._RETRY_BACKOFF_BASE = 0  # no real sleeps in tests
    layer = {
        "simplified_stem": "pais_simple",
        "url_attr": "country_geojson_url",
        "raw_tmp": "pais_raw_tmp.geojson",
    }
    mock_settings.country_geojson_url = "http://example.com/country.geojson"
    mock_settings.s3_bucket_name = ""

    attempts = {"n": 0}

    async def flaky_download(url, path):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("network blip")
        Path(path).touch()

    mock_processor.download.side_effect = flaky_download
    service._needs_regen = [(layer, [(1, 0.001)])]

    await service.regenerate()

    assert attempts["n"] == 2  # failed once, succeeded on retry
    mock_processor.simplify.assert_awaited()  # proceeded past the download


async def test_regenerate_persistent_download_failure_is_non_fatal(
    service, mock_settings, mock_processor, tmp_path
):
    # BUG-03: after exhausting retries the layer is skipped, not fatal.
    service._RETRY_BACKOFF_BASE = 0
    layer = {
        "simplified_stem": "pais_simple",
        "url_attr": "country_geojson_url",
        "raw_tmp": "pais_raw_tmp.geojson",
    }
    mock_settings.country_geojson_url = "http://example.com/country.geojson"
    mock_settings.s3_bucket_name = ""
    mock_processor.download.side_effect = RuntimeError("IGN unreachable")
    service._needs_regen = [(layer, [(1, 0.001)])]

    await service.regenerate()  # does not raise

    assert mock_processor.download.await_count == service._MAX_RETRIES
    mock_processor.simplify.assert_not_awaited()
    service.logger.error.assert_called()


# ── S3 unreachable (degraded, local-only) ────────────────────────────────────


async def test_ensure_all_falls_back_to_local_only_when_s3_unreachable(
    service, mock_storage, tmp_path
):
    mock_storage.list_keys.side_effect = StorageUnavailableError("refused")
    present = tmp_path / "pais_simple_L1_T0p001_20260322.geojson"
    present.touch()

    result = await service.ensure_all()  # does not raise

    assert service.s3_degraded is True
    assert present.exists()
    missing = {layer["simplified_stem"]: levels for layer, levels in result}
    assert missing["pais_simple"] == [(2, 0.01)]
    assert missing["departamentos_simple"] == [(None, 0.005)]
    mock_storage.upload.assert_not_called()


async def test_ensure_all_clears_degraded_once_s3_is_back(service, mock_storage):
    mock_storage.list_keys.side_effect = StorageUnavailableError("refused")
    await service.ensure_all()

    mock_storage.list_keys.side_effect = None
    mock_storage.list_keys.return_value = []
    await service.ensure_all()

    assert service.s3_degraded is False


async def test_regenerate_skips_upload_while_s3_degraded(
    service, mock_storage, mock_settings, mock_processor
):
    mock_storage.list_keys.side_effect = StorageUnavailableError("refused")
    mock_settings.country_geojson_url = "http://example.com/country.geojson"
    mock_settings.departments_geojson_url = "http://example.com/depts.geojson"

    async def fake_download(url, path):
        Path(path).touch()

    mock_processor.download.side_effect = fake_download
    await service.ensure_all()

    assert await service.regenerate() is True
    mock_storage.upload.assert_not_called()


async def test_regenerate_keeps_layer_when_upload_hits_s3_outage(
    service, mock_storage, mock_settings, mock_processor
):
    service._RETRY_BACKOFF_BASE = 0
    mock_settings.country_geojson_url = "http://example.com/country.geojson"
    mock_storage.upload.side_effect = StorageUnavailableError("refused")
    layer = {
        "simplified_stem": "pais_simple",
        "url_attr": "country_geojson_url",
        "raw_tmp": "pais_raw_tmp.geojson",
    }

    async def fake_download(url, path):
        Path(path).touch()

    mock_processor.download.side_effect = fake_download
    service._needs_regen = [(layer, [(1, 0.001)])]

    assert await service.regenerate() is True
    mock_processor.simplify.assert_awaited_once()
    assert service.s3_degraded is True


async def test_regenerate_returns_false_when_a_layer_fails(
    service, mock_settings, mock_processor
):
    service._RETRY_BACKOFF_BASE = 0
    mock_settings.country_geojson_url = "http://example.com/country.geojson"
    mock_processor.download.side_effect = RuntimeError("IGN unreachable")
    layer = {
        "simplified_stem": "pais_simple",
        "url_attr": "country_geojson_url",
        "raw_tmp": "pais_raw_tmp.geojson",
    }
    service._needs_regen = [(layer, [(1, 0.001)])]

    assert await service.regenerate() is False


# ── derived layers ────────────────────────────────────────────────────────────


class _RecordingDerivedLayer(IDerivedLayer):
    """Derived-layer double: records each ensure() and answers `ready`."""

    def __init__(self, ready: bool = True):
        self.ready = ready
        self.calls: list[bool] = []

    async def ensure(self, use_s3: bool) -> bool:
        self.calls.append(use_s3)
        return self.ready


def _with_derived(service, derived):
    return GeoLayerSyncService(
        service.settings, service.storage, service.processor, service.logger, [derived]
    )


async def test_regenerate_brings_derived_layers_up_to_date_last(service):
    derived = _RecordingDerivedLayer()
    sync = _with_derived(service, derived)
    await sync.ensure_all()

    assert await sync.regenerate() is True
    assert derived.calls == [True]


async def test_regenerate_reports_a_derived_layer_that_is_not_ready(service):
    sync = _with_derived(service, _RecordingDerivedLayer(ready=False))
    await sync.ensure_all()

    assert await sync.regenerate() is False


async def test_regenerate_builds_derived_layers_local_only_while_s3_degraded(
    service, mock_storage
):
    mock_storage.list_keys.side_effect = StorageUnavailableError("refused")
    derived = _RecordingDerivedLayer()
    sync = _with_derived(service, derived)
    await sync.ensure_all()

    await sync.regenerate()

    assert derived.calls == [False]
