#!/usr/bin/env python3
"""Build the METAREA VI zone geometry from the SMN shapefiles in `source/`.

alerts-service owns this geometry: the polygons it cuts alerts with and the
lines the frontend draws must come from the same source, or a forecaster would
see one boundary while the alert is cut along another. Two outputs, both
committed, both carrying the same `version` (a hash of the zone codes, the
corrected vertices and the inland closures) so a stale copy can be told apart:

- `resources/metarea_vi/metarea_vi_zonas.geojson` — for this service: one
  Polygon per zone with `{code, label, name, kind}`. The open coastal zones
  (Río de la Plata, A-F) are closed inland (`CLOSURES`), so subtracting land
  from a polygon leaves exactly the zone's sea.
- `scripts/metarea_vi/frontend/metarea-vi.json` — for the frontend, copied by hand to
  `visualizator/public/geo/metarea-vi.json`: one LineString per zone with
  `{id, name}`, then one label Point per zone with `{id, label, minZoom}`.

Usage (from the repository root, in an environment with the project
dependencies; the test image has them):
    python3 scripts/metarea_vi/build.py           # (re)write both outputs
    python3 scripts/metarea_vi/build.py --check   # exit 1 if either is stale

    docker run --rm -u "$(id -u):$(id -g)" -v "$PWD:/app" -w /app \
        alerts-service-test python scripts/metarea_vi/build.py

`scripts/metarea_vi/preview.py` draws the polygons over the land they will be
cut against, to review the closures by eye.

The `.shp` sources are plain PolyLine shapefiles, parsed directly instead of
depending on GDAL; shapely validates the resulting polygons.

Sources
-------
`source/` holds the SMN shapefiles (2017-09 and 2018-03), unmodified. Every
change to their geometry lives in `CORRECTIONS`, justified against the official
definitions published in the SHN/SMN METAREA VI bulletin, "Referencias METAREA
VI" (consulted 2026-11-23):
    https://www.hidro.gov.ar/smara/GP/BoletinOlasMetVI.asp?op=3

Known differences that are deliberately NOT corrected (all <= ~5 km; fixing them
needs a coastline, since those vertices are where a boundary meets the coast):
  - B/C boundary at 41°02'15"S in the source, 41°S in the official text.
  - D/E boundary at 47°57'06"S in the source, 48°S in the official text.
  - Río de la Plata/A boundary at 36°17'34"S; Punta Rasa is at 36°17'23"S.
  - The coastal zones' "300 nautical miles offshore" edge is approximated by
    straight segments in the source.

Consequences of closing the coastal zones along their boundary latitudes
(see `CLOSURES`), all small and deliberate:
  - The southern tip of Bahía Samborombón, south of 36°17'34"S, falls in A;
    the official Río de la Plata limit (Punta del Este - Punta Rasa) would put
    the whole bay in Río de la Plata.
  - Golfo San Matías is split between B and C at 41°02'15"S, and Golfo San
    Jorge between C and D at 45°S, as the official latitude bands say.
  - F includes the Beagle Channel east of 68°35'W, Chile's half too: the
    boundary runs mid-channel and no source here draws it.
  - Río de la Plata includes the last stretch of the Uruguay River below
    33°44'S, which neither land layer covers (it is the border).
  - At Punta Dúngeness the IGN and Natural Earth coasts disagree by a few
    kilometres, so the closure crosses ~7 km of water there.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from shapely.geometry import Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
SOURCE_DIR = SCRIPT_DIR / "source"
SERVICE_OUTPUT = REPO_ROOT / "resources" / "metarea_vi" / "metarea_vi_zonas.geojson"
FRONT_OUTPUT = SCRIPT_DIR / "frontend" / "metarea-vi.json"

COORDINATE_PRECISION = 5  # ~1 m
VERTEX_MATCH_TOLERANCE = 1e-7  # degrees; absorbs float noise from the .shp doubles
VERSION_LENGTH = 12  # hex characters of the SHA-256 kept as `version`

# Sanity envelope for METAREA VI (lon_min, lat_min, lon_max, lat_max), slightly
# padded: 20°W..67°16'W, Uruguay/Brazil frontier (33°45'S)..60°S.
EXPECTED_BBOX = (-68.0, -61.0, -20.0, -33.0)
# The polygons also reach inland, to the closures' meridians.
POLYGON_BBOX = (-71.0, -61.0, -20.0, -33.0)
# Two zones may share an edge but not area. Rounding coordinates to 5 decimals
# leaves slivers of ~1e-6 square degrees where a vertex sits on a shared edge.
OVERLAP_TOLERANCE = 1e-5  # square degrees

SHP_FILE_CODE = 9994
SHP_HEADER_SIZE = 100
SHP_NULL = 0
SHP_POLYLINE = 3

Coord = tuple[float, float]
Feature = dict[str, object]
ZoneKind = Literal["coastal", "oceanic"]

# Zoom from which each kind of label is shown. Coastal zones are a few degrees
# tall, so their labels would pile up below zoom 5; oceanic areas fit from the
# outset. The frontend only reads `minZoom`, so the rule lives here.
LABEL_MIN_ZOOM: dict[ZoneKind, int] = {"coastal": 5, "oceanic": 0}

# Zones whose label needs more zoom than its kind gives it. Zona F is 1° tall
# and runs east only to 60°W: "F (COSTA DE FIN DEL MUNDO)" is ~165 px wide, more
# than the open water between Tierra del Fuego and that limit at zoom 5.
LABEL_MIN_ZOOM_OVERRIDES: dict[str, int] = {"ZonaF": 6}


@dataclass(frozen=True, slots=True)
class Zone:
    """One METAREA VI zone and how it is named everywhere it is shown or stored."""

    source: str  # shapefile basename, without extension
    code: str  # stored in taviso_temporal.Zonas_metarea; never shown
    id: str  # frontend feature id
    name: str  # readable form of the file name
    label: str  # shown on the map and in the alert panels
    kind: ZoneKind  # as the official text classifies it: G is coastal, Drake an area


# Output order is the bulletin's: coastal zones north to south, then the oceanic
# areas. `Zonas_metarea` lists codes in this same order.
ZONES: tuple[Zone, ...] = (
    Zone(
        "RioDeLaPlata",
        "RIO_DE_LA_PLATA",
        "rio-de-la-plata",
        "Río de la Plata",
        "RÍO DE LA PLATA",
        "coastal",
    ),
    Zone("ZonaA", "A", "zona-a", "Zona A", "A (MAR DEL PLATA)", "coastal"),
    Zone("ZonaB", "B", "zona-b", "Zona B", "B (RINCÓN BAHÍA BLANCA)", "coastal"),
    Zone("ZonaC", "C", "zona-c", "Zona C", "C (PENÍNSULA DE VALDÉS)", "coastal"),
    Zone("ZonaD", "D", "zona-d", "Zona D", "D (GOLFO SAN JORGE)", "coastal"),
    Zone("ZonaE", "E", "zona-e", "Zona E", "E (PATAGONIA SUR)", "coastal"),
    Zone("ZonaF", "F", "zona-f", "Zona F", "F (COSTA DE FIN DEL MUNDO)", "coastal"),
    Zone(
        "ZonaMalvinas",
        "G",
        "zona-malvinas",
        "Zona Malvinas",
        "G (ISLAS MALVINAS)",
        "coastal",
    ),
    Zone("AreaNorte", "NORTE", "area-norte", "Área Norte", "NORTE", "oceanic"),
    Zone(
        "AreaCentroOeste",
        "CENTRO_OESTE",
        "area-centro-oeste",
        "Área Centro Oeste",
        "CENTRO OESTE",
        "oceanic",
    ),
    Zone(
        "AreaCentroEste",
        "CENTRO_ESTE",
        "area-centro-este",
        "Área Centro Este",
        "CENTRO ESTE",
        "oceanic",
    ),
    Zone(
        "ZonaSudoesteB",
        "SUR_OESTE",
        "zona-sudoeste-b",
        "Zona Sudoeste B",
        "SUR OESTE",
        "oceanic",
    ),
    Zone(
        "AreaSudeste", "SUR_ESTE", "area-sudeste", "Área Sudeste", "SUR ESTE", "oceanic"
    ),
    Zone("ZonaDrake", "DRAKE", "zona-drake", "Zona Drake", "DRAKE", "oceanic"),
)

# Label anchors that override the computed centroid (see `build_label_feature`),
# where the centroid lands on or against land, or where the label drawn on it
# (centred, ~6 px per character at 11 px) crosses the zone's edge from its
# minZoom on. Each must still fall inside its zone.
LABEL_POSITIONS: dict[str, Coord] = {
    # At zoom 5 the label on the centroid (-53.20, -35.43) touches the zone's
    # oblique eastern edge.
    "RioDeLaPlata": (-53.4, -35.45),
    # At zoom 5 the label on the centroid (-62.84, -46.48) ends on 60°W.
    "ZonaD": (-63.2, -46.48),
    # At zoom 5 the label on the centroid (-63.88, -50.87) crosses Zona G's
    # western edge.
    "ZonaE": (-64.6, -50.87),
    # The centroid (-59, -52) sits on the islands themselves; move it to open
    # water south of them, still inside the zone.
    "ZonaMalvinas": (-59.0, -53.2),
    # The centroid (-63.66, -54.50) is pressed against Isla de los Estados; at
    # zoom 6 the label must also end short of 60°W.
    "ZonaF": (-62.2, -54.5),
}

# Point on Zona B's eastern edge, (-50, -38.5) -> (-53, -41.0375), at 40°S.
_ZONA_B_EDGE_AT_40S: Coord = (-50.0 - 3.0 * 1.5 / 2.5375, -40.0)

# 67°16'W, the official western limit of Área Drake and of METAREA VI.
_DRAKE_WEST_LON = -(67.0 + 16.0 / 60.0)

# Vertex replacements per source shapefile: (vertex in the source, replacement).
# Every listed vertex MUST exist in its layer, or the build aborts, so a changed
# source can never silently receive a stale correction.
CORRECTIONS: dict[str, tuple[tuple[Coord, Coord], ...]] = {
    # Official text: Área Norte spans "desde límite oriental de Zonas A y B" and
    # Área Centro Oeste "desde límite oriental de Zonas B, C, D y E", i.e. their
    # western edge IS the coastal zones' eastern edge. The source puts it at
    # (-51.75, -40), ~2 km off Zona B's edge, leaving a sliver; snap it onto the
    # coastal edge, which the definition takes as the reference.
    "AreaNorte": (((-51.75, -40.0), _ZONA_B_EDGE_AT_40S),),
    "AreaCentroOeste": (((-51.75, -40.0), _ZONA_B_EDGE_AT_40S),),
    # Official text: Área Drake spans "desde latitud 55º Sur hasta 60º Sur y desde
    # longitud 67º16' Oeste hasta 60º Oeste" (also the WMO western limit of
    # METAREA VI, and the SHN 2023 map). The source stops at 66°44'W and starts
    # its northern edge at a coastal point at 55.0601°S.
    "ZonaDrake": (
        ((-66.73982, -55.0601), (_DRAKE_WEST_LON, -55.0)),
        ((-66.73982, -60.0), (_DRAKE_WEST_LON, -60.0)),
    ),
    # Keep the F/Drake boundary shared after moving Drake's north-west corner.
    "ZonaF": (((-66.73982, -55.0601), (_DRAKE_WEST_LON, -55.0)),),
}


# Inland closures of the open coastal zones. Each source line runs from one coast
# point to another; these vertices continue from the line's last vertex back to
# its first one over land, so the polygon minus land is exactly the zone's sea.
# The official zones are latitude bands "desde la costa hasta 300 millas
# náuticas", so each closure carries the zone's boundary latitudes inland to a
# meridian over land and joins them there. Neighbouring zones share those
# latitudes, so their polygons tile without overlapping, on land as at sea.
_INLAND_LON = -70.0  # over Argentine land at every latitude from 36°S to 52°S
# The zone's head: west of the Paraná and Uruguay mouths ("desde la desembocadura
# de los ríos Paraná y Uruguay").
_RIO_DE_LA_PLATA_INLAND_LON = -59.0
# Inside Argentine Tierra del Fuego, just east of the 68°36'38"W border. The IGN
# and Natural Earth borders lie ~1.6 km apart there, and a closure drawn along
# the border itself would let that gap through as sea.
_TIERRA_DEL_FUEGO_INLAND_LON = -68.59
# The eastern mouth of the Strait of Magellan, the Argentina-Chile maritime limit
# (1984 Treaty of Peace and Friendship): Cabo del Espíritu Santo, where the
# Tierra del Fuego border meets the strait, to Punta Dúngeness. Crossing it here
# keeps the strait, Chilean inland waters, out of zone E.
_CABO_DEL_ESPIRITU_SANTO: Coord = (_TIERRA_DEL_FUEGO_INLAND_LON, -52.655)
_PUNTA_DUNGENESS: Coord = (-68.4392, -52.3986)

CLOSURES: dict[str, tuple[Coord, ...]] = {
    "RioDeLaPlata": (
        (_RIO_DE_LA_PLATA_INLAND_LON, -36.29279),
        (_RIO_DE_LA_PLATA_INLAND_LON, -33.73437),
    ),
    "ZonaA": ((_INLAND_LON, -38.5), (_INLAND_LON, -36.29279)),
    "ZonaB": ((_INLAND_LON, -41.0375), (_INLAND_LON, -38.5)),
    "ZonaC": ((_INLAND_LON, -45.0), (_INLAND_LON, -41.0375)),
    "ZonaD": ((_INLAND_LON, -47.95179), (_INLAND_LON, -45.0)),
    "ZonaE": (
        (_TIERRA_DEL_FUEGO_INLAND_LON, -54.0),
        _CABO_DEL_ESPIRITU_SANTO,
        _PUNTA_DUNGENESS,
        # North over the Argentine mainland, clear of Bahía Posesión (Chile).
        (-68.45, -52.30),
        (-69.3, -51.95),
        (_INLAND_LON, -51.9),
        (_INLAND_LON, -47.95179),
    ),
    "ZonaF": (
        (_TIERRA_DEL_FUEGO_INLAND_LON, -55.0),
        (_TIERRA_DEL_FUEGO_INLAND_LON, -54.0),
    ),
}


class BuildError(Exception):
    """The sources or tables are inconsistent; the outputs must not be written."""


@dataclass(frozen=True, slots=True)
class BuildOutputs:
    """The serialized documents, keyed by where each one is written."""

    version: str
    service: str
    front: str

    def by_path(self) -> dict[Path, str]:
        """Each output document with the path it is written to."""
        return {SERVICE_OUTPUT: self.service, FRONT_OUTPUT: self.front}


# ── Shapefile reading ────────────────────────────────────────────────────────


def read_polyline_parts(shp_path: Path) -> list[list[Coord]]:
    """Return every part of every PolyLine record in a `.shp` file."""
    data = shp_path.read_bytes()
    file_code, shape_type = _read_header(data, shp_path)
    if file_code != SHP_FILE_CODE or shape_type != SHP_POLYLINE:
        raise BuildError(
            f"{shp_path.name}: not a PolyLine shapefile (type {shape_type})"
        )

    parts: list[list[Coord]] = []
    offset = SHP_HEADER_SIZE
    while offset < len(data):
        _, content_words = struct.unpack_from(">ii", data, offset)
        content_start = offset + 8
        parts.extend(_read_polyline_record(data, content_start, shp_path))
        offset = content_start + content_words * 2
    if not parts:
        raise BuildError(f"{shp_path.name}: no geometry")
    return parts


def _read_header(data: bytes, shp_path: Path) -> tuple[int, int]:
    if len(data) < SHP_HEADER_SIZE:
        raise BuildError(f"{shp_path.name}: truncated header")
    (file_code,) = struct.unpack_from(">i", data, 0)
    (shape_type,) = struct.unpack_from("<i", data, 32)
    return file_code, shape_type


def _read_polyline_record(data: bytes, start: int, shp_path: Path) -> list[list[Coord]]:
    (shape_type,) = struct.unpack_from("<i", data, start)
    if shape_type == SHP_NULL:
        return []
    if shape_type != SHP_POLYLINE:
        raise BuildError(f"{shp_path.name}: unsupported record shape type {shape_type}")

    num_parts, num_points = struct.unpack_from("<ii", data, start + 36)
    part_starts = list(struct.unpack_from(f"<{num_parts}i", data, start + 44))
    points_start = start + 44 + 4 * num_parts
    flat = struct.unpack_from(f"<{2 * num_points}d", data, points_start)
    points = [(flat[i], flat[i + 1]) for i in range(0, len(flat), 2)]

    bounds = part_starts + [num_points]
    return [points[bounds[i] : bounds[i + 1]] for i in range(num_parts)]


def assert_wgs84(prj_path: Path) -> None:
    """Fail unless the `.prj` declares geographic WGS84 coordinates."""
    wkt = prj_path.read_text(encoding="utf-8")
    if not wkt.startswith("GEOGCS[") or "WGS_1984" not in wkt.replace(" ", "_"):
        raise BuildError(
            f"{prj_path.name}: expected geographic WGS84, got {wkt[:60]!r}"
        )


# ── Zone lines ───────────────────────────────────────────────────────────────


def apply_corrections(source: str, parts: list[list[Coord]]) -> list[list[Coord]]:
    """Replace the vertices listed in `CORRECTIONS` for this layer."""
    corrected = [list(part) for part in parts]
    for original, replacement in CORRECTIONS.get(source, ()):
        hits = 0
        for part in corrected:
            for i, vertex in enumerate(part):
                if _same_vertex(vertex, original):
                    part[i] = replacement
                    hits += 1
        if hits == 0:
            raise BuildError(
                f"{source}: correction vertex {original} not found in the source"
            )
    return corrected


def _same_vertex(a: Coord, b: Coord) -> bool:
    return (
        abs(a[0] - b[0]) <= VERTEX_MATCH_TOLERANCE
        and abs(a[1] - b[1]) <= VERTEX_MATCH_TOLERANCE
    )


def build_line_feature(zone: Zone) -> Feature:
    """Read, validate and correct one zone, as the frontend's line Feature."""
    assert_wgs84(SOURCE_DIR / f"{zone.source}.prj")
    parts = read_polyline_parts(SOURCE_DIR / f"{zone.source}.shp")
    lines = [
        [_round(v) for v in part] for part in apply_corrections(zone.source, parts)
    ]
    if any(len(line) < 2 for line in lines):
        raise BuildError(f"{zone.source}: a line has fewer than two vertices")

    geometry: dict[str, object] = (
        {"type": "LineString", "coordinates": lines[0]}
        if len(lines) == 1
        else {"type": "MultiLineString", "coordinates": lines}
    )
    return {
        "type": "Feature",
        "properties": {"id": zone.id, "name": zone.name},
        "geometry": geometry,
    }


