import datetime
import logging
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.orm import Query, Session, defer

from . import database, time_utils
from .battery_analytics import (
    BATTERY_TRIP_DEFAULTS,
    MIN_RANGE_SAMPLE_PCT,
    BatteryMatches,
    TripBatteryMatcher,
    is_pure_ev,
    summarize_usage,
)
from .config import config_manager

_LOGGER = logging.getLogger(__name__)


# C-struct-like metric specifications consolidating extraction and weighting rules
ANALYTICS_SCORE_FIELDS: Dict[str, str] = {
    "score_global": "score_global",
    "score_acceleration": "score_acceleration",
    "score_braking": "score_braking",
    "score_constant_speed": "score_constant_speed",
}

ANALYTICS_RATIO_SPECS: Dict[str, Dict[str, str]] = {
    "ev_ratio_pct": {"numerator": "ev_distance_km", "denominator": "distance_km"},
    "eco_ratio_pct": {"numerator": "hdc_eco_distance_km", "denominator": "distance_km"},
    "power_ratio_pct": {"numerator": "hdc_power_distance_km", "denominator": "distance_km"},
    "charge_ratio_pct": {"numerator": "hdc_charge_distance_km", "denominator": "distance_km"},
    "highway_ratio_pct": {"numerator": "length_highway_km", "denominator": "distance_km"},
    "overspeed_ratio_pct": {"numerator": "length_overspeed_km", "denominator": "distance_km"},
}


class BaseRecordAggregator:
    """Base class providing shared safe math and ratio helpers for trip analytics."""

    @staticmethod
    def safe_float(value: Any) -> Optional[float]:
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError) as err:
            _LOGGER.debug(f"Could not convert analytics value '{value}' to float: {err}")
            return None

    @classmethod
    def safe_percentage(
        cls, numerator: Optional[float], denominator: Optional[float]
    ) -> Optional[float]:
        num = cls.safe_float(numerator)
        den = cls.safe_float(denominator)
        if num is None or den is None or den <= 0:
            return None
        pct = (num / den) * 100.0
        return round(max(0.0, min(100.0, pct)), 2)

    @staticmethod
    def weighted_average(
        records: List[Dict[str, Any]], value_key: str, weight_key: str
    ) -> Optional[float]:
        weighted_sum = 0.0
        total_weight = 0.0
        fallback_sum = 0.0
        fallback_count = 0

        for rec in records:
            val = rec.get(value_key)
            if val is None:
                continue
            fallback_sum += val
            fallback_count += 1
            weight = rec.get(weight_key)
            if weight is not None and weight > 0:
                weighted_sum += val * weight
                total_weight += weight

        if total_weight > 0:
            return round(weighted_sum / total_weight, 2)
        if fallback_count > 0:
            return round(fallback_sum / fallback_count, 2)
        return None


