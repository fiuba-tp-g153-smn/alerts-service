"""Port for geo layers derived from other layers instead of downloaded."""

from abc import ABC, abstractmethod


class IDerivedLayer(ABC):  # pylint: disable=too-few-public-methods
    """A layer built from layers this service already keeps.

    It cannot be downloaded from the IGN like the base layers; it is regenerated
    whenever the files it derives from change. Whoever refreshes those inputs
    calls `ensure` afterwards.
    """

    @abstractmethod
    async def ensure(self, use_s3: bool) -> bool:
        """Make every file of the layer match its current inputs.

        Present files are kept (and backed up to S3 when `use_s3`), missing ones
        are restored from S3 or regenerated, and stale ones are removed. Returns
        False if any file could not be made ready; never raises for that.
        """
