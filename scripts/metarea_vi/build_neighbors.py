#!/usr/bin/env python3
"""Build `resources/metarea_vi/tierra_vecinos.geojson`: neighbouring-country land.

The sea of each METAREA VI zone is its closed polygon minus land. The IGN
country layer this service already keeps (`ign:pais`) holds Argentina only, so
the land of Uruguay (inside Río de la Plata), Chile (Tierra del Fuego and the
islands around zones E, F and Drake) and southern Brazil (by the Chuy) comes
from here: Natural Earth 10m `admin_0_countries`, public domain, clipped to the
area of METAREA VI and simplified with the same tolerance as the IGN layers.

Usage (from the repository root, in an environment with the project
dependencies, e.g. the test image):
    python3 scripts/metarea_vi/build_neighbors.py                 # download
    python3 scripts/metarea_vi/build_neighbors.py --zip FILE.zip  # offline

The output is committed. Rerun only to move to a newer Natural Earth release.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import geopandas as gpd
from shapely.geometry import box, mapping

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
OUTPUT = REPO_ROOT / "resources" / "metarea_vi" / "tierra_vecinos.geojson"

NATURAL_EARTH_URL = (
    "https://naciscdn.org/naturalearth/10m/cultural/ne_10m_admin_0_countries.zip"
)
LAYER = "ne_10m_admin_0_countries"
COUNTRIES = ("URY", "CHL", "BRA")
# (lon_min, lat_min, lon_max, lat_max): METAREA VI plus room for the inland
# closures of the coastal zones. Chile's Pacific side west of 76°W never
# touches a zone.
CLIP_BBOX = (-76.0, -61.0, -20.0, -30.0)
SIMPLIFY_TOLERANCE = 0.005  # degrees, as `ign_simplify_tolerance`
COORDINATE_PRECISION = 5
DOWNLOAD_TIMEOUT_S = 120


def download(url: str, destination: Path) -> Path:
    """Fetch the Natural Earth archive into `destination`."""
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as response:
        destination.write_bytes(response.read())
    return destination


def natural_earth_version(archive: Path) -> str:
    """The release recorded inside the archive, e.g. `5.1.1`."""
    with zipfile.ZipFile(archive) as bundle:
        names = [n for n in bundle.namelist() if n.endswith("VERSION.txt")]
        if not names:
            raise SystemExit(f"error: {archive} has no VERSION.txt")
        return bundle.read(names[0]).decode("utf-8").strip()


def load_neighbours(archive: Path) -> gpd.GeoDataFrame:
    """The listed countries, clipped to `CLIP_BBOX` and simplified."""
    countries = gpd.read_file(f"zip://{archive}!{LAYER}.shp")
    chosen = countries[countries["ADM0_A3"].isin(COUNTRIES)][
        ["ADM0_A3", "NAME", "geometry"]
    ]
    missing = set(COUNTRIES) - set(chosen["ADM0_A3"])
    if missing:
        raise SystemExit(
            f"error: countries missing from Natural Earth: {sorted(missing)}"
        )
    clipped = chosen.clip(box(*CLIP_BBOX))
    clipped["geometry"] = clipped.geometry.simplify(
        SIMPLIFY_TOLERANCE, preserve_topology=True
    )
    clipped = clipped[~clipped.geometry.is_empty]
    if not clipped.geometry.is_valid.all():
        raise SystemExit("error: a simplified country geometry is invalid")
    return clipped.sort_values("ADM0_A3")


def _rounded(geometry: dict) -> dict:
    """Round every coordinate of a GeoJSON geometry mapping."""

    def walk(value):
        if isinstance(value, (list, tuple)) and value and isinstance(value[0], float):
            return [round(c, COORDINATE_PRECISION) for c in value]
        return [walk(v) for v in value]

    return {"type": geometry["type"], "coordinates": walk(geometry["coordinates"])}


def render(neighbours: gpd.GeoDataFrame, version: str) -> str:
    """Deterministic FeatureCollection, one country per line."""
    features = [
        json.dumps(
            {
                "type": "Feature",
                "properties": {"iso_a3": row.ADM0_A3, "name": row.NAME},
                "geometry": _rounded(mapping(row.geometry)),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for row in neighbours.itertuples()
    ]
    source = f"Natural Earth 10m admin_0_countries {version} (public domain)"
    head = f'{{"type":"FeatureCollection","source":"{source}","features":[\n'
    return head + ",\n".join(features) + "\n]}\n"


def main() -> int:
    """Download (or read) Natural Earth and write the neighbour-land mask."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--zip", type=Path, help="a downloaded copy of the archive")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        archive = args.zip or download(NATURAL_EARTH_URL, Path(tmp) / f"{LAYER}.zip")
        version = natural_earth_version(archive)
        content = render(load_neighbours(archive), version)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(content, encoding="utf-8")
    size = len(content.encode("utf-8"))
    print(
        f"wrote {OUTPUT.relative_to(REPO_ROOT)} ({size} bytes, Natural Earth {version})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