class TripRecordExtractor(BaseRecordAggregator):
    """Extracts and normalizes per-trip analytical metrics from Trip ORM rows."""

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr

    def extract(self, trip: database.Trip) -> Optional[Dict[str, Any]]:
        if not trip.start_timestamp:
            return None

        local_dt = time_utils.convert_utc_to_local_aware(
            trip.start_timestamp, self.config_mgr
        )
        if not local_dt:
            return None

        distance_km = self.safe_float(trip.distance_km)
        consumption_l100 = self.safe_float(trip.fuel_consumption_l_100km)
        duration_sec = self.safe_float(trip.duration_seconds)
        ev_dist_km = self.safe_float(trip.ev_distance_km)
        ev_dur_sec = self.safe_float(trip.ev_duration_seconds)
        highway_dist_km = self.safe_float(trip.length_highway_km)
        overspeed_dist_km = self.safe_float(trip.length_overspeed_km)
        temp_c = self.safe_float(getattr(trip, "outside_temp_c", None))

        fuel_liters: Optional[float] = None
        if (
            distance_km is not None
            and consumption_l100 is not None
            and distance_km >= 0
            and consumption_l100 >= 0
        ):
            fuel_liters = round((distance_km * consumption_l100) / 100.0, 4)

        duration_min = round(duration_sec / 60.0, 2) if duration_sec is not None else None
        ev_duration_min = round(ev_dur_sec / 60.0, 2) if ev_dur_sec is not None else None

        avg_speed_kmh = self.safe_float(trip.average_speed_kmh)
        if (
            (avg_speed_kmh is None or avg_speed_kmh == 0)
            and distance_km
            and duration_sec
            and duration_sec > 0
        ):
            avg_speed_kmh = round(distance_km / (duration_sec / 3600.0), 2)
        elif avg_speed_kmh is not None:
            avg_speed_kmh = round(avg_speed_kmh, 2)

        record: Dict[str, Any] = {
            "id": trip.id,
            "vin": trip.vin,
            "start_timestamp": local_dt.isoformat(),
            "date": local_dt.date().isoformat(),
            "hour": local_dt.hour,
            "hour_of_day": round(local_dt.hour + (local_dt.minute / 60.0), 2),
            "weekday": local_dt.weekday(),
            "month": local_dt.month,
            "night_trip": bool(trip.night_trip) if trip.night_trip is not None else None,
            "countries": trip.countries if isinstance(trip.countries, list) else [],
            "distance_km": round(distance_km, 3) if distance_km is not None else None,
            "fuel_liters": fuel_liters,
            "fuel_consumption_l_100km": (
                round(consumption_l100, 2) if consumption_l100 is not None else None
            ),
            "duration_min": duration_min,
            "average_speed_kmh": avg_speed_kmh,
            "max_speed_kmh": self.safe_float(trip.max_speed_kmh),
            "ev_distance_km": round(ev_dist_km, 3) if ev_dist_km is not None else None,
            "ev_duration_min": ev_duration_min,
            "ev_time_ratio_pct": self.safe_percentage(ev_dur_sec, duration_sec),
            "highway_distance_km": (
                round(highway_dist_km, 3) if highway_dist_km is not None else None
            ),
            "overspeed_distance_km": (
                round(overspeed_dist_km, 3) if overspeed_dist_km is not None else None
            ),
            "outside_temp_c": round(temp_c, 1) if temp_c is not None else None,
            **BATTERY_TRIP_DEFAULTS,
        }

        for ratio_key, spec in ANALYTICS_RATIO_SPECS.items():
            num_val = getattr(trip, spec["numerator"], None)
            den_val = getattr(trip, spec["denominator"], None)
            record[ratio_key] = self.safe_percentage(num_val, den_val)

        for out_key, attr_name in ANALYTICS_SCORE_FIELDS.items():
            raw_score = getattr(trip, attr_name, None)
            record[out_key] = self.safe_float(raw_score)

        return record


