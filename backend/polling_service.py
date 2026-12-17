import asyncio
import datetime
import json
import logging
import time
from typing import Optional

from . import fetcher
from . import time_utils
from .cache_manager import vehicle_cache
from .config import config_manager

_LOGGER = logging.getLogger(__name__)


class PollingService:
    """Manages background Toyota API polling and reactive rescheduling on configuration changes."""

    def __init__(self, mqtt_handler=None):
        self.mqtt_handler = mqtt_handler
        self._task: Optional[asyncio.Task] = None
        self._reschedule_event: Optional[asyncio.Event] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._last_polling_signature = self._serialize_polling_config(config_manager.settings)
        self._last_mqtt_signature = self._serialize_mqtt_config(config_manager.settings)

    @staticmethod
    def _serialize_polling_config(settings: dict) -> str:
        polling = settings.get("web_server", {}).get("polling", {})
        tz = settings.get("timezone", "UTC")
        return json.dumps({"polling": polling, "timezone": tz}, sort_keys=True)

    @staticmethod
    def _serialize_mqtt_config(settings: dict) -> str:
        return json.dumps(settings.get("mqtt", {}), sort_keys=True)

    def _on_config_changed(self, settings: dict) -> None:
        """Handles live configuration updates without busy-waiting background loops."""
        new_mqtt_sig = self._serialize_mqtt_config(settings)
        if new_mqtt_sig != self._last_mqtt_signature:
            self._last_mqtt_signature = new_mqtt_sig
            _LOGGER.info("MQTT configuration change detected. Reloading listener...")
            if self.mqtt_handler:
                self.mqtt_handler.stop_listener()
                if settings.get("mqtt", {}).get("enabled"):
                    self.mqtt_handler.start_listener()

        new_polling_sig = self._serialize_polling_config(settings)
        if new_polling_sig != self._last_polling_signature:
            self._last_polling_signature = new_polling_sig
            _LOGGER.info("Polling schedule configuration changed. Waking scheduler to recalculate.")
            if self._loop and self._reschedule_event and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self._reschedule_event.set)

    async def execute_poll_and_publish(self) -> Optional[list]:
        """Executes one fetch cycle and publishes results to MQTT if enabled."""
        all_vehicles_data = await fetcher.run_fetch_cycle()
        if self.mqtt_handler and all_vehicles_data:
            _LOGGER.info(f"Publishing data for {len(all_vehicles_data)} vehicles to MQTT...")
            for vehicle_data in all_vehicles_data:
                await asyncio.to_thread(self.mqtt_handler.publish, vehicle_data, autodiscovery=True)
        return all_vehicles_data

    @staticmethod
    def calculate_next_sleep_seconds() -> float:
        """Computes seconds until the next scheduled poll based on interval or fixed_time mode."""
        web_server_settings = config_manager.settings.get("web_server", {})
        polling_settings = web_server_settings.get("polling", {})
        mode = polling_settings.get("mode", "interval")

        if mode == "fixed_time":
            tz = time_utils.get_timezone(config_manager)
            now = datetime.datetime.now(tz)
            target_time_str = polling_settings.get("fixed_time", "07:00")
            try:
                hour, minute = map(int, str(target_time_str).split(":"))
            except ValueError as e:
                _LOGGER.warning(f"Invalid fixed_time '{target_time_str}', defaulting to 07:00: {e}")
                hour, minute = 7, 0

            target_today = datetime.datetime(
                now.year, now.month, now.day, hour, minute, 0, 0, tzinfo=tz
            )
            target_next = (
                target_today + datetime.timedelta(days=1)
                if now >= target_today
                else target_today
            )
            sleep_duration = max(1.0, (target_next - now).total_seconds())
            _LOGGER.info(
                f"Next poll scheduled for {target_next}. Sleeping for {int(sleep_duration)} seconds."
            )
            return sleep_duration

        interval = polling_settings.get("interval_seconds") or web_server_settings.get(
            "data_refresh_interval_seconds", 3600
        )
        sleep_duration = max(1.0, float(interval))
        _LOGGER.info(f"Next poll in {int(sleep_duration)} seconds.")
        return sleep_duration

    async def _sleep_interruptible(self, seconds: float) -> bool:
        """Sleeps up to 'seconds', returning True if woken early due to config reschedule."""
        if seconds <= 0 or not self._reschedule_event:
            return False
        self._reschedule_event.clear()
        try:
            await asyncio.wait_for(self._reschedule_event.wait(), timeout=seconds)
            self._reschedule_event.clear()
            return True
        except asyncio.TimeoutError:
            return False

    async def _run_loop(self, initial_delay: float = 0.0) -> None:
        if initial_delay > 0:
            _LOGGER.info(f"Cache is fresh. Scheduling first fetch in {int(initial_delay)} seconds.")
            woken_early = await self._sleep_interruptible(initial_delay)
            if woken_early:
                _LOGGER.info("Initial delay interrupted by schedule change.")

        while True:
            try:
                await self.execute_poll_and_publish()
            except asyncio.CancelledError:
                _LOGGER.info("Scheduled fetch task cancelled.")
                break
            except Exception as e:
                _LOGGER.error(f"Error in scheduled fetch: {e}", exc_info=True)

            try:
                while True:
                    sleep_seconds = self.calculate_next_sleep_seconds()
                    woken_early = await self._sleep_interruptible(sleep_seconds)
                    if not woken_early:
                        break
            except asyncio.CancelledError:
                _LOGGER.info("Scheduled fetch sleep cancelled.")
                break

    def start(self) -> None:
        """Starts the background polling loop and registers configuration listeners."""
        self._loop = asyncio.get_running_loop()
        self._reschedule_event = asyncio.Event()
        config_manager.register_listener(self._on_config_changed)

        web_server_settings = config_manager.settings.get("web_server", {})
        polling_settings = web_server_settings.get("polling", {})
        refresh_interval = polling_settings.get("interval_seconds") or web_server_settings.get(
            "data_refresh_interval_seconds", 3600
        )

        initial_delay = 0.0
        cache_path = vehicle_cache.cache_file
        if cache_path.exists():
            time_since_last_fetch = time.time() - cache_path.stat().st_mtime
            if time_since_last_fetch < refresh_interval:
                initial_delay = refresh_interval - time_since_last_fetch
            else:
                _LOGGER.info("Cache is stale. Triggering immediate data fetch.")
        else:
            _LOGGER.info("Cache is missing. Triggering immediate data fetch.")

        self._task = asyncio.create_task(self._run_loop(initial_delay=initial_delay))

    async def stop(self) -> None:
        """Stops the background polling task and unregisters configuration listeners."""
        config_manager.unregister_listener(self._on_config_changed)
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
