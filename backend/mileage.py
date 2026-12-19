"""Driving pace (distance over time) and service-interval forecasting."""

import calendar
import datetime
import logging
import math
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import database, time_utils
from .config import config_manager
from .units import UnitConverter

_LOGGER = logging.getLogger(__name__)

# Trailing windows (days) used to measure the driving pace; the first available one in
# PRIMARY_PACE_ORDER drives the "expected" forecast, the spread of all of them gives the range.
PACE_WINDOWS_DAYS = (30, 90, 365)
PRIMARY_PACE_ORDER = (90, 365, 30)
MIN_PACE_DAYS = 14
# The seasonal (per calendar month) profile needs a full year of history and enough days per month.
SEASONAL_MIN_HISTORY_DAYS = 365
SEASONAL_MIN_MONTH_DAYS = 14
MAX_PROJECTION_DAYS = 3660

# C-struct-like defaults for the service reminder; overridden by config and per-VIN entries.
SERVICE_DEFAULTS: Dict[str, Any] = {
    "interval_km": 15000,
    "interval_months": 12,
    "warn_days": 30,
    "warn_km": 1000,
    "notify": True,
    "last_service_km": None,
    "last_service_date": None,
}
PER_VEHICLE_KEYS = tuple(SERVICE_DEFAULTS.keys())
# Service history categories that count as a periodic service (Toyota uses "MNT" for maintenance).
# An empty list accepts every record.
DEFAULT_HISTORY_CATEGORIES = ["MNT"]


def normalize_categories(value: Any) -> List[str]:
    """Accepts a list or a comma separated string; returns upper-case, de-duplicated categories."""
    if value is None:
        return list(DEFAULT_HISTORY_CATEGORIES)
    items = value.split(",") if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)):
        _LOGGER.warning(f"Ignoring invalid service history categories '{value}'.")
        return list(DEFAULT_HISTORY_CATEGORIES)
    categories: List[str] = []
    for item in items:
        name = str(item).strip().upper()
        if name and name not in categories:
            categories.append(name)
    return categories