class DailyRecordAggregator(BaseRecordAggregator):
    """Aggregates normalized trip records into chronological daily buckets."""

    MAX_CALENDAR_FILL_DAYS = 1500

    # Zero-trip idle day template (C-struct-like defaults); totals are 0, rates are undefined.
    IDLE_DAY_DEFAULTS: Dict[str, Any] = {
        "trip_count": 0,
        "distance_km": 0.0,
        "fuel_liters": 0.0,
        "fuel_consumption_l_100km": None,
        "duration_min": 0.0,
        "average_speed_kmh": None,
        "max_speed_kmh": None,
        "ev_distance_km": 0.0,
        "ev_duration_min": 0.0,
        "ev_time_ratio_pct": None,
        "highway_distance_km": 0.0,
        "overspeed_distance_km": 0.0,
        "outside_temp_c": None,
        "battery_used_pct": None,
        "battery_kwh": None,
        "battery_consumption_pct_100km": None,
        "battery_consumption_kwh_100km": None,
        "battery_matched_distance_km": 0.0,
        "battery_kwh_distance_km": 0.0,
        **{ratio_key: None for ratio_key in ANALYTICS_RATIO_SPECS},
        **{score_key: None for score_key in ANALYTICS_SCORE_FIELDS},
    }

    @staticmethod
    def _parse_bound(value: Optional[str]) -> Optional[datetime.date]:
        if not value:
            return None
        try:
            return datetime.date.fromisoformat(str(value)[:10])
        except ValueError as err:
            raise ValueError(f"Invalid date bound '{value}'. Use YYYY-MM-DD.") from err

    def _resolve_day_keys(
        self,
        active_days: List[str],
        start_date: Optional[str],
        end_date: Optional[str],
    ) -> List[str]:
        """Returns the calendar day keys to emit: explicit bounds win over first/last active trip."""
        first_day = self._parse_bound(start_date) or datetime.date.fromisoformat(active_days[0])
        last_day = self._parse_bound(end_date) or datetime.date.fromisoformat(active_days[-1])
        if first_day > last_day:
            first_day, last_day = last_day, first_day

        span_days = (last_day - first_day).days + 1
        if span_days > self.MAX_CALENDAR_FILL_DAYS:
            _LOGGER.debug(
                f"Daily range of {span_days} days exceeds {self.MAX_CALENDAR_FILL_DAYS}; "
                "emitting active days only."
            )
            first_iso, last_iso = first_day.isoformat(), last_day.isoformat()
            return [d for d in active_days if first_iso <= d <= last_iso]
        return [
            (first_day + datetime.timedelta(days=offset)).isoformat()
            for offset in range(span_days)
        ]

    def aggregate(
        self,
        trips: List[Dict[str, Any]],
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        battery_intervals: Sequence[Dict[str, Any]] = (),
    ) -> List[Dict[str, Any]]:
        """Daily records; battery_intervals add the battery use of trips that share one pair of readings."""
        if not trips:
            return []

        battery_by_day: Dict[str, List[Dict[str, Any]]] = {}
        for usage in (*trips, *battery_intervals):
            if usage.get("battery_used_pct") is not None:
                battery_by_day.setdefault(usage["date"], []).append(usage)
        # An idle day used 0 % only if the car reports its battery at all; otherwise the value stays unknown.
        idle_battery = {
            key: 0.0
            for key in ("battery_used_pct", "battery_kwh")
            if any(u.get(key) is not None for usages in battery_by_day.values() for u in usages)
        }

        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for trip in trips:
            grouped.setdefault(trip["date"], []).append(trip)

        day_keys = self._resolve_day_keys(sorted(grouped.keys()), start_date, end_date)

        daily_records: List[Dict[str, Any]] = []
        for day_str in day_keys:
            day_trips = grouped.get(day_str, [])
            day_dt = datetime.date.fromisoformat(day_str)
            if not day_trips:
                daily_records.append(
                    {
                        "date": day_str,
                        "weekday": day_dt.weekday(),
                        "month": day_dt.month,
                        **self.IDLE_DAY_DEFAULTS,
                        **idle_battery,
                    }
                )
                continue

            total_dist = sum(t["distance_km"] or 0.0 for t in day_trips)
            has_fuel = any(t["fuel_liters"] is not None for t in day_trips)
            total_fuel = sum(t["fuel_liters"] or 0.0 for t in day_trips)
            total_dur_min = sum(t["duration_min"] or 0.0 for t in day_trips)
            total_ev_dist = sum(t["ev_distance_km"] or 0.0 for t in day_trips)
            total_ev_dur_min = sum(t["ev_duration_min"] or 0.0 for t in day_trips)
            total_hw_dist = sum(t["highway_distance_km"] or 0.0 for t in day_trips)
            total_os_dist = sum(t["overspeed_distance_km"] or 0.0 for t in day_trips)

            max_speeds = [
                t["max_speed_kmh"] for t in day_trips if t["max_speed_kmh"] is not None
            ]

            consumption = (
                round((total_fuel / total_dist) * 100.0, 2)
                if has_fuel and total_dist > 0
                else None
            )
            avg_speed = (
                round(total_dist / (total_dur_min / 60.0), 2)
                if total_dur_min > 0 and total_dist > 0
                else self.weighted_average(day_trips, "average_speed_kmh", "duration_min")
            )

            day_record: Dict[str, Any] = {
                "date": day_str,
                "weekday": day_dt.weekday(),
                "month": day_dt.month,
                "trip_count": len(day_trips),
                "distance_km": round(total_dist, 3),
                "fuel_liters": round(total_fuel, 4) if has_fuel else None,
                "fuel_consumption_l_100km": consumption,
                "duration_min": round(total_dur_min, 2),
                "average_speed_kmh": avg_speed,
                "max_speed_kmh": round(max(max_speeds), 2) if max_speeds else None,
                "ev_distance_km": round(total_ev_dist, 3),
                "ev_duration_min": round(total_ev_dur_min, 2),
                "ev_time_ratio_pct": self.weighted_average(
                    day_trips, "ev_time_ratio_pct", "duration_min"
                ),
                "highway_distance_km": round(total_hw_dist, 3),
                "overspeed_distance_km": round(total_os_dist, 3),
                "outside_temp_c": self.weighted_average(day_trips, "outside_temp_c", "duration_min"),
            }
            day_record.update(summarize_usage(battery_by_day.get(day_str, [])))

            for ratio_key in ANALYTICS_RATIO_SPECS:
                day_record[ratio_key] = self.weighted_average(
                    day_trips, ratio_key, "distance_km"
                )

            for score_key in ANALYTICS_SCORE_FIELDS:
                day_record[score_key] = self.weighted_average(
                    day_trips, score_key, "distance_km"
                )

            daily_records.append(day_record)

        return daily_records


