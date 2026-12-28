"""Opt-in write-back actuation of Toyota vehicles (door/trunk locks, climate, status wake-ups).

Every command is gated by the ``remote_control`` settings before a Toyota session is opened,
serialized per VIN, applied optimistically to the vehicle cache and followed by an optional
delayed, targeted refresh of only the affected endpoints.
"""

import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional, Tuple

import httpx
from pytoyoda.exceptions import (
    ToyotaActionNotSupportedError,
    ToyotaApiError,
    ToyotaInvalidUsernameError,
    ToyotaLoginError,
)
from pytoyoda.models.endpoints.climate import (
    HeatingOptionsModel,
    SeatOptionsModel,
    V2RemoteClimateControlRequestModel,
)
from pytoyoda.models.endpoints.command import CommandType
from pytoyoda.models.endpoints.common import UnitValueModel

from . import time_utils
from .auth import auth_manager
from .cache_manager import vehicle_cache
from .config import config_manager
from .fetcher import fetcher_service as default_fetcher_service
from .vehicle_capabilities import (
    CAPABILITY_FLAGS,
    HEATING_KEYS,
    SEAT_HEATER_KEYS,
    SEAT_HEATER_LEVELS,
    CapabilityInspector,
)
from .vehicle_parser import VehicleParser

_LOGGER = logging.getLogger(__name__)

ACCEPTED_RETURN_CODE = "000000"
# Only explicit failure strings reject; unknown status text is left to errors/code/return_code checks.
FAILED_STATUS_VALUES = frozenset({"error", "failed", "failure", "rejected"})
REFRESH_DELAY_LIMITS = (5, 120)
CLIMATE_TEMPERATURE_LIMITS_C = (15.0, 30.0)
CLIMATE_DURATION_LIMITS_MIN = (1, 60)

# Human-readable descriptions of Toyota remote-command return codes. Toyota does not document these
# codes; the descriptions name the usual causes, and Toyota's own status messages are appended.
TOYOTA_RETURN_CODES: Dict[str, str] = {
    ACCEPTED_RETURN_CODE: "Command accepted by the vehicle.",
    "118003": "The vehicle rejected the command (usually a door, the trunk or the hood is open, "
    "or the vehicle is not locked).",
    "200000": "The vehicle cannot execute the command right now (usually the ignition is on, the key is "
    "inside the vehicle or another remote command is still running).",
    "600000": "Remote climate is unavailable right now (usually climate is already active, the battery or "
    "fuel level is too low, or the vehicle is in use).",
}


# --- Domain exceptions (each carries the HTTP status the API router answers with) --------------


class RemoteCommandError(Exception):
    """Base class of remote command failures."""

    http_status = 500


class RemoteControlDisabledError(RemoteCommandError):
    http_status = 403


class VehicleNotFoundError(RemoteCommandError):
    http_status = 404


class CommandConflictError(RemoteCommandError):
    http_status = 409


class CommandPreconditionError(RemoteCommandError):
    http_status = 400


class UpstreamCommandError(RemoteCommandError):
    http_status = 502


# --- Commands ----------------------------------------------------------------------------------


