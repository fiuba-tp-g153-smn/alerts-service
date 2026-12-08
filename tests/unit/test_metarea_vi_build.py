"""Tests for the METAREA VI geometry build script (scripts/metarea_vi/build.py).

The script owns the zone geometry that both this service and the frontend use,
so these tests pin what both consumers rely on: the committed outputs are in
sync with the sources, codes and labels are the agreed ones, both files carry
the same version, and the zone polygons tile the area without overlaps or gaps.
"""

import dataclasses
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon, shape
from shapely.ops import unary_union

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO_ROOT / "scripts" / "metarea_vi" / "build.py"
_NEIGHBOURS = _REPO_ROOT / "resources" / "metarea_vi" / "tierra_vecinos.geojson"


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
EXPECTED_CODES = [code for code, _, _ in EXPECTED_ZONES]


@pytest.fixture(name="outputs", scope="module")
def fixture_outputs():
    return build.build()


def _features(document: str) -> list[dict]:
    return json.loads(document)["features"]


def _by_geometry(document: str, geometry_type: str) -> list[dict]:
    return [f for f in _features(document) if f["geometry"]["type"] == geometry_type]


def _polygons(outputs) -> dict[str, Polygon]:
    return {
        f["properties"]["code"]: shape(f["geometry"])
        for f in _by_geometry(outputs.service, "Polygon")
    }


# ── Outputs and naming ───────────────────────────────────────────────────────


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


def test_moving_a_closure_changes_the_version(outputs, monkeypatch):
    monkeypatch.setitem(build.CLOSURES, "ZonaD", ((-69.5, -47.95179), (-69.5, -45.0)))

    assert build.build().version != outputs.version


def test_front_has_one_line_and_one_label_per_zone(outputs):
    lines = _by_geometry(outputs.front, "LineString")
    labels = _by_geometry(outputs.front, "Point")

    assert [f["properties"]["id"] for f in lines] == [z.id for z in build.ZONES]
    assert [f["properties"]["label"] for f in labels] == [z[1] for z in EXPECTED_ZONES]
    assert [f["properties"]["minZoom"] for f in labels] == [
        6 if code == "F" else 5 if kind == "coastal" else 0
        for code, _, kind in EXPECTED_ZONES
    ]


# ── Zone polygons ────────────────────────────────────────────────────────────


def test_every_zone_has_a_valid_counterclockwise_polygon(outputs):
    features = _by_geometry(outputs.service, "Polygon")

    assert [f["properties"]["code"] for f in features] == EXPECTED_CODES
    for feature in features:
        (ring,) = feature["geometry"]["coordinates"]
        assert ring[0] == ring[-1]
        assert shape(feature["geometry"]).is_valid
        assert build.ring_twice_area([tuple(v) for v in ring]) > 0


def test_zone_polygons_share_edges_but_no_area(outputs):
    polygons = list(_polygons(outputs).values())

    for i, first in enumerate(polygons):
        for second in polygons[i + 1 :]:
            assert first.intersection(second).area <= build.OVERLAP_TOLERANCE


def test_zone_polygons_leave_no_gap_between_them(outputs):
    union = unary_union(list(_polygons(outputs).values()))

    assert union.geom_type == "Polygon"
    assert not list(union.interiors)


def test_coastal_zones_are_closed_inland_through_their_closure(outputs):
    polygons = _polygons(outputs)

    for zone in build.ZONES:
        closure = build.CLOSURES.get(zone.source, ())
        boundary = polygons[zone.code].exterior
        assert all(boundary.distance(Point(v)) < 1e-9 for v in closure)
    assert {z.code for z in build.ZONES if z.source in build.CLOSURES} == {
        "RIO_DE_LA_PLATA",
        "A",
        "B",
        "C",
        "D",
        "E",
        "F",
    }


