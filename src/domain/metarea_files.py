"""Where the METAREA VI files live and how they are named.

Shared by the service that keeps the sea layer up to date and the repository
that reads it, so both agree on which file belongs to which inputs.
"""

import glob
import json
import os

ZONES_FILENAME = "metarea_vi_zonas.geojson"
NEIGHBOURS_FILENAME = "tierra_vecinos.geojson"
SEA_STEM = "metarea_mar"
COUNTRY_STEM = "pais_simple"


class MetareaSourceError(Exception):
    """The committed METAREA VI geometry cannot be read."""


def zones_path(resources_dir: str) -> str:
    """The committed zone polygons, closed inland."""
    return os.path.join(resources_dir, ZONES_FILENAME)


def neighbours_path(resources_dir: str) -> str:
    """The committed neighbour-country land mask."""
    return os.path.join(resources_dir, NEIGHBOURS_FILENAME)


def read_zones_version(resources_dir: str) -> str:
    """The `version` the build script stamped on the zone polygons."""
    path = zones_path(resources_dir)
    try:
        with open(path, encoding="utf-8") as file:
            version = json.load(file).get("version")
    except (OSError, ValueError) as exc:
        raise MetareaSourceError(f"cannot read {path}: {exc}") from exc
    if not isinstance(version, str) or not version:
        raise MetareaSourceError(f"{path} has no version")
    return version


def latest_country_file(data_dir: str, level: int) -> str | None:
    """The newest simplified country layer of `level`, or None if there is none."""
    pattern = f"{COUNTRY_STEM}_L{level}_T*_????????.geojson"
    matches = sorted(glob.glob(os.path.join(data_dir, pattern)))
    return matches[-1] if matches else None


def file_date(path: str) -> str:
    """The 8-digit date that ends a versioned layer filename."""
    return os.path.splitext(os.path.basename(path))[0].rsplit("_", 1)[-1]


def sea_files_glob(data_dir: str, level: int) -> str:
    """Glob for every sea file of `level`, whatever its version or date."""
    return os.path.join(data_dir, f"{SEA_STEM}_L{level}_*.geojson")
