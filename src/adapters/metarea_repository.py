"""Filesystem adapter that loads and caches the METAREA VI sea layer."""

import asyncio
import os
import time
from dataclasses import dataclass
from logging import Logger

import geopandas as gpd

from domain import metarea_files
from domain.metarea_files import MetareaSourceError
from domain.models import MetareaLayerUnavailableError
from ports.geo_layer_processor import IGeoLayerProcessor
from ports.metarea_repository import IMetareaRepository


@dataclass(slots=True)
class _CacheEntry:
    path: str
    gdf: gpd.GeoDataFrame
    last_used: float  # time.monotonic()


class FileSystemMetareaRepository(IMetareaRepository):
    """Serves each level's sea file from `data/`, cached per level.

    The file for a level is the one built against the newest country layer of
    that level, so a weekly refresh switches to the new file as soon as it
    exists, and never serves sea built against land the cut no longer uses.
    Idle entries expire after `ttl_s`, checked on each read: there are at most
    six of them, so no background sweep is needed.
    """

    def __init__(
        self, data_dir: str, resources_dir: str, logger: Logger, ttl_s: float = 1800.0
    ):
        """Initialise with the layer and resources directories, a logger and a TTL."""
        self.data_dir = data_dir
        self.resources_dir = resources_dir
        self.logger = logger
        self._ttl_s = ttl_s
        self._version: str | None = None
        self._cache: dict[int, _CacheEntry] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    async def get_version(self) -> str:
        """Read once: the committed zones only change with a new image."""
        if self._version is None:
            try:
                self._version = await asyncio.to_thread(
                    metarea_files.read_zones_version, self.resources_dir
                )
            except MetareaSourceError as exc:
                raise MetareaLayerUnavailableError(str(exc)) from exc
        return self._version

    async def get_sea_zones(self, detail_level: int) -> gpd.GeoDataFrame:
        """Return the cached sea of `detail_level`, loading it on a miss."""
        path = await self._current_path(detail_level)
        self._evict_expired()
        entry = self._cache.get(detail_level)
        if entry is not None and entry.path == path:
            entry.last_used = time.monotonic()
            return entry.gdf
        async with self._locks.setdefault(detail_level, asyncio.Lock()):
            entry = self._cache.get(detail_level)
            if entry is None or entry.path != path:
                entry = await self._load(path)
                self._cache[detail_level] = entry
            return entry.gdf

    async def _current_path(self, detail_level: int) -> str:
        """The sea file matching the zones and the level's current country layer."""
        country = await asyncio.to_thread(
            metarea_files.latest_country_file, self.data_dir, detail_level
        )
        if country is None:
            raise MetareaLayerUnavailableError(
                f"no country layer for detail level {detail_level}"
            )
        key = IGeoLayerProcessor.metarea_sea_key(
            detail_level, await self.get_version(), metarea_files.file_date(country)
        )
        path = os.path.join(self.data_dir, key)
        if not await asyncio.to_thread(os.path.exists, path):
            raise MetareaLayerUnavailableError(f"{key} has not been built yet")
        return path

    async def _load(self, path: str) -> _CacheEntry:
        t0 = time.perf_counter()
        gdf = await asyncio.to_thread(gpd.read_file, path)
        self.logger.info(f"Loaded {path} in {time.perf_counter() - t0:.3f}s")
        return _CacheEntry(path=path, gdf=gdf, last_used=time.monotonic())

    def _evict_expired(self) -> None:
        now = time.monotonic()
        for level, entry in list(self._cache.items()):
            if now - entry.last_used > self._ttl_s:
                del self._cache[level]
