"""Domain models for geographic layers and job results."""

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

from shapely.geometry.base import BaseGeometry


class PolygonTooLargeError(ValueError):
    """Raised when the serialized polygon exceeds the database column limit.

    Carries `max_vertex_count`: the maximum number of vertices the input polygon
    may have to fit the column, derived from the column's character limit.
    """

    def __init__(self, message: str, max_vertex_count: int):
        super().__init__(message)
        self.max_vertex_count = max_vertex_count


class AreaTooLargeError(ValueError):
    """Raised when the affected-area HTML exceeds the database column limit.

    Unlike the polygon size (known up front), the affected area depends on the
    intersection result, so this can only be detected during generation. Carries
    the column limit, the actual length, and the number of affected departments
    so the user can be told to reduce the polygon.
    """

    def __init__(
        self, message: str, max_chars: int, actual_chars: int, affected_count: int
    ):
        super().__init__(message)
        self.max_chars = max_chars
        self.actual_chars = actual_chars
        self.affected_count = affected_count


class MetareaLayerUnavailableError(LookupError):
    """The METAREA VI sea layer cannot be served for a detail level.

    Either its file has not been built yet for the current zones and country
    layer (right after a deploy or a weekly refresh, until the sync builds it),
    or the committed zone geometry is unreadable. Callers answer 503: the land
    cut keeps working without it.
    """


class MetareaDisabledError(Exception):
    """A METAREA VI feature was asked for while `metarea.enabled` is off."""


class CoverageScope(str, Enum):
    """What an alert polygon is cut against: land, METAREA VI sea, or both."""

    LAND = "land"
    SEA = "sea"
    LAND_SEA = "land_sea"


@dataclass(frozen=True, slots=True)
class AffectedZone:
    """A METAREA VI zone an alert polygon reaches, and the part of it reached."""

    code: str
    label: str
    name: str
    intersection: BaseGeometry


@dataclass(frozen=True, slots=True)
class MetareaCapability:
    """What clients need to know about METAREA VI support in this deployment.

    `version` is the zone geometry version, or None if it cannot be read; the
    frontend compares it with the one in its copy of the zone lines.
    """

    enabled: bool
    version: Optional[str]


def parse_zone_codes(raw: Optional[str]) -> List[str]:
    """The zone codes stored in Zonas_metarea ('A,B,NORTE'); [] for none."""
    return [code for code in (raw or "").split(",") if code]


class LayerType(Enum):
    """Enumeration of supported geographic layer types."""

    COUNTRY = "country"
    DEPARTMENTS = "departments"


@dataclass
class LayerRefreshResult:
    """Result of a layer refresh job run."""

    status: str
    files: List[str] = field(default_factory=list)
    duration_seconds: float = 0.0
    error: Optional[str] = None
