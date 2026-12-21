import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

# Fix for Windows asyncio ProactorEventLoop socket shutdown errors
if sys.platform == "win32":
    import asyncio.proactor_events

    def _install_proactor_reset_guard() -> None:
        orig_call_connection_lost = (
            asyncio.proactor_events._ProactorBasePipeTransport._call_connection_lost
        )

        def _call_connection_lost(self, exc):
            try:
                orig_call_connection_lost(self, exc)
            except (ConnectionResetError, OSError) as err:
                logging.getLogger(__name__).debug(
                    f"Suppressed benign Windows Proactor socket reset on close: {err}"
                )

        asyncio.proactor_events._ProactorBasePipeTransport._call_connection_lost = (
            _call_connection_lost
        )

    _install_proactor_reset_guard()

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import database, mqtt
from .config import config_manager
from .geocoder import BaseGeocoder
from .logging_config import setup_logging
from .polling_service import PollingService
from .routers import analytics, commands, pages, system, trips, vehicles, version
from .update_checker import update_checker
from .weather import BaseWeatherProvider

setup_logging()
_LOGGER = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """Manages application startup and shutdown lifecycle."""
    _LOGGER.info("Initializing database...")
    database.init_db()
    _LOGGER.info("Application startup...")

    loop = asyncio.get_running_loop()
    mqtt_handler = mqtt.MqttHandler(loop=loop)
    app_instance.state.mqtt_handler = mqtt_handler

    if config_manager.settings.get("mqtt", {}).get("enabled"):
        mqtt_handler.start_listener()

    polling_service = PollingService(mqtt_handler=mqtt_handler)
    app_instance.state.polling_service = polling_service
    polling_service.start()
    update_checker.start()

    try:
        yield
    finally:
        _LOGGER.info("Application shutdown initiated...")
        await polling_service.stop()
        await update_checker.stop()
        mqtt_handler.stop_listener()
        await BaseGeocoder.close_http_client()
        await BaseWeatherProvider.close_http_client()
        _LOGGER.info("Background services stopped cleanly.")


app = FastAPI(lifespan=lifespan)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
STATIC_DIR = FRONTEND_DIR / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.include_router(pages.router)
app.include_router(trips.router)
app.include_router(analytics.router)
app.include_router(vehicles.router)
app.include_router(commands.router)
app.include_router(system.router)
app.include_router(version.router)