def _round(vertex: Coord) -> list[float]:
    return [
        round(vertex[0], COORDINATE_PRECISION),
        round(vertex[1], COORDINATE_PRECISION),
    ]


def line_coordinates(line_feature: Feature) -> list[list[float]]:
    """The single line of a zone; every zone must be one LineString."""
    geometry = line_feature["geometry"]
    if geometry["type"] != "LineString":  # type: ignore[index]
        raise BuildError("every zone must be a single LineString")
    return geometry["coordinates"]  # type: ignore[index]


def is_closed(line_feature: Feature) -> bool:
    """Whether the zone's source line already closes on itself."""
    coords = line_coordinates(line_feature)
    return coords[0] == coords[-1]


# ── Rings: labels and polygons ───────────────────────────────────────────────


def zone_ring(line_feature: Feature) -> list[Coord]:
    """The zone as a closed ring.

    Oceanic areas already are closed rings. A coastal zone is an open line from
    one coast point to another (the coast closes it), so it is closed with the
    straight chord between its two ends: close enough to the real coastline to
    place a label and test containment, not to cut alerts with.
    """
    ring = [(lon, lat) for lon, lat in line_coordinates(line_feature)]
    return ring if ring[0] == ring[-1] else ring + [ring[0]]


def ring_twice_area(ring: list[Coord]) -> float:
    """Twice the signed area of a closed ring; positive when counterclockwise."""
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(ring, ring[1:]))


