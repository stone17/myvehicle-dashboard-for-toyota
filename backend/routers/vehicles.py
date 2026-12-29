import datetime
import logging
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from .. import database, fetcher, time_utils
from ..battery_analytics import (
    BATTERY_TRIP_METRICS,
    BatteryAnalyticsService,
    TripBatteryMatcher,
    summarize_usage,
)
from ..cache_manager import vehicle_cache
from ..config import config_manager

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api/vehicles", tags=["vehicles"])


async def get_cached_vehicle_data() -> list:
    """Helper to read and return vehicle data from VehicleCacheRepository."""
    return await vehicle_cache.get_vehicles()


def _vehicles_without_live_data(db: Session, known_vins: set) -> list:
    """Minimal entries for vehicles that only the database knows, e.g. after importing one before the first poll."""
    return [
        {
            "vin": vin,
            "alias": vin,
            "model_name": "",
            "dashboard": {},
            "statistics": {"daily": {}},
            "status": None,
            "capabilities": {"door_lock": False, "climate": False},  # Hides the remote controls.
        }
        for vin in database.db_manager.get_vins(db)
        if vin not in known_vins
    ]


@router.get("")
async def get_vehicle_data(db: Session = Depends(database.get_db)):
    """Returns cached vehicle telemetry enriched with live database statistics."""
    data = await vehicle_cache.read_cache(recover_if_corrupt=True)
    vehicles_data = data.get("vehicles", [])
    live_vins = {vehicle.get("vin") for vehicle in vehicles_data}
    vehicles_data = vehicles_data + _vehicles_without_live_data(db, live_vins)
    last_updated = data.get("last_updated") or "Never"

    if last_updated != "Never":
        try:
            dt = datetime.datetime.fromisoformat(last_updated)
            local_dt = time_utils.convert_utc_to_local_aware(dt, config_manager)
            last_updated = local_dt.isoformat()
        except ValueError as e:
            _LOGGER.debug(f"Could not parse last_updated timestamp '{last_updated}': {e}")

    for vehicle in vehicles_data:
        vin = vehicle.get("vin")
        vehicle["last_updated"] = last_updated if vin in live_vins else "Never"
        if not vin:
            continue

        if not vehicle.get("alias"):
            vehicle["alias"] = vin

        if "statistics" not in vehicle or not isinstance(vehicle["statistics"], dict):
            vehicle["statistics"] = {}

        vehicle["statistics"]["overall"] = database.db_manager.calculate_overall_trip_stats(
            db, vin, include_countries=True
        )

        if not vehicle.get("service_history"):
            persisted_history = database.db_manager.get_service_history(db, vin)
            if persisted_history:
                vehicle["service_history"] = persisted_history

    return vehicles_data


