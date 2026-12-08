"""Service for computing geospatial intersections against Argentine geographic layers."""

import json
import time
from logging import Logger

from shapely.geometry import mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from domain.models import CoverageScope, MetareaDisabledError
from geo_utils import build_department_features
from ports.geo_repository import IGeoLayerRepository
from ports.metarea_repository import IMetareaRepository


class GeoIntersectionService:
    """Computes polygon intersections with country and department layers."""

    def __init__(
        self,
        repo: IGeoLayerRepository,
        logger: Logger,
        metarea_repo: IMetareaRepository,
        metarea_enabled: bool,
    ):
        """Initialise with the geo layer repositories, a logger and the METAREA flag."""
        self.repo = repo
        self.logger = logger
        self.metarea_repo = metarea_repo
        self.metarea_enabled = metarea_enabled

    async def intersect_country(self, geometry_dict: dict, detail_level: int) -> dict:
        """Return a GeoJSON FeatureCollection of the intersection with Argentina."""
        input_geom = shape(geometry_dict)

        t0 = time.perf_counter()
        gdf = await self.repo.get_country_layer(detail_level)
        self.logger.info(f"intersect_country: load={time.perf_counter()-t0:.3f}s")

        t0 = time.perf_counter()
        intersection = gdf[gdf.intersects(input_geom)].intersection(input_geom)
        self.logger.info(f"intersect_country: intersect={time.perf_counter()-t0:.3f}s")

        t0 = time.perf_counter()
        result = json.loads(intersection.to_json())
        self.logger.info(
            f"intersect_country: serialize={time.perf_counter()-t0:.3f}s"
            f" (detail_level={detail_level})"
        )
        return result

    async def intersect_coverage(
        self, geometry_dict: dict, scope: CoverageScope, detail_level: int
    ) -> dict:
        """Cut the input against land, METAREA VI sea, or both, at `detail_level`.

        `land` is exactly `intersect_country`. The sea scopes need `metarea.enabled`
        (else `MetareaDisabledError`) and the level's sea layer (else
        `MetareaLayerUnavailableError`). The sea of each zone is that same level's
        country layer subtracted from the zone, so the pieces cut out of land and
        of every zone share their edges and merge into one surface. Cutting each
        piece and merging the small results avoids building the union of
        Argentina and the whole sea on every request.
        """
        if scope is CoverageScope.LAND:
            return await self.intersect_country(geometry_dict, detail_level)
        if not self.metarea_enabled:
            raise MetareaDisabledError(f"scope {scope.value} needs metarea.enabled")

        input_geom = shape(geometry_dict)
        t0 = time.perf_counter()
        pieces = await self._sea_pieces(input_geom, detail_level)
        if scope is CoverageScope.LAND_SEA:
            pieces += await self._land_pieces(input_geom, detail_level)
        cut = unary_union(pieces)
        self.logger.info(
            f"intersect_coverage: {scope.value} L{detail_level}"
            f" in {time.perf_counter() - t0:.3f}s"
        )
        return _feature_collection(cut)

    async def _sea_pieces(
        self, input_geom: BaseGeometry, detail_level: int
    ) -> list[BaseGeometry]:
        sea = await self.metarea_repo.get_sea_zones(detail_level)
        return list(sea[sea.intersects(input_geom)].intersection(input_geom))

    async def _land_pieces(
        self, input_geom: BaseGeometry, detail_level: int
    ) -> list[BaseGeometry]:
        land = await self.repo.get_country_layer(detail_level)
        return list(land[land.intersects(input_geom)].intersection(input_geom))

    async def intersect_departments(self, geometry_dict: dict) -> list[dict]:
        """Return departments intersecting the input geometry with their intersection shapes."""
        input_geom = shape(geometry_dict)

        t0 = time.perf_counter()
        gdf = await self.repo.get_departments_layer()
        self.logger.info(f"intersect_departments: load={time.perf_counter()-t0:.3f}s")

        t0 = time.perf_counter()
        intersecting = gdf[gdf.intersects(input_geom)].copy()
        intersecting["intersection"] = intersecting["geometry"].intersection(input_geom)
        self.logger.info(
            f"intersect_departments: intersect={time.perf_counter()-t0:.3f}s"
        )

        t0 = time.perf_counter()
        features = build_department_features(intersecting)
        self.logger.info(f"intersect_departments: serialize={time.perf_counter()-t0:.3f}s")
        return features


def _feature_collection(geometry: BaseGeometry) -> dict:
    """The cut as a FeatureCollection shaped like `intersect_country`'s."""
    if geometry.is_empty:
        return {"type": "FeatureCollection", "features": []}
    feature = {"type": "Feature", "properties": {}, "geometry": mapping(geometry)}
    return {"type": "FeatureCollection", "features": [feature]}