def ring_centroid(ring: list[Coord]) -> Coord:
    """Area centroid of a closed ring (shoelace formula)."""
    twice_area = ring_twice_area(ring)
    if twice_area == 0:
        raise BuildError("degenerate zone ring (zero area)")
    pairs = list(zip(ring, ring[1:]))
    cx = sum((x0 + x1) * (x0 * y1 - x1 * y0) for (x0, y0), (x1, y1) in pairs)
    cy = sum((y0 + y1) * (x0 * y1 - x1 * y0) for (x0, y0), (x1, y1) in pairs)
    return cx / (3 * twice_area), cy / (3 * twice_area)


def ring_contains(ring: list[Coord], point: Coord) -> bool:
    """Even-odd ray casting; the ring must be closed."""
    x, y = point
    inside = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside


def build_label_feature(zone: Zone, line_feature: Feature) -> Feature:
    """The zone's label Point: a `LABEL_POSITIONS` override or the ring centroid."""
    ring = zone_ring(line_feature)
    anchor = LABEL_POSITIONS.get(zone.source) or ring_centroid(ring)
    if not ring_contains(ring, anchor):
        raise BuildError(f"{zone.source}: label anchor {anchor} falls outside the zone")
    return {
        "type": "Feature",
        "properties": {
            "id": zone.id,
            "label": zone.label,
            "minZoom": LABEL_MIN_ZOOM_OVERRIDES.get(
                zone.source, LABEL_MIN_ZOOM[zone.kind]
            ),
        },
        "geometry": {"type": "Point", "coordinates": _round(anchor)},
    }


