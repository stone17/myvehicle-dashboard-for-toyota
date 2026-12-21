"""Validated request bodies of remote commands, shared by the REST API and the MQTT command topic."""

from typing import Dict, Literal, Optional

from pydantic import BaseModel, Field

from .command_service import (
    CLIMATE_DURATION_LIMITS_MIN,
    CLIMATE_TEMPERATURE_LIMITS_C,
    BaseRemoteCommand,
    ClimateRemoteCommand,
    LockRemoteCommand,
    RefreshRemoteCommand,
)

SeatRole = Literal["driver_seat", "passenger_seat", "rear_driver_seat", "rear_passenger_seat"]
SeatLevel = Literal["off", "low", "medium", "high"]


class LockCommandRequest(BaseModel):
    action: Literal["lock", "unlock"]
    target: Literal["doors", "trunk"] = "doors"

    def to_command(self) -> BaseRemoteCommand:
        return LockRemoteCommand(self.action, self.target)


class ClimateCommandRequest(BaseModel):
    command: Literal["start", "stop"]
    temperature_c: Optional[float] = Field(
        default=None, ge=CLIMATE_TEMPERATURE_LIMITS_C[0], le=CLIMATE_TEMPERATURE_LIMITS_C[1]
    )
    duration: Optional[int] = Field(default=None, ge=CLIMATE_DURATION_LIMITS_MIN[0], le=CLIMATE_DURATION_LIMITS_MIN[1])
    front_defroster: Optional[bool] = None
    rear_defogger: Optional[bool] = None
    steering_heater: Optional[bool] = None
    seat_heaters: Optional[Dict[SeatRole, SeatLevel]] = None
    save_settings: bool = False

    def to_command(self) -> BaseRemoteCommand:
        return ClimateRemoteCommand(
            self.command,
            temperature_c=self.temperature_c,
            duration=self.duration,
            heating={
                "front_defroster": self.front_defroster,
                "rear_defogger": self.rear_defogger,
                "steering_heater": self.steering_heater,
            },
            seat_heaters=self.seat_heaters,
            save_settings=self.save_settings,
        )


class RefreshCommandRequest(BaseModel):
    target: Literal["status", "climate"]

    def to_command(self) -> BaseRemoteCommand:
        return RefreshRemoteCommand(self.target)


# C-struct-like mapping of MQTT command names to the request model and its fixed fields.
MQTT_REMOTE_COMMANDS: Dict[str, Dict] = {
    "door_lock": {"model": LockCommandRequest, "fields": {"action": "lock", "target": "doors"}},
    "door_unlock": {"model": LockCommandRequest, "fields": {"action": "unlock", "target": "doors"}},
    "trunk_lock": {"model": LockCommandRequest, "fields": {"action": "lock", "target": "trunk"}},
    "trunk_unlock": {"model": LockCommandRequest, "fields": {"action": "unlock", "target": "trunk"}},
    "climate_start": {"model": ClimateCommandRequest, "fields": {"command": "start"}},
    "climate_stop": {"model": ClimateCommandRequest, "fields": {"command": "stop"}},
}
CLIMATE_MQTT_OPTIONS = (
    "temperature_c",
    "duration",
    "front_defroster",
    "rear_defogger",
    "steering_heater",
    "seat_heaters",
    "save_settings",
)


def build_mqtt_command(payload: dict) -> BaseRemoteCommand:
    """Validates an MQTT command payload; raises KeyError/ValidationError on bad input."""
    spec = MQTT_REMOTE_COMMANDS[payload["command"]]
    options = {}
    if payload["command"] == "climate_start":
        options = {key: payload[key] for key in CLIMATE_MQTT_OPTIONS if key in payload}
    return spec["model"](**options, **spec["fields"]).to_command()