class BaseRemoteCommand(ABC):
    """One remote action: permission, capability check, Toyota call, optimistic cache update, refresh."""

    name: str = ""
    permission_key: str = ""
    refresh_endpoints: Tuple[str, ...] = ()
    success_message: str = "Command accepted by the vehicle."

    def check_capability(self, inspector) -> None:
        """Raises CommandPreconditionError when the vehicle does not support the command."""

    @abstractmethod
    async def send(self, vehicle) -> None:
        """Sends the command; raises CommandPreconditionError when Toyota rejects it."""

    def apply_optimistic(self, vehicle_dict: dict, now_iso: str) -> None:
        """Reflects the expected outcome in the cached vehicle dict until the targeted refresh runs."""

    @staticmethod
    def toyota_messages(response) -> str:
        """Joins Toyota's status.messages descriptions (if any) into one string."""
        status = getattr(response, "status", None)
        messages = getattr(status, "messages", None) or []
        texts = []
        for message in messages:
            text = getattr(message, "detailed_description", None) or getattr(message, "description", None)
            code = getattr(message, "response_code", None)
            if text:
                texts.append(f"{text} ({code})" if code else text)
        return "; ".join(texts)

    @classmethod
    def raise_rejected(cls, code: Optional[str], response) -> None:
        description = TOYOTA_RETURN_CODES.get(code or "", "The vehicle rejected the command.")
        details = cls.toyota_messages(response) or getattr(response, "message", None) or ""
        code_text = f" (Toyota code {code})" if code else ""
        raise CommandPreconditionError(f"{description}{code_text}{f' {details}' if details else ''}".strip())

    @classmethod
    def check_status_model(cls, response) -> None:
        """A StatusModel is rejected when it lists errors, carries an HTTP error code, or reports an explicit failure status."""
        errors = getattr(response, "errors", None)
        code = getattr(response, "code", None)
        status = getattr(response, "status", None)
        failed_status = isinstance(status, str) and status.strip().lower() in FAILED_STATUS_VALUES
        if errors or (isinstance(code, int) and code >= 400) or failed_status:
            details = "; ".join(str(error) for error in errors) if errors else ""
            status_detail = getattr(response, "message", None) or (f"status={status}" if failed_status else "")
            _LOGGER.error(f"Toyota rejected remote command: status={status}, code={code}, errors={errors}")
            raise CommandPreconditionError(
                " ".join(
                    part
                    for part in (
                        "The vehicle rejected the command.",
                        details,
                        status_detail,
                        cls.toyota_messages(response),
                    )
                    if part
                )
            )

    @classmethod
    def check_return_code(cls, response, required: bool) -> None:
        """Verifies payload.return_code == "000000" (a missing code only fails when required)."""
        payload = getattr(response, "payload", None)
        if isinstance(payload, dict):
            code = payload.get("return_code") if "return_code" in payload else payload.get("returnCode")
        else:
            code = getattr(payload, "return_code", None) if payload is not None else None
        if code == ACCEPTED_RETURN_CODE or (code is None and not required):
            return
        _LOGGER.error(f"Toyota returned code {code} for remote command: {cls.toyota_messages(response)}")
        cls.raise_rejected(code, response)


class LockRemoteCommand(BaseRemoteCommand):
    """Locks or unlocks the doors or the trunk."""

    permission_key = "allow_locks"
    refresh_endpoints = ("status",)

    # C-struct-like command specification: (action, target) -> (command name, pytoyoda command type).
    COMMANDS: Dict[Tuple[str, str], Tuple[str, CommandType]] = {
        ("lock", "doors"): ("door_lock", CommandType.DOOR_LOCK),
        ("unlock", "doors"): ("door_unlock", CommandType.DOOR_UNLOCK),
        ("lock", "trunk"): ("trunk_lock", CommandType.TRUNK_LOCK),
        ("unlock", "trunk"): ("trunk_unlock", CommandType.TRUNK_UNLOCK),
    }
    CAPABILITY_KEYS = {"doors": "door_lock", "trunk": "trunk_lock"}

    def __init__(self, action: str, target: str = "doors"):
        if (action, target) not in self.COMMANDS:
            raise ValueError(f"Unsupported lock command: {action} {target}")
        self.action = action
        self.target = target
        self.name, self.command_type = self.COMMANDS[(action, target)]
        self.success_message = f"{target.capitalize()} {action} command accepted by the vehicle."

    def check_capability(self, inspector) -> None:
        if inspector.explicitly_unsupported(CAPABILITY_FLAGS[self.CAPABILITY_KEYS[self.target]]):
            raise CommandPreconditionError(f"This vehicle does not support remote {self.target} {self.action}.")

    async def send(self, vehicle) -> None:
        response = await vehicle.post_command(self.command_type)
        self.check_status_model(response)
        self.check_return_code(response, required=False)

    def apply_optimistic(self, vehicle_dict: dict, now_iso: str) -> None:
        status = vehicle_dict.setdefault("status", {})
        locked = self.action == "lock"
        reported = status.get("reported") or {}
        if self.target == "trunk":
            status["trunk_locked"] = locked
        else:
            for door in (status.get("doors") or {}).values():
                door["locked"] = locked
            for door in (reported.get("doors") or {}).values():
                if door.get("locked") is not None:
                    door["locked"] = locked
            if "trunk_locked" in status:
                status["trunk_locked"] = locked
        trunk = reported.get("trunk") or {}
        if trunk.get("locked") is not None:
            trunk["locked"] = locked
        status["last_update_timestamp"] = now_iso