def polygon_ring(zone: Zone, line_feature: Feature) -> list[Coord]:
    """The zone's closed ring for cutting: its line plus its inland closure.

    A zone whose source line is open must have a closure, and one whose line
    already closes must not: either mismatch means the tables went stale.
    """
    ring: list[Coord] = [(lon, lat) for lon, lat in line_coordinates(line_feature)]
    closure = CLOSURES.get(zone.source)
    if is_closed(line_feature):
        if closure:
            raise BuildError(f"{zone.source}: closed in the source, yet has a closure")
        return ring
    if not closure:
        raise BuildError(f"{zone.source}: open in the source and has no closure")
    return ring + list(closure) + [ring[0]]


def build_polygon_feature(zone: Zone, line_feature: Feature) -> Feature:
    """The service's Polygon for a zone, its exterior ring counterclockwise."""
    ring = polygon_ring(zone, line_feature)
    if len(ring) < 4:
        raise BuildError(f"{zone.source}: a polygon ring needs at least four vertices")
    polygon = Polygon(ring)
    if not polygon.is_valid or polygon.area == 0:
        raise BuildError(f"{zone.source}: invalid or empty polygon")
    ring = [tuple(v) for v in orient(polygon, sign=1.0).exterior.coords]
    return {
        "type": "Feature",
        "properties": {
            "code": zone.code,
            "label": zone.label,
            "name": zone.name,
            "kind": zone.kind,
        },
        "geometry": {"type": "Polygon", "coordinates": [[list(v) for v in ring]]},
    }


