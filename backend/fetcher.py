import asyncio
import datetime
import logging
from contextlib import asynccontextmanager
from typing import Optional

from pytoyoda.client import MyT
from pytoyoda.exceptions import ToyotaApiError

from . import config, database, time_utils
from .cache_manager import vehicle_cache
from .config import config_manager
from .credentials_manager import load_credentials
from .geocoder import GeocoderFactory, redact_secrets
from .raw_archive import (
    current_poll_id,
    current_poll_updates,
    raw_archive,
)
from .toyota_interceptor import PatchedController
from .trip_analyzer import TripAnalyzer
from .vehicle_parser import VehicleParser
from .weather import WeatherProviderFactory

_LOGGER = logging.getLogger(__name__)

GEOCODE_SEMAPHORE = asyncio.Semaphore(1)
WEATHER_SEMAPHORE = asyncio.Semaphore(1)

# The service history changes rarely; it is refreshed during a fetch cycle at most this often.
SERVICE_HISTORY_REFRESH_HOURS = 24

# Re-export raw archive helpers for compatibility
save_raw_response = raw_archive.save_raw_response
save_poll_metadata = raw_archive.save_poll_metadata


class ToyotaFetcherService:
    """Encapsulates Toyota API polling, geocoding, trip backfill, and cache synchronization."""

    def __init__(self):
        # VIN -> naive UTC time of the last successful service history download.
        self._service_history_refreshed: dict = {}

    @asynccontextmanager
    async def _authenticated_client(self, poll_suffix: str):
        """Creates an authenticated MyT client and guarantees session cleanup and poll metadata persistence."""
        raw_archive.start_poll(poll_suffix)

        username, password = load_credentials()
        if not username or not password:
            yield None
            return

        client = MyT(
            username=username,
            password=password,
            use_metric=True,
            controller_class=PatchedController,
        )
        try:
            await client.login()
            yield client
        finally:
            await raw_archive.save_poll_metadata()
            await self._close_client(client)

    @staticmethod
    async def _close_client(client) -> None:
        """Releases the pooled httpx client of a MyT instance (pytoyoda 7.x aclose(), legacy _session fallback)."""
        try:
            if hasattr(client, "aclose"):
                await client.aclose()
            elif hasattr(client, "_session") and client._session and not client._session.is_closed:
                await client._session.aclose()
        except Exception as e:
            _LOGGER.warning(f"Failed to close Toyota API client: {e}")

    @staticmethod
    def _store_trip_values(db, trip, values: dict) -> bool:
        """Saves looked-up values, unless a database import gave the trip's id to another trip meanwhile."""
        if not values:
            return True
        updated = (
            db.query(database.Trip)
            .filter(
                database.Trip.id == trip.id,
                database.Trip.vin == trip.vin,
                database.Trip.start_timestamp == trip.start_timestamp,
            )
            .update(values, synchronize_session=False)
        )
        db.commit()
        if not updated:
            _LOGGER.info("Discarded looked-up trip data: the trip was replaced or deleted meanwhile.")
        return bool(updated)

    async def reverse_geocode_trip(self, trip_id: int, force: bool = False) -> None:
        """Performs reverse geocoding for a specific trip, respecting the rate-limit semaphore."""
        async with GEOCODE_SEMAPHORE:
            _LOGGER.info(f"Starting geocoding for trip {trip_id}...")
            db = database.SessionLocal()
            try:
                trip = db.query(database.Trip).filter(database.Trip.id == trip_id).first()
                if not trip:
                    return

                placeholder = database.Trip.GEOCODING_PLACEHOLDER
                needs_start_address = force or trip.start_address == placeholder
                needs_end_address = force or trip.end_address == placeholder
                needs_address = needs_start_address or needs_end_address
                needs_countries = force or not trip.countries

                if not needs_address and not needs_countries:
                    return

                endpoints = (
                    {"attr": "start_address", "lat": trip.start_lat, "lon": trip.start_lon, "needs": needs_start_address},
                    {"attr": "end_address", "lat": trip.end_lat, "lon": trip.end_lon, "needs": needs_end_address},
                )

                values = {}
                if not config_manager.settings.get("reverse_geocode_enabled", True):
                    for point in endpoints:
                        if point["needs"]:
                            values[point["attr"]] = f"{point['lat']}, {point['lon']}"
                    self._store_trip_values(db, trip, values)
                    return

                geocoder = GeocoderFactory.get_geocoder(config_manager)
                countries = set()

                for point in endpoints:
                    if not (point["needs"] or needs_countries):
                        continue
                    if point["lat"] is None or point["lon"] is None:
                        if point["needs"]:
                            values[point["attr"]] = "Unknown"
                        continue
                    address, country = await geocoder.reverse_geocode(point["lat"], point["lon"])
                    if point["needs"]:
                        values[point["attr"]] = address or "Unknown"
                    if needs_countries and country:
                        countries.add(country)

                if needs_countries and countries:
                    values["countries"] = sorted(countries)

                if self._store_trip_values(db, trip, values):
                    _LOGGER.info(f"Successfully geocoded trip {trip_id}.")
            except Exception as e:
                _LOGGER.error(f"Error during background geocoding for trip {trip_id}: {e}", exc_info=True)
                db.rollback()
            finally:
                db.close()

    async def fetch_trip_weather(self, trip_id: int, force: bool = False) -> None:
        """Resolves and stores the average outdoor temperature of a trip (serialized via semaphore)."""
        async with WEATHER_SEMAPHORE:
            if not force and not (config_manager.settings.get("weather", {}) or {}).get("enabled", True):
                return
            db = database.SessionLocal()
            try:
                trip = db.query(database.Trip).filter(database.Trip.id == trip_id).first()
                if not trip or (trip.outside_temp_c is not None and not force):
                    return
                provider = WeatherProviderFactory.get_provider(config_manager)
                temp_c = await provider.get_trip_temperature_c(
                    trip.start_lat,
                    trip.start_lon,
                    trip.start_timestamp,
                    trip.end_lat,
                    trip.end_lon,
                    trip.end_timestamp,
                )
                if temp_c is None:
                    _LOGGER.warning(
                        f"{provider.provider_name} could not resolve an outdoor temperature for trip {trip_id}."
                    )
                    return
                if self._store_trip_values(db, trip, {"outside_temp_c": temp_c}):
                    _LOGGER.info(f"Stored outdoor temperature {temp_c} °C for trip {trip_id}.")
            except Exception as e:
                _LOGGER.error(
                    f"Error fetching outdoor temperature for trip {trip_id}: {redact_secrets(e)}",
                    exc_info=True,
                )
                db.rollback()
            finally:
                db.close()

    async def _process_vehicle(self, vehicle) -> dict:
        """Processes a single vehicle: updates live status, checks odometer, and fetches trips if needed."""
        vin = vehicle.vin
        _LOGGER.info(f"Processing vehicle: {vin} ({vehicle.alias})")

        api_retries = config_manager.settings.get("api_retries", 3)
        api_retry_delay = config_manager.settings.get("api_retry_delay_seconds", 5)

        for attempt in range(api_retries + 1):
            try:
                await vehicle.update()
                _LOGGER.info(f"Live data updated for VIN: {vin}")
                break
            except ToyotaApiError as e:
                _LOGGER.warning(
                    f"API error during vehicle.update() for VIN {vin} (Attempt {attempt + 1}): {e}"
                )
                if attempt < api_retries:
                    await asyncio.sleep(api_retry_delay)
                else:
                    _LOGGER.error(f"Failed to update vehicle {vin} after all retries.")
                    raise

        reverse_geocode_enabled = config_manager.settings.get("reverse_geocode_enabled", False)
        geocoder = None

        async def dashboard_geocode_wrapper(lat, lon):
            nonlocal geocoder
            if not reverse_geocode_enabled:
                return None
            if geocoder is None:
                geocoder = GeocoderFactory.get_geocoder(config_manager)
            address, _ = await geocoder.reverse_geocode(lat, lon)
            return None if address == "Unavailable" else address

        parser = VehicleParser(
            vehicle, reverse_geocode_enabled, geocode_callback=dashboard_geocode_wrapper
        )

        vehicle_info = await parser.build_info_dict()
        try:
            await parser.update_daily_statistics(vehicle_info)
        except Exception as e:
            _LOGGER.error(f"Failed to fetch daily statistics for VIN {vin}: {e}", exc_info=True)

        db_session = database.SessionLocal()
        try:
            new_odometer = vehicle_info.get("dashboard", {}).get("odometer")
            try:
                updates = current_poll_updates.get()
                if updates is not None:
                    updates["odometer"] = new_odometer
                    updates["status_updated"] = True
            except Exception as e:
                _LOGGER.debug(f"Could not update odometer in current_poll_updates: {e}")

            if new_odometer is None:
                _LOGGER.warning(
                    f"Odometer data not available for {vin}. Skipping database entry and trip fetch."
                )
                return vehicle_info

            latest_reading = database.get_latest_reading(vin=vin)
            latest_trip_ts = database.get_latest_trip_timestamp(vin=vin)

            is_first_run = not latest_trip_ts
            odometer_changed = not latest_reading or new_odometer > latest_reading.odometer
            has_new_activity = odometer_changed or is_first_run

            if has_new_activity:
                _LOGGER.info(
                    f"New activity detected for {vin}. Odometer: {new_odometer} km. Saving reading and fetching trips."
                )
                database.add_reading(vehicle_info)
            elif new_odometer == latest_reading.odometer and latest_reading.battery_changed(vehicle_info["dashboard"]):
                # A parked car that charges or loses charge: keep the battery history, there are no new trips.
                _LOGGER.info(f"Battery or charging status of {vin} changed while parked. Saving reading.")
                database.add_reading(vehicle_info)

            if has_new_activity:
                to_date = time_utils.get_local_today(config_manager)
                from_date = (
                    (to_date - datetime.timedelta(days=7))
                    if is_first_run
                    else latest_trip_ts.date()
                )

                _LOGGER.info(f"Auto-fetching recent trips from {from_date} to {to_date}.")
                try:
                    analyzer = TripAnalyzer(
                        vehicle,
                        db_session,
                        geocode_callback=self.reverse_geocode_trip,
                        weather_callback=self.fetch_trip_weather,
                    )
                    await analyzer.fetch_and_process(from_date, to_date)
                except Exception as e:
                    _LOGGER.error(f"Failed to auto-fetch trips for VIN {vin}: {e}", exc_info=True)
            else:
                _LOGGER.info(f"Odometer for {vin} has not changed. Skipping trip fetch.")

            vehicle_info["statistics"]["overall"] = database.db_manager.calculate_overall_trip_stats(
                db_session, vin, include_countries=False
            )
            return vehicle_info
        finally:
            db_session.close()

    async def run_fetch_cycle(self) -> Optional[list]:
        """Main entrypoint for scheduled or manual data fetching."""
        _LOGGER.info("Starting scheduled data fetch cycle...")
        all_vehicle_data = []

        try:
            async with self._authenticated_client("fetch") as client:
                if client is None:
                    _LOGGER.error("Credentials not found. Please set them on the Settings page.")
                    return None

                existing_vehicles = await vehicle_cache.get_vehicles()
                vin_to_service_history = {
                    v["vin"]: v["service_history"]
                    for v in existing_vehicles
                    if "vin" in v and "service_history" in v
                }

                vehicles = await client.get_vehicles()
                if not vehicles:
                    _LOGGER.info("No vehicles found for this account.")
                    return None

                tasks = [self._process_vehicle(v) for v in vehicles if v and v.vin]
                results = await asyncio.gather(*tasks, return_exceptions=True)

                for res in results:
                    if isinstance(res, dict):
                        vin = res.get("vin")
                        if vin in vin_to_service_history:
                            res["service_history"] = vin_to_service_history[vin]
                        if self._service_history_due(vin):
                            histories = await self._download_service_history(client, vin)
                            if histories is not None:
                                res["service_history"] = histories
                        all_vehicle_data.append(res)
                    elif isinstance(res, Exception):
                        _LOGGER.error(
                            f"An error occurred while processing a vehicle: {res}", exc_info=res
                        )

                if all_vehicle_data:
                    naive_utcnow = time_utils.get_naive_utc_now(config_manager)
                    await vehicle_cache.write_vehicles(all_vehicle_data, naive_utcnow.isoformat())
                    _LOGGER.info(
                        f"Successfully fetched and cached data for {len(all_vehicle_data)} vehicle(s)."
                    )
        except Exception as e:
            _LOGGER.error(f"An unexpected error occurred in the fetch cycle: {e}", exc_info=True)
            return None

        return all_vehicle_data

    async def backfill_trips(self, vin: str, period: str) -> dict:
        """Manually fetches historical trips for a specific vehicle and period."""
        _LOGGER.info(f"Starting manual trip backfill for VIN {vin}, period: {period}")
        period_map = {"week": 7, "month": 31, "year": 365, "all": 365 * 5}
        if period not in period_map:
            return {"error": "Invalid period specified."}

        try:
            async with self._authenticated_client("backfill_trips") as client:
                if client is None:
                    return {"error": "Credentials not found."}

                target_vehicle = next(
                    (v for v in await client.get_vehicles() if v.vin == vin), None
                )
                if not target_vehicle:
                    return {"error": f"Vehicle with VIN {vin} not found on this account."}

                to_date = time_utils.get_local_today(config_manager)
                from_date = to_date - datetime.timedelta(days=period_map[period])

                db = database.SessionLocal()
                try:
                    analyzer = TripAnalyzer(
                        target_vehicle,
                        db,
                        geocode_callback=self.reverse_geocode_trip,
                        weather_callback=self.fetch_trip_weather,
                    )
                    result = await analyzer.fetch_and_process(from_date, to_date)
                    return {"message": f"Fetch for '{period}' complete.", **result}
                finally:
                    db.close()
        except Exception as e:
            _LOGGER.error(f"Error during trip backfill: {e}", exc_info=True)
            return {"error": "An internal error occurred during the fetch."}

    async def backfill_geocoding(self, force_all: bool = False) -> dict:
        """Finds trips needing geocoding and schedules background geocoding tasks."""
        _LOGGER.info(f"Starting manual geocoding backfill process (force_all={force_all})...")
        db = database.SessionLocal()
        try:
            query = db.query(database.Trip)
            if not force_all:
                query = query.filter(database.Trip.pending_geocode_clause())

            pending_trips = query.all()
            if not pending_trips:
                return {"message": "No trips require geocoding."}

            for trip in pending_trips:
                asyncio.create_task(self.reverse_geocode_trip(trip.id, force=force_all))

            return {"message": f"Successfully queued {len(pending_trips)} trips for geocoding."}
        finally:
            db.close()

    async def backfill_weather(self, force_all: bool = False) -> dict:
        """Finds trips lacking an outdoor temperature (or all with coordinates) and queues fetches."""
        _LOGGER.info(f"Starting outdoor temperature backfill (force_all={force_all})...")
        db = database.SessionLocal()
        try:
            query = db.query(database.Trip.id)
            if force_all:
                query = query.filter(
                    database.Trip.start_lat.is_not(None),
                    database.Trip.start_lon.is_not(None),
                    database.Trip.start_timestamp.is_not(None),
                )
            else:
                query = query.filter(database.Trip.pending_weather_clause())
            trip_ids = [row.id for row in query.order_by(database.Trip.start_timestamp).all()]
            if not trip_ids:
                return {"message": "No trips require outdoor temperature data.", "queued": 0}
            for trip_id in trip_ids:
                asyncio.create_task(self.fetch_trip_weather(trip_id, force=force_all))
            return {
                "message": f"Successfully queued {len(trip_ids)} trips for outdoor temperature fetching.",
                "queued": len(trip_ids),
            }
        except Exception as e:
            _LOGGER.error(f"Error during outdoor temperature backfill: {e}", exc_info=True)
            return {"error": "An internal error occurred during the temperature backfill."}
        finally:
            db.close()

    def forget_service_history_refresh(self) -> None:
        """Makes the next fetch cycle download the service histories again, e.g. for an imported database."""
        self._service_history_refreshed.clear()

    def _service_history_due(self, vin: Optional[str]) -> bool:
        if not vin:
            return False
        last = self._service_history_refreshed.get(vin)
        if last is None:
            return True
        age = time_utils.get_naive_utc_now(config_manager) - last
        return age >= datetime.timedelta(hours=SERVICE_HISTORY_REFRESH_HOURS)

    async def _download_service_history(self, client, vin: str) -> Optional[list]:
        """Downloads and stores the service history with an open client; None if the request failed."""
        try:
            history_response = await client._api.get_service_history(vin=vin)
            dumped = (
                history_response.payload.model_dump(mode="json")
                if history_response and history_response.payload
                else {}
            )
            histories = [h for h in (dumped.get("service_histories") or []) if h]
            if histories:
                database.insert_service_history(vin, histories)
            self._service_history_refreshed[vin] = time_utils.get_naive_utc_now(config_manager)
            _LOGGER.info(f"Stored {len(histories)} service history records for VIN {vin}.")
            return histories
        except Exception as e:
            _LOGGER.error(f"Error fetching service history for VIN {vin}: {e}", exc_info=True)
            return None

    async def fetch_service_history(self, vin: str) -> dict:
        """Fetches full service history for a vehicle and persists it to SQLite."""
        _LOGGER.info(f"Fetching service history for VIN {vin}...")
        try:
            async with self._authenticated_client("service_history") as client:
                if client is None:
                    return {"error": "Credentials not found."}

                histories = await self._download_service_history(client, vin)
                if histories is None:
                    return {"error": "An error occurred during the service history fetch."}
                return {"service_histories": histories}
        except Exception as e:
            _LOGGER.error(f"Error fetching service history for VIN {vin}: {e}", exc_info=True)
            return {"error": "An error occurred during the service history fetch."}


fetcher_service = ToyotaFetcherService()
_reverse_geocode_trip = fetcher_service.reverse_geocode_trip
run_fetch_cycle = fetcher_service.run_fetch_cycle
backfill_trips = fetcher_service.backfill_trips
backfill_geocoding = fetcher_service.backfill_geocoding
backfill_weather = fetcher_service.backfill_weather
fetch_service_history = fetcher_service.fetch_service_history
