"""Port definition for reading the METAREA VI sea layer."""

from abc import ABC, abstractmethod

import geopandas as gpd


class IMetareaRepository(ABC):
    """Read access to the METAREA VI zones' sea, per detail level."""

    @abstractmethod
    async def get_sea_zones(self, detail_level: int) -> gpd.GeoDataFrame:
        """The sea of every zone at `detail_level`, one row per zone in code order.

        It is the file built against the country layer currently in use for that
        level, so its coastline matches the land cut. Raises
        `MetareaLayerUnavailableError` if that file does not exist yet.
        """

    @abstractmethod
    async def get_version(self) -> str:
        """The version of the zone geometry, shared with the frontend's lines."""
