"""FastAPI integration of /api/vehicles/{vin}/commands/* (validation and status code mapping)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from pytoyoda.exceptions import ToyotaApiError

from backend.cache_manager import vehicle_cache
from backend.command_service import command_service
from toyota_fakes import VIN, FakeFetcher, build_api, build_vehicle, climate_ack, status_ok

BASE = f"/api/vehicles/{VIN}/commands"


@pytest.fixture
def toyota(monkeypatch):
    """Points the shared command service at a fake Toyota account with one vehicle."""

    def use(api, vehicles=None, **kwargs):
        fetcher = FakeFetcher(vehicles if vehicles is not None else [build_vehicle(api=api)], **kwargs)
        monkeypatch.setattr(command_service, "fetcher_service", fetcher)
        return fetcher

    return use


@pytest.mark.asyncio
async def test_lock_returns_accepted_with_updated_vehicle(client, remote, toyota):
    await vehicle_cache.write_vehicles(
        [{"vin": VIN, "status": {"doors": {"front_left": {"closed": True, "locked": False}}}}], None
    )
    api = build_api(send_command=status_ok())
    toyota(api)

    response = await client.post(f"{BASE}/lock", json={"action": "lock"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "accepted" and body["auto_refresh_seconds"] is None
    assert body["vehicle"]["status"]["doors"]["front_left"]["locked"] is True
    assert "Doors lock" in body["message"]


@pytest.mark.asyncio
async def test_climate_and_refresh_routes(client, remote, toyota):
    api = build_api(send_climate_control_command=climate_ack(), refresh_climate_status=status_ok())
    toyota(api)

    start = await client.post(
        f"{BASE}/climate",
        json={
            "command": "start",
            "temperature_c": 21.5,
            "duration": 10,
            "steering_heater": True,
            "seat_heaters": {"driver_seat": "medium"},
            "save_settings": True,
        },
    )
    refresh = await client.post(f"{BASE}/refresh", json={"target": "climate"})

    assert start.status_code == 200 and refresh.status_code == 200
    request = api.send_climate_control_command.await_args.args[1]
    assert request.model_dump(by_alias=True, exclude_none=True) == {
        "command": "start",
        "duration": 10,
        "temperature": {"unit": "C", "value": 21.5},
        "heatingOptions": {"steeringHeater": "on"},
        "seatOptions": {"driverSeat": "medium"},
        "saveSettings": True,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path, body",
    [
        ("lock", {"action": "open"}),
        ("lock", {"action": "lock", "target": "hood"}),
        ("climate", {"command": "start", "temperature_c": 31}),
        ("climate", {"command": "start", "temperature_c": 14.5}),
        ("climate", {"command": "start", "duration": 0}),
        ("climate", {"command": "start", "duration": 61}),
        ("climate", {"command": "start", "seat_heaters": {"driver_seat": "max"}}),
        ("climate", {"command": "start", "seat_heaters": {"middle_seat": "low"}}),
        ("climate", {"command": "pause"}),
        ("refresh", {"target": "engine"}),
    ],
)
async def test_invalid_bodies_are_rejected_with_422(client, remote, toyota, path, body):
    api = build_api()
    toyota(api)
    response = await client.post(f"{BASE}/{path}", json=body)
    assert response.status_code == 422
    api.send_command.assert_not_awaited()


@pytest.mark.asyncio
async def test_write_back_disabled_returns_403(client, remote, toyota):
    remote["enabled"] = False
    fetcher = toyota(build_api())
    response = await client.post(f"{BASE}/lock", json={"action": "unlock"})
    assert response.status_code == 403
    assert "disabled" in response.json()["detail"]
    assert fetcher.suffixes == []


@pytest.mark.asyncio
async def test_unknown_vehicle_returns_404(client, remote, toyota):
    toyota(build_api(), vehicles=[])
    response = await client.post(f"{BASE}/lock", json={"action": "lock"})
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_rejected_command_returns_400_with_toyota_details(client, remote, toyota):
    toyota(build_api(send_climate_control_command=climate_ack("600000")))
    response = await client.post(f"{BASE}/climate", json={"command": "start"})
    assert response.status_code == 400
    assert "600000" in response.json()["detail"]


@pytest.mark.asyncio
async def test_command_in_flight_returns_409(client, remote, toyota):
    toyota(build_api())
    lock = command_service._vin_locks.setdefault(VIN, asyncio.Lock())
    await lock.acquire()
    try:
        response = await client.post(f"{BASE}/lock", json={"action": "lock"})
    finally:
        lock.release()
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_toyota_api_failure_returns_502(client, remote, toyota):
    api = build_api()
    api.send_command.side_effect = ToyotaApiError("Request Failed. 500, upstream.")
    toyota(api)
    response = await client.post(f"{BASE}/lock", json={"action": "lock"})
    assert response.status_code == 502
    assert "Toyota API error" in response.json()["detail"]


@pytest.mark.asyncio
async def test_unexpected_error_returns_500(client, remote, caplog):
    with patch.object(command_service, "execute", AsyncMock(side_effect=RuntimeError("kaboom"))):
        response = await client.post(f"{BASE}/refresh", json={"target": "status"})
    assert response.status_code == 500
    assert "kaboom" in caplog.text and "kaboom" not in response.json()["detail"]
