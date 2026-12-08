"""Tests for the METAREA VI geometry build script (scripts/metarea_vi/build.py).

The script owns the zone geometry that both this service and the frontend use,
so these tests pin what both consumers rely on: the committed outputs are in
sync with the sources, codes and labels are the agreed ones, and both files
carry the same version.
"""

import dataclasses
import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "metarea_vi" / "build.py"


def _load_build_module():
    spec = importlib.util.spec_from_file_location("metarea_vi_build", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # Registered before execution: dataclasses resolve their module by name.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


build = _load_build_module()

EXPECTED_ZONES = (
    ("RIO_DE_LA_PLATA", "RÍO DE LA PLATA", "coastal"),
    ("A", "A (MAR DEL PLATA)", "coastal"),
    ("B", "B (RINCÓN BAHÍA BLANCA)", "coastal"),
    ("C", "C (PENÍNSULA DE VALDÉS)", "coastal"),
    ("D", "D (GOLFO SAN JORGE)", "coastal"),
    ("E", "E (PATAGONIA SUR)", "coastal"),
    ("F", "F (COSTA DE FIN DEL MUNDO)", "coastal"),
    ("G", "G (ISLAS MALVINAS)", "coastal"),
    ("NORTE", "NORTE", "oceanic"),
    ("CENTRO_OESTE", "CENTRO OESTE", "oceanic"),
    ("CENTRO_ESTE", "CENTRO ESTE", "oceanic"),
    ("SUR_OESTE", "SUR OESTE", "oceanic"),
    ("SUR_ESTE", "SUR ESTE", "oceanic"),
    ("DRAKE", "DRAKE", "oceanic"),
)

# Zones whose source line already closes on itself; the open coastal zones
# need an inland closure before they can become polygons.
CLOSED_ZONE_CODES = [
    "G",
    "NORTE",
    "CENTRO_OESTE",
    "CENTRO_ESTE",
    "SUR_OESTE",
    "SUR_ESTE",
    "DRAKE",
]


@pytest.fixture(name="outputs", scope="module")
def fixture_outputs():
    return build.build()


def _features(document: str) -> list[dict]:
    return json.loads(document)["features"]


def _by_geometry(document: str, geometry_type: str) -> list[dict]:
    return [f for f in _features(document) if f["geometry"]["type"] == geometry_type]


def test_committed_outputs_are_up_to_date(outputs):
    assert build.stale_outputs(outputs) == []


def test_zones_keep_the_agreed_codes_labels_and_order():
    assert tuple((z.code, z.label, z.kind) for z in build.ZONES) == EXPECTED_ZONES


def test_both_outputs_carry_the_same_version(outputs):
    service_version = json.loads(outputs.service)["version"]
    front_version = json.loads(outputs.front)["version"]

    assert service_version == front_version == outputs.version
    assert len(outputs.version) == 12


def test_relabelling_a_zone_does_not_change_the_version(outputs, monkeypatch):
    first, *rest = build.ZONES
    relabelled = (dataclasses.replace(first, label="OTRO NOMBRE"), *rest)
    monkeypatch.setattr(build, "ZONES", relabelled)

    assert build.build().version == outputs.version


def test_front_has_one_line_and_one_label_per_zone(outputs):
    lines = _by_geometry(outputs.front, "LineString")
    labels = _by_geometry(outputs.front, "Point")

    assert [f["properties"]["id"] for f in lines] == [z.id for z in build.ZONES]
    assert [f["properties"]["label"] for f in labels] == [z[1] for z in EXPECTED_ZONES]
    assert [f["properties"]["minZoom"] for f in labels] == [
        5 if kind == "coastal" else 0 for _, _, kind in EXPECTED_ZONES
    ]


def test_service_polygons_are_the_closed_zones_counterclockwise(outputs):
    polygons = _by_geometry(outputs.service, "Polygon")

    assert [f["properties"]["code"] for f in polygons] == CLOSED_ZONE_CODES
    for feature in polygons:
        (ring,) = feature["geometry"]["coordinates"]
        assert ring[0] == ring[-1]
        assert build.ring_twice_area([tuple(v) for v in ring]) > 0


def test_official_corrections_are_applied(outputs):
    polygons = {
        f["properties"]["code"]: f for f in _by_geometry(outputs.service, "Polygon")
    }
    drake_lons = {lon for lon, _ in polygons["DRAKE"]["geometry"]["coordinates"][0]}
    norte_ring = polygons["NORTE"]["geometry"]["coordinates"][0]

    assert min(drake_lons) == -67.26667  # 67°16'W, not the source's 66°44'W
    assert [-51.7734, -40.0] in norte_ring  # on Zona B's edge, not (-51.75, -40)


def test_a_correction_whose_vertex_is_missing_aborts_the_build(monkeypatch):
    monkeypatch.setitem(build.CORRECTIONS, "ZonaA", (((-1.0, -1.0), (0.0, 0.0)),))

    with pytest.raises(build.BuildError, match="not found in the source"):
        build.build()


def test_a_label_anchor_outside_its_zone_aborts_the_build(monkeypatch):
    monkeypatch.setitem(build.LABEL_POSITIONS, "ZonaF", (-58.0, -54.5))

    with pytest.raises(build.BuildError, match="falls outside the zone"):
        build.build()
