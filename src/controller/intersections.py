"""Geo intersection API endpoints."""

import time

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from container import (
    get_history_repo,
    get_intersection_service,
    get_logger,
    get_metarea_service,
)
from controller.schemas import GeoJSONInput, MetareaZone, MetareaZonesResponse
from domain.models import (
    CoverageScope,
    MetareaDisabledError,
    MetareaLayerUnavailableError,
)
from ports.history_repository import IHistoryRepository
from services.geo_intersection_service import GeoIntersectionService
from services.metarea_service import MetareaService

router = APIRouter(prefix="/intersect", tags=["Geo Intersection"])


@router.post(
    "/country",
    summary="Intersect polygon with Argentina",
    response_description="Returns intersection with Argentina's territory",
)
async def intersect_country(
    geojson: GeoJSONInput,
    detail_level: int = Query(
        5,
        ge=1,
        le=5,
        description="Detail level (1-5); higher means more detail (less tolerance)",
    ),
    service: GeoIntersectionService = Depends(get_intersection_service),
    logger=Depends(get_logger),
):
    """
    Return the intersection of the input polygon (GeoJSON) with Argentina's territory.

    Input: GeoJSON Geometry, Feature, or FeatureCollection.
    Output: GeoJSON FeatureCollection of intersection(s).
    """
    start_time = time.perf_counter()
    try:
        geometry = geojson.extract_geometry()
        logger.info(
            f"intersect_country: processing (detail_level={detail_level},"
            f" type={geometry.get('type')})"
        )
        result = await service.intersect_country(geometry, detail_level)
        elapsed = time.perf_counter() - start_time
        logger.info(
            f"intersect_country: done (detail_level={detail_level})"
            f" in {elapsed:.3f}s"
        )
        return JSONResponse(content=result)
    except FileNotFoundError as e:
        logger.error(f"intersect_country: layer file not found: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e
    except ValueError as e:
        logger.warning(f"intersect_country: bad request: {e}")
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"intersect_country: unexpected error: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post(
    "/coverage",
    summary="Cut a polygon against land, METAREA VI sea, or both",
    response_description="Returns the cut polygon as a FeatureCollection",
    responses={
        409: {"description": "A sea scope was requested while METAREA VI is off"},
        503: {"description": "The METAREA VI sea layer is not built yet"},
    },
)
async def intersect_coverage(
    geojson: GeoJSONInput,
    scope: CoverageScope = Query(
        CoverageScope.LAND,
        description=(
            "land: Argentine land only, like /intersect/country; sea: METAREA VI"
            " sea only; land_sea: both"
        ),
    ),
    detail_level: int = Query(
        5,
        ge=1,
        le=5,
        description="Detail level (1-5); higher means more detail (less tolerance)",
    ),
    service: GeoIntersectionService = Depends(get_intersection_service),
    logger=Depends(get_logger),
):
    """
    Return the input polygon (GeoJSON) cut against the surface `scope` names.

    Input: GeoJSON Geometry, Feature, or FeatureCollection.
    Output: GeoJSON FeatureCollection with the cut (no features if nothing is left).
    """
    try:
        geometry = geojson.extract_geometry()
        result = await service.intersect_coverage(geometry, scope, detail_level)
        return JSONResponse(content=result)
    except MetareaDisabledError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except MetareaLayerUnavailableError as e:
        logger.warning(f"intersect_coverage: sea layer unavailable: {e}")
        raise HTTPException(status_code=503, detail=str(e)) from e
    except FileNotFoundError as e:
        logger.error(f"intersect_coverage: layer file not found: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e
    except ValueError as e:
        logger.warning(f"intersect_coverage: bad request: {e}")
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"intersect_coverage: unexpected error: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post(
    "/metarea",
    summary="List the METAREA VI zones a polygon covers",
    response_model=MetareaZonesResponse,
    responses={
        409: {"description": "METAREA VI is off"},
        503: {"description": "The METAREA VI sea layer is not built yet"},
    },
)
async def intersect_metarea(
    geojson: GeoJSONInput,
    service: MetareaService = Depends(get_metarea_service),
    logger=Depends(get_logger),
):
    """
    List the METAREA VI zones whose sea the input polygon (GeoJSON) covers.

    A zone the polygon only touches along an edge is not listed. Zones come in
    the bulletin's order, with the part of each zone's sea the polygon covers.
    They are computed at the detail level alerts are generated with, so they are
    the zones an alert emitted with this polygon will store.

    Input: GeoJSON Geometry, Feature, or FeatureCollection.
    """
    try:
        zones = await service.affected_zones(geojson.extract_geometry())
        return MetareaZonesResponse(
            version=await service.version(),
            zones=[
                MetareaZone(
                    code=zone.code,
                    label=zone.label,
                    name=zone.name,
                    intersection=zone.intersection.__geo_interface__,
                )
                for zone in zones
            ],
        )
    except MetareaDisabledError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except MetareaLayerUnavailableError as e:
        logger.warning(f"intersect_metarea: sea layer unavailable: {e}")
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ValueError as e:
        logger.warning(f"intersect_metarea: bad request: {e}")
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"intersect_metarea: unexpected error: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post(
    "/departments",
    summary="Intersect polygon with departments",
    response_description="Returns list of intersecting departments with geometries",
)
async def intersect_departments(
    geojson: GeoJSONInput,
    service: GeoIntersectionService = Depends(get_intersection_service),
    logger=Depends(get_logger),
):
    """
    Return a list of departments intersecting the input polygon (GeoJSON).

    Each result includes department properties, the full geometry, and the intersection geometry.

    Input: GeoJSON Geometry, Feature, or FeatureCollection.
    Output: List of departments with intersection and full geometry.
    """
    start_time = time.perf_counter()
    try:
        geometry = geojson.extract_geometry()
        logger.info(f"intersect_departments: processing (type={geometry.get('type')})")
        features = await service.intersect_departments(geometry)
        elapsed = time.perf_counter() - start_time
        logger.info(
            f"intersect_departments: done in {elapsed:.3f}s, {len(features)} departments"
        )
        return {"departments": features}
    except FileNotFoundError as e:
        logger.error(f"intersect_departments: layer file not found: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e
    except ValueError as e:
        logger.warning(f"intersect_departments: bad request: {e}")
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"intersect_departments: unexpected error: {e}", exc_info=True)
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get(
    "/layer-refresh-history",
    tags=["General"],
    summary="Layer refresh job history",
    response_description="Returns recent layer refresh job runs",
)
def layer_refresh_history(
    limit: int = Query(20, ge=1, le=100),
    history_repo: IHistoryRepository = Depends(get_history_repo),
    logger=Depends(get_logger),
):
    """Return the most recent layer refresh job run records."""
    logger.info(f"Layer refresh history requested (limit={limit})")
    return {"runs": history_repo.get_recent(limit)}
