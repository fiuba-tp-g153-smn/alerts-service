"""Port definition for geo layer download and processing operations."""

import os
from abc import ABC, abstractmethod
from datetime import date


class IGeoLayerProcessor(ABC):
    """Abstract base class for geo layer download and processing operations."""

    # ── Naming helpers (pure, concrete on the base class) ────────────────────

    @staticmethod
    def versioned_key(fname: str) -> str:
        """Return a date-stamped filename, e.g. pais_20260312.geojson."""
        stem, ext = os.path.splitext(fname)
        return f"{stem}_{date.today().strftime('%Y%m%d')}{ext}"

    @staticmethod
    def tolerance_str(tolerance: float) -> str:
        """Encode a tolerance as a filename-safe string. 0.0001 → '0p0001'."""
        return str(tolerance).replace(".", "p")

    @staticmethod
    def tolerance_versioned_key(fname: str, tolerance: float) -> str:
        """Return a tolerance+date-stamped filename.

        Example: pais_simple_L1_T0p0001_20260312.geojson
        """
        stem, ext = os.path.splitext(fname)
        tol = str(tolerance).replace(".", "p")
        return f"{stem}_T{tol}_{date.today().strftime('%Y%m%d')}{ext}"

    @staticmethod
    def metarea_sea_key(level: int, version: str, country_date: str) -> str:
        """Return the filename of one level's METAREA VI sea layer.

        It is derived from two inputs, so it is named after both: the zone
        geometry `version` and the date of the country layer it subtracts.
        Either changing makes the file stale. Example:
        metarea_mar_L5_Va6acb0786efd_20260601.geojson
        """
        return f"metarea_mar_L{level}_V{version}_{country_date}.geojson"

    # ── I/O operations (abstract) ─────────────────────────────────────────────

    @abstractmethod
    async def download(self, url: str, out_path: str) -> None:
        """Download a URL to a local path."""

    @abstractmethod
    async def simplify(self, in_path: str, out_path: str, tolerance: float) -> None:
        """Simplify a GeoJSON layer with the given tolerance and save to out_path."""

    @abstractmethod
    async def build_metarea_sea(
        self, zones_path: str, country_path: str, neighbours_path: str, out_path: str
    ) -> None:
        """Write each METAREA VI zone's sea (zone minus land) to out_path.

        Land is the country layer at `country_path` plus the neighbour-country
        mask at `neighbours_path`.
        """