class ClimateRemoteCommand(BaseRemoteCommand):
    """Starts (with bundled temperature, defroster, steering wheel and seat heater options) or stops climate."""

    permission_key = "allow_climate"
    refresh_endpoints = ("climate_status", "climate_settings")

    def __init__(
        self,
        command: str,
        temperature_c: Optional[float] = None,
        duration: Optional[int] = None,
        heating: Optional[Dict[str, Optional[bool]]] = None,
        seat_heaters: Optional[Dict[str, str]] = None,
        save_settings: bool = False,
    ):
        if command not in ("start", "stop"):
            raise ValueError(f"Unsupported climate command: {command}")
        self.command = command
        self.name = f"climate_{command}"
        self.success_message = f"Climate {command} command accepted by the vehicle."
        # C-struct-like bundle of the requested climate settings (None = keep the vehicle's value).
        self.settings: Dict[str, Any] = {
            "temperature_c": None if temperature_c is None else round(float(temperature_c), 1),
            "duration": duration,
            "heating": {key: value for key, value in (heating or {}).items() if key in HEATING_KEYS and value is not None},
            "seat_heaters": {
                key: level
                for key, level in (seat_heaters or {}).items()
                if key in SEAT_HEATER_KEYS and level in SEAT_HEATER_LEVELS
            },
            "save_settings": bool(save_settings),
        }

    def check_capability(self, inspector) -> None:
        if not inspector.climate_capable():
            raise CommandPreconditionError("This vehicle does not support remote climate control.")

    def build_request(self) -> V2RemoteClimateControlRequestModel:
        if self.command == "stop":
            return V2RemoteClimateControlRequestModel(command="stop")
        settings = self.settings
        fields: Dict[str, Any] = {"command": "start", "save_settings": settings["save_settings"]}
        if settings["duration"] is not None:
            fields["duration"] = settings["duration"]
        if settings["temperature_c"] is not None:
            fields["temperature"] = UnitValueModel(value=settings["temperature_c"], unit="C")
        if settings["heating"]:
            fields["heating_options"] = HeatingOptionsModel(
                **{key: "on" if value else "off" for key, value in settings["heating"].items()}
            )
        if settings["seat_heaters"]:
            fields["seat_options"] = SeatOptionsModel(**settings["seat_heaters"])
        return V2RemoteClimateControlRequestModel(**fields)

    async def send(self, vehicle) -> None:
        response = await vehicle.set_climate(self.build_request())
        self.check_status_model(response)
        self.check_return_code(response, required=True)

    def apply_optimistic(self, vehicle_dict: dict, now_iso: str) -> None:
        climate = vehicle_dict.setdefault("climate", {})
        starting = self.command == "start"
        climate.update({"available": True, "status": "starting" if starting else "stopping", "is_on": starting})
        climate["updated_at"] = now_iso
        if not starting:
            return
        climate["using_preset"] = False
        targets = [climate]
        if self.settings["save_settings"]:
            targets.append(climate.setdefault("preset", {}))
        for target in targets:
            if self.settings["temperature_c"] is not None:
                target["target_temp_c"] = self.settings["temperature_c"]
            if self.settings["duration"] is not None:
                target["duration_minutes"] = self.settings["duration"]
            target.setdefault("heating", {}).update(self.settings["heating"])
            target.setdefault("seat_heaters", {}).update(self.settings["seat_heaters"])


class RefreshRemoteCommand(BaseRemoteCommand):
    """Wakes the vehicle to refresh its lock status or climate status (uses 12V battery and airtime)."""

    # C-struct-like refresh specification: target -> name, permission key and refreshed endpoints.
    TARGETS: Dict[str, Dict[str, Any]] = {
        "status": {"name": "refresh_status", "permission_key": "allow_locks", "endpoints": ("status",)},
        "climate": {
            "name": "refresh_climate",
            "permission_key": "allow_climate",
            "endpoints": ("climate_status", "climate_settings"),
        },
    }

    def __init__(self, target: str):
        if target not in self.TARGETS:
            raise ValueError(f"Unsupported refresh target: {target}")
        spec = self.TARGETS[target]
        self.target = target
        self.name = spec["name"]
        self.permission_key = spec["permission_key"]
        self.refresh_endpoints = spec["endpoints"]
        self.success_message = f"Vehicle {target} refresh requested."

    def check_capability(self, inspector) -> None:
        if self.target == "climate" and not inspector.climate_capable():
            raise CommandPreconditionError("This vehicle does not support remote climate control.")

    async def send(self, vehicle) -> None:
        response = (
            await vehicle.refresh_status() if self.target == "status" else await vehicle.refresh_climate_status()
        )
        self.check_status_model(response)
        self.check_return_code(response, required=False)


# --- Service -------------------------------------------------------------------------------------


