"""Tests for MetareaService — which zones an alert polygon covers."""

from unittest.mock import MagicMock

import geopandas as gpd
import pytest
from shapely.geometry import box, mapping

from domain.models import (
    MetareaDisabledError,
    MetareaLayerUnavailableError,
)
from ports.metarea_repository import IMetareaRepository
from services.metarea_service import MetareaService

# Three zones' sea, in code order: A and B share the 40°S edge, A and C 50°W.
_SEA = gpd.GeoDataFrame(
    {
        "code": ["A", "B", "C"],
        "label": ["A (X)", "B (Y)", "C"],
        "name": ["A", "B", "C"],
    },
    geometry=[
        box(-60, -40, -50, -35),
        box(-60, -45, -50, -40),
        box(-50, -45, -40, -35),
    ],
    crs="EPSG:4326",
)


class _FakeMetareaRepository(IMetareaRepository):
    """Serves `_SEA` and records the levels asked for."""

    def __init__(self, version: str | None = "a6acb0786efd"):
        self.version = version
        self.levels: list[int] = []

    async def get_sea_zones(self, detail_level: int) -> gpd.GeoDataFrame:
        self.levels.append(detail_level)
        return _SEA

    async def get_version(self) -> str:
        if self.version is None:
            raise MetareaLayerUnavailableError("zones unreadable")
        return self.version


def _service(repo=None, enabled=True) -> MetareaService:
    return MetareaService(repo or _FakeMetareaRepository(), 7, enabled, MagicMock())


async def _codes(service: MetareaService, polygon) -> list[str]:
    return [zone.code for zone in await service.affected_zones(mapping(polygon))]


async def test_lists_every_zone_whose_sea_the_polygon_covers():
    zones = await _service().affected_zones(mapping(box(-55, -42, -45, -37)))

    assert [z.code for z in zones] == ["A", "B", "C"]
    assert [z.label for z in zones] == ["A (X)", "B (Y)", "C"]
    assert zones[0].intersection.equals(box(-55, -40, -50, -37))


async def test_a_zone_only_touched_along_an_edge_is_not_listed():
    # Ends exactly on the 40°S edge A shares with B, and on A's 50°W edge.
    assert await _codes(_service(), box(-58, -40, -50, -37)) == ["A"]


async def test_a_negligible_overlap_is_not_listed():
    sliver = box(-58, -40.0000000001, -52, -37)

    assert await _codes(_service(), sliver) == ["A"]


async def test_zones_come_in_code_order_whatever_the_polygon():
    assert await _codes(_service(), box(-45, -37, -55, -36)) == ["A", "C"]


async def test_a_polygon_outside_every_zone_lists_none():
    assert not await _codes(_service(), box(0, 0, 1, 1))


async def test_reads_the_sea_at_the_alerts_detail_level():
    repo = _FakeMetareaRepository()

    await _service(repo).affected_zones(mapping(box(-55, -39, -52, -37)))

    assert repo.levels == [7]


async def test_needs_metarea_enabled():
    with pytest.raises(MetareaDisabledError):
        await _service(enabled=False).affected_zones(mapping(box(-55, -39, -52, -37)))


async def test_capability_reports_the_flag_and_the_version():
    capability = await _service(enabled=False).capability()

    assert (capability.enabled, capability.version) == (False, "a6acb0786efd")


async def test_capability_survives_an_unreadable_version():
    capability = await _service(_FakeMetareaRepository(version=None)).capability()

    assert (capability.enabled, capability.version) == (True, None)
