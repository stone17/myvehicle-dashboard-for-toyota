import datetime
import json
import logging
from typing import Generator, List, Optional, Tuple

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    String,
    create_engine,
    event,
    func,
    inspect,
    or_,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, declarative_base, defer, sessionmaker
from sqlalchemy.types import TEXT, TypeDecorator

from . import config, time_utils
from .config import config_manager

DB_FILE = config.DATA_DIR / config_manager.settings.get("database_filename", "mytoyota.db")
DATABASE_URL = f"sqlite:///{DB_FILE.resolve()}"


def create_sqlite_engine(url: str) -> Engine:
    """Engine whose connections refuse unsafe functions in the schema, as the file may be an imported one."""
    sqlite_engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(sqlite_engine, "connect")
    def distrust_schema(connection, _record) -> None:
        connection.execute("PRAGMA trusted_schema=OFF")

    return sqlite_engine


engine = create_sqlite_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()
_LOGGER = logging.getLogger(__name__)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a managed SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class SafeJSON(TypeDecorator):
    """Custom JSON type for SQLite treating empty strings as NULL to avoid JSONDecodeError."""

    impl = TEXT
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is None or value == "":
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError as e:
            _LOGGER.warning(f"Could not decode invalid JSON value from DB ({e}): {value}")
            return None

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return json.dumps(value)


class VehicleReading(Base):
    __tablename__ = "readings"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=time_utils.get_naive_utc_now)
    vin = Column(String, index=True)
    odometer = Column(Float)
    fuel_level = Column(Float)
    total_range = Column(Float)
    daily_distance = Column(Float)
    daily_fuel_consumed = Column(Float)
    battery_level = Column(Float, nullable=True)
    battery_range = Column(Float, nullable=True)
    charging_status = Column(String, nullable=True)

    def battery_changed(self, dashboard: dict) -> bool:
        """True if the battery level or charging status differs; values the car did not report do not count."""
        return any(
            dashboard.get(key) is not None and dashboard[key] != getattr(self, key)
            for key in ("battery_level", "charging_status")
        )


class Trip(Base):
    __tablename__ = "trips"

    id = Column(Integer, primary_key=True, index=True)
    vin = Column(String, index=True)
    start_timestamp = Column(DateTime, index=True)
    end_timestamp = Column(DateTime)
    start_address = Column(String, nullable=True)
    start_lat = Column(Float, nullable=True)
    start_lon = Column(Float, nullable=True)
    end_address = Column(String, nullable=True)
    end_lat = Column(Float, nullable=True)
    end_lon = Column(Float, nullable=True)
    distance_km = Column(Float, nullable=True)
    fuel_consumption_l_100km = Column(Float, nullable=True)
    duration_seconds = Column(Integer, nullable=True)
    average_speed_kmh = Column(Float, nullable=True)
    max_speed_kmh = Column(Float, nullable=True)
    ev_distance_km = Column(Float, nullable=True)
    ev_duration_seconds = Column(Integer, nullable=True)
    score_acceleration = Column(Integer, nullable=True)
    score_braking = Column(Integer, nullable=True)
    score_global = Column(Integer, nullable=True)
    api_id = Column(String, index=True, nullable=True)

    countries = Column(SafeJSON, nullable=True)
    night_trip = Column(Boolean, nullable=True)
    length_overspeed_km = Column(Float, nullable=True)
    duration_overspeed_seconds = Column(Integer, nullable=True)
    length_highway_km = Column(Float, nullable=True)
    duration_highway_seconds = Column(Integer, nullable=True)
    score_advice = Column(Integer, nullable=True)
    score_constant_speed = Column(Integer, nullable=True)
    hdc_charge_duration_seconds = Column(Integer, nullable=True)
    hdc_charge_distance_km = Column(Float, nullable=True)
    hdc_eco_duration_seconds = Column(Integer, nullable=True)
    hdc_eco_distance_km = Column(Float, nullable=True)
    hdc_power_duration_seconds = Column(Integer, nullable=True)
    hdc_power_distance_km = Column(Float, nullable=True)

    distance_mi = Column(Float, nullable=True)
    mpg = Column(Float, nullable=True)
    mpg_uk = Column(Float, nullable=True)
    average_speed_mph = Column(Float, nullable=True)
    ev_distance_mi = Column(Float, nullable=True)
    route = Column(SafeJSON, nullable=True)
    behaviours = Column(SafeJSON, nullable=True)
    outside_temp_c = Column(Float, nullable=True)

    GEOCODING_PLACEHOLDER = "Geocoding..."

    @classmethod
    def pending_geocode_clause(cls):
        """SQL clause matching trips whose start or end address still awaits reverse geocoding."""
        return (cls.start_address == cls.GEOCODING_PLACEHOLDER) | (
            cls.end_address == cls.GEOCODING_PLACEHOLDER
        )

    @classmethod
    def pending_weather_clause(cls):
        """SQL clause matching trips that can be, but have not yet been, enriched with weather."""
        return (
            cls.outside_temp_c.is_(None)
            & cls.start_lat.is_not(None)
            & cls.start_lon.is_not(None)
            & cls.start_timestamp.is_not(None)
        )


