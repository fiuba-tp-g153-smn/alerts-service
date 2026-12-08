"""Weather alert generation endpoints."""

import asyncio
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from container import (
    get_alert_service,
    get_job_processor,
    get_logger,
    get_metarea_service,
    get_mysql_repo,
    get_taviso_repo,
)
from controller.schemas import (
    AlertCreateRequest,
    AlertJobAccepted,
    AlertJobStatus,
    AlertLimits,
    AlertSummary,
    PendingAlertSummary,
    Phenomenon,
)
from domain.models import PolygonTooLargeError, parse_zone_codes
from ports.mysql_repository import IMySQLRepository
from ports.taviso_repository import ITavisoReadRepository
from services.alert_generation_service import AlertGenerationService
from services.alert_job_processor import AlertJobProcessor
from services.metarea_service import MetareaService

router = APIRouter(prefix="/alerts", tags=["Alerts"])


@router.post(
    "",
    status_code=202,
    response_model=AlertJobAccepted,
    summary="Queue weather alert generation",
    response_description="Returns a job id to poll for the generation outcome",
)
async def generate_alert(
    request: AlertCreateRequest,
    service: AlertGenerationService = Depends(get_alert_service),
    processor: AlertJobProcessor = Depends(get_job_processor),
    logger=Depends(get_logger),
):
    """
    Queue background generation of weather alert GIF maps for the given polygon
    and phenomenon, returning immediately with a job id.

    Request body:
    - **phenomenon_code**: Integer code for the weather phenomenon (1-92)
    - **geojson**: GeoJSON Geometry, Feature, or FeatureCollection
    - **scope** (optional, default `land`): what the polygon was cut against;
      decides whether departments, METAREA VI zones or both are stored

    The request is validated synchronously (so an invalid phenomenon returns
    `400` and an oversized polygon returns `413`), then the heavy work
    (intersection + GIF rendering + DB insert) runs in a background worker.

    Returns `202 Accepted` with a `job_id` and any non-fatal `warnings` (e.g.
    `watermark_missing`). Poll `GET /alerts/jobs/{job_id}` for
    the outcome; on success the alert appears in `GET /alerts/pending`. If the
    queue is saturated, returns `503`.
    """
    try:
        phenomenon_code = request.phenomenon_code
        geometry = request.geojson.extract_geometry()
        logger.info(
            f"generate_alert: queueing (phenomenon={phenomenon_code},"
            f" type={geometry.get('type')})"
        )
        prepared = await service.validate_request(geometry, phenomenon_code)
    except PolygonTooLargeError as e:
        logger.error(f"generate_alert: polygon too large: {e}")
        return JSONResponse(
            status_code=413,
            content={"max_vertex_count": e.max_vertex_count},
        )
    except ValueError as e:
        logger.warning(f"generate_alert: bad request: {e}")
        raise HTTPException(status_code=400, detail=str(e)) from e

    job_id = processor.try_submit(
        geometry, phenomenon_code, prepared.phenomenon_text, scope=request.scope
    )
    if job_id is None:
        logger.warning("generate_alert: queue full, rejecting submission")
        raise HTTPException(
            status_code=503, detail="Alert generation queue is full, try again later"
        )

    logger.info(f"generate_alert: accepted (job_id={job_id})")
    return AlertJobAccepted(
        job_id=job_id,
        phenomenon_code=phenomenon_code,
        phenomenon=prepared.phenomenon_text,
        polygon=prepared.polygon_str,
        warnings=list(prepared.warnings),
    )


