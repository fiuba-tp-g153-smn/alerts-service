"""Unit tests for the METAREA VI feature flags in Settings."""

import json

import pytest

from settings import Settings

_FLAGS = ("METAREA_ENABLED", "METAREA_READ_TAVISO_ZONES")


@pytest.fixture(autouse=True)
def _no_flag_env(monkeypatch):
    for name in _FLAGS:
        monkeypatch.delenv(name, raising=False)


def _settings_file(tmp_path, monkeypatch, metarea: dict) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"metarea": metarea}))
    monkeypatch.setenv("SETTINGS_FILE", str(path))


def test_flags_are_off_in_the_shipped_settings():
    settings = Settings()

    assert settings.metarea_enabled is False
    assert settings.metarea_read_taviso_zones is False


def test_flags_are_read_from_the_metarea_section(tmp_path, monkeypatch):
    _settings_file(tmp_path, monkeypatch, {"enabled": True, "read_taviso_zones": True})

    settings = Settings()

    assert settings.metarea_enabled is True
    assert settings.metarea_read_taviso_zones is True


@pytest.mark.parametrize(
    ("raw", "expected"), [("true", True), ("1", True), ("false", False), ("no", False)]
)
def test_the_environment_overrides_the_file(tmp_path, monkeypatch, raw, expected):
    _settings_file(
        tmp_path, monkeypatch, {"enabled": not expected, "read_taviso_zones": False}
    )
    monkeypatch.setenv("METAREA_ENABLED", raw)

    assert Settings().metarea_enabled is expected


def test_an_unrecognised_environment_value_keeps_the_file_value(tmp_path, monkeypatch):
    _settings_file(tmp_path, monkeypatch, {"enabled": True, "read_taviso_zones": False})
    monkeypatch.setenv("METAREA_ENABLED", "quizás")

    assert Settings().metarea_enabled is True
