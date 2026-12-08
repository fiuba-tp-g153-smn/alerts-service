"""Which METAREA VI zones an alert polygon affects."""

from logging import Logger

from shapely.geometry import shape

from domain.models import (
    AffectedZone,
    MetareaCapability,
    MetareaDisabledError,
    MetareaLayerUnavailableError,
)
from ports.metarea_repository import IMetareaRepository

# Below this the overlap is a shared edge plus floating-point noise, not water
# the alert covers: 1e-8 square degrees is about 120 m² at these latitudes.
MIN_AFFECTED_AREA = 1e-8


class MetareaService:
    """Lists the zones whose sea an alert polygon covers."""

    def __init__(
        self,
        metarea_repo: IMetareaRepository,
        detail_level: int,
        enabled: bool,
        logger: Logger,
    ):
        """Initialise with the sea layer repository, the alerts detail level and flag.

        `detail_level` is the one alerts are generated with, so the zones listed
        before emitting are the ones the emitted alert will store.
        """
        self.metarea_repo = metarea_repo
        self.detail_level = detail_level
        self.enabled = enabled
        self.logger = logger

    async def affected_zones(self, geometry_dict: dict) -> list[AffectedZone]:
        """The zones whose sea the polygon covers, in code order.

        A zone counts only when the polygon covers some of its water, not when
        they merely share an edge: a polygon cut against land and sea shares the
        coastline with the zones along it, and touching is not covering.
        """
        if not self.enabled:
            raise MetareaDisabledError("affected zones need metarea.enabled")
        polygon = shape(geometry_dict)
        sea = await self.metarea_repo.get_sea_zones(self.detail_level)
        hits = sea[sea.intersects(polygon)]
        covered = hits.geometry.intersection(polygon)
        return [
            AffectedZone(str(code), str(label), str(name), piece)
            for code, label, name, piece in zip(
                hits["code"], hits["label"], hits["name"], covered
            )
            if piece.area > MIN_AFFECTED_AREA
        ]

    async def version(self) -> str:
        """The zone geometry version; raises `MetareaLayerUnavailableError`."""
        return await self.metarea_repo.get_version()

    async def capability(self) -> MetareaCapability:
        """Whether METAREA VI is on, and the zone geometry version if readable."""
        try:
            version = await self.version()
        except MetareaLayerUnavailableError as exc:
            self.logger.warning("METAREA VI version unavailable: %s", exc)
            version = None
        return MetareaCapability(enabled=self.enabled, version=version)
