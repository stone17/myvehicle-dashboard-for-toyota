# app/database.py
import datetime
import logging
import json
from typing import Optional
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, Boolean, func, or_, inspect, text
from sqlalchemy.orm import sessionmaker, declarative_base, defer
from sqlalchemy.types import TypeDecorator, TEXT

from .config import config_manager, DATA_DIR
from . import time_utils

DB_FILE = DATA_DIR / config_manager.settings.get("database_filename", "mytoyota.db")
DATABASE_URL = f"sqlite:///{DB_FILE.resolve()}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()
_LOGGER = logging.getLogger(__name__)


class SafeJSON(TypeDecorator):
    """
    Custom JSON type for SQLite to gracefully handle empty strings by treating
    them as NULL, preventing JSONDecodeError during data retrieval.
    """
    impl = TEXT
    cache_ok = True

    def process_result_value(self, value, dialect):
        """On the way out from the DB, load JSON from text."""
        if value is None or value == '':
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError as e:
            _LOGGER.warning(f"Could not decode invalid JSON value from DB ({e}): {value}")
            return None

    def process_bind_param(self, value, dialect):
        """On the way into the DB, dump JSON to text."""
        if value is None:
            return None
        return json.dumps(value)


class VehicleReading(Base):
    __tablename__ = "readings"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)
    vin = Column(String, index=True)
    odometer = Column(Float)
    fuel_level = Column(Float)
    total_range = Column(Float)
    daily_distance = Column(Float)
    daily_fuel_consumed = Column(Float)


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


def _add_missing_columns(db_engine):
    """
    Compares the columns in the live 'trips' table with the columns in the
    SQLAlchemy model and adds any that are missing.
    """
    inspector = inspect(db_engine)
    try:
        db_columns = {c['name'] for c in inspector.get_columns('trips')}
    except Exception as e:
        _LOGGER.debug(f"Could not inspect 'trips' table (may not exist yet): {e}")
        return

    model_columns = {c.name for c in Trip.__table__.columns}
    missing_columns = model_columns - db_columns

    if missing_columns:
        _LOGGER.info(f"Found missing database columns: {', '.join(missing_columns)}. Updating schema.")
        with db_engine.connect() as connection:
            for col_name in missing_columns:
                try:
                    model_column = Trip.__table__.columns[col_name]
                    col_type = model_column.type.compile(db_engine.dialect)
                    _LOGGER.info(f"Adding missing column '{col_name}' with type '{col_type}' to 'trips' table.")
                    with connection.begin():
                        connection.execute(text(f'ALTER TABLE trips ADD COLUMN {col_name} {col_type}'))

                    if getattr(model_column, "index", False):
                        _LOGGER.info(f"Adding index for column '{col_name}'.")
                        with connection.begin():
                            connection.execute(text(f'CREATE INDEX IF NOT EXISTS ix_trips_{col_name} ON trips ({col_name})'))
                except Exception as e:
                    _LOGGER.error(f"Failed to add column '{col_name}': {e}")
            connection.commit()