def test_open_sea_points_fall_in_the_expected_zone(outputs):
    polygons = _polygons(outputs)
    samples = {
        "RIO_DE_LA_PLATA": (-56.5, -35.2),  # mid-estuary
        "A": (-56.0, -38.0),  # off Mar del Plata
        "B": (-64.6, -40.9),  # Golfo San Matías north of 41°S
        "C": (-64.6, -41.5),  # Golfo San Matías south of 41°S
        "D": (-66.5, -46.0),  # Golfo San Jorge
        "E": (-68.3, -53.1),  # Bahía San Sebastián
        "F": (-64.0, -54.5),  # Estrecho de Le Maire
        "DRAKE": (-65.0, -57.0),
    }

    for code, point in samples.items():
        assert polygons[code].contains(Point(point)), code


def test_the_strait_of_magellan_is_left_out(outputs):
    strait = Point(-70.0, -53.0)  # near Punta Arenas, Chilean inland waters

    assert not any(p.contains(strait) for p in _polygons(outputs).values())


def test_official_corrections_are_applied(outputs):
    polygons = _polygons(outputs)
    drake_lons = {lon for lon, _ in polygons["DRAKE"].exterior.coords}
    norte_ring = list(polygons["NORTE"].exterior.coords)

    assert min(drake_lons) == -67.26667  # 67°16'W, not the source's 66°44'W
    assert (-51.7734, -40.0) in norte_ring  # on Zona B's edge, not (-51.75, -40)


# ── Failures abort the build ─────────────────────────────────────────────────


def test_a_correction_whose_vertex_is_missing_aborts_the_build(monkeypatch):
    monkeypatch.setitem(build.CORRECTIONS, "ZonaA", (((-1.0, -1.0), (0.0, 0.0)),))

    with pytest.raises(build.BuildError, match="not found in the source"):
        build.build()


def test_a_label_anchor_outside_its_zone_aborts_the_build(monkeypatch):
    monkeypatch.setitem(build.LABEL_POSITIONS, "ZonaF", (-58.0, -54.5))

    with pytest.raises(build.BuildError, match="falls outside the zone"):
        build.build()


@pytest.mark.parametrize(
    ("table_name", "value"),
    [
        ("CORRECTIONS", ()),
        ("LABEL_POSITIONS", (-60.0, -45.0)),
        ("LABEL_MIN_ZOOM_OVERRIDES", 6),
        ("CLOSURES", ()),
    ],
)
def test_a_table_entry_for_an_unknown_layer_aborts_the_build(
    monkeypatch, table_name, value
):
    monkeypatch.setitem(getattr(build, table_name), "ZonaZ", value)

    with pytest.raises(build.BuildError, match=f"{table_name} for unknown layers"):
        build.build()


def test_an_open_zone_without_a_closure_aborts_the_build(monkeypatch):
    monkeypatch.delitem(build.CLOSURES, "ZonaB")

    with pytest.raises(build.BuildError, match="has no closure"):
        build.build()


def test_a_closure_reaching_into_another_zone_aborts_the_build(monkeypatch):
    # A valid ring, but closing Zona A a degree south of 38°30'S swallows a strip
    # of Zona B.
    monkeypatch.setitem(
        build.CLOSURES,
        "ZonaA",
        ((-60.0, -39.5), (-70.0, -39.5), (-70.0, -36.29279)),
    )

    with pytest.raises(build.BuildError, match="overlap"):
        build.build()


def test_a_self_crossing_closure_aborts_the_build(monkeypatch):
    # Closing Zona A out at sea makes its ring cross its own line.
    monkeypatch.setitem(build.CLOSURES, "ZonaA", ((-30.0, -38.5), (-30.0, -36.29279)))

    with pytest.raises(build.BuildError, match="invalid or empty polygon"):
        build.build()


# ── Neighbour-land mask ──────────────────────────────────────────────────────


def test_neighbour_land_mask_holds_uruguay_chile_and_brazil():
    document = json.loads(_NEIGHBOURS.read_text(encoding="utf-8"))

    assert document["source"].startswith("Natural Earth 10m admin_0_countries")
    assert [f["properties"]["iso_a3"] for f in document["features"]] == [
        "BRA",
        "CHL",
        "URY",
    ]
    for feature in document["features"]:
        geometry = shape(feature["geometry"])
        lon_min, lat_min, lon_max, lat_max = geometry.bounds
        assert geometry.is_valid
        assert lon_min >= -76.0 and lat_min >= -61.0 and lat_max <= -30.0
