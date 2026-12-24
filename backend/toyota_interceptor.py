import contextvars
import functools
import hashlib
import hmac
import inspect
import json
import logging
import re
from typing import Any

from pydantic import ConfigDict, Field
from pytoyoda.api import Api
from pytoyoda.controller import Controller
from pytoyoda.models.endpoints.climate import RemoteClimateControlPayloadModel
from pytoyoda.models.endpoints.common import StatusModel
from pytoyoda.models.endpoints.trips import (
    TripDetailResponseModel,
    TripsModel,
    TripsResponseModel,
    _BehaviourModel,
    _TripModel,
)
from pytoyoda.models.vehicle import Vehicle

from .config import config_manager
from .raw_archive import current_poll_updates, raw_archive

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

# OneApp OS headers required by the Toyota EU API gateway (APIGW-403 "Missing required
# field: x-osname" since 2026-12-16): header -> (config key, fallback). A configured value
# overrides pytoyoda's; the fallback is only used when pytoyoda does not send the header.
DEFAULT_OS_HEADERS = {
    "x-osname": ("os_name", "Android"),
    "x-osversion": ("os_version", "14"),
}

# Minimum OneApp version accepted by the Toyota EU API gateway (APIGW-403
# "2.14.0 is not allowed"). pytoyoda's CLIENT_VERSION is raised to at least this
# value; newer upstream versions are kept. Matches com.toyota.oneapp.eu 2.26.1.
DEFAULT_MIN_APP_VERSION = "2.26.1"

# pytoyoda raises ToyotaApiError(f"Request Failed. {status_code}, {response.text}.")
_REQUEST_FAILED_PATTERN = re.compile(r"^Request Failed\. (\d{3}), (.*)\.$", re.DOTALL)

_HAS_PREPARE_HEADERS = hasattr(Controller, "_prepare_headers")
if not _HAS_PREPARE_HEADERS:
    _LOGGER.warning(
        "pytoyoda Controller has no _prepare_headers(); falling back to request_raw() "
        "header injection for x-osname/x-osversion/x-appversion."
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


class PayloadStatusModel(StatusModel):
    """Preserves payload.return_code on endpoints where pytoyoda parses into bare StatusModel."""

    payload: RemoteClimateControlPayloadModel | None = None


class ExtendedBehaviourModel(_BehaviourModel):
    """Preserves GPS tags and evaluation fields that pytoyoda's _BehaviourModel omits."""

    model_config = ConfigDict(extra="allow")

    lat: float | None = None
    lon: float | None = None
    index_in_points: int | None = Field(alias="indexInPoints", default=None)
    good: bool | None = None
    diagnostic_msg: int | None = Field(alias="diagnosticMsg", default=None)
    coaching_msg: int | None = Field(alias="coachingMsg", default=None)
    severity: float | None = None
    priority: bool | None = None
    context: dict[str, Any] | None = None


class ExtendedTripModel(_TripModel):
    """Trip model carrying ExtendedBehaviourModel items."""

    model_config = ConfigDict(extra="allow")

    behaviours: list[ExtendedBehaviourModel] | None = None


class ExtendedTripsModel(TripsModel):
    """Trips list payload carrying ExtendedTripModel items."""

    trips: list[ExtendedTripModel] | None = None


class ExtendedTripsResponseModel(TripsResponseModel):
    """Trips list response preserving full behaviour metadata."""

    payload: ExtendedTripsModel | None = None


class ExtendedTripDetailResponseModel(TripDetailResponseModel):
    """Single-trip detail response preserving full behaviour metadata."""

    payload: ExtendedTripModel | None = None


_MODEL_OVERRIDES = {
    StatusModel: PayloadStatusModel,
    TripsResponseModel: ExtendedTripsResponseModel,
    TripDetailResponseModel: ExtendedTripDetailResponseModel,
}

_active_trip_details: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "_active_trip_details", default=None
)

_orig_request_and_parse = getattr(Api._request_and_parse, "__wrapped__", Api._request_and_parse)