# ── Checks ───────────────────────────────────────────────────────────────────


def check_tables() -> None:
    """`source/`, `ZONES` and the correction tables agree; keys are unique."""
    on_disk = {path.stem for path in SOURCE_DIR.glob("*.shp")}
    declared = {zone.source for zone in ZONES}
    if on_disk != declared:
        raise BuildError(
            f"source/ and ZONES differ: missing in ZONES {sorted(on_disk - declared)}, "
            f"missing on disk {sorted(declared - on_disk)}"
        )
    for attribute in ("code", "id", "label"):
        if len({getattr(zone, attribute) for zone in ZONES}) != len(ZONES):
            raise BuildError(f"duplicate {attribute}s in ZONES")
    if any("," in zone.code or " " in zone.code for zone in ZONES):
        raise BuildError("zone codes are stored comma-separated: no commas or spaces")
    for table_name, table in (
        ("CORRECTIONS", CORRECTIONS),
        ("LABEL_POSITIONS", LABEL_POSITIONS),
        ("LABEL_MIN_ZOOM_OVERRIDES", LABEL_MIN_ZOOM_OVERRIDES),
        ("CLOSURES", CLOSURES),
    ):
        unknown = set(table) - declared
        if unknown:
            raise BuildError(f"{table_name} for unknown layers: {sorted(unknown)}")


