import asyncio
import datetime
import logging
import os
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import database, fetcher
from ..auth import ROLE_ADMIN, ROLE_VIEWER, auth_manager
from ..cache_manager import vehicle_cache
from ..config import REDACTED_VALUE, ConfigManager, config_manager
from ..credentials_manager import get_username, save_credentials
from ..geocoder import GoogleMapsGeocoder, NominatimGeocoder, OpenCageGeocoder, redact_secrets
from ..logging_config import log_stream_broker
from ..raw_archive import raw_archive
from ..weather import WeatherProviderFactory

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["system"])

# Configuration keys a view-only account may read (display preferences only, no integrations or secrets).
VIEWER_CONFIG_KEYS = ("unit_system", "timezone", "dashboard_sensors", "service_reminder", "battery")


class MqttTestRequest(BaseModel):
    enabled: bool
    host: str
    port: int
    username: Optional[str] = ""
    password: Optional[str] = ""
    base_topic: str
    discovery_prefix: str
    ha_extras: bool = False
    enabled_sensors: dict


class GeocodeTestRequest(BaseModel):
    lat: float
    lon: float
    provider: str
    opencage_api_key: Optional[str] = None
    google_maps_api_key: Optional[str] = None


class WeatherTestRequest(BaseModel):
    lat: float
    lon: float
    timestamp: Optional[str] = None
    provider: str = "open_meteo"
    visual_crossing_api_key: Optional[str] = None
    openweathermap_api_key: Optional[str] = None


@router.get("/logs")
async def stream_logs(request: Request):
    """Streams historical and live application logs via Server-Sent Events (SSE)."""
    return StreamingResponse(
        log_stream_broker.stream(request), media_type="text/event-stream"
    )


@router.get("/geocode_status")
def get_geocode_status(db: Session = Depends(database.get_db)):
    """Returns the number of trips pending reverse geocoding."""
    pending_count = (
        db.query(database.Trip)
        .filter(database.Trip.pending_geocode_clause())
        .count()
    )
    total_count = db.query(database.Trip).count()
    return {"pending": pending_count, "total": total_count}


@router.post("/force_poll")
async def force_poll(request: Request):
    """Manually triggers an immediate Toyota API data fetch cycle."""
    try:
        _LOGGER.info("Manual poll triggered via API.")
        all_vehicles_data = await fetcher.run_fetch_cycle()
        mqtt_handler = getattr(request.app.state, "mqtt_handler", None)
        if mqtt_handler and all_vehicles_data:
            _LOGGER.info(
                f"Publishing data for {len(all_vehicles_data)} vehicles to MQTT..."
            )
            for vehicle_data in all_vehicles_data:
                await asyncio.to_thread(mqtt_handler.publish, vehicle_data, autodiscovery=True)
        return {"message": "Data poll completed successfully."}
    except Exception as e:
        _LOGGER.error(f"Error during manual poll: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="An internal error occurred during the data poll."
        )


@router.post("/mqtt/test")
async def mqtt_test(request: Request, test_config: MqttTestRequest):
    """Sends the latest cached vehicle telemetry to the MQTT broker using test parameters."""
    _LOGGER.info("MQTT test message triggered via API.")

    mqtt_handler = getattr(request.app.state, "mqtt_handler", None)
    if not mqtt_handler:
        raise HTTPException(status_code=400, detail="MQTT handler is not initialized.")

    vehicles = await vehicle_cache.get_vehicles()
    if not vehicles:
        raise HTTPException(
            status_code=404,
            detail="No cached vehicle data found. Please run a poll first.",
        )

    config_dict = test_config.model_dump()
    if config_dict.get("password") == REDACTED_VALUE:
        saved_config = config_manager.settings.get("mqtt", {})
        config_dict["password"] = saved_config.get("password", "")

    try:
        for vehicle in vehicles:
            await asyncio.to_thread(
                mqtt_handler.publish, vehicle, autodiscovery=True, override_config=config_dict
            )
        return {"message": "Test message sent successfully to MQTT broker."}
    except Exception as e:
        _LOGGER.error(f"Error during MQTT test publish: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to connect or publish to MQTT broker: {str(e)}",
        )


@router.get("/credentials")
def get_stored_username():
    """Returns the stored Toyota account username."""
    username = get_username()
    return {"username": username or ""}


