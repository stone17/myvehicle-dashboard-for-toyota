import functools
import inspect
import logging

from pytoyoda.api import Api
from pytoyoda.controller import Controller

_LOGGER = logging.getLogger(__name__)

REQUIRED_TRIP_SUMMARY_KEYS = (
    "durationIdle",
    "countries",
    "maxSpeed",
    "lengthOverspeed",
    "durationOverspeed",
    "lengthHighway",
    "durationHighway",
)

# Patch Api.get_trips to handle signature mismatch (e.g. unexpected 'route' keyword argument) across pytoyoda versions
_orig_get_trips = Api.get_trips


@functools.wraps(_orig_get_trips)
async def _patched_get_trips(self, *args, **kwargs):
    sig = inspect.signature(_orig_get_trips)
    has_var_keyword = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )
    if not has_var_keyword:
        kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return await _orig_get_trips(self, *args, **kwargs)


Api.get_trips = _patched_get_trips


class PatchedController(Controller):
    """Intercepts raw API responses to fix missing keys before Pydantic parsing."""

    async def request_json(self, method: str, endpoint: str, **kwargs) -> dict:
        response = await super().request_json(method, endpoint, **kwargs)

        try:
            from .raw_archive import raw_archive

            await raw_archive.save_raw_response(endpoint, response)
        except Exception as e:
            _LOGGER.warning(f"Failed to save raw API response for endpoint '{endpoint}': {e}")

        if "trips" in endpoint and isinstance(response, dict) and "payload" in response:
            payload = response.get("payload")
            if payload and isinstance(payload.get("trips"), list):
                for trip in payload["trips"]:
                    summary = trip.get("summary")
                    if isinstance(summary, dict):
                        for key in REQUIRED_TRIP_SUMMARY_KEYS:
                            summary.setdefault(key, None)

        if "vehicle/guid" in endpoint and isinstance(response, dict) and "payload" in response:
            payload = response.get("payload")
            if isinstance(payload, list):
                for vehicle in payload:
                    if isinstance(vehicle, dict):
                        vehicle.setdefault("remoteDisplay", None)

        return response