class DatabaseManager:
    """Repository manager for database initialization, queries, and mutations."""

    @staticmethod
    def init_db():
        """Initializes the database and creates tables if they don't exist."""
        DATA_DIR.mkdir(exist_ok=True)
        Base.metadata.create_all(bind=engine)
        _add_missing_columns(engine)

    @staticmethod
    def get_latest_reading(vin: str) -> Optional[VehicleReading]:
        """Gets the most recent database reading for a given VIN."""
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
    def add_reading(vehicle_data: dict):
        """Adds a new vehicle reading to the database."""
        db = SessionLocal()
        try:
            daily_stats = vehicle_data.get("statistics", {}).get("daily") or {}
            reading = VehicleReading(
                vin=vehicle_data.get("vin"),
                odometer=vehicle_data.get("dashboard", {}).get("odometer"),
                fuel_level=vehicle_data.get("dashboard", {}).get("fuel_level"),
                total_range=vehicle_data.get("dashboard", {}).get("total_range"),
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
        """Gets the start timestamp of the most recent trip for a given VIN."""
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
    def insert_trips(trips: list):
        """Inserts a list of trip objects into the database in a single session."""
        db = SessionLocal()
        try:
            for trip_data in trips:
                new_trip = Trip(
                    id=trip_data.id,
                    vin=trip_data.vin,
                    start_timestamp=trip_data.start_timestamp,
                    end_timestamp=trip_data.end_timestamp,
                    start_address=getattr(trip_data, 'start_address', None),
                    end_address=getattr(trip_data, 'end_address', None),
                    distance_km=trip_data.distance_km,
                    fuel_consumption_l_100km=trip_data.fuel_consumption_l_100km,
                )
                db.merge(new_trip)
            db.commit()
            _LOGGER.info(f"Successfully inserted/updated {len(trips)} trips.")
        except Exception as e:
            db.rollback()
            _LOGGER.error(f"Error during bulk trip insert: {e}", exc_info=True)
        finally:
            db.close()

    @staticmethod
    def get_all_trips() -> list:
        """Fetches all trips from the database. Used primarily for testing."""
        db = SessionLocal()
        try:
            return [{"vin": t.vin, "distance_km": t.distance_km} for t in db.query(Trip).all()]
        finally:
            db.close()

    @staticmethod
    def insert_service_history(vin: str, service_histories: list):
        """Inserts or updates service history records for a given VIN."""
        db = SessionLocal()
        try:
            for item in service_histories:
                service_id = item.get("service_history_id") or item.get("id")
                if not service_id:
                    continue
                service_date_raw = item.get("service_date")
                service_dt = None
                if service_date_raw:
                    try:
                        service_dt = datetime.datetime.fromisoformat(str(service_date_raw).replace("Z", "+00:00"))
                    except ValueError as e:
                        _LOGGER.warning(f"Could not parse service_date '{service_date_raw}': {e}")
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
            _LOGGER.info(f"Successfully inserted/updated {len(service_histories)} service history records for VIN {vin}.")
        except Exception as e:
            db.rollback()
            _LOGGER.error(f"Error during service history insert for VIN {vin}: {e}", exc_info=True)
        finally:
            db.close()

    @staticmethod
    def calculate_overall_trip_stats(db, vin: str, include_countries: bool = False) -> dict:
        """
        Calculates aggregated all-time trip statistics for a VIN from the database.
        Shared between fetcher.py and routers/vehicles.py.
        """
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
            "total_ev_distance_km": round(total_ev_distance),
            "total_fuel_l": round(total_fuel, 2),
            "total_duration_seconds": total_duration_seconds,
            "total_highway_distance_km": round(total_highway_distance),
            "ev_ratio_percent": round((total_ev_distance / total_distance) * 100, 1) if total_distance > 0 else 0.0,
            "highway_ratio_percent": round((total_highway_distance / total_distance) * 100, 1) if total_distance > 0 else 0,
            "fuel_consumption_l_100km": round((total_fuel / total_distance) * 100, 2) if (total_distance > 0 and total_fuel > 0) else 0.0,
            "score_global": round(stats.score_global) if stats.score_global is not None else None,
        }
        if stats.overall_max_speed is not None:
            result["overall_max_speed_kmh"] = round(stats.overall_max_speed)
        if include_countries:
            result["countries"] = ", ".join(sorted_countries) if sorted_countries else "N/A"
        return result

    @staticmethod
    def get_period_start_date(db, vin: str, period: str, config_mgr=config_manager) -> Optional[datetime.datetime]:
        """
        Determines the clamped start_timestamp boundary for a VIN and period ('30', 'all', etc.).
        Returns None if no trips exist for the VIN.
        Raises ValueError if period is invalid.
        """
        days: Optional[int] = None
        if period.isdigit():
            days = int(period)
        elif period != "all":
            raise ValueError(f"Invalid period specified: {period}")

        if vin == "all":
            earliest_trip_ts = db.query(func.min(Trip.start_timestamp)).scalar()
        else:
            earliest_trip_ts = (
                db.query(func.min(Trip.start_timestamp))
                .filter(Trip.vin == vin)
                .scalar()
            )

        if not earliest_trip_ts:
            return None

        if days is not None:
            requested_start_date = time_utils.get_naive_utc_now(config_mgr) - datetime.timedelta(days=days)
            return max(earliest_trip_ts, requested_start_date)
        return earliest_trip_ts

    @staticmethod
    def build_filtered_trips_query(
        db,
        vin: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        countries: Optional[str] = None,
        config_mgr=config_manager,
    ):
        """
        Builds a filtered SQLAlchemy query for Trip records (excluding route column).
        Raises ValueError if start_date or end_date format is invalid.
        """
        query = db.query(Trip).options(defer(Trip.route))
        if vin != "all":
            query = query.filter(Trip.vin == vin)

        if start_date:
            try:
                start_dt = datetime.datetime.fromisoformat(start_date[:10]).replace(hour=0, minute=0, second=0)
                start_dt_aware = time_utils.convert_from_local_naive(start_dt, config_mgr)
                start_dt_utc = time_utils.convert_to_naive_utc(start_dt_aware)
                query = query.filter(Trip.start_timestamp >= start_dt_utc)
            except ValueError as e:
                raise ValueError("Invalid start_date format. Use YYYY-MM-DD.") from e

        if end_date:
            try:
                end_dt = datetime.datetime.fromisoformat(end_date[:10]).replace(hour=23, minute=59, second=59)
                end_dt_aware = time_utils.convert_from_local_naive(end_dt, config_mgr)
                end_dt_utc = time_utils.convert_to_naive_utc(end_dt_aware)
                query = query.filter(Trip.start_timestamp <= end_dt_utc)
            except ValueError as e:
                raise ValueError("Invalid end_date format. Use YYYY-MM-DD.") from e

        if countries:
            country_list = [c.strip() for c in countries.split(",") if c.strip()]
            if country_list:
                country_filters = [
                    func.instr(Trip.countries, f'"{country}"') > 0
                    for country in country_list
                ]
                query = query.filter(or_(*country_filters))

        return query


db_manager = DatabaseManager()
init_db = db_manager.init_db
get_latest_reading = db_manager.get_latest_reading
add_reading = db_manager.add_reading
get_latest_trip_timestamp = db_manager.get_latest_trip_timestamp
insert_trips = db_manager.insert_trips
get_all_trips = db_manager.get_all_trips
insert_service_history = db_manager.insert_service_history