class ServiceHistory(Base):
    __tablename__ = "service_history"

    id = Column(String, primary_key=True, index=True)
    vin = Column(String, index=True)
    service_date = Column(DateTime)
    mileage = Column(Float)
    unit = Column(String)
    service_provider = Column(String, nullable=True)
    service_category = Column(String, nullable=True)
    notes = Column(String, nullable=True)
    customer_created_record = Column(Boolean)
    ro_number = Column(String, nullable=True)
    operations_performed = Column(SafeJSON, nullable=True)


def _add_missing_columns(db_engine, model) -> None:
    """Adds any columns defined on the ORM model that are missing in SQLite."""
    table = model.__table__
    inspector = inspect(db_engine)
    try:
        db_columns = {c["name"] for c in inspector.get_columns(table.name)}
    except Exception as e:
        _LOGGER.debug(f"Could not inspect '{table.name}' table (may not exist yet): {e}")
        return

    model_columns = {c.name for c in table.columns}
    missing_columns = model_columns - db_columns

    if missing_columns:
        _LOGGER.info(f"Found missing database columns: {', '.join(missing_columns)}. Updating schema.")
        with db_engine.connect() as connection:
            for col_name in missing_columns:
                try:
                    model_column = table.columns[col_name]
                    col_type = model_column.type.compile(db_engine.dialect)
                    _LOGGER.info(f"Adding missing column '{col_name}' ({col_type}) to '{table.name}' table.")
                    with connection.begin():
                        connection.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {col_name} {col_type}"))

                    if getattr(model_column, "index", False):
                        with connection.begin():
                            connection.execute(
                                text(f"CREATE INDEX IF NOT EXISTS ix_{table.name}_{col_name} ON {table.name} ({col_name})")
                            )
                except Exception as e:
                    _LOGGER.error(f"Failed to add column '{col_name}': {e}")
            connection.commit()


