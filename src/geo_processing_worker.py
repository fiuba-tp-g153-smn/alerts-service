"""Subprocess worker for heavy geo processing.

Input (stdin): a JSON list of tasks, each one of
    {"op": "simplify", "in_path": "...", "out_path": "...", "tolerance": 0.01}
    {"op": "metarea_sea", "zones_path": "...", "country_path": "...",
     "neighbours_path": "...", "out_path": "..."}
Output: exits 0 on success, 1 on error (errors printed to stderr).
"""

import json
import os
import sys

import geopandas as gpd
from shapely import make_valid
from shapely.ops import unary_union


def _write_atomic(gdf, out_path: str, driver: str) -> None:
    """Write gdf to a .tmp sidecar then atomically rename to out_path."""
    stem, ext = os.path.splitext(out_path)
    tmp = f"{stem}.tmp{ext}"
    try:
        gdf.to_file(tmp, driver=driver)
        os.replace(tmp, out_path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _simplify(task: dict) -> None:
    """Simplify every geometry of a layer with the task's tolerance."""
    gdf = gpd.read_file(task["in_path"])
    gdf["geometry"] = gdf["geometry"].simplify(
        task["tolerance"], preserve_topology=True
    )
    _write_atomic(gdf, task["out_path"], "GeoJSON")


def _metarea_sea(task: dict) -> None:
    """Write each METAREA VI zone's sea: its closed polygon minus all land.

    Land is the IGN country layer of one detail level plus the neighbour-country
    mask, so the sea's coastline matches the land cut of that same level. Every
    piece of sea is kept, isolated or not: the north of Golfo San Matías is zone
    B's although its water only reaches the open sea through zone C. Narrow gaps
    between the two land layers are not closed on purpose: the zone closures stay
    clear of the borders where they meet, and closing would also fill genuine
    narrow channels (Falkland Sound, the South Georgia straits). A zone left with
    no sea at all means mismatched inputs, and fails the task.
    """
    zones = gpd.read_file(task["zones_path"])
    # Simplified land can self-intersect; repair it before the union so the
    # difference below works on valid input and yields valid polygons.
    land = unary_union(
        [
            make_valid(geometry)
            for path in (task["country_path"], task["neighbours_path"])
            for geometry in gpd.read_file(path).geometry
        ]
    )
    sea = zones.copy()
    sea["geometry"] = zones.geometry.difference(land)
    empty = sea.loc[sea.geometry.is_empty, "code"].tolist()
    if empty:
        raise ValueError(f"METAREA VI zones with no sea left: {empty}")
    _write_atomic(sea, task["out_path"], "GeoJSON")


_OPS = {"simplify": _simplify, "metarea_sea": _metarea_sea}


def main():
    """Read geo processing tasks from stdin and execute each op."""
    tasks = json.load(sys.stdin)
    for task in tasks:
        handler = _OPS.get(task["op"])
        if handler is None:
            print(f"Unknown op: {task['op']}", file=sys.stderr)
            sys.exit(1)
        handler(task)


if __name__ == "__main__":
    main()
