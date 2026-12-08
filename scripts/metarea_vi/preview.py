#!/usr/bin/env python3
"""Draw the METAREA VI zone polygons over the land they are cut against.

A review aid for `CLOSURES` in `build.py`: each zone's sea (its polygon minus
Argentine land from the IGN layer in `data/`, minus `tierra_vecinos.geojson`) is
filled, its inland closure is drawn dashed, and a per-zone report lists the sea
area, how many pieces it splits into and how much of each closure segment runs
over water (only the planned crossings should).

Usage (from the repository root, with the project dependencies and a `data/`
holding the IGN country layer, e.g. the test image with `data/` mounted):
    python3 scripts/metarea_vi/preview.py --out /tmp/metarea.png
    python3 scripts/metarea_vi/preview.py --out /tmp/sur.png --bbox -70 -56 -62 -50
"""

from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import sys
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # pylint: disable=wrong-import-position
from shapely.geometry import (
    LineString,
    Polygon,
)  # pylint: disable=wrong-import-position
from shapely.ops import unary_union  # pylint: disable=wrong-import-position

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
NEIGHBOURS = REPO_ROOT / "resources" / "metarea_vi" / "tierra_vecinos.geojson"
DEFAULT_ARGENTINA_GLOB = str(REPO_ROOT / "data" / "pais_simple_L3_*.geojson")
# Closes the slivers where the IGN and Natural Earth borders do not meet.
LAND_CLOSING_EPS = 0.005  # degrees


def _load_build():
    spec = importlib.util.spec_from_file_location(
        "metarea_vi_build", SCRIPT_DIR / "build.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_land(argentina_path: str):
    """Argentina (IGN) plus the neighbours, with border slivers closed."""
    argentina = unary_union(gpd.read_file(argentina_path).geometry)
    neighbours = unary_union(gpd.read_file(NEIGHBOURS).geometry)
    land = unary_union([argentina, neighbours])
    return land.buffer(LAND_CLOSING_EPS).buffer(-LAND_CLOSING_EPS)


def report(build, zones_doc: dict, land) -> None:
    """Print each zone's sea area, piece count and closure water crossings."""
    lines = {
        f["properties"]["id"]: f["geometry"]["coordinates"]
        for f in json.loads(build.build().front)["features"]
        if f["geometry"]["type"] == "LineString"
    }
    for zone, feature in zip(build.ZONES, zones_doc["features"]):
        polygon = Polygon(feature["geometry"]["coordinates"][0])
        sea = polygon.difference(land)
        pieces = len(getattr(sea, "geoms", [sea]))
        closure = build.CLOSURES.get(zone.source, ())
        line = lines[zone.id]
        path = [line[-1], *closure, line[0]] if closure else []
        water = [
            round(LineString([a, b]).difference(land).length, 3)
            for a, b in zip(path, path[1:])
        ]
        print(
            f"{zone.code:16} sea {sea.area:8.3f} sq deg in {pieces:3d} piece(s);"
            f" closure water per segment (deg): {water or '-'}"
        )


def draw(build, zones_doc: dict, land, out: Path, bbox) -> None:
    """Fill each zone's sea, outline land and dash the inland closures."""
    fig, ax = plt.subplots(figsize=(12, 12), dpi=110)
    gpd.GeoSeries([land]).plot(
        ax=ax, color="#d9d2c3", edgecolor="#7a6f5a", linewidth=0.3
    )
    colors = plt.get_cmap("tab20")
    for i, feature in enumerate(zones_doc["features"]):
        polygon = Polygon(feature["geometry"]["coordinates"][0])
        gpd.GeoSeries([polygon.difference(land)]).plot(
            ax=ax, color=colors(i % 20), alpha=0.55
        )
        gpd.GeoSeries([polygon.exterior]).plot(ax=ax, color="#333333", linewidth=0.4)
        point = polygon.difference(land).representative_point()
        ax.annotate(
            feature["properties"]["code"], (point.x, point.y), fontsize=7, ha="center"
        )
    for zone in build.ZONES:
        closure = build.CLOSURES.get(zone.source)
        if closure and len(closure) > 1:
            gpd.GeoSeries([LineString(closure)]).plot(
                ax=ax, color="#c62828", linewidth=1.0, linestyle="--"
            )
    if bbox:
        ax.set_xlim(bbox[0], bbox[2])
        ax.set_ylim(bbox[1], bbox[3])
    ax.set_aspect("equal")
    ax.set_title(f"METAREA VI zones, version {zones_doc['version']}")
    fig.savefig(out, bbox_inches="tight")
    print(f"wrote {out}")


def main() -> int:
    """Draw the preview image and print the per-zone report."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--out", type=Path, required=True, help="PNG to write")
    parser.add_argument(
        "--argentina", help="IGN country GeoJSON (default: latest L3 in data/)"
    )
    parser.add_argument(
        "--bbox",
        type=float,
        nargs=4,
        metavar=("W", "S", "E", "N"),
        help="zoom to this box",
    )
    args = parser.parse_args()

    argentina = (
        args.argentina or (sorted(glob.glob(DEFAULT_ARGENTINA_GLOB)) or [None])[-1]
    )
    if not argentina:
        print("error: no IGN country layer in data/; pass --argentina", file=sys.stderr)
        return 2

    build = _load_build()
    zones_doc = json.loads(build.build().service)
    land = load_land(argentina)
    report(build, zones_doc, land)
    draw(build, zones_doc, land, args.out, args.bbox)
    return 0


if __name__ == "__main__":
    sys.exit(main())