@router.post("/credentials")
def update_credentials(creds: dict = Body(...)):
    """Encrypts and saves Toyota account credentials."""
    username = creds.get("username")
    password = creds.get("password")
    if not username or not password:
        raise HTTPException(
            status_code=400, detail="Username and password are required."
        )
    try:
        save_credentials(username, password)
        return {"message": "Credentials saved successfully."}
    except Exception as e:
        _LOGGER.error(f"Error saving credentials: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to save credentials.")


@router.get("/raw_responses")
def list_raw_responses():
    """Lists archived raw Toyota API response directories."""
    return raw_archive.list_polls()


@router.get("/raw_responses/{poll_id}/download")
def download_poll_zip(poll_id: str, background_tasks: BackgroundTasks):
    """Packages a poll directory into a downloadable ZIP archive."""
    try:
        temp_zip_path, download_name = raw_archive.create_poll_zip(poll_id)
    except ValueError as e:
        _LOGGER.warning(f"Rejected invalid raw response poll_id '{poll_id}': {e}")
        raise HTTPException(status_code=400, detail="Invalid path.")
    except FileNotFoundError as e:
        _LOGGER.info(f"Raw response poll directory not found ('{poll_id}'): {e}")
        raise HTTPException(status_code=404, detail="Poll directory not found.")
    except RuntimeError as e:
        _LOGGER.error(f"Error creating poll zip for '{poll_id}': {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to create zip file.")

    background_tasks.add_task(os.unlink, temp_zip_path)
    return FileResponse(
        path=temp_zip_path,
        media_type="application/zip",
        filename=download_name,
    )


@router.get("/raw_responses/{poll_id}/{filename}")
def get_raw_response(poll_id: str, filename: str):
    """Returns a single archived raw JSON response file."""
    try:
        file_path = raw_archive.resolve_response_file(poll_id, filename)
    except ValueError as e:
        _LOGGER.warning(
            f"Rejected invalid raw response path poll_id='{poll_id}', filename='{filename}': {e}"
        )
        raise HTTPException(status_code=400, detail="Invalid path.")

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="Raw response file not found.")

    return FileResponse(
        path=file_path, filename=file_path.name, media_type="application/json"
    )


def build_security_info(request: Request) -> dict:
    """Login wall state and the signed-in account's permissions, as reported to the dashboard UI."""
    allow_unsecure = auth_manager.allow_unsecure
    user = getattr(request.state, "user", None)
    role = user["role"] if user else None
    can_edit = allow_unsecure or role == ROLE_ADMIN
    configured_on_disk = (config_manager.settings.get("remote_control") or {}).get("enabled") is True
    if allow_unsecure:
        blocked_reason = "allow_unsecure"
    else:
        blocked_reason = "viewer_role" if role == ROLE_VIEWER else None
    info = {
        "allow_unsecure": allow_unsecure,
        "auth_required": not allow_unsecure,
        "authenticated": allow_unsecure or user is not None,
        "username": user["username"] if user else None,
        "role": role,
        "can_edit": can_edit,
        "can_remote_control": (not allow_unsecure) and role == ROLE_ADMIN,
        "remote_control_blocked_reason": blocked_reason,
        "remote_control_configured_on_disk": configured_on_disk if can_edit else False,
    }
    if user and user.get("ingress"):
        info["ingress"] = True
    return info


@router.get("/config")
def get_config(request: Request):
    """Returns the active configuration (secrets redacted) plus the login wall / permission state.

    Remote control is reported as disabled unless a Full Access account is signed in behind the login
    wall, and view-only accounts only receive display preferences.
    """
    security_info = build_security_info(request)
    sanitized = ConfigManager.sanitize(config_manager.settings)
    if not security_info["can_remote_control"]:
        sanitized.setdefault("remote_control", {})["enabled"] = False
    if security_info["role"] == ROLE_VIEWER:
        sanitized = {key: sanitized[key] for key in VIEWER_CONFIG_KEYS if key in sanitized}
        sanitized["remote_control"] = {"enabled": False}
    sanitized["security"] = security_info
    return sanitized


@router.post("/config")
def update_config(new_settings: dict = Body(...)):
    """Merges updated user settings into user_config.yaml and triggers live listeners."""
    if auth_manager.allow_unsecure and (new_settings.get("remote_control") or {}).get("enabled") is True:
        text = auth_manager.login_off_text
        _LOGGER.warning(f"Refused enabling remote vehicle control: no login wall ({text['reason']}).")
        raise HTTPException(
            status_code=403,
            detail=f"Remote vehicle control cannot be enabled because {text['reason']} (no login wall). "
            f"{text['hint']} and sign in with a Full Access account.",
        )
    try:
        config_manager.merge_and_save(new_settings)
        return {"message": "Settings saved successfully."}
    except Exception as e:
        _LOGGER.error(f"Error updating user config file: {e}", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Failed to write to user configuration file."
        )