@router.get("/{vin}/history")
def get_vehicle_history(
    vin: str,
    days: int = 30,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    db: Session = Depends(database.get_db),
):
    """Returns historical odometer, fuel and battery readings; local dates take precedence over days."""
    try:
        start, end = database.db_manager.local_day_bounds(start_date, end_date, config_manager)
    except ValueError as e:
        _LOGGER.warning(f"Invalid history date range: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    if start is None and end is None:
        start = time_utils.get_naive_utc_now(config_manager) - datetime.timedelta(days=days)

    filters = []
    if start is not None:
        filters.append(database.VehicleReading.timestamp >= start)
    if end is not None:
        filters.append(database.VehicleReading.timestamp <= end)
    if vin != "all":
        filters.append(database.VehicleReading.vin == vin)

    readings = (
        db.query(database.VehicleReading)
        .filter(*filters)
        .order_by(database.VehicleReading.timestamp.asc())
        .all()
    )

    reading_dicts = []
    for reading in readings:
        reading_dict = {
            c.name: getattr(reading, c.name) for c in reading.__table__.columns
        }
        reading_dict["timestamp"] = time_utils.convert_utc_to_local_aware(
            reading.timestamp, config_manager
        )
        reading_dicts.append(reading_dict)

    return reading_dicts


def _match_battery(db: Session, filters: list) -> tuple:
    """The trips passing the filters and the battery use that belongs to them."""
    columns = (getattr(database.Trip, name) for name in ("id", "vin", "start_timestamp", "end_timestamp", "distance_km"))
    trips = db.query(*columns).filter(*filters).order_by(database.Trip.start_timestamp.asc()).all()
    return trips, TripBatteryMatcher(config_manager).match(db, trips)


def _daily_battery_data(db: Session, vin: str, since: datetime.datetime, trip_filters: list) -> dict:
    """Battery level, electric range and battery use per local day (only days with such data)."""
    trips, battery = _match_battery(db, trip_filters)
    usage: dict = {}
    for trip in trips:
        day = time_utils.convert_utc_to_local_aware(trip.start_timestamp, config_manager).date().isoformat()
        usage.setdefault(day, []).append({"distance_km": trip.distance_km, **battery.fields(trip.id)})
    for interval in battery.intervals:
        usage.setdefault(interval["date"], []).append(interval)

    daily = BatteryAnalyticsService(config_manager).daily_levels(db, vin, since)
    for day, records in usage.items():
        daily.setdefault(day, {}).update(summarize_usage(records))
    return daily


@router.get("/{vin}/daily_summary")
def get_daily_summary(
    vin: str, period: str = "30", db: Session = Depends(database.get_db)
):
    """Returns daily aggregated distance, consumption, EV, and score metrics."""
    try:
        actual_start_date_filter = database.db_manager.get_period_start_date(
            db, vin, period, config_manager
        )
    except ValueError as e:
        _LOGGER.warning(f"Invalid period '{period}' requested in daily_summary: {e}")
        raise HTTPException(status_code=400, detail="Invalid period specified.")

    if not actual_start_date_filter:
        _LOGGER.info(f"No trip data found for VIN {vin}. Returning empty daily summary.")
        return []

    filters = [database.Trip.start_timestamp >= actual_start_date_filter]
    if vin != "all":
        filters.append(database.Trip.vin == vin)

    offset_str = time_utils.get_sqlite_offset_string(config_manager)
    local_timestamp = func.datetime(database.Trip.start_timestamp, offset_str)

    trips_query = (
        db.query(
            func.date(local_timestamp).label("day"),
            func.sum(database.Trip.distance_km).label("distance"),
            func.sum(
                database.Trip.fuel_consumption_l_100km * database.Trip.distance_km / 100
            ).label("fuel"),
            func.sum(database.Trip.ev_distance_km).label("ev_distance"),
            func.sum(database.Trip.ev_duration_seconds).label("ev_duration"),
            func.avg(database.Trip.score_global).label("avg_score"),
            func.sum(database.Trip.duration_seconds).label("total_duration"),
            func.max(database.Trip.max_speed_kmh).label("max_speed"),
        )
        .filter(*filters)
        .group_by(func.date(local_timestamp))
        .all()
    )

    daily_data = {}
    local_start_date_filter = time_utils.convert_utc_to_local_aware(
        actual_start_date_filter, config_manager
    )
    local_end_date_filter = time_utils.convert_utc_to_local_aware(
        time_utils.get_naive_utc_now(config_manager), config_manager
    )
    start_date_for_range = local_start_date_filter.date()
    end_date_for_range = local_end_date_filter.date()
    num_days_in_range = (end_date_for_range - start_date_for_range).days + 1

    if num_days_in_range > 0:
        for i in range(num_days_in_range):
            current_date = start_date_for_range + datetime.timedelta(days=i)
            daily_data[current_date.isoformat()] = {
                "distance": 0.0,
                "fuel": 0.0,
                "ev_distance": 0.0,
                "ev_duration": 0,
                "score": None,
                "duration_seconds": 0,
                "max_speed": None,
            }

    for r in trips_query:
        day_str = r.day
        if day_str in daily_data:
            daily_data[day_str]["distance"] = r.distance or 0.0
            daily_data[day_str]["fuel"] = r.fuel or 0.0
            daily_data[day_str]["ev_distance"] = r.ev_distance or 0.0
            daily_data[day_str]["ev_duration"] = r.ev_duration or 0
            daily_data[day_str]["score"] = r.avg_score
            daily_data[day_str]["duration_seconds"] = r.total_duration or 0
            daily_data[day_str]["max_speed"] = r.max_speed

    # The period may begin with a trip, but the battery level is averaged over whole days.
    first_day_start, _ = database.db_manager.local_day_bounds(start_date_for_range.isoformat(), None, config_manager)
    battery_data = _daily_battery_data(db, vin, first_day_start, filters)
    battery_defaults = {"battery_level": None, "battery_range": None, **summarize_usage([])}

    return [
        {
            **battery_defaults,
            **battery_data.get(day, {}),
            "date": day,
            "distance_km": round(data["distance"], 2),
            "fuel_total_l": round(data["fuel"], 2),
            "fuel_consumption_l_100km": round((data["fuel"] / data["distance"]) * 100, 2)
            if data["fuel"] > 0 and data["distance"] > 0
            else 0.0,
            "ev_distance_km": round(data.get("ev_distance", 0), 2),
            "ev_duration_seconds": data.get("ev_duration", 0),
            "score_global": round(data["score"], 0)
            if data.get("score") is not None
            else None,
            "duration_seconds": data.get("duration_seconds", 0),
            "average_speed_kmh": round(
                data["distance"] / (data["duration_seconds"] / 3600), 2
            )
            if data.get("duration_seconds", 0) > 0 and data["distance"] > 0
            else 0.0,
            "max_speed_kmh": data.get("max_speed"),
        }
        for day, data in sorted(daily_data.items())
    ]


@router.get("/{vin}/trip_count")
def get_trip_count(
    vin: str, period: str = "30", db: Session = Depends(database.get_db)
):
    """Returns total trip count for a VIN and period."""
    try:
        start_date_filter = database.db_manager.get_period_start_date(
            db, vin, period, config_manager
        )
    except ValueError as e:
        _LOGGER.warning(f"Invalid period '{period}' requested in trip_count: {e}")
        return {"trip_count": 0}

    if not start_date_filter:
        return {"trip_count": 0}

    filters = [database.Trip.start_timestamp >= start_date_filter]
    if vin != "all":
        filters.append(database.Trip.vin == vin)

    count = db.query(database.Trip).filter(*filters).count()
    return {"trip_count": count}


@router.get("/{vin}/countries")
def get_available_countries(vin: str, db: Session = Depends(database.get_db)):
    """Returns unique sorted country codes across all trips for a VIN."""
    filters = [database.Trip.countries.is_not(None), database.Trip.countries != ""]
    if vin != "all":
        filters.append(database.Trip.vin == vin)

    results = db.query(database.Trip.countries).filter(*filters).distinct().all()

    unique_countries = set()
    for res in results:
        if res[0]:
            unique_countries.update(res[0])

    return sorted(unique_countries)


@router.get("/{vin}/trip_data")
def get_trip_data(
    vin: str,
    period: str = "30",
    metric: str = "fuel_consumption_l_100km",
    db: Session = Depends(database.get_db),
):
    """Returns raw metric values across individual trips in a period."""
    valid_metrics = {c.name for c in database.Trip.__table__.columns} - {"route", "behaviours"}
    if metric not in valid_metrics and metric not in BATTERY_TRIP_METRICS:
        raise HTTPException(
            status_code=400, detail=f"Invalid metric specified: {metric}"
        )

    try:
        start_date_filter = database.db_manager.get_period_start_date(
            db, vin, period, config_manager
        )
    except ValueError as e:
        _LOGGER.warning(f"Invalid period '{period}' requested in trip_data: {e}")
        return {"values": []}

    if not start_date_filter:
        return {"values": []}

    filters = [database.Trip.start_timestamp >= start_date_filter]
    if vin != "all":
        filters.append(database.Trip.vin == vin)

    if metric in BATTERY_TRIP_METRICS:
        trips, battery = _match_battery(db, filters)
        values = [battery.fields(trip.id)[metric] for trip in trips]
        return {"values": [value for value in values if value is not None]}

    query_result = db.query(getattr(database.Trip, metric)).filter(*filters).all()
    values = [item[0] for item in query_result if item[0] is not None]
    return {"values": values}


def _parse_bbox_param(bbox_str: str) -> tuple[float, float, float, float]:
    """Parses a 'south,west,north,east' bounding box query parameter."""
    parts = [float(p.strip()) for p in bbox_str.split(",")]
    if len(parts) != 4:
        raise ValueError("Bounding box must have 4 comma-separated coordinates.")
    return parts[0], parts[1], parts[2], parts[3]


@router.get("/{vin}/heatmap")
def get_heatmap_data(
    vin: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    countries: Optional[str] = Query(None),
    area_bounds: Optional[str] = Query(None),
    start_bounds: Optional[str] = Query(None),
    end_bounds: Optional[str] = Query(None),
    drive_mode: str = Query("all"),
    db: Session = Depends(database.get_db),
):
    """Returns GPS route coordinates across filtered trips in a single bulk query."""
    base_query = db.query(database.Trip.route).filter(database.Trip.route.is_not(None))
    try:
        filtered_query = database.db_manager.apply_trip_filters(
            query=base_query,
            vin=vin,
            start_date=start_date,
            end_date=end_date,
            countries=countries,
            config_mgr=config_manager,
            drive_mode=drive_mode,
        )
        if area_bounds:
            south, west, north, east = _parse_bbox_param(area_bounds)
            filtered_query = filtered_query.filter(
                or_(
                    and_(
                        database.Trip.start_lat.between(south, north),
                        database.Trip.start_lon.between(west, east),
                    ),
                    and_(
                        database.Trip.end_lat.between(south, north),
                        database.Trip.end_lon.between(west, east),
                    ),
                )
            )
        if start_bounds:
            south, west, north, east = _parse_bbox_param(start_bounds)
            filtered_query = filtered_query.filter(
                database.Trip.start_lat.between(south, north),
                database.Trip.start_lon.between(west, east),
            )
        if end_bounds:
            south, west, north, east = _parse_bbox_param(end_bounds)
            filtered_query = filtered_query.filter(
                database.Trip.end_lat.between(south, north),
                database.Trip.end_lon.between(west, east),
            )
    except ValueError as e:
        _LOGGER.warning(f"Invalid heatmap filter parameter: {e}")
        raise HTTPException(status_code=400, detail=str(e))

    trips_with_routes = filtered_query.all()

    all_points = []
    for (route_points,) in trips_with_routes:
        if isinstance(route_points, list):
            for point in route_points:
                if (
                    isinstance(point, dict)
                    and point.get("lat") is not None
                    and point.get("lon") is not None
                ):
                    all_points.append([point["lat"], point["lon"]])

    _LOGGER.info(f"Returning {len(all_points)} points for VIN {vin} heatmap.")
    return all_points


@router.post("/{vin}/fetch_trips")
async def trigger_trip_fetch(vin: str, period_data: dict = Body(...)):
    """Triggers a manual on-demand fetch of historical trip data."""
    period = period_data.get("period")
    if not period:
        raise HTTPException(status_code=400, detail="Missing 'period' in request body.")

    try:
        result = await fetcher.backfill_trips(vin=vin, period=period)
        if "error" in result:
            raise HTTPException(status_code=500, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        _LOGGER.error(
            f"Error during manual trip backfill for VIN {vin}: {e}", exc_info=True
        )
        raise HTTPException(
            status_code=500, detail="An internal error occurred during the trip fetch."
        )


@router.post("/{vin}/service_history")
async def trigger_service_history_fetch(vin: str):
    """Fetches service history from Toyota API, saves to SQLite, and updates vehicle cache."""
    history_data = await fetcher.fetch_service_history(vin=vin)
    if "error" in history_data:
        raise HTTPException(status_code=500, detail=history_data["error"])

    histories = history_data.get("service_histories", [])
    updated = await vehicle_cache.update_vehicle_service_history(vin, histories)
    if updated:
        _LOGGER.info(f"Successfully fetched and cached service history for VIN {vin}.")
    return history_data