def add_months(day: datetime.date, months: int) -> datetime.date:
    """Adds calendar months, clamping to the last day of shorter months (31 Jan + 1 = 28/29 Feb)."""
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    return datetime.date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _parse_date(value: Any) -> Optional[datetime.date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError as err:
        _LOGGER.warning(f"Ignoring invalid service date '{value}': {err}")
        return None


def _parse_number(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as err:
        _LOGGER.warning(f"Ignoring invalid service reminder number '{value}': {err}")
        return None
    return number if math.isfinite(number) else None


class DailyDistanceSeries:
    """Calendar-filled daily driven distance (all trips, no filters) from the first trip until today."""

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr

    def build(self, db: Session, vin: str, today: datetime.date) -> List[Dict[str, Any]]:
        offset_str = time_utils.get_sqlite_offset_string(self.config_mgr)
        local_day = func.date(func.datetime(database.Trip.start_timestamp, offset_str))
        query = db.query(local_day.label("day"), func.sum(database.Trip.distance_km).label("distance"))
        query = query.filter(database.Trip.start_timestamp.is_not(None))
        if vin != "all":
            query = query.filter(database.Trip.vin == vin)
        totals = {row.day: float(row.distance or 0.0) for row in query.group_by(local_day).all() if row.day}
        if not totals:
            return []

        first_day = datetime.date.fromisoformat(min(totals))
        last_day = max(today, datetime.date.fromisoformat(max(totals)))
        return [
            {"date": day.isoformat(), "distance_km": round(totals.get(day.isoformat(), 0.0), 3)}
            for day in (first_day + datetime.timedelta(days=i) for i in range((last_day - first_day).days + 1))
        ]


class PaceCalculator:
    """Average km per day over trailing windows that end today."""

    @staticmethod
    def compute(daily: List[Dict[str, Any]], today: datetime.date) -> Dict[str, Optional[float]]:
        today_iso = today.isoformat()
        history = [d["distance_km"] for d in daily if d["date"] <= today_iso]
        pace: Dict[str, Optional[float]] = {}
        for window in PACE_WINDOWS_DAYS:
            days = min(window, len(history))
            pace[str(window)] = round(sum(history[-days:]) / days, 2) if days >= MIN_PACE_DAYS else None
        return pace

    @staticmethod
    def primary(pace: Dict[str, Optional[float]]) -> Optional[Dict[str, Any]]:
        for window in PRIMARY_PACE_ORDER:
            value = pace.get(str(window))
            if value is not None and value > 0:
                return {"window_days": window, "km_per_day": value}
        return None


class SeasonalProfile:
    """Per calendar month driving pattern: factor > 1 means that month is busier than the yearly average."""

    @staticmethod
    def compute(daily: List[Dict[str, Any]], today: datetime.date) -> Optional[Dict[str, Any]]:
        today_iso = today.isoformat()
        history = [d for d in daily if d["date"] <= today_iso]
        if len(history) < SEASONAL_MIN_HISTORY_DAYS:
            return None

        km_by_month = [0.0] * 12
        days_by_month = [0] * 12
        for day in history:
            month_idx = int(day["date"][5:7]) - 1
            km_by_month[month_idx] += day["distance_km"]
            days_by_month[month_idx] += 1

        rates = [
            km_by_month[m] / days_by_month[m] if days_by_month[m] >= SEASONAL_MIN_MONTH_DAYS else None
            for m in range(12)
        ]
        known = [r for r in rates if r is not None]
        mean_rate = sum(known) / len(known) if known else 0.0
        if mean_rate <= 0:
            return None
        # Months without enough data behave like an average month.
        factors = [round(r / mean_rate, 3) if r is not None else 1.0 for r in rates]
        return {
            "factors": factors,
            "km_per_day_by_month": [round(r, 2) if r is not None else None for r in rates],
        }

    @staticmethod
    def project_date(
        remaining_km: float, base_km_per_day: Optional[float], factors: List[float], today: datetime.date
    ) -> Optional[datetime.date]:
        """Walks forward day by day, driving each calendar month at base pace x that month's factor."""
        if remaining_km <= 0:
            return today
        if not base_km_per_day or base_km_per_day <= 0 or not any(f > 0 for f in factors):
            return None
        driven = 0.0
        for offset in range(1, MAX_PROJECTION_DAYS + 1):
            day = today + datetime.timedelta(days=offset)
            driven += base_km_per_day * factors[day.month - 1]
            if driven >= remaining_km:
                return day
        return None


class ServicePlanResolver:
    """Merges global service defaults, per-VIN config and the latest service history record."""

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr

    def configured(self, vin: str) -> Dict[str, Any]:
        """Raw per-VIN overrides exactly as stored (None = not set)."""
        reminder = self.config_mgr.settings.get("service_reminder") or {}
        vehicle_cfg = (reminder.get("vehicles") or {}).get(vin) or {}
        return {key: vehicle_cfg.get(key) for key in PER_VEHICLE_KEYS}

    def defaults(self) -> Dict[str, Any]:
        reminder = self.config_mgr.settings.get("service_reminder") or {}
        return {key: reminder.get(key, default) for key, default in SERVICE_DEFAULTS.items()}

    def history_categories(self) -> List[str]:
        reminder = self.config_mgr.settings.get("service_reminder") or {}
        return normalize_categories(reminder.get("history_categories"))

    @staticmethod
    def latest_history_anchor(db: Session, vin: str, categories: List[str]) -> Optional[Dict[str, Any]]:
        """Newest service history record of the given categories (all records if the list is empty)."""
        query = db.query(database.ServiceHistory).filter(
            database.ServiceHistory.vin == vin,
            (database.ServiceHistory.mileage.is_not(None)) | (database.ServiceHistory.service_date.is_not(None)),
        )
        if categories:
            query = query.filter(func.upper(func.trim(database.ServiceHistory.service_category)).in_(categories))
        record = query.order_by(database.ServiceHistory.service_date.desc()).first()
        if not record:
            return None
        mileage = _parse_number(record.mileage)
        if mileage is not None and str(record.unit or "").lower().startswith("mi"):
            mileage = mileage / UnitConverter.KM_TO_MI
        return {
            "km": round(mileage, 1) if mileage is not None else None,
            "date": record.service_date.date() if record.service_date else None,
            "category": record.service_category,
        }

    @staticmethod
    def history_category_summary(db: Session) -> List[Dict[str, Any]]:
        """Categories present in the stored service history, with record counts and the newest date."""
        rows = (
            db.query(
                database.ServiceHistory.service_category,
                func.count(database.ServiceHistory.id),
                func.max(database.ServiceHistory.service_date),
            )
            .group_by(database.ServiceHistory.service_category)
            .all()
        )
        return sorted(
            (
                {
                    "category": category,
                    "count": count,
                    "latest_date": latest.date().isoformat() if latest else None,
                }
                for category, count, latest in rows
            ),
            key=lambda item: (-item["count"], str(item["category"])),
        )

    def resolve(self, db: Session, vin: str) -> Dict[str, Any]:
        defaults = self.defaults()
        configured = self.configured(vin)
        plan = {key: configured[key] if configured[key] is not None else defaults[key] for key in PER_VEHICLE_KEYS}

        interval_km = _parse_number(plan["interval_km"])
        interval_months = _parse_number(plan["interval_months"])
        anchor_km = _parse_number(plan["last_service_km"])
        anchor_date = _parse_date(plan["last_service_date"])
        anchor_source = "config" if anchor_km is not None or anchor_date is not None else None
        history = None
        categories = self.history_categories()
        if anchor_source is None:
            try:
                history = self.latest_history_anchor(db, vin, categories)
            except Exception as err:
                _LOGGER.error(f"Could not read service history for VIN {vin}: {err}", exc_info=True)
            if history:
                anchor_km, anchor_date, anchor_source = history["km"], history["date"], "service_history"

        return {
            "interval_km": interval_km if interval_km and interval_km > 0 else None,
            "interval_months": int(interval_months) if interval_months and interval_months > 0 else None,
            "warn_days": max(0, int(_parse_number(plan["warn_days"]) or 0)),
            "warn_km": max(0.0, _parse_number(plan["warn_km"]) or 0.0),
            "notify": bool(plan["notify"]),
            "anchor_km": anchor_km,
            "anchor_date": anchor_date,
            "anchor_source": anchor_source,
            "configured": configured,
            "defaults": defaults,
            "history_categories": categories,
            "history_anchor": (
                {
                    "km": history["km"],
                    "date": history["date"].isoformat() if history["date"] else None,
                    "category": history["category"],
                }
                if history else None
            ),
        }


class ServiceForecaster:
    """Projects when the next distance or time based service threshold is reached."""

    @staticmethod
    def next_due_km(plan: Dict[str, Any], odometer_km: float) -> Optional[float]:
        interval = plan["interval_km"]
        if not interval:
            return None
        if plan["anchor_km"] is not None:
            return plan["anchor_km"] + interval
        # No known last service: thresholds sit on multiples of the interval (15k, 30k, ...).
        return (math.floor(odometer_km / interval) + 1) * interval

    @staticmethod
    def project_date(remaining_km: float, km_per_day: Optional[float], today: datetime.date) -> Optional[datetime.date]:
        if remaining_km <= 0:
            return today
        if not km_per_day or km_per_day <= 0:
            return None
        return today + datetime.timedelta(days=math.ceil(remaining_km / km_per_day))

    @staticmethod
    def projections(
        remaining_km: float, driving: Dict[str, Any], today: datetime.date
    ) -> Dict[str, Any]:
        """Projected dates per method; 'expected' prefers the seasonal model over the flat primary pace."""
        windows = driving["windows"]
        flat_dates = {
            str(w): ServiceForecaster.project_date(remaining_km, windows.get(str(w)), today) for w in PACE_WINDOWS_DAYS
        }
        seasonal = driving.get("seasonal")
        seasonal_date = (
            SeasonalProfile.project_date(remaining_km, windows.get("365"), seasonal["factors"], today)
            if seasonal else None
        )
        primary = PaceCalculator.primary(windows)
        if seasonal_date:
            expected, method = seasonal_date, "seasonal"
        elif primary:
            expected, method = flat_dates[str(primary["window_days"])], "flat"
        else:
            expected, method = None, None
        all_dates = [d for d in (*flat_dates.values(), seasonal_date) if d]
        return {
            "expected": expected,
            "method": method,
            "earliest": min(all_dates) if all_dates else None,
            "latest": max(all_dates) if all_dates else None,
            "by_window": {key: d.isoformat() if d else None for key, d in flat_dates.items()},
            "seasonal": seasonal_date.isoformat() if seasonal_date else None,
        }

    def forecast(
        self,
        plan: Dict[str, Any],
        odometer_km: Optional[float],
        driving: Dict[str, Any],
        today: datetime.date,
    ) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "status": "unknown",
            "odometer_km": odometer_km,
            "interval_km": plan["interval_km"],
            "interval_months": plan["interval_months"],
            "warn_days": plan["warn_days"],
            "warn_km": plan["warn_km"],
            "notify": plan["notify"],
            "anchor_km": plan["anchor_km"],
            "anchor_date": plan["anchor_date"].isoformat() if plan["anchor_date"] else None,
            "anchor_source": plan["anchor_source"],
            "next_due_km": None,
            "remaining_km": None,
            "pace": PaceCalculator.primary(driving["windows"]),
            "projection_method": None,
            "projected_date": None,
            "projected_earliest": None,
            "projected_latest": None,
            "projected_by_window": {},
            "projected_seasonal": None,
            "time_due_date": None,
            "due_date": None,
            "due_reason": None,
            "days_until_due": None,
            "configured": plan["configured"],
            "defaults": plan["defaults"],
            "history_categories": plan["history_categories"],
            "history_anchor": plan["history_anchor"],
        }

        time_due = (
            add_months(plan["anchor_date"], plan["interval_months"])
            if plan["anchor_date"] and plan["interval_months"]
            else None
        )
        result["time_due_date"] = time_due.isoformat() if time_due else None

        remaining = None
        expected_km_date = None
        earliest_km_date = None
        due_km = self.next_due_km(plan, odometer_km) if odometer_km is not None else None
        if due_km is not None:
            remaining = due_km - odometer_km
            proj = self.projections(remaining, driving, today)
            expected_km_date, earliest_km_date = proj["expected"], proj["earliest"]
            result.update({
                "next_due_km": round(due_km, 1),
                "remaining_km": round(remaining, 1),
                "projection_method": proj["method"],
                "projected_date": expected_km_date.isoformat() if expected_km_date else None,
                "projected_earliest": earliest_km_date.isoformat() if earliest_km_date else None,
                "projected_latest": proj["latest"].isoformat() if proj["latest"] else None,
                "projected_by_window": proj["by_window"],
                "projected_seasonal": proj["seasonal"],
            })

        candidates = [(d, reason) for d, reason in ((expected_km_date, "distance"), (time_due, "time")) if d]
        if candidates:
            due_date, reason = min(candidates, key=lambda item: item[0])
            result["due_date"] = due_date.isoformat()
            result["due_reason"] = reason
            result["days_until_due"] = (due_date - today).days

        if remaining is None and time_due is None:
            return result

        # Warn on the earliest plausible date, so a busy month or a long trip cannot sneak past.
        warn_dates = [d for d in (earliest_km_date, time_due) if d]
        days_to_warn = min((d - today).days for d in warn_dates) if warn_dates else None
        if (remaining is not None and remaining <= 0) or (time_due is not None and time_due <= today):
            result["status"] = "overdue"
        elif (remaining is not None and remaining <= plan["warn_km"]) or (
            days_to_warn is not None and days_to_warn <= plan["warn_days"]
        ):
            result["status"] = "due_soon"
        else:
            result["status"] = "ok"
        return result


class MileageService:
    """Facade building the distance-over-time series and the service forecast for a vehicle."""

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr
        self.series = DailyDistanceSeries(config_mgr=config_mgr)
        self.resolver = ServicePlanResolver(config_mgr=config_mgr)
        self.forecaster = ServiceForecaster()

    @staticmethod
    def latest_odometer(db: Session, vin: str) -> Optional[Dict[str, Any]]:
        reading = (
            db.query(database.VehicleReading)
            .filter(database.VehicleReading.vin == vin, database.VehicleReading.odometer.is_not(None))
            .order_by(database.VehicleReading.timestamp.desc())
            .first()
        )
        if not reading:
            return None
        return {
            "km": float(reading.odometer),
            "timestamp": reading.timestamp.replace(tzinfo=datetime.timezone.utc).isoformat()
            if reading.timestamp else None,
        }

    @staticmethod
    def driving_pace(daily: List[Dict[str, Any]], today: datetime.date) -> Dict[str, Any]:
        return {
            "windows": PaceCalculator.compute(daily, today),
            "seasonal": SeasonalProfile.compute(daily, today),
        }

    def service_forecast(
        self, db: Session, vin: str, driving: Dict[str, Any], today: datetime.date
    ) -> Dict[str, Any]:
        odometer = self.latest_odometer(db, vin)
        plan = self.resolver.resolve(db, vin)
        forecast = self.forecaster.forecast(plan, odometer["km"] if odometer else None, driving, today)
        forecast["odometer_timestamp"] = odometer["timestamp"] if odometer else None
        return forecast

    def build(self, db: Session, vin: str) -> Dict[str, Any]:
        today = time_utils.get_local_today(self.config_mgr)
        daily = self.series.build(db, vin, today)
        driving = self.driving_pace(daily, today)
        return {
            "vin": vin,
            "today": today.isoformat(),
            "daily": daily,
            "pace_km_per_day": driving["windows"],
            "seasonal": driving["seasonal"],
            "service": self.service_forecast(db, vin, driving, today) if vin != "all" else None,
        }

    def forecast_for_vin(self, vin: str) -> Optional[Dict[str, Any]]:
        """Standalone forecast with its own DB session (used by MQTT publishing); None on failure."""
        db = database.SessionLocal()
        try:
            today = time_utils.get_local_today(self.config_mgr)
            driving = self.driving_pace(self.series.build(db, vin, today), today)
            return self.service_forecast(db, vin, driving, today)
        except Exception as err:
            _LOGGER.error(f"Failed to build service forecast for VIN {vin}: {err}", exc_info=True)
            return None
        finally:
            db.close()

    def all_forecasts(self, db: Session) -> List[Dict[str, Any]]:
        """Service forecasts for every VIN with a stored odometer reading."""
        today = time_utils.get_local_today(self.config_mgr)
        vins = [row[0] for row in db.query(database.VehicleReading.vin).distinct().all() if row[0]]
        forecasts = []
        for vin in sorted(vins):
            try:
                driving = self.driving_pace(self.series.build(db, vin, today), today)
                forecasts.append({"vin": vin, **self.service_forecast(db, vin, driving, today)})
            except Exception as err:
                _LOGGER.error(f"Failed to build service forecast for VIN {vin}: {err}", exc_info=True)
        return forecasts
