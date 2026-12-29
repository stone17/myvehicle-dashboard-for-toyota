import csv
import datetime
import io
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import case
from sqlalchemy.orm import Session

from .. import database, time_utils
from ..battery_analytics import BATTERY_TRIP_METRICS, TripBatteryMatcher
from ..config import config_manager
from ..route_events import BehaviourLocator
from ..units import UnitConverter

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["trips"])


class TripCheckItem(BaseModel):
    id: Optional[str] = None
    start_timestamp: Optional[str] = None


class CheckTripsRequest(BaseModel):
    items: List[TripCheckItem]


def _resolve_sort_column(sort_by: str, unit_system: str) -> str:
    is_imperial = unit_system.startswith("imperial")
    imperial_map = {
        "distance_km": "distance_mi" if is_imperial else "distance_km",
        "fuel_consumption_l_100km": (
            "mpg_uk"
            if unit_system == "imperial_uk"
            else ("mpg" if unit_system == "imperial_us" else "fuel_consumption_l_100km")
        ),
        "average_speed_kmh": "average_speed_mph" if is_imperial else "average_speed_kmh",
        "ev_distance_km": "ev_distance_mi" if is_imperial else "ev_distance_km",
    }
    return imperial_map.get(sort_by, sort_by)


# Per-trip JSON blobs served only by the single-trip route endpoint, not the trip list.
_HEAVY_JSON_COLUMNS = {"route", "behaviours"}

# MPG columns store 0.0 for trips without fuel use; they are ranked with NULLs (always last).
_ZERO_AS_MISSING_COLUMNS = {"mpg", "mpg_uk"}


def _build_sort_expression(sort_column_name: str, sort_direction: str) -> Tuple[Any, Any]:
    """Builds (missing-last, value) ORDER BY clauses; numeric order always follows the sort arrow."""
    column = getattr(database.Trip, sort_column_name)
    missing_condition = column.is_(None)
    if sort_column_name in _ZERO_AS_MISSING_COLUMNS:
        missing_condition = missing_condition | (column == 0)
    missing_last = case((missing_condition, 1), else_=0)
    ordered = column.desc() if sort_direction == "desc" else column.asc()
    return missing_last, ordered


# C-struct-like CSV column specification: (header_template, extractor(trip, unit_system))
CSV_COLUMN_SPECS: List[Tuple[str, Callable[[Any, str], Any]]] = [
    ("start_timestamp_utc", lambda t, _u: t.start_timestamp),
    ("end_timestamp_utc", lambda t, _u: t.end_timestamp),
    ("start_address", lambda t, _u: t.start_address),
    ("end_address", lambda t, _u: t.end_address),
    ("distance_{dist}", lambda t, u: UnitConverter.convert_distance(t.distance_km, u)),
    ("consumption_{cons}", lambda t, u: UnitConverter.convert_consumption(t.fuel_consumption_l_100km, u)),
    ("duration_seconds", lambda t, _u: t.duration_seconds),
    ("average_speed_{speed}", lambda t, u: UnitConverter.convert_distance(t.average_speed_kmh, u)),
    ("max_speed_{speed}", lambda t, u: UnitConverter.convert_distance(t.max_speed_kmh, u)),
    ("ev_distance_{dist}", lambda t, u: UnitConverter.convert_distance(t.ev_distance_km, u)),
    ("ev_duration_seconds", lambda t, _u: t.ev_duration_seconds),
    ("score_global", lambda t, _u: t.score_global),
    ("score_acceleration", lambda t, _u: t.score_acceleration),
    ("score_braking", lambda t, _u: t.score_braking),
    ("score_constant_speed", lambda t, _u: t.score_constant_speed),
    ("night_trip", lambda t, _u: t.night_trip),
    ("countries", lambda t, _u: ",".join(t.countries) if t.countries else ""),
    ("overspeed_distance_{dist}", lambda t, u: UnitConverter.convert_distance(t.length_overspeed_km, u)),
    ("overspeed_duration_seconds", lambda t, _u: t.duration_overspeed_seconds),
    ("highway_distance_{dist}", lambda t, u: UnitConverter.convert_distance(t.length_highway_km, u)),
    ("highway_duration_seconds", lambda t, _u: t.duration_highway_seconds),
    ("hdc_eco_distance_{dist}", lambda t, u: UnitConverter.convert_distance(t.hdc_eco_distance_km, u)),
    ("hdc_eco_duration_seconds", lambda t, _u: t.hdc_eco_duration_seconds),
    ("hdc_power_distance_{dist}", lambda t, u: UnitConverter.convert_distance(t.hdc_power_distance_km, u)),
    ("hdc_power_duration_seconds", lambda t, _u: t.hdc_power_duration_seconds),
    ("hdc_charge_distance_{dist}", lambda t, u: UnitConverter.convert_distance(t.hdc_charge_distance_km, u)),
    ("hdc_charge_duration_seconds", lambda t, _u: t.hdc_charge_duration_seconds),
    ("outside_temp_{temp}", lambda t, u: UnitConverter.convert_temperature(t.outside_temp_c, u, round_digits=1)),
]