@router.get(
    "/jobs/{job_id}",
    summary="Get alert generation job status",
    response_description="Returns the status of a background alert generation job",
    response_model=AlertJobStatus,
)
async def get_alert_job(
    job_id: str,
    processor: AlertJobProcessor = Depends(get_job_processor),
):
    """
    Get the status of a background alert generation job.

    - **status**: queued | processing | done | failed
    - **alert_id**: present on `done` (the generated `IdAviso_temporal`)
    - **error_code** / **error**: present on `failed` (e.g. `area_too_large`)

    Live jobs come from the in-memory registry; terminal (done/failed) jobs are
    recovered from the durable metrics store after the registry evicts them or the
    process restarts. A truly unknown `job_id` returns `404`.
    """
    record = await processor.get_status_durable(job_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Unknown job_id")
    return AlertJobStatus(
        job_id=job_id,
        status=record.status.value,
        alert_id=record.alert_id,
        error_code=record.error_code,
        error=record.error,
    )


@router.get(
    "/phenomena",
    summary="Get available weather phenomena",
    response_description="Returns list of weather phenomenon codes and descriptions",
    response_model=List[Phenomenon],
)
async def get_phenomena(
    mysql_repo: IMySQLRepository = Depends(get_mysql_repo),
    logger=Depends(get_logger),
):
    """
    Get all available weather phenomenon codes and their descriptions.

    Returns a list of objects with:
    - **code**: Integer code for the weather phenomenon (1-92)
    - **description**: Human-readable description of the phenomenon (null for code 50)
    """
    try:
        phenomena = mysql_repo.get_all_phenomena()
        result = [
            Phenomenon(code=code, description=desc) for code, desc in phenomena.items()
        ]
        return result
    except Exception as e:
        logger.error(f"get_phenomena: unexpected error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get(
    "/limits",
    summary="Get alert generation limits",
    response_description="Returns max polygon vertex count allowed for alert generation",
    response_model=AlertLimits,
)
async def get_alert_limits(
    service: AlertGenerationService = Depends(get_alert_service),
    metarea: MetareaService = Depends(get_metarea_service),
    logger=Depends(get_logger),
):
    """
    Get alert generation limits.

    Returns:
    - **max_vertex_count**: maximum number of vertices an input polygon may have.
    - **metarea_enabled**: whether the METAREA VI sea cut scopes are available.
    - **metarea_version**: version of the METAREA VI zone geometry, or null.
    """
    try:
        max_vertex_count = await service.get_max_vertex_count()
        capability = await metarea.capability()
        return AlertLimits(
            max_vertex_count=max_vertex_count,
            metarea_enabled=capability.enabled,
            metarea_version=capability.version,
        )
    except Exception as e:
        logger.error(f"get_alert_limits: unexpected error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e)) from e


def _normalize_etag(raw: str) -> str:
    """Strip weak-validator prefix and surrounding whitespace from an ETag value."""
    return raw.strip().removeprefix("W/").strip()


@router.get(
    "/pending",
    summary="List pending alerts",
    response_description="Returns pending alerts from the taviso_temporal table",
    response_model=List[PendingAlertSummary],
)
async def get_pending_alerts(
    response: Response,
    since_id: Optional[int] = Query(
        None,
        ge=0,
        description="Return only pending alerts with IdAviso_temporal greater than this",
    ),
    if_none_match: Optional[str] = Header(None),
    mysql_repo: IMySQLRepository = Depends(get_mysql_repo),
    logger=Depends(get_logger),
):
    """
    List pending alerts (`taviso_temporal` rows with `Procesado='N'`) — generated
    by POST /alerts but not yet mirrored into the active `taviso` table.

    - **since_id** (optional): only return alerts with `IdAviso_temporal` greater
      than it.

    Supports conditional requests: the response carries an `ETag` of the form
    `"<count>-<max_id>"` over the pending set. The count detects removals
    (alerts processed, `Procesado` 'N'->'Y') and max_id detects insertions, so
    the ETag changes on any add or removal. Send it back as `If-None-Match` to
    get `304 Not Modified` while the pending set is unchanged. The ETag is opaque
    — do not reuse it as `since_id`.
    """
    try:
        count, max_id = await asyncio.to_thread(mysql_repo.get_pending_alerts_etag)
        etag = f'"{count}-{max_id or 0}"'

        if if_none_match and _normalize_etag(if_none_match) == etag:
            return Response(status_code=304, headers={"ETag": etag})

        rows = await asyncio.to_thread(mysql_repo.get_pending_alerts, since_id)
        response.headers["ETag"] = etag
        return [
            PendingAlertSummary(
                alert_id=row["IdAviso_temporal"],
                phenomenon=row["Fenomeno"],
                area=row["Area"],
                polygon=row["Poligono"],
                gif_gral_url=f"/alerts/{row['Gif_general']}",
                gif_area_url=f"/alerts/{row['Gif_zoom']}",
                metarea_zones=parse_zone_codes(row.get("Zonas_metarea")),
            )
            for row in rows
        ]
    except Exception as e:
        logger.error(f"get_pending_alerts: unexpected error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.get(
    "",
    summary="List active alerts",
    response_description="Returns active alerts from the taviso table",
    response_model=List[AlertSummary],
)
async def get_alerts(
    response: Response,
    since_id: Optional[int] = Query(
        None, ge=0, description="Return only alerts with IdAlerta greater than this"
    ),
    if_none_match: Optional[str] = Header(None),
    taviso_repo: ITavisoReadRepository = Depends(get_taviso_repo),
    logger=Depends(get_logger),
):
    """
    List active alerts (started and not expired) from the external `taviso` table.

    - **since_id** (optional): only return alerts with `IdAlerta` greater than it.

    Supports conditional requests: the response carries an `ETag` equal to the
    highest active `IdAlerta`. Send it back as `If-None-Match` to get `304 Not
    Modified` when there are no newer alerts.
    """
    try:
        max_id = await asyncio.to_thread(taviso_repo.get_max_active_alert_id)
        etag = f'"{max_id or 0}"'

        if if_none_match and _normalize_etag(if_none_match) == etag:
            return Response(status_code=304, headers={"ETag": etag})

        rows = await asyncio.to_thread(taviso_repo.get_active_alerts, since_id)
        response.headers["ETag"] = etag
        return [
            AlertSummary(
                alert_id=row["IdAlerta"],
                phenomenon=row["Fenomeno"],
                area=row["Area"],
                polygon=row["Poligono"],
                start_datetime=row["FechaHora"],
                end_datetime=row["FechaFin"],
                metarea_zones=parse_zone_codes(row.get("Zonas_metarea")),
            )
            for row in rows
        ]
    except Exception as e:
        logger.error(f"get_alerts: unexpected error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e)) from e