class ToyotaCommandService:
    """Executes remote commands: permission gate, per-VIN serialization, cache/MQTT sync, delayed refresh."""

    def __init__(self, fetcher_service=None):
        # The fetcher owns the authenticated MyT session (PatchedController headers, raw response archive).
        self.fetcher_service = fetcher_service or default_fetcher_service
        self._vin_locks: Dict[str, asyncio.Lock] = {}
        self._vin_generations: Dict[str, int] = {}
        self._vin_refresh_tasks: Dict[str, asyncio.Task] = {}
        self._background_tasks: set = set()

    @staticmethod
    def remote_settings() -> dict:
        return config_manager.settings.get("remote_control") or {}

    @classmethod
    def check_permissions(cls, command: BaseRemoteCommand) -> None:
        if auth_manager.allow_unsecure:
            text = auth_manager.login_off_text
            raise RemoteControlDisabledError(
                f"Remote vehicle control is refused while {text['reason']} (login wall disabled). {text['hint']}."
            )
        settings = cls.remote_settings()
        if settings.get("enabled") is not True:
            raise RemoteControlDisabledError("Remote vehicle control is disabled. Enable it on the Settings page.")
        if settings.get(command.permission_key) is not True:
            raise RemoteControlDisabledError(
                f"Remote control for '{command.name}' is disabled ({command.permission_key}) on the Settings page."
            )

    @classmethod
    def refresh_delay(cls) -> Optional[int]:
        """Clamped delay of the post-command refresh, or None when auto refresh is off."""
        settings = cls.remote_settings()
        if settings.get("auto_refresh_after_command", True) is not True:
            return None
        try:
            delay = int(settings.get("refresh_delay_seconds", 15))
        except (TypeError, ValueError) as e:
            _LOGGER.warning(f"Invalid refresh_delay_seconds ({e}); using 15 seconds.")
            delay = 15
        return max(REFRESH_DELAY_LIMITS[0], min(REFRESH_DELAY_LIMITS[1], delay))

    @staticmethod
    async def _find_vehicle(client, vin: str):
        vehicle = next((v for v in (await client.get_vehicles() or []) if v and v.vin == vin), None)
        if vehicle is None:
            raise VehicleNotFoundError(f"Vehicle with VIN {vin} not found on this account.")
        return vehicle

    async def _send(self, vin: str, command: BaseRemoteCommand) -> None:
        """Opens a Toyota session, checks the capability and sends the command (Toyota errors -> 502)."""
        try:
            async with self.fetcher_service._authenticated_client(f"cmd_{command.name}") as client:
                if client is None:
                    raise CommandPreconditionError("Credentials not configured.")
                vehicle = await self._find_vehicle(client, vin)
                command.check_capability(CapabilityInspector(vehicle))
                _LOGGER.info(f"Sending remote command '{command.name}' to VIN {vin}.")
                await command.send(vehicle)
        except RemoteCommandError:
            raise
        except ToyotaActionNotSupportedError as e:
            _LOGGER.error(f"Remote command '{command.name}' not supported for VIN {vin}: {e}")
            raise CommandPreconditionError(f"The vehicle does not support this command: {e}") from e
        except (ToyotaApiError, ToyotaLoginError, ToyotaInvalidUsernameError, httpx.HTTPError) as e:
            _LOGGER.error(f"Toyota API error during remote command '{command.name}' for VIN {vin}: {e}")
            raise UpstreamCommandError(f"Toyota API error: {e}") from e

    @staticmethod
    def _now_iso() -> str:
        return time_utils.convert_utc_to_local_aware(
            time_utils.get_naive_utc_now(config_manager), config_manager
        ).isoformat()

    @staticmethod
    async def _publish(mqtt_handler, vehicle_dict: Optional[dict]) -> None:
        if mqtt_handler is None or not vehicle_dict:
            return
        if not (config_manager.settings.get("mqtt") or {}).get("enabled"):
            return
        try:
            await asyncio.to_thread(mqtt_handler.publish, vehicle_dict)
        except Exception as e:
            _LOGGER.error(f"Failed to publish vehicle {vehicle_dict.get('vin')} to MQTT after command: {e}", exc_info=True)

    def _advance_generation(self, vin: str) -> int:
        """Advances the VIN's command generation and cancels any superseded delayed refresh task."""
        generation = self._vin_generations.get(vin, 0) + 1
        self._vin_generations[vin] = generation
        prior = self._vin_refresh_tasks.pop(vin, None)
        if prior is not None and not prior.done():
            prior.cancel()
        return generation

    def _is_generation_current(self, vin: str, generation: Optional[int]) -> bool:
        """True when no newer command has succeeded for this VIN since `generation` was issued."""
        return generation is None or self._vin_generations.get(vin, 0) == generation

    def _is_command_in_flight(self, vin: str) -> bool:
        lock = self._vin_locks.get(vin)
        return lock is not None and lock.locked()

    async def _wait_for_idle(self, vin: str) -> None:
        """Waits until no command is being sent for this VIN.

        The lock is only touched to queue behind the running command and is released without an
        intervening await, so this never makes a new command hit the 409 "in progress" check.
        """
        lock = self._vin_locks.get(vin)
        while lock is not None and lock.locked():
            async with lock:
                pass

    async def execute(self, vin: str, command: BaseRemoteCommand, mqtt_handler=None) -> dict:
        """Runs one command end to end; raises RemoteCommandError subclasses on failure."""
        self.check_permissions(command)
        lock = self._vin_locks.setdefault(vin, asyncio.Lock())
        if lock.locked():
            raise CommandConflictError("Another remote command is already in progress for this vehicle.")

        async with lock:
            await self._send(vin, command)
            generation = self._advance_generation(vin)
            now_iso = self._now_iso()
            try:
                updated = await vehicle_cache.update_vehicle(vin, lambda v: command.apply_optimistic(v, now_iso))
            except Exception as e:
                _LOGGER.error(f"Failed to apply optimistic cache update for VIN {vin}: {e}", exc_info=True)
                updated = None
            await self._publish(mqtt_handler, updated)

        delay = self.refresh_delay()
        if delay is not None:
            self._schedule_refresh(
                vin, self._delayed_targeted_refresh(vin, command, delay, mqtt_handler, generation=generation)
            )
        _LOGGER.info(f"Remote command '{command.name}' accepted for VIN {vin}.")
        return {
            "status": "accepted",
            "message": command.success_message,
            "auto_refresh_seconds": delay,
            "vehicle": updated,
        }

    def _schedule_refresh(self, vin: str, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._background_tasks.add(task)
        self._vin_refresh_tasks[vin] = task

        def _cleanup(finished: asyncio.Task) -> None:
            self._background_tasks.discard(finished)
            if self._vin_refresh_tasks.get(vin) is finished:
                self._vin_refresh_tasks.pop(vin, None)

        task.add_done_callback(_cleanup)

    async def _delayed_targeted_refresh(
        self,
        vin: str,
        command: BaseRemoteCommand,
        delay: float,
        mqtt_handler=None,
        generation: Optional[int] = None,
    ) -> Optional[dict]:
        """Waits, re-reads only the endpoints the command affected and updates that cache slice if still current."""
        try:
            await asyncio.sleep(delay)
            # A command still being sent may be rejected (generation unchanged) or succeed (generation
            # advances and its own refresh takes over), so wait for the outcome instead of guessing.
            await self._wait_for_idle(vin)
            if not self._is_generation_current(vin, generation):
                _LOGGER.info(f"Skipping superseded refresh after '{command.name}' for VIN {vin}.")
                return None
            async with self.fetcher_service._authenticated_client(f"cmd_refresh_{command.name}") as client:
                if client is None:
                    _LOGGER.warning(f"Skipping refresh after '{command.name}': credentials not configured.")
                    return None
                vehicle = await self._find_vehicle(client, vin)
                await vehicle.update(only=list(command.refresh_endpoints))
            parser = VehicleParser(vehicle)
            applied = False

            def apply_if_current(vehicle_dict: dict) -> None:
                nonlocal applied
                if not self._is_command_in_flight(vin) and self._is_generation_current(vin, generation):
                    parser.apply_refreshed_slices(vehicle_dict, command.refresh_endpoints)
                    applied = True

            while True:
                await self._wait_for_idle(vin)
                if not self._is_generation_current(vin, generation):
                    _LOGGER.info(f"Discarding stale refresh after '{command.name}' for VIN {vin} (newer command succeeded).")
                    return None
                updated = await vehicle_cache.update_vehicle(vin, apply_if_current)
                if applied:
                    break
                if updated is None:
                    return None  # cache missing or VIN absent; update_vehicle already logged why
                # A command started while the cache write was queued: wait for its outcome and re-check.
            _LOGGER.info(f"Refreshed {', '.join(command.refresh_endpoints)} for VIN {vin} after '{command.name}'.")
            await self._publish(mqtt_handler, updated)
            return updated
        except asyncio.CancelledError:
            if not self._is_generation_current(vin, generation):
                _LOGGER.info(f"Cancelled superseded refresh after '{command.name}' for VIN {vin}.")
                return None
            raise
        except Exception as e:
            _LOGGER.error(f"Targeted refresh after '{command.name}' failed for VIN {vin}: {e}", exc_info=True)
            return None


command_service = ToyotaCommandService()
