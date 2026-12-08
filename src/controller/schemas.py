"""Pydantic input schemas for geo intersection endpoints."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import (
    BaseModel,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from domain.models import CoverageScope


class GeoJSONInput(BaseModel):
    """Pydantic model for validating GeoJSON input (Geometry, Feature, or FeatureCollection)."""

    model_config = {"extra": "allow"}

    type: str

    @model_validator(mode="before")
    @classmethod
    def validate_geojson(cls, v: Any) -> Any:
        """Validate that the input is a dict with a 'type' field."""
        if not isinstance(v, dict):
            raise ValueError("Input must be a GeoJSON object")
        if not v.get("type"):
            raise ValueError("Missing 'type' field in GeoJSON")
        return v

    def extract_geometry(self) -> Dict[str, Any]:
        """Extract the geometry dict from a GeoJSON Geometry, Feature, or FeatureCollection.

        A FeatureCollection must hold exactly one feature: an empty or multi-feature
        collection raises ValueError rather than silently dropping features[1:]. Any
        input whose resolved geometry is missing/empty/invalid also raises, instead of
        returning ``{}`` — so callers get a clear 400 instead of a silently partial or
        empty intersection.
        """
        data = self.model_dump()
        geojson_type = data.get("type", "").lower()

        if geojson_type == "featurecollection":
            features = data.get("features", [])
            if not features:
                raise ValueError("FeatureCollection is empty")
            if len(features) > 1:
                raise ValueError(
                    f"FeatureCollection must contain exactly one feature "
                    f"(got {len(features)}); send a single Feature or Geometry"
                )
            geometry = features[0].get("geometry")
        elif geojson_type == "feature":
            geometry = data.get("geometry")
        else:
            geometry = data

        if not isinstance(geometry, dict) or not geometry:
            raise ValueError("GeoJSON has no valid geometry")
        return geometry


class AlertCreateRequest(BaseModel):
    """Request body for generating a weather alert."""

    phenomenon_code: int = Field(
        ..., ge=1, le=92, description="Weather phenomenon code (1-92)"
    )
    geojson: GeoJSONInput
    scope: CoverageScope = Field(
        CoverageScope.LAND,
        description=(
            "What the polygon was cut against (see /intersect/coverage): land"
            " lists departments, sea METAREA VI zones, land_sea both. Behaves as"
            " land while metarea.enabled is off."
        ),
    )


class Phenomenon(BaseModel):
    """Model for a weather phenomenon."""

    code: int
    description: Optional[str]


class AlertLimits(BaseModel):
    """Limits for alert generation derived from the database schema.

    Also advertises METAREA VI support: the frontend offers the sea cut scopes
    only when `metarea_enabled`, and compares `metarea_version` with the version
    of its own copy of the zone lines.
    """

    max_vertex_count: int
    metarea_enabled: bool = False
    metarea_version: Optional[str] = None


class MetareaZone(BaseModel):
    """A METAREA VI zone an alert polygon covers."""

    code: str = Field(description="Stored in Zonas_metarea, e.g. CENTRO_OESTE")
    label: str = Field(description="Shown to users, e.g. CENTRO OESTE")
    name: str
    intersection: Dict[str, Any] = Field(
        description="GeoJSON geometry of the zone's sea the polygon covers"
    )


class MetareaZonesResponse(BaseModel):
    """The zones an alert polygon covers, in the bulletin's order."""

    version: str
    zones: List[MetareaZone]


class AlertSummary(BaseModel):
    """Summary of an active alert from the external taviso table.

    The taviso datetimes are stored in UTC but are timezone-naive in the DB, so
    they are interpreted as UTC and serialized with a trailing 'Z'.
    """

    alert_id: int
    phenomenon: str
    area: str
    polygon: str
    start_datetime: datetime
    end_datetime: datetime
    metarea_zones: List[str] = Field(
        default_factory=list,
        description=(
            "METAREA VI zone codes, in the bulletin's order; empty until"
            " metarea.read_taviso_zones is on"
        ),
    )

    @field_validator("start_datetime", "end_datetime", mode="before")
    @classmethod
    def _assume_utc(cls, value: Any) -> Any:
        """Interpret naive datetimes coming from the DB as UTC."""
        if isinstance(value, datetime) and value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value

    @field_serializer("start_datetime", "end_datetime")
    def _serialize_utc_z(self, value: datetime) -> str:
        """Serialize as ISO-8601 in UTC with a trailing 'Z'."""
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AlertJobAccepted(BaseModel):
    """Body returned by `POST /alerts` (202) when a job is accepted.

    Generation runs in the background; poll `GET /alerts/jobs/{job_id}` for the
    outcome. The echoed `phenomenon` and `polygon` let the client render an
    optimistic "processing" placeholder before the alert is generated.
    `warnings` lists non-fatal issues to show the user (e.g.
    `watermark_missing`: the GIFs will render without the SMN watermark).
    """

    job_id: str
    phenomenon_code: int
    phenomenon: str
    polygon: str
    warnings: List[str] = Field(default_factory=list)


class AlertJobStatus(BaseModel):
    """Status of a background alert generation job.

    `status` is one of queued | processing | done | failed. On `done`,
    `alert_id` is the generated `IdAviso_temporal`. On `failed`, `error_code`
    is a stable machine-readable reason (e.g. `area_too_large`) and `error` a
    human-readable message.
    """

    job_id: str
    status: str
    alert_id: Optional[int] = None
    error_code: Optional[str] = None
    error: Optional[str] = None


class PendingAlertSummary(BaseModel):
    """Summary of a pending alert from the `taviso_temporal` table.

    Pending alerts are rows with `Procesado='N'` — generated by POST /alerts but
    not yet mirrored into `taviso`. The GIF URLs follow the same format the
    generation endpoint returns: `/alerts/{filename}`.
    """

    alert_id: int
    phenomenon: str
    area: str
    polygon: str
    gif_gral_url: str
    gif_area_url: str
    metarea_zones: List[str] = Field(
        default_factory=list,
        description=(
            "METAREA VI zone codes, in the bulletin's order; empty while"
            " metarea.enabled is off"
        ),
    )
