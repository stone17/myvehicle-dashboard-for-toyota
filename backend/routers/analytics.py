import asyncio
import datetime
import logging
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from .. import database
from ..analytics import AnalyticsService
from ..battery_analytics import BatteryAnalyticsService
from ..cache_manager import vehicle_cache
from ..config import config_manager
from ..mileage import MileageService
from ..trip_routes import PLACE_RADIUS_M, TripRouteService

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


class ServicePlanUpdate(BaseModel):
    """Per-vehicle service reminder overrides; None clears an override (default or service history applies)."""

    interval_km: Optional[float] = Field(None, gt=0, le=200000)
    interval_months: Optional[int] = Field(None, ge=0, le=120)
    last_service_km: Optional[float] = Field(None, ge=0, le=5000000)
    last_service_date: Optional[str] = None
    warn_days: Optional[int] = Field(None, ge=0, le=365)
    warn_km: Optional[float] = Field(None, ge=0, le=100000)
    notify: Optional[bool] = None

    @field_validator("last_service_date")
    @classmethod
    def validate_date(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        try:
            return datetime.date.fromisoformat(value[:10]).isoformat()
        except ValueError as err:
            raise ValueError(f"Invalid last_service_date '{value}'. Use YYYY-MM-DD.") from err


class BatteryConfigUpdate(BaseModel):
    """Per-vehicle battery data; None clears the capacity, so energy is shown in % only."""

    capacity_kwh: Optional[float] = Field(None, gt=0, le=300)


class TripFilterParams:
    """Statistics page filters shared by the dataset and route endpoints (query parameters)."""

    def __init__(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        countries: Optional[str] = Query(None),
        min_distance_km: Optional[float] = Query(None, ge=0.0),
        max_distance_km: Optional[float] = Query(None, ge=0.0),
        time_of_day: str = Query("all"),
        drive_mode: str = Query("all"),
    ):
        self.values: Dict[str, Any] = {
            "start_date": start_date,
            "end_date": end_date,
            "countries": countries,
            "min_distance_km": min_distance_km,
            "max_distance_km": max_distance_km,
            "time_of_day": time_of_day,
            "drive_mode": drive_mode,
        }


class RouteGroupingParams:
    """How trips are grouped into routes (query parameters)."""

    def __init__(
        self,
        radius_m: float = Query(PLACE_RADIUS_M["default"], ge=PLACE_RADIUS_M["min"], le=PLACE_RADIUS_M["max"]),
        both_directions: bool = True,
    ):
        self.values: Dict[str, Any] = {"radius_m": radius_m, "both_directions": both_directions}


@router.get("/dataset")
def get_analytics_dataset(
    vin: str,
    filters: TripFilterParams = Depends(),
    db: Session = Depends(database.get_db),
):
    """Returns chronological per-trip and daily driving statistics for free-form graphing."""
    service = AnalyticsService(config_mgr=config_manager)
    try:
        return service.build_dataset(db=db, vin=vin, **filters.values)
    except ValueError as err:
        _LOGGER.warning(f"Invalid analytics filter query parameter: {err}")
        raise HTTPException(status_code=400, detail=str(err))
    except Exception as err:
        _LOGGER.error(f"Unexpected error building analytics dataset for VIN {vin}: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to build analytics dataset.")


def _run_route_query(action: str, query: Callable[[TripRouteService], Any]) -> Any:
    """Runs a route query and maps its failures to HTTP errors; None means the trip is unknown."""
    try:
        result = query(TripRouteService(config_mgr=config_manager))
    except ValueError as err:
        _LOGGER.warning(f"Invalid route filter query parameter: {err}")
        raise HTTPException(status_code=400, detail=str(err))
    except Exception as err:
        _LOGGER.error(f"Failed to {action}: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to {action}: {err}")
    if result is None:
        raise HTTPException(status_code=404, detail="Trip not found or it has no recorded start and stop position.")
    return result


@router.get("/routes")
def get_trip_routes(
    vin: str,
    selected_trip_id: Optional[int] = None,
    grouping: RouteGroupingParams = Depends(),
    filters: TripFilterParams = Depends(),
    db: Session = Depends(database.get_db),
):
    """Lists routes (same start and stop place) driven at least twice, with their trip counts."""
    return _run_route_query(
        "list trip routes",
        lambda service: service.list_routes(
            db, vin, selected_trip_id=selected_trip_id, **grouping.values, **filters.values
        ),
    )


@router.get("/routes/{trip_id}")
def get_trip_route_details(
    trip_id: int,
    vin: str,
    grouping: RouteGroupingParams = Depends(),
    filters: TripFilterParams = Depends(),
    db: Session = Depends(database.get_db),
):
    """Returns every trip on the same route as the given trip."""
    return _run_route_query(
        f"load the route of trip {trip_id}",
        lambda service: service.get_route(db, vin, trip_id, **grouping.values, **filters.values),
    )


@router.get("/routes/{trip_id}/tracks")
def get_trip_route_tracks(
    trip_id: int,
    vin: str,
    grouping: RouteGroupingParams = Depends(),
    filters: TripFilterParams = Depends(),
    db: Session = Depends(database.get_db),
):
    """Returns the simplified GPS tracks of the newest trips on the same route as the given trip."""
    return _run_route_query(
        f"load the tracks of trip {trip_id}",
        lambda service: service.get_tracks(db, vin, trip_id, **grouping.values, **filters.values),
    )


@router.get("/mileage")
def get_mileage(vin: str, db: Session = Depends(database.get_db)):
    """Returns the all-time daily distance series, driving pace and the next service forecast."""
    try:
        return MileageService(config_mgr=config_manager).build(db, vin)
    except Exception as err:
        _LOGGER.error(f"Failed to build mileage data for VIN {vin}: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to build mileage data: {err}")


@router.get("/service_forecasts")
async def get_service_forecasts(db: Session = Depends(database.get_db)):
    """Returns the service forecast of every vehicle with an odometer reading (used for reminders)."""
    try:
        forecasts = MileageService(config_mgr=config_manager).all_forecasts(db)
    except Exception as err:
        _LOGGER.error(f"Failed to build service forecasts: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to build service forecasts: {err}")
    try:
        aliases = {v.get("vin"): v.get("alias") for v in await vehicle_cache.get_vehicles() if v.get("vin")}
    except Exception as err:
        _LOGGER.warning(f"Could not read vehicle aliases for service forecasts: {err}")
        aliases = {}
    for forecast in forecasts:
        forecast["alias"] = aliases.get(forecast["vin"]) or forecast["vin"]
    return forecasts


@router.get("/service_categories")
def get_service_categories(db: Session = Depends(database.get_db)):
    """Lists the service history categories stored so far and the ones counted as a periodic service."""
    try:
        service = MileageService(config_mgr=config_manager)
        return {
            "selected": service.resolver.history_categories(),
            "available": service.resolver.history_category_summary(db),
        }
    except Exception as err:
        _LOGGER.error(f"Failed to list service history categories: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to list service history categories: {err}")


@router.post("/service_plan/{vin}")
def update_service_plan(vin: str, update: ServicePlanUpdate, db: Session = Depends(database.get_db)):
    """Stores the vehicle's service reminder overrides in user_config.yaml and returns the new data."""
    if vin == "all":
        raise HTTPException(status_code=400, detail="Select a single vehicle to configure its service plan.")
    try:
        config_manager.merge_and_save({"service_reminder": {"vehicles": {vin: update.model_dump()}}})
    except Exception as err:
        _LOGGER.error(f"Failed to save service plan for VIN {vin}: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to save service plan: {err}")
    return get_mileage(vin, db)


@router.get("/battery")
async def get_battery_analytics(
    vin: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    db: Session = Depends(database.get_db),
):
    """Returns the battery level history, the charging sessions and their summary."""
    try:
        cached_vehicles = await vehicle_cache.get_vehicles()
        service = BatteryAnalyticsService(config_mgr=config_manager)
        return await asyncio.to_thread(service.build, db, vin, start_date, end_date, cached_vehicles)
    except ValueError as err:
        _LOGGER.warning(f"Invalid battery analytics query parameter: {err}")
        raise HTTPException(status_code=400, detail=str(err))
    except Exception as err:
        _LOGGER.error(f"Failed to build battery analytics for VIN {vin}: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to build battery analytics.")


@router.post("/battery_config/{vin}")
async def update_battery_config(vin: str, update: BatteryConfigUpdate, db: Session = Depends(database.get_db)):
    """Stores the vehicle's battery capacity in user_config.yaml and returns the new battery data."""
    if vin == "all":
        raise HTTPException(status_code=400, detail="Select a single vehicle to configure its battery.")
    try:
        config_manager.merge_and_save({"battery": {"vehicles": {vin: update.model_dump()}}})
    except Exception as err:
        _LOGGER.error(f"Failed to save battery configuration for VIN {vin}: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to save battery configuration: {err}")
    return await get_battery_analytics(vin, db=db)