def check_within_bbox(
    features: list[Feature], bbox: tuple[float, float, float, float]
) -> None:
    """Every vertex falls inside `bbox` (lon_min, lat_min, lon_max, lat_max)."""
    lon_min, lat_min, lon_max, lat_max = bbox
    for feature in features:
        for lon, lat in _vertices(feature):
            if not (lon_min <= lon <= lon_max and lat_min <= lat <= lat_max):
                props = feature["properties"]
                raise BuildError(f"{props}: vertex ({lon}, {lat}) outside METAREA VI")


def check_polygons_tile(polygons: list[Feature]) -> None:
    """The zone polygons share edges but no area, and leave no hole between them.

    No overlap means no stretch of sea belongs to two zones; a single polygon
    without holes for their union means no stretch between zones belongs to none.
    """
    shapes = [_shape(feature) for feature in polygons]
    for i, first in enumerate(shapes):
        for j in range(i + 1, len(shapes)):
            overlap = first.intersection(shapes[j]).area
            if overlap > OVERLAP_TOLERANCE:
                codes = [_code(polygons[i]), _code(polygons[j])]
                raise BuildError(
                    f"zones {codes} overlap by {overlap:.6f} square degrees"
                )
    union = unary_union(shapes)
    if union.geom_type != "Polygon" or list(union.interiors):
        raise BuildError("the zone polygons leave a gap between them")


