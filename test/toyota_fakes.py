"""Real pytoyoda Vehicle objects backed by a mocked Api, shared by the climate and command tests."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from pytoyoda.models.endpoints.climate import (
    ClimateSettingsResponseModel,
    ClimateStatusResponseModel,
    RemoteClimateControlResponseModel,
)
from pytoyoda.models.endpoints.common import StatusModel
from pytoyoda.models.endpoints.refresh_status import RefreshStatusResponseModel
from pytoyoda.models.endpoints.status import RemoteStatusResponseModel
from pytoyoda.models.endpoints.vehicle_guid import VehicleGuidModel
from pytoyoda.models.vehicle import Vehicle

VIN = "TESTVIN0000000001"

FULL_CAPABILITIES = {
    "extendedCapabilities": {
        "climateCapable": True,
        "vehicleStatus": True,
        "doorLockUnlockCapable": True,
        "trunkLockUnlockCapable": True,
        "frontDriverSeatHeater": True,
        "frontPassengerSeatHeater": True,
    },
    "remoteServiceCapabilities": {"steeringWheelHeaterCapable": True},
}


def vehicle_info(capabilities=None, vin=VIN) -> VehicleGuidModel:
    return VehicleGuidModel.model_validate({"vin": vin, "nickName": "Test Car", **(capabilities or {})})


def climate_status(payload) -> ClimateStatusResponseModel:
    return ClimateStatusResponseModel.model_validate({"status": "success", "payload": payload})


def climate_settings(payload) -> ClimateSettingsResponseModel:
    return ClimateSettingsResponseModel.model_validate({"status": "success", "payload": payload})


def _door(locked, closed=True):
    return {
        "lockStatus": {"status": "locked" if locked else "unlocked"},
        "openStatus": {"status": "closed" if closed else "open"},
    }


def lock_status(locked=True, trunk_locked=True) -> RemoteStatusResponseModel:
    return RemoteStatusResponseModel.model_validate(
        {
            "status": "success",
            "payload": {
                "vin": VIN,
                "leftHandDrive": True,
                "doors": {
                    "driver": _door(locked),
                    "passenger": _door(locked),
                    "rearLeft": _door(locked),
                    "rearRight": _door(locked),
                    "rearBack": _door(trunk_locked),
                    "hood": {"openStatus": {"status": "closed"}},
                },
            },
        }
    )


def status_ok(**fields) -> StatusModel:
    return StatusModel.model_validate({"status": "success", **fields})


def climate_ack(return_code="000000", messages=None) -> RemoteClimateControlResponseModel:
    body = {"payload": {"appRequestNo": "REQ1", "returnCode": return_code}}
    body["status"] = {"messages": messages} if messages else "success"
    return RemoteClimateControlResponseModel.model_validate(body)


def refresh_ack(return_code="000000") -> RefreshStatusResponseModel:
    return RefreshStatusResponseModel.model_validate({"payload": {"returnCode": return_code}})


def build_api(**responses) -> MagicMock:
    """Mocked pytoyoda Api; every endpoint is an AsyncMock (unset ones return None)."""
    api = MagicMock()
    for name in (
        "get_location",
        "get_vehicle_health_status",
        "get_vehicle_electric_status",
        "get_telemetry",
        "get_notifications",
        "get_remote_status",
        "get_service_history",
        "get_climate_settings",
        "get_climate_status",
        "get_trips",
        "send_command",
        "send_climate_control_command",
        "refresh_vehicle_status",
        "refresh_climate_status",
    ):
        setattr(api, name, AsyncMock(return_value=responses.get(name)))
    return api


def build_vehicle(capabilities=FULL_CAPABILITIES, endpoint_data=None, api=None, vin=VIN) -> Vehicle:
    """A real Vehicle; endpoint_data pre-populates _endpoint_data as if update() had run."""
    vehicle = Vehicle(api=api or build_api(), vehicle_info=vehicle_info(capabilities, vin))
    vehicle._endpoint_data.update(endpoint_data or {})
    return vehicle


def fake_client(vehicles):
    """A MyT-like client returning the given vehicles."""
    return SimpleNamespace(get_vehicles=AsyncMock(return_value=vehicles))


class FakeFetcher:
    """Stands in for ToyotaFetcherService._authenticated_client (records the poll suffixes)."""

    def __init__(self, vehicles=None, no_credentials=False):
        self.vehicles = vehicles or []
        self.no_credentials = no_credentials
        self.suffixes = []

    @asynccontextmanager
    async def _authenticated_client(self, poll_suffix):
        self.suffixes.append(poll_suffix)
        yield None if self.no_credentials else fake_client(self.vehicles)