@functools.wraps(_orig_request_and_parse)
async def _patched_request_and_parse(self, model, method: str, endpoint: str, **kwargs):
    effective_model = _MODEL_OVERRIDES.get(model, model)
    parsed = await _orig_request_and_parse(self, effective_model, method, endpoint, **kwargs)
    if model is TripDetailResponseModel and getattr(parsed, "payload", None) is not None:
        details = _active_trip_details.get()
        if details is not None and getattr(parsed.payload, "id", None) is not None:
            details[str(parsed.payload.id)] = parsed.payload
    return parsed


Api._request_and_parse = _patched_request_and_parse


def _has_behaviour_location(behaviours) -> bool:
    return any(
        (getattr(b, "lat", None) is not None and getattr(b, "lon", None) is not None)
        or getattr(b, "index_in_points", None) is not None
        for b in (behaviours or [])
    )


def _merge_trip_detail(trip: Any, detail: Any) -> None:
    """Copies detail-endpoint behaviours onto trip when the list response omitted them or their coordinates."""
    detail_behaviours = getattr(detail, "behaviours", None)
    if detail_behaviours is None:
        return
    list_behaviours = getattr(trip, "behaviours", None)
    if not list_behaviours or (
        _has_behaviour_location(detail_behaviours) and not _has_behaviour_location(list_behaviours)
    ):
        trip.behaviours = detail_behaviours