# Battery use is not stored but derived from the readings; the extractors convert the value of a trip.
BATTERY_CSV_COLUMN_SPECS: List[Tuple[str, str, Callable[[Any, str], Any]]] = [
    ("battery_used_pct", "battery_used_pct", lambda v, _u: v),
    ("battery_consumption_pct_100{dist}", "battery_consumption_pct_100km", UnitConverter.convert_soc_rate),
    ("battery_kwh", "battery_kwh", lambda v, _u: v),
    ("battery_consumption_{elec}", "battery_consumption_kwh_100km", UnitConverter.convert_electric_consumption),
]


def _sort_by_battery(trips: List[dict], sort_by: str, sort_direction: str, unit_system: str) -> List[dict]:
    """Sorts by the displayed value, like the stored columns: missing values (and 0 mi/kWh) always come last."""

    def shown(trip: dict) -> Optional[float]:
        if sort_by == "battery_consumption_kwh_100km" and unit_system.startswith("imperial"):
            return UnitConverter.kwh100km_to_mi_per_kwh(trip[sort_by]) or None
        return trip[sort_by]

    known = [trip for trip in trips if shown(trip) is not None]
    missing = [trip for trip in trips if shown(trip) is None]
    return sorted(known, key=shown, reverse=sort_direction == "desc") + missing


@router.get("/trips")
def get_trips(
    vin: str,
    sort_by: str = "start_timestamp",
    sort_direction: str = "desc",
    unit_system: str = "metric",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    countries: Optional[str] = Query(None),
    drive_mode: str = Query("all"),
    db: Session = Depends(database.get_db),
):
    """Returns imported trips for a vehicle with sorting, date, country and drive mode filtering."""
    valid_sort_columns = {c.name for c in database.Trip.__table__.columns} - _HEAVY_JSON_COLUMNS
    is_battery_sort = sort_by in BATTERY_TRIP_METRICS
    if sort_by not in valid_sort_columns and not is_battery_sort:
        raise HTTPException(status_code=400, detail="Invalid sort_by parameter.")

    # Battery values are derived after the query, which only provides the order of equal ones.
    sort_column_name = "start_timestamp" if is_battery_sort else _resolve_sort_column(sort_by, unit_system)
    if sort_direction not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail="Invalid sort_direction parameter.")
    sort_expressions = _build_sort_expression(sort_column_name, sort_direction)

    try:
        query = database.db_manager.build_filtered_trips_query(
            db=db,
            vin=vin,
            start_date=start_date,
            end_date=end_date,
            countries=countries,
            config_mgr=config_manager,
            drive_mode=drive_mode,
        )
    except ValueError as e:
        _LOGGER.warning(f"Invalid trip filter query parameter: {e}")
        raise HTTPException(status_code=400, detail=str(e))

    trips = query.order_by(*sort_expressions).all()
    battery = TripBatteryMatcher(config_manager).match(db, trips)

    trip_dicts = []
    for trip in trips:
        trip_dict = {
            c.name: getattr(trip, c.name)
            for c in trip.__table__.columns
            if c.name not in _HEAVY_JSON_COLUMNS
        }
        trip_dict["start_timestamp"] = time_utils.convert_utc_to_local_aware(
            trip.start_timestamp, config_manager
        )
        trip_dict["end_timestamp"] = time_utils.convert_utc_to_local_aware(
            trip.end_timestamp, config_manager
        )
        trip_dict.update(battery.fields(trip.id))
        trip_dicts.append(trip_dict)

    if unit_system.startswith("imperial"):
        for trip in trip_dicts:
            if trip.get("distance_km") is not None:
                trip["distance_mi"] = UnitConverter.km_to_mi(trip["distance_km"])
            if trip.get("ev_distance_km") is not None:
                trip["ev_distance_mi"] = UnitConverter.km_to_mi(trip["ev_distance_km"])
            if trip.get("average_speed_kmh") is not None:
                trip["average_speed_mph"] = UnitConverter.km_to_mi(trip["average_speed_kmh"])

            fuel_l100km = trip.get("fuel_consumption_l_100km")
            trip["mpg"] = UnitConverter.l100km_to_mpg_us(fuel_l100km)
            trip["mpg_uk"] = UnitConverter.l100km_to_mpg_uk(fuel_l100km)

    return _sort_by_battery(trip_dicts, sort_by, sort_direction, unit_system) if is_battery_sort else trip_dicts


