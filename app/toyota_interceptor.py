import functools
import inspect
import json
import logging
import re
from typing import Any

from pytoyoda.controller import Controller
from pytoyoda.api import Api

from app.config import config_manager

_LOGGER = logging.getLogger(__name__)

# Defaults for the OneApp OS headers required by the Toyota EU API gateway
# (APIGW-403 "Missing required field: x-osname" since 2026-12-16).
DEFAULT_OS_HEADERS = {
    "x-osname": ("os_name", "Android"),
    "x-osversion": ("os_version", "14"),
}

# pytoyoda raises ToyotaApiError(f"Request Failed. {status_code}, {response.text}.")
_REQUEST_FAILED_PATTERN = re.compile(r"^Request Failed\. (\d{3}), (.*)\.$", re.DOTALL)

_HAS_PREPARE_HEADERS = hasattr(Controller, "_prepare_headers")
if not _HAS_PREPARE_HEADERS:
    _LOGGER.warning(
        "pytoyoda Controller has no _prepare_headers(); falling back to request_raw() "
        "header injection for x-osname/x-osversion."
    )

# Patch Api.get_trips to handle signature mismatch (e.g. unexpected 'route' keyword argument) across pytoyoda versions
_orig_get_trips = Api.get_trips

@functools.wraps(_orig_get_trips)
async def _patched_get_trips(self, *args, **kwargs):
    sig = inspect.signature(_orig_get_trips)
    has_var_keyword = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if not has_var_keyword:
        kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return await _orig_get_trips(self, *args, **kwargs)

Api.get_trips = _patched_get_trips

class PatchedController(Controller):
    """Intercepts raw API requests/responses to add missing headers and fix missing keys."""

    @staticmethod
    def _set_header_case_insensitive(headers: dict, key: str, value: Any, overwrite: bool = False) -> None:
        """Sets a header without creating a duplicate key that differs only in case.

        An existing case-insensitive match is updated in place when overwrite is True
        and left untouched otherwise.
        """
        existing_key = next((k for k in headers if k.lower() == key.lower()), None)
        if existing_key is None:
            headers[key] = str(value)
        elif overwrite:
            headers[existing_key] = str(value)

    @classmethod
    def _apply_oneapp_headers(cls, headers: dict) -> dict:
        """Injects the OneApp OS headers plus any configured extra headers into headers."""
        toyota_cfg = config_manager.settings.get("toyota_api")
        if not isinstance(toyota_cfg, dict):
            toyota_cfg = {}

        # x-appversion / x-client-ref are intentionally never touched: x-client-ref is an
        # HMAC of pytoyoda's CLIENT_VERSION and must stay paired with x-appversion.
        for header, (cfg_key, default) in DEFAULT_OS_HEADERS.items():
            cls._set_header_case_insensitive(headers, header, toyota_cfg.get(cfg_key) or default)

        extra_headers = toyota_cfg.get("extra_headers")
        if isinstance(extra_headers, dict):
            for key, value in extra_headers.items():
                if key and value not in (None, ""):
                    cls._set_header_case_insensitive(headers, str(key), value, overwrite=True)
        return headers

    def _prepare_headers(self, *args, **kwargs) -> dict:
        headers = super()._prepare_headers(*args, **kwargs)
        return self._apply_oneapp_headers(headers)

    if not _HAS_PREPARE_HEADERS:
        async def request_raw(self, method, endpoint, vin=None, body=None, params=None, headers=None, **kwargs):
            """Fallback for pytoyoda versions without _prepare_headers()."""
            merged_headers = self._apply_oneapp_headers(dict(headers or {}))
            return await super().request_raw(method, endpoint, vin, body, params, merged_headers, **kwargs)

    @staticmethod
    def _build_error_payload(exc: Exception, method: str, endpoint: str) -> dict:
        """Converts a failed request into a structured dict for the raw response archive."""
        payload = {"error": str(exc), "method": method, "endpoint": endpoint}
        match = _REQUEST_FAILED_PATTERN.match(str(exc))
        if match:
            payload["status_code"] = int(match.group(1))
            body_text = match.group(2)
            try:
                payload["response_body"] = json.loads(body_text)
            except ValueError:
                payload["response_body"] = body_text
        return payload

    @classmethod
    async def _record_failure(cls, exc: Exception, method: str, endpoint: str) -> None:
        """Archives the failed response and records a warning for the current poll."""
        try:
            from app.fetcher import save_raw_response, current_poll_updates
            await save_raw_response(f"{endpoint}_error", cls._build_error_payload(exc, method, endpoint))
            updates = current_poll_updates.get()
            if isinstance(updates, dict) and isinstance(updates.get("warnings"), list):
                updates["warnings"].append(f"{method} {endpoint} failed: {exc}")
        except Exception as archive_exc:
            _LOGGER.warning(f"Failed to archive error response for {endpoint}: {archive_exc}")

    async def request_json(self, method: str, endpoint: str, *args, **kwargs) -> dict:
        try:
            response = await super().request_json(method, endpoint, *args, **kwargs)
        except Exception as exc:
            await self._record_failure(exc, method, endpoint)
            raise

        try:
            from app.fetcher import save_raw_response
            await save_raw_response(endpoint, response)
        except Exception as exc:
            _LOGGER.warning(f"Failed to archive raw response for {endpoint}: {exc}")

        # Intercept trips endpoint to patch missing summary keys
        if "trips" in endpoint and isinstance(response, dict) and "payload" in response:
            payload = response.get("payload")
            if payload and "trips" in payload and isinstance(payload["trips"], list):
                for trip in payload["trips"]:
                    summary = trip.get("summary")
                    if isinstance(summary, dict):
                        # Inject missing keys required by pytoyoda's strict Pydantic model
                        missing_keys = [
                            "durationIdle",
                            "countries",
                            "maxSpeed",
                            "lengthOverspeed",
                            "durationOverspeed",
                            "lengthHighway",
                            "durationHighway"
                        ]
                        for key in missing_keys:
                            summary.setdefault(key, None)

        # Intercept vehicle/guid endpoint to patch missing remoteDisplay key
        if "vehicle/guid" in endpoint and isinstance(response, dict) and "payload" in response:
            payload = response.get("payload")
            if isinstance(payload, list):
                for vehicle in payload:
                    if isinstance(vehicle, dict):
                        vehicle.setdefault("remoteDisplay", None)

        return response
