from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from shapely.geometry import box, shape

from domain.models import (
    AffectedZone,
    CoverageScope,
    MetareaDisabledError,
    MetareaLayerUnavailableError,
)
from services.geo_intersection_service import GeoIntersectionService
from services.metarea_service import MetareaService

_VALID_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[-55.5, -26.5], [-54.5, -26.5], [-54.5, -26.0], [-55.5, -26.0], [-55.5, -26.5]]
    ],
}

_VALID_FEATURE = {
    "type": "Feature",
    "geometry": _VALID_POLYGON,
    "properties": {},
}

_VALID_FEATURE_COLLECTION = {
    "type": "FeatureCollection",
    "features": [_VALID_FEATURE],
}

_TWO_FEATURE_COLLECTION = {
    "type": "FeatureCollection",
    "features": [
        _VALID_FEATURE,
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [0, 0]},
            "properties": {},
        },
    ],
}

_EMPTY_FEATURE_COLLECTION = {"type": "FeatureCollection", "features": []}


@pytest.fixture
def mock_service():
    return AsyncMock(spec=GeoIntersectionService)


@pytest.fixture
def mock_history_repo():
    repo = MagicMock()
    repo.get_recent.return_value = []
    return repo


@pytest.fixture
def app_client(mock_service, mock_history_repo, monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    from main import app
    from container import get_history_repo, get_intersection_service

    app.dependency_overrides[get_intersection_service] = lambda: mock_service
    app.dependency_overrides[get_history_repo] = lambda: mock_history_repo
    yield TestClient(app)
    app.dependency_overrides.clear()


# --- /intersect/country ---


def test_intersect_country_200(app_client, mock_service):
    mock_service.intersect_country.return_value = {
        "type": "FeatureCollection",
        "features": [],
    }

    response = app_client.post("/intersect/country", json=_VALID_POLYGON)

    assert response.status_code == 200
    assert response.json()["type"] == "FeatureCollection"
    mock_service.intersect_country.assert_called_once_with(_VALID_POLYGON, 5)


def test_intersect_country_accepts_feature_wrapper(app_client, mock_service):
    mock_service.intersect_country.return_value = {
        "type": "FeatureCollection",
        "features": [],
    }

    response = app_client.post("/intersect/country", json=_VALID_FEATURE)

    assert response.status_code == 200
    called_geometry = mock_service.intersect_country.call_args.args[0]
    assert called_geometry == _VALID_POLYGON


def test_intersect_country_accepts_feature_collection(app_client, mock_service):
    mock_service.intersect_country.return_value = {
        "type": "FeatureCollection",
        "features": [],
    }

    response = app_client.post("/intersect/country", json=_VALID_FEATURE_COLLECTION)

    assert response.status_code == 200
    called_geometry = mock_service.intersect_country.call_args.args[0]
    assert called_geometry == _VALID_POLYGON


def test_intersect_country_multiple_features_rejected(app_client, mock_service):
    # BUG-06: a multi-feature collection is rejected with 400, not silently reduced
    # to its first feature.
    response = app_client.post("/intersect/country", json=_TWO_FEATURE_COLLECTION)

    assert response.status_code == 400
    mock_service.intersect_country.assert_not_called()


def test_intersect_country_default_level_is_five(app_client, mock_service):
    mock_service.intersect_country.return_value = {
        "type": "FeatureCollection",
        "features": [],
    }

    app_client.post("/intersect/country", json=_VALID_POLYGON)

    assert mock_service.intersect_country.call_args.args[1] == 5


def test_intersect_country_level_param_forwarded_to_service(app_client, mock_service):
    mock_service.intersect_country.return_value = {
        "type": "FeatureCollection",
        "features": [],
    }

    app_client.post("/intersect/country?detail_level=3", json=_VALID_POLYGON)

    assert mock_service.intersect_country.call_args.args[1] == 3


def test_intersect_country_detail_level_5_accepted(app_client, mock_service):
    mock_service.intersect_country.return_value = {
        "type": "FeatureCollection",
        "features": [],
    }

    response = app_client.post("/intersect/country?detail_level=5", json=_VALID_POLYGON)

    assert response.status_code == 200
    assert mock_service.intersect_country.call_args.args[1] == 5


def test_intersect_country_detail_level_6_returns_422(app_client):
    response = app_client.post("/intersect/country?detail_level=6", json=_VALID_POLYGON)

    assert response.status_code == 422


def test_intersect_country_detail_level_0_returns_422(app_client):
    response = app_client.post("/intersect/country?detail_level=0", json=_VALID_POLYGON)

    assert response.status_code == 422


def test_intersect_country_missing_type_422(app_client):
    response = app_client.post("/intersect/country", json={"coordinates": []})

    assert response.status_code == 422


def test_intersect_country_empty_feature_collection_returns_400(
    app_client, mock_service
):
    response = app_client.post("/intersect/country", json=_EMPTY_FEATURE_COLLECTION)

    assert response.status_code == 400


def test_intersect_country_layer_not_found_500(app_client, mock_service):
    mock_service.intersect_country.side_effect = FileNotFoundError("layer not found")

    response = app_client.post("/intersect/country", json=_VALID_POLYGON)

    assert response.status_code == 500


def test_intersect_country_value_error_400(app_client, mock_service):
    mock_service.intersect_country.side_effect = ValueError("bad geometry")

    response = app_client.post("/intersect/country", json=_VALID_POLYGON)

    assert response.status_code == 400


def test_intersect_country_unexpected_exception_returns_400(app_client, mock_service):
    mock_service.intersect_country.side_effect = RuntimeError("unexpected failure")

    response = app_client.post("/intersect/country", json=_VALID_POLYGON)

    assert response.status_code == 400


# --- /intersect/departments ---


def test_intersect_departments_200(app_client, mock_service):
    dep_feature = {
        "properties": {"nombre": "Dep1", "in_id": 1},
        "geometry": {"type": "Polygon", "coordinates": []},
        "intersection": {"type": "Polygon", "coordinates": []},
    }
    mock_service.intersect_departments.return_value = [dep_feature]

    response = app_client.post("/intersect/departments", json=_VALID_POLYGON)

    assert response.status_code == 200
    body = response.json()
    assert body["departments"][0]["properties"]["nombre"] == "Dep1"


def test_intersect_departments_calls_service_with_geometry_only(
    app_client, mock_service
):
    mock_service.intersect_departments.return_value = []

    app_client.post("/intersect/departments", json=_VALID_POLYGON)

    mock_service.intersect_departments.assert_called_once_with(_VALID_POLYGON)


def test_intersect_departments_layer_not_found_500(app_client, mock_service):
    mock_service.intersect_departments.side_effect = FileNotFoundError(
        "layer not found"
    )

    response = app_client.post("/intersect/departments", json=_VALID_POLYGON)

    assert response.status_code == 500


def test_intersect_departments_value_error_returns_400(app_client, mock_service):
    mock_service.intersect_departments.side_effect = ValueError("bad geometry")

    response = app_client.post("/intersect/departments", json=_VALID_POLYGON)

    assert response.status_code == 400


# --- /intersect/layer-refresh-history ---


def test_layer_refresh_history_returns_runs(app_client, mock_history_repo):
    mock_history_repo.get_recent.return_value = [{"status": "success"}]

    response = app_client.get("/intersect/layer-refresh-history")

    assert response.status_code == 200
    assert len(response.json()["runs"]) == 1
    mock_history_repo.get_recent.assert_called_once_with(20)


def test_layer_refresh_history_limit_param_forwarded_to_repo(
    app_client, mock_history_repo
):
    response = app_client.get("/intersect/layer-refresh-history?limit=5")

    assert response.status_code == 200
    mock_history_repo.get_recent.assert_called_once_with(5)


def test_layer_refresh_history_limit_below_min_returns_422(app_client):
    response = app_client.get("/intersect/layer-refresh-history?limit=0")

    assert response.status_code == 422


def test_layer_refresh_history_limit_above_max_returns_422(app_client):
    response = app_client.get("/intersect/layer-refresh-history?limit=101")

    assert response.status_code == 422


# --- /intersect/coverage ---


def test_intersect_coverage_forwards_scope_and_level(app_client, mock_service):
    mock_service.intersect_coverage.return_value = _EMPTY_FEATURE_COLLECTION

    response = app_client.post(
        "/intersect/coverage?scope=land_sea&detail_level=3", json=_VALID_POLYGON
    )

    assert response.status_code == 200
    mock_service.intersect_coverage.assert_called_once_with(
        _VALID_POLYGON, CoverageScope.LAND_SEA, 3
    )


def test_intersect_coverage_defaults_to_land_at_level_five(app_client, mock_service):
    mock_service.intersect_coverage.return_value = _EMPTY_FEATURE_COLLECTION

    app_client.post("/intersect/coverage", json=_VALID_POLYGON)

    mock_service.intersect_coverage.assert_called_once_with(
        _VALID_POLYGON, CoverageScope.LAND, 5
    )


def test_intersect_coverage_unknown_scope_returns_422(app_client):
    response = app_client.post("/intersect/coverage?scope=air", json=_VALID_POLYGON)

    assert response.status_code == 422


def test_intersect_coverage_sea_while_disabled_returns_409(app_client, mock_service):
    mock_service.intersect_coverage.side_effect = MetareaDisabledError("off")

    response = app_client.post("/intersect/coverage?scope=sea", json=_VALID_POLYGON)

    assert response.status_code == 409


def test_intersect_coverage_sea_layer_not_built_returns_503(app_client, mock_service):
    mock_service.intersect_coverage.side_effect = MetareaLayerUnavailableError("L5")

    response = app_client.post("/intersect/coverage?scope=sea", json=_VALID_POLYGON)

    assert response.status_code == 503


# --- /intersect/metarea ---


@pytest.fixture
def mock_metarea_service(app_client):
    from main import app
    from container import get_metarea_service

    service = AsyncMock(spec=MetareaService)
    app.dependency_overrides[get_metarea_service] = lambda: service
    return service


def test_intersect_metarea_lists_zones_with_their_covered_sea(
    app_client, mock_metarea_service
):
    covered = box(-55, -40, -50, -37)
    mock_metarea_service.affected_zones.return_value = [
        AffectedZone("A", "A (MAR DEL PLATA)", "Zona A", covered)
    ]
    mock_metarea_service.version.return_value = "a6acb0786efd"

    response = app_client.post("/intersect/metarea", json=_VALID_POLYGON)

    assert response.status_code == 200
    body = response.json()
    assert body["version"] == "a6acb0786efd"
    (zone,) = body["zones"]
    assert (zone["code"], zone["label"], zone["name"]) == (
        "A",
        "A (MAR DEL PLATA)",
        "Zona A",
    )
    assert shape(zone["intersection"]).equals(covered)
    mock_metarea_service.affected_zones.assert_called_once_with(_VALID_POLYGON)


def test_intersect_metarea_while_disabled_returns_409(app_client, mock_metarea_service):
    mock_metarea_service.affected_zones.side_effect = MetareaDisabledError("off")

    response = app_client.post("/intersect/metarea", json=_VALID_POLYGON)

    assert response.status_code == 409


def test_intersect_metarea_sea_layer_not_built_returns_503(
    app_client, mock_metarea_service
):
    mock_metarea_service.affected_zones.side_effect = MetareaLayerUnavailableError("L7")

    response = app_client.post("/intersect/metarea", json=_VALID_POLYGON)

    assert response.status_code == 503