class DatabaseManager:
    """Repository manager for database initialization, queries, and mutations."""

    @staticmethod
    def init_db() -> None:
        """Initializes database directory, tables, and additive schema migrations."""
        config.DATA_DIR.mkdir(exist_ok=True)
        Base.metadata.create_all(bind=engine)
        for model in (Trip, VehicleReading):
            _add_missing_columns(engine, model)

    @staticmethod
    def get_latest_reading(vin: str) -> Optional[VehicleReading]:
        db = SessionLocal()
        try:
            return (
                db.query(VehicleReading)
                .filter(VehicleReading.vin == vin)
                .order_by(VehicleReading.timestamp.desc())
                .first()
            )
        finally:
            db.close()

    @staticmethod
    def add_reading(vehicle_data: dict) -> None:
        db = SessionLocal()
        try:
            daily_stats = vehicle_data.get("statistics", {}).get("daily") or {}
            dashboard = vehicle_data.get("dashboard", {})
            reading = VehicleReading(
                vin=vehicle_data.get("vin"),
                odometer=dashboard.get("odometer"),
                fuel_level=dashboard.get("fuel_level"),
                total_range=dashboard.get("total_range"),
                battery_level=dashboard.get("battery_level"),
                battery_range=dashboard.get("battery_range"),
                charging_status=dashboard.get("charging_status"),
                daily_distance=daily_stats.get("distance"),
                daily_fuel_consumed=daily_stats.get("fuel_consumed"),
            )
            if reading.vin and reading.odometer is not None:
                db.add(reading)
                db.commit()
                db.refresh(reading)
        finally:
            db.close()

    @staticmethod
    def get_latest_trip_timestamp(vin: str) -> Optional[datetime.datetime]:
        db = SessionLocal()
        try:
            latest_trip = (
                db.query(Trip)
                .filter(Trip.vin == vin)
                .order_by(Trip.start_timestamp.desc())
                .first()
            )
            return latest_trip.start_timestamp if latest_trip else None
        finally:
            db.close()

    @staticmethod
    def insert_trips(trips: list) -> None:
        """Inserts or merges a list of trip dicts or objects preserving all Trip model columns."""
        trip_columns = {c.name for c in Trip.__table__.columns}
        db = SessionLocal()
        try:
            for trip_data in trips:
                if isinstance(trip_data, dict):
                    col_values = {k: v for k, v in trip_data.items() if k in trip_columns}
                else:
                    col_values = {
                        col: getattr(trip_data, col)
                        for col in trip_columns
                        if hasattr(trip_data, col)
                    }

                if "start_timestamp" in col_values and col_values["start_timestamp"] is not None:
                    col_values["start_timestamp"] = time_utils.convert_to_naive_utc(
                        col_values["start_timestamp"]
                    )
                if "end_timestamp" in col_values and col_values["end_timestamp"] is not None:
                    col_values["end_timestamp"] = time_utils.convert_to_naive_utc(
                        col_values["end_timestamp"]
                    )

                db.merge(Trip(**col_values))
            db.commit()
            _LOGGER.info(f"Successfully inserted/updated {len(trips)} trips.")
        except Exception as e:
            db.rollback()
            _LOGGER.error(f"Error during bulk trip insert: {e}", exc_info=True)
        finally:
            db.close()

    @staticmethod
    def get_all_trips() -> list:
        """Fetches all trips from the database."""
        db = SessionLocal()
        try:
            return [
                {c.name: getattr(t, c.name) for c in Trip.__table__.columns}
                for t in db.query(Trip).all()
            ]
        finally:
            db.close()

    @staticmethod
    def insert_service_history(vin: str, service_histories: list) -> None:
        """Inserts or updates service history records for a given VIN."""
        db = SessionLocal()
        try:
            for item in service_histories:
                service_id = item.get("service_history_id") or item.get("id")
                if not service_id:
                    continue
                service_date_raw = item.get("service_date")
                service_dt = time_utils.parse_iso_to_naive_utc(str(service_date_raw)) if service_date_raw else None
                record = ServiceHistory(
                    id=str(service_id),
                    vin=vin,
                    service_date=service_dt,
                    mileage=item.get("mileage"),
                    unit=item.get("unit"),
                    service_provider=item.get("service_provider"),
                    service_category=item.get("service_category"),
                    notes=item.get("notes"),
                    customer_created_record=item.get("customer_created_record"),
                    ro_number=item.get("ro_number"),
                    operations_performed=item.get("operations_performed"),
                )
                db.merge(record)
            db.commit()
            _LOGGER.info(
                f"Successfully inserted/updated {len(service_histories)} service history records for VIN {vin}."
            )
        except Exception as e:
            db.rollback()
            _LOGGER.error(f"Error during service history insert for VIN {vin}: {e}", exc_info=True)
        finally:
            db.close()

    @staticmethod
    def get_vins(db: Session) -> List[str]:
        """VINs of all vehicles with any stored data, sorted."""
        models = (Trip, VehicleReading, ServiceHistory)
        return sorted({vin for model in models for (vin,) in db.query(model.vin).distinct() if vin})

    @staticmethod
    def get_service_history(db: Session, vin: str) -> List[dict]:
        """Retrieves persisted service history records from SQLite for a VIN."""
        records = (
            db.query(ServiceHistory)
            .filter(ServiceHistory.vin == vin)
            .order_by(ServiceHistory.service_date.desc())
            .all()
        )
        return [
            {
                "service_history_id": r.id,
                "service_date": r.service_date.date().isoformat() if r.service_date else None,
                "mileage": r.mileage,
                "unit": r.unit,
                "service_provider": r.service_provider,
                "service_category": r.service_category,
                "notes": r.notes,
                "customer_created_record": r.customer_created_record,
                "ro_number": r.ro_number,
                "operations_performed": r.operations_performed,
            }
            for r in records
        ]

    @staticmethod
    def calculate_overall_trip_stats(db: Session, vin: str, include_countries: bool = False) -> dict:
        """Calculates aggregated all-time trip statistics for a VIN."""
        stats = (
            db.query(
                func.sum(Trip.distance_km).label("total_distance"),
                func.sum(Trip.ev_distance_km).label("total_ev_distance"),
                func.sum(Trip.fuel_consumption_l_100km * Trip.distance_km / 100).label("total_fuel"),
                func.sum(Trip.duration_seconds).label("total_duration_seconds"),
                func.max(Trip.max_speed_kmh).label("overall_max_speed"),
                func.sum(Trip.length_highway_km).label("total_highway_distance"),
                func.avg(Trip.score_global).label("score_global"),
            )
            .filter(Trip.vin == vin)
            .first()
        )

        sorted_countries = []
        if include_countries:
            countries_results = (
                db.query(Trip.countries)
                .filter(Trip.vin == vin, Trip.countries.is_not(None), Trip.countries != "")
                .all()
            )
            all_countries = set()
            for res in countries_results:
                if res[0]:
                    all_countries.update(res[0])
            sorted_countries = sorted(all_countries)

        if not stats or stats.total_distance is None:
            if include_countries:
                return {}
            return {
                "total_distance_km": 0.0,
                "total_ev_distance_km": 0,
                "total_fuel_l": 0.0,
                "total_duration_seconds": 0,
                "ev_ratio_percent": 0.0,
                "fuel_consumption_l_100km": 0.0,
                "total_highway_distance_km": 0,
                "score_global": None,
            }

        total_distance = stats.total_distance
        total_ev_distance = stats.total_ev_distance or 0.0
        total_fuel = stats.total_fuel or 0.0
        total_duration_seconds = stats.total_duration_seconds or 0
        total_highway_distance = stats.total_highway_distance or 0.0

        result = {
            "total_distance_km": round(total_distance, 2),
            "total_ev_distance_km": round(total_ev_distance),
            "total_fuel_l": round(total_fuel, 2),
            "total_duration_seconds": total_duration_seconds,
            "total_highway_distance_km": round(total_highway_distance),
            "ev_ratio_percent": round((total_ev_distance / total_distance) * 100, 1)
            if total_distance > 0
            else 0.0,
            "highway_ratio_percent": round((total_highway_distance / total_distance) * 100, 1)
            if total_distance > 0
            else 0,
            "fuel_consumption_l_100km": round((total_fuel / total_distance) * 100, 2)
            if (total_distance > 0 and total_fuel > 0)
            else 0.0,
            "score_global": round(stats.score_global) if stats.score_global is not None else None,
        }
        if stats.overall_max_speed is not None:
            result["overall_max_speed_kmh"] = round(stats.overall_max_speed)
        if include_countries:
            result["countries"] = ", ".join(sorted_countries) if sorted_countries else "N/A"
        return result

    @staticmethod
    def get_period_start_date(
        db: Session, vin: str, period: str, config_mgr=config_manager
    ) -> Optional[datetime.datetime]:
        """Determines the clamped start_timestamp boundary for a VIN and period."""
        days: Optional[int] = None
        if period.isdigit():
            days = int(period)
        elif period != "all":
            raise ValueError(f"Invalid period specified: {period}")

        if vin == "all":
            earliest_trip_ts = db.query(func.min(Trip.start_timestamp)).scalar()
        else:
            earliest_trip_ts = (
                db.query(func.min(Trip.start_timestamp)).filter(Trip.vin == vin).scalar()
            )

        if not earliest_trip_ts:
            return None

        if days is not None:
            requested_start_date = time_utils.get_naive_utc_now(config_mgr) - datetime.timedelta(
                days=days
            )
            return max(earliest_trip_ts, requested_start_date)
        return earliest_trip_ts

    @staticmethod
    def local_day_bounds(
        start_date: Optional[str], end_date: Optional[str], config_mgr=config_manager
    ) -> Tuple[Optional[datetime.datetime], Optional[datetime.datetime]]:
        """First and last second of a range of local days as naive UTC; None for an open end."""
        bounds = []
        for name, value, clock in (
            ("start_date", start_date, datetime.time(0, 0)),
            ("end_date", end_date, datetime.time(23, 59, 59)),
        ):
            if not value:
                bounds.append(None)
                continue
            try:
                local = datetime.datetime.combine(datetime.date.fromisoformat(value[:10]), clock)
            except ValueError as e:
                raise ValueError(f"Invalid {name} format. Use YYYY-MM-DD.") from e
            bounds.append(time_utils.convert_to_naive_utc(time_utils.convert_from_local_naive(local, config_mgr)))
        return bounds[0], bounds[1]

    @staticmethod
    def apply_trip_filters(
        query,
        vin: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        countries: Optional[str] = None,
        config_mgr=config_manager,
        drive_mode: str = "all",
    ):
        """Applies VIN, local date range, country code and drive mode filters to any Trip SQLAlchemy query."""
        if vin != "all":
            query = query.filter(Trip.vin == vin)

        start, end = DatabaseManager.local_day_bounds(start_date, end_date, config_mgr)
        if start:
            query = query.filter(Trip.start_timestamp >= start)
        if end:
            query = query.filter(Trip.start_timestamp <= end)

        if countries:
            country_list = [c.strip() for c in countries.split(",") if c.strip()]
            if country_list:
                country_filters = [
                    func.instr(Trip.countries, f'"{country}"') > 0 for country in country_list
                ]
                query = query.filter(or_(*country_filters))

        if drive_mode == "ev_only":
            query = query.filter(
                (Trip.fuel_consumption_l_100km.is_(None)) | (Trip.fuel_consumption_l_100km <= 0)
            )
        elif drive_mode == "fuel_only":
            query = query.filter(Trip.fuel_consumption_l_100km > 0)
        elif drive_mode != "all":
            raise ValueError("Invalid drive_mode parameter. Use 'all', 'ev_only', or 'fuel_only'.")

        return query

    @classmethod
    def build_filtered_trips_query(
        cls,
        db: Session,
        vin: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        countries: Optional[str] = None,
        config_mgr=config_manager,
        drive_mode: str = "all",
    ):
        """Builds a filtered SQLAlchemy query for Trip records (excluding route column)."""
        query = db.query(Trip).options(defer(Trip.route), defer(Trip.behaviours))
        return cls.apply_trip_filters(
            query=query,
            vin=vin,
            start_date=start_date,
            end_date=end_date,
            countries=countries,
            config_mgr=config_mgr,
            drive_mode=drive_mode,
        )


db_manager = DatabaseManager()
init_db = db_manager.init_db
get_latest_reading = db_manager.get_latest_reading
add_reading = db_manager.add_reading
get_latest_trip_timestamp = db_manager.get_latest_trip_timestamp
insert_trips = db_manager.insert_trips
get_all_trips = db_manager.get_all_trips
insert_service_history = db_manager.insert_service_history