class OverallSummaryAggregator(BaseRecordAggregator):
    """Computes top-level KPI summary metrics across a filtered list of trips."""

    @staticmethod
    def _summarize_powertrain(
        trips: Sequence[Dict[str, Any]], battery_intervals: Sequence[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Which energy the trips used, how much battery, and the electric range it implies."""
        pure_ev = [t for t in trips if is_pure_ev(t.get("fuel_consumption_l_100km"))]
        usage = summarize_usage((*trips, *battery_intervals))
        ev_usage = summarize_usage((*pure_ev, *(i for i in battery_intervals if i["pure_ev"])))
        ev_used_pct = ev_usage["battery_used_pct"] or 0.0
        return {
            "has_fuel_data": any((t.get("fuel_liters") or 0) > 0 for t in trips),
            "has_battery_data": usage["battery_used_pct"] is not None,
            "has_kwh_data": usage["battery_kwh"] is not None,
            "pure_ev_trip_count": len(pure_ev),
            "total_battery_used_pct": usage["battery_used_pct"],
            "total_battery_kwh": usage["battery_kwh"],
            "weighted_battery_consumption_pct_100km": usage["battery_consumption_pct_100km"],
            "weighted_battery_consumption_kwh_100km": usage["battery_consumption_kwh_100km"],
            "implied_full_ev_range_km": (
                round(ev_usage["battery_matched_distance_km"] / ev_used_pct * 100.0, 1)
                if ev_used_pct >= MIN_RANGE_SAMPLE_PCT
                else None
            ),
        }

    def summarize(
        self, trips: List[Dict[str, Any]], battery_intervals: Sequence[Dict[str, Any]] = ()
    ) -> Dict[str, Any]:
        if not trips:
            return {
                "trip_count": 0,
                "active_days": 0,
                "total_distance_km": 0.0,
                "total_fuel_liters": 0.0,
                "total_duration_min": 0.0,
                "weighted_consumption_l_100km": None,
                "weighted_ev_ratio_pct": None,
                "weighted_highway_ratio_pct": None,
                "weighted_average_speed_kmh": None,
                "weighted_score_global": None,
                "weighted_outside_temp_c": None,
                **self._summarize_powertrain((), ()),
            }

        total_dist = sum(t["distance_km"] or 0.0 for t in trips)
        has_fuel = any(t["fuel_liters"] is not None for t in trips)
        total_fuel = sum(t["fuel_liters"] or 0.0 for t in trips)
        total_dur_min = sum(t["duration_min"] or 0.0 for t in trips)
        active_days = len({t["date"] for t in trips})

        weighted_cons = (
            round((total_fuel / total_dist) * 100.0, 2)
            if has_fuel and total_dist > 0
            else None
        )
        weighted_speed = (
            round(total_dist / (total_dur_min / 60.0), 2)
            if total_dur_min > 0 and total_dist > 0
            else self.weighted_average(trips, "average_speed_kmh", "duration_min")
        )

        return {
            "trip_count": len(trips),
            "active_days": active_days,
            "total_distance_km": round(total_dist, 2),
            "total_fuel_liters": round(total_fuel, 2) if has_fuel else 0.0,
            "total_duration_min": round(total_dur_min, 1),
            "weighted_consumption_l_100km": weighted_cons,
            "weighted_ev_ratio_pct": self.weighted_average(
                trips, "ev_ratio_pct", "distance_km"
            ),
            "weighted_highway_ratio_pct": self.weighted_average(
                trips, "highway_ratio_pct", "distance_km"
            ),
            "weighted_average_speed_kmh": weighted_speed,
            "weighted_score_global": self.weighted_average(
                trips, "score_global", "distance_km"
            ),
            "weighted_outside_temp_c": self.weighted_average(
                trips, "outside_temp_c", "duration_min"
            ),
            **self._summarize_powertrain(trips, battery_intervals),
        }


class AnalyticsService:
    """Facade coordinating filtered database queries and analytical aggregations."""

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr
        self.trip_extractor = TripRecordExtractor(config_mgr=config_mgr)
        self.daily_aggregator = DailyRecordAggregator()
        self.summary_aggregator = OverallSummaryAggregator()
        self.battery_matcher = TripBatteryMatcher(config_mgr)

    def build_filtered_query(
        self,
        db: Session,
        vin: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        countries: Optional[str] = None,
        min_distance_km: Optional[float] = None,
        max_distance_km: Optional[float] = None,
        time_of_day: str = "all",
        drive_mode: str = "all",
    ) -> Query:
        """Builds the Trip query for the statistics page filters; raises ValueError for invalid ones."""
        if time_of_day not in ("all", "day", "night"):
            raise ValueError("Invalid time_of_day parameter. Use 'all', 'day', or 'night'.")
        if (
            min_distance_km is not None
            and max_distance_km is not None
            and min_distance_km > max_distance_km
        ):
            raise ValueError("min_distance_km cannot be greater than max_distance_km.")

        query = db.query(database.Trip).options(
            defer(database.Trip.route),
            defer(database.Trip.behaviours),
            defer(database.Trip.start_address),
            defer(database.Trip.end_address),
        )
        query = database.db_manager.apply_trip_filters(
            query=query,
            vin=vin,
            start_date=start_date,
            end_date=end_date,
            countries=countries,
            config_mgr=self.config_mgr,
            drive_mode=drive_mode,
        )

        if min_distance_km is not None and min_distance_km > 0:
            query = query.filter(database.Trip.distance_km >= min_distance_km)
        if max_distance_km is not None:
            query = query.filter(database.Trip.distance_km <= max_distance_km)
        if time_of_day == "night":
            query = query.filter(database.Trip.night_trip.is_(True))
        elif time_of_day == "day":
            query = query.filter(
                (database.Trip.night_trip.is_(False)) | (database.Trip.night_trip.is_(None))
            )
        return query

    def extract_records(
        self, query: Query, battery: Optional[BatteryMatches] = None
    ) -> List[Dict[str, Any]]:
        """Runs a Trip query and returns its normalized records in chronological order.

        Given battery matches fill the battery fields of the records.
        """
        return self._to_records(query.order_by(database.Trip.start_timestamp.asc()).all(), battery)

    def _to_records(
        self, trips: List[database.Trip], battery: Optional[BatteryMatches]
    ) -> List[Dict[str, Any]]:
        records: List[Dict[str, Any]] = []
        for orm_trip in trips:
            try:
                rec = self.trip_extractor.extract(orm_trip)
                if rec is not None:
                    if battery:
                        rec.update(battery.fields(orm_trip.id))
                    records.append(rec)
            except Exception as err:
                _LOGGER.error(
                    f"Failed to extract analytics record for trip ID {orm_trip.id}: {err}",
                    exc_info=True,
                )
        return records

    def build_dataset(
        self,
        db: Session,
        vin: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        **filters: Any,
    ) -> Dict[str, Any]:
        """Returns per-trip and daily records plus the summary; filters as in build_filtered_query."""
        if start_date and not end_date:
            end_date = time_utils.get_local_today(self.config_mgr).isoformat()

        query = self.build_filtered_query(db, vin, start_date=start_date, end_date=end_date, **filters)
        orm_trips = query.order_by(database.Trip.start_timestamp.asc()).all()
        battery = self.battery_matcher.match(db, orm_trips)
        extracted_trips = self._to_records(orm_trips, battery)

        daily_records = self.daily_aggregator.aggregate(
            extracted_trips,
            start_date=start_date,
            end_date=end_date,
            battery_intervals=battery.intervals,
        )
        summary = self.summary_aggregator.summarize(extracted_trips, battery.intervals)

        return {
            "vin": vin,
            "trip_count": len(extracted_trips),
            "summary": summary,
            "trips": extracted_trips,
            "daily": daily_records,
        }