@router.post("/raw_responses/check_trips")
def check_trips_exist(
    request: CheckTripsRequest, db: Session = Depends(database.get_db)
):
    """Checks whether archived raw-response trips exist in the SQLite database."""
    ids_to_check = [item.id for item in request.items if item.id]
    timestamps_to_check = []
    parsed_by_raw_ts: Dict[str, Optional[datetime.datetime]] = {}

    for item in request.items:
        if item.start_timestamp:
            dt = time_utils.parse_iso_to_naive_utc(item.start_timestamp)
            parsed_by_raw_ts[item.start_timestamp] = dt
            if dt:
                timestamps_to_check.append(dt)

    existing_ids = set()
    if ids_to_check:
        results = (
            db.query(database.Trip.api_id)
            .filter(database.Trip.api_id.in_(ids_to_check))
            .all()
        )
        existing_ids = {r[0] for r in results if r[0]}

    existing_timestamps = set()
    if timestamps_to_check:
        results = (
            db.query(database.Trip.start_timestamp)
            .filter(database.Trip.start_timestamp.in_(timestamps_to_check))
            .all()
        )
        existing_timestamps = {r[0] for r in results if r[0]}

    response_map: Dict[str, bool] = {}
    for item in request.items:
        exists = False
        if item.id and item.id in existing_ids:
            exists = True
        elif item.start_timestamp:
            dt = parsed_by_raw_ts.get(item.start_timestamp)
            if dt and dt in existing_timestamps:
                exists = True

        key = item.id if item.id else item.start_timestamp
        if key:
            response_map[key] = exists

    return response_map


@router.get("/trips/{trip_id}/route")
def get_trip_route(trip_id: int, db: Session = Depends(database.get_db)):
    """Fetches GPS route points and Toyota's driving-behaviour events (positioned on the route) for a trip."""
    trip = (
        db.query(
            database.Trip.route,
            database.Trip.behaviours,
            database.Trip.start_timestamp,
            database.Trip.end_timestamp,
        )
        .filter(database.Trip.id == trip_id)
        .first()
    )
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    behaviours = BehaviourLocator(trip.route).locate(
        trip.behaviours, trip.start_timestamp, trip.end_timestamp, config_manager
    )
    return {"route": trip.route, "behaviours": behaviours}


@router.get("/export/trips.csv")
def export_trips_to_csv(
    vin: str,
    unit_system: str = "metric",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    countries: Optional[str] = Query(None),
    drive_mode: str = Query("all"),
    db: Session = Depends(database.get_db),
):
    """Exports the filtered list of trips to a semicolon-delimited CSV file."""
    try:
        query = database.db_manager.build_filtered_trips_query(
            db=db,
            vin=vin,
            start_date=start_date,
            end_date=end_date,
            countries=countries,
            config_mgr=config_manager,
            drive_mode=drive_mode,
        )
    except ValueError as e:
        _LOGGER.warning(f"Invalid CSV export filter parameter: {e}")
        raise HTTPException(status_code=400, detail=str(e))

    trips = query.order_by(database.Trip.start_timestamp.desc()).all()
    battery = TripBatteryMatcher(config_manager).match(db, trips)

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")

    is_imperial = unit_system.startswith("imperial")
    unit_tokens = {
        "dist": "mi" if is_imperial else "km",
        "speed": "mph" if is_imperial else "kmh",
        "cons": (
            f"mpg_{'uk' if unit_system == 'imperial_uk' else 'us'}"
            if is_imperial
            else "l_100km"
        ),
        "elec": "mi_per_kwh" if is_imperial else "kwh_100km",
        "temp": "f" if unit_system == "imperial_us" else "c",
    }

    headers = [spec[0].format(**unit_tokens) for spec in (*CSV_COLUMN_SPECS, *BATTERY_CSV_COLUMN_SPECS)]
    writer.writerow(headers)

    for trip in trips:
        values = battery.fields(trip.id)
        writer.writerow(
            [extractor(trip, unit_system) for _, extractor in CSV_COLUMN_SPECS]
            + [extractor(values[key], unit_system) for _, key, extractor in BATTERY_CSV_COLUMN_SPECS]
        )

    output.seek(0)
    return StreamingResponse(
        output,
        media_type="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=trips_export_{vin}_{time_utils.get_local_today(config_manager)}.csv"
        },
    )