def _shape(feature: Feature) -> Polygon:
    (ring,) = feature["geometry"]["coordinates"]  # type: ignore[index]
    return Polygon(ring)


def _code(feature: Feature) -> str:
    return feature["properties"]["code"]  # type: ignore[index]


def _vertices(feature: Feature) -> list[list[float]]:
    geometry = feature["geometry"]
    coords = geometry["coordinates"]  # type: ignore[index]
    if geometry["type"] == "Point":  # type: ignore[index]
        return [coords]
    if geometry["type"] == "LineString":  # type: ignore[index]
        return coords
    return [vertex for part in coords for vertex in part]


# ── Output ───────────────────────────────────────────────────────────────────


def geometry_version(lines: list[Feature]) -> str:
    """Short hash of every zone's code, corrected vertices and inland closure.

    It changes when, and only when, a boundary or a code changes: labels and
    their positions are presentation and do not invalidate the cut geometry.
    """
    payload = [
        [zone.code, line_coordinates(line), CLOSURES.get(zone.source, ())]
        for zone, line in zip(ZONES, lines)
    ]
    canonical = json.dumps(payload, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:VERSION_LENGTH]


def render(features: list[Feature], version: str) -> str:
    """Serialize deterministically: one Feature per line, for readable diffs."""
    lines = [json.dumps(f, ensure_ascii=False, separators=(",", ":")) for f in features]
    head = f'{{"type":"FeatureCollection","version":"{version}","features":[\n'
    return head + ",\n".join(lines) + "\n]}\n"


def build() -> BuildOutputs:
    """Build both output documents from `source/`, or raise `BuildError`."""
    check_tables()
    lines = [build_line_feature(zone) for zone in ZONES]
    labels = [build_label_feature(zone, line) for zone, line in zip(ZONES, lines)]
    polygons = [build_polygon_feature(zone, line) for zone, line in zip(ZONES, lines)]
    check_within_bbox(lines + labels, EXPECTED_BBOX)
    check_within_bbox(polygons, POLYGON_BBOX)
    check_polygons_tile(polygons)
    version = geometry_version(lines)
    return BuildOutputs(
        version=version,
        service=render(polygons, version),
        front=render(lines + labels, version),
    )


def stale_outputs(outputs: BuildOutputs) -> list[Path]:
    """The output files whose committed content differs from `outputs`."""
    return [
        path
        for path, content in outputs.by_path().items()
        if not path.exists() or path.read_text(encoding="utf-8") != content
    ]


def main() -> int:
    """Write the outputs, or with `--check` only verify they are up to date."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="do not write; exit 1 if a committed output differs from a fresh build",
    )
    args = parser.parse_args()

    try:
        outputs = build()
    except BuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.check:
        stale = stale_outputs(outputs)
        for path in stale:
            print(
                f"{path.relative_to(REPO_ROOT)} is stale: rerun this script",
                file=sys.stderr,
            )
        if stale:
            return 1
        print(f"outputs are up to date (version {outputs.version})")
        return 0

    for path, content in outputs.by_path().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        size = len(content.encode("utf-8"))
        print(f"wrote {path.relative_to(REPO_ROOT)} ({size} bytes)")
    print(f"version {outputs.version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