@router.post("/backfill_geocoding")
async def trigger_geocoding_backfill(force_all: bool = False):
    """Triggers a manual backfill of missing or all reverse-geocoded trip addresses."""
    try:
        result = await fetcher.backfill_geocoding(force_all=force_all)
        if "error" in result:
            raise HTTPException(status_code=500, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        _LOGGER.error(f"Error during manual geocoding backfill: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="An internal error occurred during the geocoding backfill.",
        )


@router.post("/geocoding/test")
async def test_geocoding_endpoint(request: GeocodeTestRequest):
    """Tests the selected geocoding provider, resolving redacted API keys from saved config."""
    provider = request.provider.lower()
    saved_geo = config_manager.settings.get("geocoding", {})

    if provider == "opencage":
        api_key = request.opencage_api_key or ""
        if api_key == REDACTED_VALUE:
            api_key = saved_geo.get("opencage_api_key", "")
        geocoder = OpenCageGeocoder(api_key)
    elif provider == "google_maps":
        api_key = request.google_maps_api_key or ""
        if api_key == REDACTED_VALUE:
            api_key = saved_geo.get("google_maps_api_key", "")
        geocoder = GoogleMapsGeocoder(api_key)
    else:
        geocoder = NominatimGeocoder()

    try:
        address, _ = await geocoder.reverse_geocode(request.lat, request.lon)
        if address and address != "Unavailable":
            return {"address": address}
        raise HTTPException(
            status_code=400,
            detail="Could not resolve address or provider unavailable.",
        )
    except HTTPException:
        raise
    except Exception as e:
        _LOGGER.error(f"Geocoding test failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Geocoding test failed: {str(e)}")


@router.get("/weather_status")
def get_weather_status(db: Session = Depends(database.get_db)):
    """Returns the number of trips still lacking an outdoor temperature."""
    pending_count = (
        db.query(database.Trip)
        .filter(database.Trip.pending_weather_clause())
        .count()
    )
    total_count = db.query(database.Trip).count()
    return {"pending": pending_count, "total": total_count}


@router.post("/backfill_weather")
async def trigger_weather_backfill(force_all: bool = False):
    """Queues outdoor temperature fetches for trips missing one (or all trips when forced)."""
    try:
        result = await fetcher.backfill_weather(force_all=force_all)
        if "error" in result:
            raise HTTPException(status_code=500, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        _LOGGER.error(f"Error during outdoor temperature backfill: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="An internal error occurred during the temperature backfill.",
        )


@router.post("/weather/test")
async def test_weather_endpoint(request: WeatherTestRequest):
    """Tests the selected weather provider, resolving redacted API keys from saved config."""
    provider = (request.provider or "open_meteo").lower()
    _provider_cls, key_field = WeatherProviderFactory.PROVIDER_CLASSES.get(
        provider, WeatherProviderFactory.PROVIDER_CLASSES["open_meteo"]
    )
    api_key = (getattr(request, key_field, None) or "") if key_field else ""
    if api_key == REDACTED_VALUE:
        api_key = (config_manager.settings.get("weather", {}) or {}).get(key_field, "")
    provider_obj = WeatherProviderFactory.create(provider, api_key)

    try:
        if request.timestamp:
            target = datetime.datetime.fromisoformat(request.timestamp.replace("Z", "+00:00"))
        else:
            target = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
    except ValueError as e:
        _LOGGER.warning(f"Rejected invalid weather test timestamp '{request.timestamp}': {e}")
        raise HTTPException(status_code=400, detail="Invalid timestamp. Use ISO-8601 format.")

    try:
        temp_c = await provider_obj.get_trip_temperature_c(request.lat, request.lon, target)
    except Exception as e:
        _LOGGER.error(f"Weather test failed: {redact_secrets(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Weather test failed: {redact_secrets(e)}")
    if temp_c is None:
        raise HTTPException(
            status_code=400,
            detail=f"{provider_obj.provider_name} could not resolve a temperature (check the API key or try again later).",
        )
    return {"temperature_c": temp_c, "provider": provider_obj.provider_name}
