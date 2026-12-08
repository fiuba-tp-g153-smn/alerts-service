"""Keeps the METAREA VI sea layer in step with the country layer and the zones."""

import glob
import os
import subprocess
from logging import Logger
from typing import TYPE_CHECKING

from domain import metarea_files
from domain.metarea_files import MetareaSourceError
from ports.derived_layer import IDerivedLayer
from ports.geo_layer_processor import IGeoLayerProcessor
from ports.object_storage import IObjectStorage, StorageUnavailableError

if TYPE_CHECKING:
    from settings import Settings


class MetareaSeaLayerService(IDerivedLayer):  # pylint: disable=too-few-public-methods
    """One sea file per detail level: the zones minus that level's land.

    Each file is named after what it derives from, the zone geometry version
    and the date of the country layer of its level (see
    `IGeoLayerProcessor.metarea_sea_key`), so a new zone release or a weekly
    country refresh makes the old files stale and `ensure` rebuilds them.
    """

    def __init__(
        self,
        settings: "Settings",
        storage: IObjectStorage,
        processor: IGeoLayerProcessor,
        logger: Logger,
    ):
        """Initialise with settings, object storage, the geo processor and a logger."""
        self.settings = settings
        self.storage = storage
        self.processor = processor
        self.logger = logger

    async def ensure(self, use_s3: bool) -> bool:
        """Make the sea file of every detail level match its inputs."""
        try:
            version = metarea_files.read_zones_version(
                self.settings.metarea_resources_dir
            )
        except MetareaSourceError as exc:
            self.logger.error("METAREA VI sea layer unavailable: %s", exc)
            return False
        ready = True
        for level in self.settings.detail_level_tolerances:
            ready = await self._ensure_level(int(level), version, use_s3) and ready
        return ready

    async def _ensure_level(self, level: int, version: str, use_s3: bool) -> bool:
        """Keep, restore or rebuild one level's file; drop its stale ones."""
        country = metarea_files.latest_country_file(self.settings.data_dir, level)
        if country is None:
            self.logger.warning("METAREA VI sea L%s: no country layer yet", level)
            return False
        country_date = metarea_files.file_date(country)
        key = IGeoLayerProcessor.metarea_sea_key(level, version, country_date)
        path = os.path.join(self.settings.data_dir, key)
        self._purge_local(level, keep=key)
        use_s3 = use_s3 and await self._purge_s3(level, keep=key)
        if os.path.exists(path) or (use_s3 and await self._download(key, path)):
            return await self._backed_up(key, path, use_s3)
        if not await self._build(country, path):
            return False
        return await self._backed_up(key, path, use_s3)

    async def _build(self, country: str, path: str) -> bool:
        """Run the geo worker for one level; a failure is logged, not raised."""
        resources = self.settings.metarea_resources_dir
        try:
            await self.processor.build_metarea_sea(
                metarea_files.zones_path(resources),
                country,
                metarea_files.neighbours_path(resources),
                path,
            )
        except (subprocess.CalledProcessError, OSError) as exc:
            self.logger.error("METAREA VI sea %s could not be built: %s", path, exc)
            return False
        return True

    def _purge_local(self, level: int, keep: str) -> None:
        pattern = metarea_files.sea_files_glob(self.settings.data_dir, level)
        for path in glob.glob(pattern):
            if os.path.basename(path) != keep:
                self.logger.info("Removing stale METAREA VI sea file: %s", path)
                os.remove(path)

    async def _purge_s3(self, level: int, keep: str) -> bool:
        """Delete stale S3 copies; False if S3 is unreachable."""
        try:
            prefix = f"{metarea_files.SEA_STEM}_L{level}_"
            for key in await self.storage.list_keys(prefix):
                if key.endswith(".geojson") and key != keep:
                    await self.storage.delete(key)
        except StorageUnavailableError as exc:
            self.logger.warning("S3 unreachable, METAREA VI sea local-only: %s", exc)
            return False
        return True

    async def _download(self, key: str, path: str) -> bool:
        try:
            return await self.storage.download(key, path)
        except StorageUnavailableError:
            return False

    async def _backed_up(self, key: str, path: str, use_s3: bool) -> bool:
        """Upload the file if S3 lacks it; S3 trouble never fails the layer."""
        if not use_s3:
            return True
        try:
            if key not in await self.storage.list_keys(key):
                await self.storage.upload(path, key)
        except StorageUnavailableError as exc:
            self.logger.warning("S3 unreachable, keeping %s local-only: %s", key, exc)
        return True