if hasattr(Vehicle, "_load_routes"):
    _orig_load_routes = getattr(Vehicle._load_routes, "__wrapped__", Vehicle._load_routes)

    @functools.wraps(_orig_load_routes)
    async def _patched_load_routes(self, trips):
        details: dict[str, Any] = {}
        token = _active_trip_details.set(details)
        orig_mock_get_details = None
        if not isinstance(getattr(self, "_api", None), Api) and hasattr(self._api, "get_trip_details"):
            orig_mock_get_details = self._api.get_trip_details

            async def _recording_get_trip_details(vin, trip_id):
                resp = await orig_mock_get_details(vin, trip_id)
                if getattr(resp, "payload", None) is not None:
                    details[str(trip_id)] = resp.payload
                return resp

            self._api.get_trip_details = _recording_get_trip_details
        try:
            await _orig_load_routes(self, trips)
        finally:
            if orig_mock_get_details is not None:
                self._api.get_trip_details = orig_mock_get_details
            _active_trip_details.reset(token)

        for trip in trips or []:
            trip_id = getattr(trip, "id", None)
            detail = details.get(str(trip_id)) if trip_id is not None else None
            if detail is not None:
                _merge_trip_detail(trip, detail)

    Vehicle._load_routes = _patched_load_routes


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

    @staticmethod
    def _get_header_case_insensitive(headers: dict, key: str) -> str | None:
        """Returns the value of a header regardless of its key's case, or None."""
        if not isinstance(headers, dict):
            return None
        return next((v for k, v in headers.items() if str(k).lower() == key.lower()), None)

    @staticmethod
    def _drop_shadowed_headers(headers: dict, preferred: dict) -> None:
        """Removes headers that differ only in case from a key in preferred, so each header is sent once."""
        preferred_keys = {str(key).lower(): key for key in preferred}
        for key in list(headers):
            if preferred_keys.get(str(key).lower(), key) != key:
                del headers[key]

    @staticmethod
    def _parse_version(value: Any) -> tuple[int, ...] | None:
        """Parses a dotted numeric version such as "2.14.0" into (2, 14, 0)."""
        if value is None:
            return None
        parts = str(value).strip().split(".")
        if not parts or not all(part.isdigit() for part in parts):
            return None
        return tuple(int(part) for part in parts)

    @staticmethod
    def _compute_client_ref(app_version: str, uuid: str) -> str:
        """Computes x-client-ref the same way pytoyoda does: HMAC-SHA256(key=app version, msg=uuid)."""
        return hmac.new(app_version.encode("utf-8"), uuid.encode("utf-8"), hashlib.sha256).hexdigest()

    def _apply_oneapp_headers(self, headers: dict, additional_headers: dict | None = None) -> dict:
        """Injects the OneApp OS/app-version headers plus any configured extra headers.

        x-client-ref is an HMAC of x-appversion keyed with the user's UUID, so whenever
        x-appversion changes it is recomputed (unless explicitly supplied) to keep both paired.
        """
        toyota_cfg = config_manager.settings.get("toyota_api")
        if not isinstance(toyota_cfg, dict):
            toyota_cfg = {}
        if not isinstance(additional_headers, dict):
            additional_headers = {}

        self._drop_shadowed_headers(headers, additional_headers)
        initial_app_version = self._get_header_case_insensitive(headers, "x-appversion")
        initial_client_ref = self._get_header_case_insensitive(headers, "x-client-ref")

        for header, (cfg_key, default) in DEFAULT_OS_HEADERS.items():
            configured = str(toyota_cfg.get(cfg_key) or "").strip()
            caller_value = self._get_header_case_insensitive(additional_headers, header) is not None
            self._set_header_case_insensitive(
                headers, header, configured or default, overwrite=bool(configured) and not caller_value
            )

        explicit_app_version = str(toyota_cfg.get("app_version") or "").strip()
        min_app_version = str(toyota_cfg.get("min_app_version") or DEFAULT_MIN_APP_VERSION).strip()
        caller_app_version = self._get_header_case_insensitive(additional_headers, "x-appversion") is not None

        if explicit_app_version:
            self._set_header_case_insensitive(headers, "x-appversion", explicit_app_version, overwrite=True)
        elif not caller_app_version and min_app_version:
            current = self._parse_version(initial_app_version)
            minimum = self._parse_version(min_app_version)
            if initial_app_version is None or (minimum is not None and (current is None or current < minimum)):
                self._set_header_case_insensitive(headers, "x-appversion", min_app_version, overwrite=True)

        extra_headers = toyota_cfg.get("extra_headers")
        if not isinstance(extra_headers, dict):
            extra_headers = {}
        for key, value in extra_headers.items():
            if key and value not in (None, ""):
                self._set_header_case_insensitive(headers, str(key), value, overwrite=True)

        final_app_version = self._get_header_case_insensitive(headers, "x-appversion")
        explicit_client_ref = any(
            self._get_header_case_insensitive(source, "x-client-ref") not in (None, "")
            for source in (additional_headers, extra_headers)
        )
        if final_app_version and not explicit_client_ref:
            uuid = (
                getattr(self, "_uuid", None)
                or self._get_header_case_insensitive(headers, "x-guid")
                or self._get_header_case_insensitive(headers, "guid")
            )
            if uuid and (
                final_app_version != initial_app_version or caller_app_version or initial_client_ref is None
            ):
                self._set_header_case_insensitive(
                    headers, "x-client-ref", self._compute_client_ref(str(final_app_version), str(uuid)), overwrite=True
                )
        return headers

    def _prepare_headers(self, *args, **kwargs) -> dict:
        additional_headers = args[1] if len(args) >= 2 else kwargs.get("additional_headers")
        headers = super()._prepare_headers(*args, **kwargs)
        return self._apply_oneapp_headers(headers, additional_headers if isinstance(additional_headers, dict) else None)

    if not _HAS_PREPARE_HEADERS:
        async def request_raw(self, method, endpoint, vin=None, body=None, params=None, headers=None, **kwargs):
            """Fallback for pytoyoda versions without _prepare_headers()."""
            caller_headers = dict(headers or {})
            merged_headers = self._apply_oneapp_headers(dict(caller_headers), caller_headers)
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
            await raw_archive.save_raw_response(f"{endpoint}_error", cls._build_error_payload(exc, method, endpoint))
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
            await raw_archive.save_raw_response(endpoint, response)
        except Exception as exc:
            _LOGGER.warning(f"Failed to archive raw response for {endpoint}: {exc}")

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
