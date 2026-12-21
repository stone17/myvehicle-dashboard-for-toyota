"""Remote command execution: permission gating, per-VIN serialization, Toyota payloads, cache and refresh."""

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from pytoyoda.exceptions import ToyotaActionNotSupportedError, ToyotaApiError
from pytoyoda.models.endpoints.command import CommandType

from backend.cache_manager import vehicle_cache
from backend.climate_parser import ClimateTelemetryParser
from backend.command_service import (
    ClimateRemoteCommand,
    CommandConflictError,
    CommandPreconditionError,
    LockRemoteCommand,
    RefreshRemoteCommand,
    RemoteControlDisabledError,
    ToyotaCommandService,
    UpstreamCommandError,
    VehicleNotFoundError,
)
from toyota_fakes import (
    FULL_CAPABILITIES,
    VIN,
    FakeFetcher,
    build_api,
    build_vehicle,
    climate_ack,
    climate_status,
    lock_status,
    refresh_ack,
    status_ok,
)


def cached_vehicle() -> dict:
    return {
        "vin": VIN,
        "alias": "Test Car",
        "dashboard": {"odometer": 1000},
        "statistics": {"overall": {"total_distance_km": 5}},
        "service_history": [{"id": 7}],
        "status": {
            "doors": {pos: {"closed": True, "locked": False} for pos in ("front_left", "front_right", "rear_left", "rear_right")},
            "trunk_locked": True,
            "last_update_timestamp": "2026-12-01T00:00:00+00:00",
        },
        "climate": ClimateTelemetryParser.empty(),
        "capabilities": {},
    }


async def seed_cache():
    await vehicle_cache.write_vehicles([cached_vehicle()], "2026-12-20T00:00:00")


async def cached(vin=VIN) -> dict:
    return next(v for v in await vehicle_cache.get_vehicles() if v["vin"] == vin)


def service_with(vehicle=None, **fetcher_kwargs):
    fetcher = FakeFetcher([vehicle] if vehicle else [], **fetcher_kwargs)
    return ToyotaCommandService(fetcher_service=fetcher), fetcher


# --- Permission gate -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_defaults_are_read_only(test_data_dir):
    from backend.config import config_manager

    assert config_manager.settings["remote_control"]["enabled"] is False
    service, fetcher = service_with(build_vehicle())
    with pytest.raises(RemoteControlDisabledError) as exc:
        await service.execute(VIN, LockRemoteCommand("unlock"))
    assert exc.value.http_status == 403
    assert fetcher.suffixes == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "disabled_key, command",
    [
        ("allow_locks", LockRemoteCommand("lock")),
        ("allow_climate", ClimateRemoteCommand("stop")),
        ("allow_locks", RefreshRemoteCommand("status")),
        ("allow_climate", RefreshRemoteCommand("climate")),
    ],
)
async def test_disabled_sub_feature_is_refused_before_opening_a_session(remote, disabled_key, command):
    remote[disabled_key] = False
    service, fetcher = service_with(build_vehicle())
    with pytest.raises(RemoteControlDisabledError, match=disabled_key):
        await service.execute(VIN, command)
    assert fetcher.suffixes == []


@pytest.mark.asyncio
async def test_concurrent_command_for_same_vin_conflicts(remote):
    await seed_cache()
    release = asyncio.Event()
    api = build_api()

    async def slow_command(*_args, **_kwargs):
        await release.wait()
        return status_ok()

    api.send_command.side_effect = slow_command
    service, _ = service_with(build_vehicle(api=api))

    first = asyncio.create_task(service.execute(VIN, LockRemoteCommand("lock")))
    await asyncio.sleep(0)
    with pytest.raises(CommandConflictError) as exc:
        await service.execute(VIN, LockRemoteCommand("unlock"))
    assert exc.value.http_status == 409
    release.set()
    assert (await first)["status"] == "accepted"
    # The lock is released afterwards, so the next command goes through.
    assert (await service.execute(VIN, LockRemoteCommand("unlock")))["status"] == "accepted"


@pytest.mark.asyncio
async def test_unknown_vin_and_missing_credentials(remote):
    service, _ = service_with(build_vehicle(vin="OTHERVIN000000000"))
    with pytest.raises(VehicleNotFoundError) as exc:
        await service.execute(VIN, LockRemoteCommand("lock"))
    assert exc.value.http_status == 404

    service, _ = service_with(no_credentials=True)
    with pytest.raises(CommandPreconditionError, match="Credentials not configured"):
        await service.execute(VIN, LockRemoteCommand("lock"))


# --- Locks -----------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_door_lock_sends_command_and_updates_cache(remote):
    initial = cached_vehicle()
    initial["status"]["trunk_locked"] = False
    await vehicle_cache.write_vehicles([initial], "2026-12-20T00:00:00")
    api = build_api(send_command=status_ok())
    service, fetcher = service_with(build_vehicle(api=api))

    result = await service.execute(VIN, LockRemoteCommand("lock", "doors"))

    api.send_command.assert_awaited_once_with(VIN, command=CommandType.DOOR_LOCK, beeps=0)
    assert fetcher.suffixes == ["cmd_door_lock"]
    assert result["status"] == "accepted" and result["auto_refresh_seconds"] is None
    assert all(door["locked"] for door in result["vehicle"]["status"]["doors"].values())
    assert result["vehicle"]["status"]["trunk_locked"] is True
    stored = await cached()
    assert all(door["locked"] for door in stored["status"]["doors"].values())
    assert stored["status"]["trunk_locked"] is True
    assert stored["status"]["last_update_timestamp"] != "2026-12-01T00:00:00+00:00"
    assert stored["dashboard"] == {"odometer": 1000} and stored["service_history"] == [{"id": 7}]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "action, target, command_type",
    [
        ("unlock", "doors", CommandType.DOOR_UNLOCK),
        ("lock", "trunk", CommandType.TRUNK_LOCK),
        ("unlock", "trunk", CommandType.TRUNK_UNLOCK),
    ],
)
async def test_lock_command_types(remote, action, target, command_type):
    await seed_cache()
    api = build_api(send_command=status_ok())
    service, _ = service_with(build_vehicle(api=api))

    result = await service.execute(VIN, LockRemoteCommand(action, target))

    assert api.send_command.await_args.kwargs["command"] == command_type
    status = result["vehicle"]["status"]
    if target == "trunk":
        assert status["trunk_locked"] is (action == "lock")
        assert status["doors"]["front_left"]["locked"] is False
    else:
        assert status["doors"]["front_left"]["locked"] is False


@pytest.mark.asyncio
async def test_explicitly_unsupported_trunk_is_rejected(remote):
    api = build_api()
    capabilities = {"extendedCapabilities": {"doorLockUnlockCapable": True, "trunkLockUnlockCapable": False}}
    service, _ = service_with(build_vehicle(capabilities=capabilities, api=api))

    with pytest.raises(CommandPreconditionError, match="trunk") as exc:
        await service.execute(VIN, LockRemoteCommand("unlock", "trunk"))
    assert exc.value.http_status == 400
    api.send_command.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        status_ok(errors=[{"code": "CTP-REMOTE-40006"}]),
        status_ok(code=403, message="Forbidden"),
        status_ok(status="error", message="Command failed"),
        climate_ack("118003", [{"description": "Driver door is open", "responseCode": "RC-LOCK"}]),
        climate_ack("200000"),
    ],
)
@pytest.mark.parametrize("target", ["doors", "trunk"])
async def test_lock_rejection_does_not_update_cache_optimistically(remote, response, target):
    await seed_cache()
    before = await cached()
    service, _ = service_with(build_vehicle(api=build_api(send_command=response)))

    with pytest.raises(CommandPreconditionError) as exc:
        await service.execute(VIN, LockRemoteCommand("lock", target))
    assert exc.value.http_status == 400
    assert await cached() == before


@pytest.mark.asyncio
async def test_lock_accepts_zero_return_code_and_rejects_raw_api_nonzero_return_code(remote):
    from pytoyoda.api import Api

    await seed_cache()
    controller = MagicMock()
    controller.request_json = AsyncMock(
        return_value={"status": "success", "payload": {"appRequestNo": "REQ-9", "returnCode": "118003"}}
    )
    real_api = Api(controller)
    vehicle = build_vehicle(api=real_api)
    service, _ = service_with(vehicle)

    with pytest.raises(CommandPreconditionError, match="118003"):
        await service.execute(VIN, LockRemoteCommand("lock", "doors"))
    assert (await cached())["status"]["doors"]["front_left"]["locked"] is False

    controller.request_json = AsyncMock(
        return_value={"status": "success", "payload": {"appRequestNo": "REQ-10", "returnCode": "000000"}}
    )
    result = await service.execute(VIN, LockRemoteCommand("lock", "doors"))
    assert result["status"] == "accepted"
    assert (await cached())["status"]["doors"]["front_left"]["locked"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error, expected",
    [
        (ToyotaApiError("Request Failed. 503, down."), UpstreamCommandError),
        (httpx.ConnectError("no route"), UpstreamCommandError),
        (ToyotaActionNotSupportedError("not here"), CommandPreconditionError),
    ],
)
async def test_toyota_errors_are_mapped(remote, error, expected, caplog):
    api = build_api()
    api.send_command.side_effect = error
    service, _ = service_with(build_vehicle(api=api))

    with pytest.raises(expected):
        await service.execute(VIN, LockRemoteCommand("lock"))
    assert str(error) in caplog.text


def test_command_constructors_reject_unknown_values():
    for factory in (
        lambda: LockRemoteCommand("open", "doors"),
        lambda: ClimateRemoteCommand("pause"),
        lambda: RefreshRemoteCommand("engine"),
    ):
        with pytest.raises(ValueError):
            factory()


# --- Climate ---------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_climate_start_bundles_v2_payload_and_updates_cache(remote):
    await seed_cache()
    api = build_api(send_climate_control_command=climate_ack())
    service, _ = service_with(build_vehicle(api=api))
    command = ClimateRemoteCommand(
        "start",
        temperature_c=22.46,
        duration=20,
        heating={"front_defroster": True, "rear_defogger": False, "steering_heater": None},
        seat_heaters={"driver_seat": "high", "passenger_seat": "off", "rear_driver_seat": "turbo"},
        save_settings=True,
    )

    result = await service.execute(VIN, command)

    vin, request = api.send_climate_control_command.await_args.args
    assert vin == VIN
    assert request.model_dump(by_alias=True, exclude_none=True) == {
        "command": "start",
        "duration": 20,
        "temperature": {"unit": "C", "value": 22.5},
        "heatingOptions": {"frontDefroster": "on", "rearDefogger": "off"},
        "seatOptions": {"driverSeat": "high", "passengerSeat": "off"},
        "saveSettings": True,
    }
    climate = result["vehicle"]["climate"]
    assert climate["status"] == "starting" and climate["is_on"] is True and climate["available"] is True
    assert climate["target_temp_c"] == 22.5 and climate["duration_minutes"] == 20
    assert climate["heating"]["front_defroster"] is True and climate["heating"]["steering_heater"] is None
    assert climate["seat_heaters"]["driver_seat"] == "high"
    assert climate["preset"]["target_temp_c"] == 22.5
    assert climate["preset"]["seat_heaters"]["driver_seat"] == "high"
    assert (await cached())["climate"]["status"] == "starting"


@pytest.mark.asyncio
async def test_climate_start_without_options_and_stop(remote):
    await seed_cache()
    api = build_api(send_climate_control_command=climate_ack())
    service, _ = service_with(build_vehicle(api=api))

    await service.execute(VIN, ClimateRemoteCommand("start"))
    start_request = api.send_climate_control_command.await_args.args[1]
    assert start_request.model_dump(by_alias=True, exclude_none=True) == {"command": "start", "saveSettings": False}

    result = await service.execute(VIN, ClimateRemoteCommand("stop", temperature_c=20, save_settings=True))
    stop_request = api.send_climate_control_command.await_args.args[1]
    assert stop_request.model_dump(by_alias=True, exclude_none=True) == {"command": "stop"}
    assert result["vehicle"]["climate"]["status"] == "stopping" and result["vehicle"]["climate"]["is_on"] is False
    assert result["vehicle"]["climate"]["preset"]["target_temp_c"] is None


@pytest.mark.asyncio
async def test_climate_rejection_surfaces_return_code_and_toyota_messages(remote):
    messages = [{"description": "Vehicle door is open", "responseCode": "RC-1"}]
    api = build_api(send_climate_control_command=climate_ack("118003", messages))
    service, _ = service_with(build_vehicle(api=api))

    with pytest.raises(CommandPreconditionError) as exc:
        await service.execute(VIN, ClimateRemoteCommand("start"))
    message = str(exc.value)
    assert "118003" in message and "door" in message and "Vehicle door is open (RC-1)" in message


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["600000", "999999", None])
async def test_climate_unknown_or_missing_return_code_is_rejected(remote, code):
    response = climate_ack(code) if code else climate_ack()
    if code is None:
        response.payload = None
    service, _ = service_with(build_vehicle(api=build_api(send_climate_control_command=response)))

    with pytest.raises(CommandPreconditionError):
        await service.execute(VIN, ClimateRemoteCommand("stop"))


@pytest.mark.asyncio
async def test_climate_on_unsupported_vehicle(remote):
    api = build_api()
    service, _ = service_with(build_vehicle(capabilities={}, api=api))

    with pytest.raises(CommandPreconditionError, match="climate"):
        await service.execute(VIN, ClimateRemoteCommand("start"))
    api.send_climate_control_command.assert_not_awaited()


# --- Refresh (wake) commands -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_refresh_status_and_climate(remote):
    api = build_api(refresh_vehicle_status=refresh_ack(), refresh_climate_status=status_ok())
    service, fetcher = service_with(build_vehicle(api=api))

    status_result = await service.execute(VIN, RefreshRemoteCommand("status"))
    climate_result = await service.execute(VIN, RefreshRemoteCommand("climate"))

    api.refresh_vehicle_status.assert_awaited_once_with(VIN)
    api.refresh_climate_status.assert_awaited_once_with(VIN)
    assert fetcher.suffixes == ["cmd_refresh_status", "cmd_refresh_climate"]
    assert status_result["vehicle"] is None and climate_result["status"] == "accepted"


@pytest.mark.asyncio
async def test_refresh_status_rejected_return_code(remote):
    service, _ = service_with(build_vehicle(api=build_api(refresh_vehicle_status=refresh_ack("200000"))))
    with pytest.raises(CommandPreconditionError, match="200000"):
        await service.execute(VIN, RefreshRemoteCommand("status"))


# --- Cache, MQTT and the delayed targeted refresh ------------------------------------------------------


@pytest.mark.asyncio
async def test_update_vehicle_is_atomic_and_reused_by_service_history(test_data_dir, caplog):
    assert await vehicle_cache.update_vehicle(VIN, lambda v: v.update(x=1)) is None
    await seed_cache()

    updated = await vehicle_cache.update_vehicle(VIN, lambda v: v.update(alias="Renamed"))
    updated["alias"] = "mutating the copy must not touch the cache"
    assert (await cached())["alias"] == "Renamed"

    assert await vehicle_cache.update_vehicle("MISSING", lambda v: v.update(alias="x")) is None
    assert await vehicle_cache.update_vehicle_service_history(VIN, [{"id": 9}]) is True
    assert await vehicle_cache.update_vehicle_service_history("MISSING", []) is False
    stored = await cached()
    assert stored["service_history"] == [{"id": 9}] and stored["alias"] == "Renamed"
    assert "MISSING not found" in caplog.text

    vehicle_cache.cache_file.write_text("{broken", encoding="utf-8")
    assert await vehicle_cache.update_vehicle(VIN, lambda v: None) is None


@pytest.mark.asyncio
async def test_command_without_cache_entry_is_still_accepted(remote):
    service, _ = service_with(build_vehicle(api=build_api(send_command=status_ok())))
    result = await service.execute(VIN, LockRemoteCommand("lock"))
    assert result["status"] == "accepted" and result["vehicle"] is None


@pytest.mark.asyncio
async def test_updated_vehicle_published_to_mqtt_only_when_enabled(remote):
    from backend.config import config_manager

    await seed_cache()
    mqtt_handler = MagicMock()
    service, _ = service_with(build_vehicle(api=build_api(send_command=status_ok())))

    await service.execute(VIN, LockRemoteCommand("lock"), mqtt_handler=mqtt_handler)
    mqtt_handler.publish.assert_not_called()

    config_manager.settings["mqtt"] = {"enabled": True}
    mqtt_handler.publish.side_effect = RuntimeError("broker down")
    result = await service.execute(VIN, LockRemoteCommand("unlock"), mqtt_handler=mqtt_handler)
    mqtt_handler.publish.assert_called_once()
    assert mqtt_handler.publish.call_args.args[0]["status"]["doors"]["front_left"]["locked"] is False
    assert result["status"] == "accepted"


@pytest.mark.parametrize("configured, expected", [(1, 5), (30, 30), (500, 120), ("abc", 15)])
def test_refresh_delay_is_clamped(remote, configured, expected):
    remote.update(auto_refresh_after_command=True, refresh_delay_seconds=configured)
    assert ToyotaCommandService.refresh_delay() == expected


def test_refresh_delay_none_when_disabled(remote):
    assert ToyotaCommandService.refresh_delay() is None


@pytest.mark.asyncio
async def test_execute_schedules_targeted_refresh(remote):
    remote.update(auto_refresh_after_command=True, refresh_delay_seconds=1)
    await seed_cache()
    service, _ = service_with(build_vehicle(api=build_api(send_command=status_ok())))

    with patch.object(service, "_delayed_targeted_refresh", AsyncMock()) as refresh:
        result = await service.execute(VIN, LockRemoteCommand("lock"))
        await asyncio.gather(*service._background_tasks)

    assert result["auto_refresh_seconds"] == 5
    args = refresh.await_args.args
    assert args[0] == VIN and args[1].refresh_endpoints == ("status",) and args[2] == 5


@pytest.mark.asyncio
async def test_delayed_refresh_updates_only_the_affected_slice(remote):
    from backend.config import config_manager

    await seed_cache()
    config_manager.settings["mqtt"] = {"enabled": True}
    api = build_api(get_remote_status=lock_status(locked=True), get_climate_status=climate_status({"status": "running"}))
    service, fetcher = service_with(build_vehicle(api=api))
    mqtt_handler = MagicMock()

    updated = await service._delayed_targeted_refresh(VIN, LockRemoteCommand("lock"), 0, mqtt_handler)

    api.get_remote_status.assert_awaited_once()
    api.get_climate_status.assert_not_awaited()
    assert fetcher.suffixes == ["cmd_refresh_door_lock"]
    assert updated["status"]["doors"]["front_left"]["locked"] is True
    assert updated["capabilities"]["door_lock"] is True
    stored = await cached()
    assert stored["dashboard"] == {"odometer": 1000} and stored["climate"]["status"] is None
    mqtt_handler.publish.assert_called_once()


@pytest.mark.asyncio
async def test_delayed_climate_refresh(remote):
    await seed_cache()
    api = build_api(get_climate_status=climate_status({"status": "running", "currentTemperature": {"value": 19, "unit": "C"}}))
    service, _ = service_with(build_vehicle(capabilities=FULL_CAPABILITIES, api=api))

    updated = await service._delayed_targeted_refresh(VIN, ClimateRemoteCommand("start"), 0)

    api.get_climate_settings.assert_awaited_once()
    api.get_remote_status.assert_not_awaited()
    assert updated["climate"]["status"] == "running" and updated["climate"]["current_temp_c"] == 19.0


@pytest.mark.asyncio
async def test_delayed_refresh_errors_are_logged(remote, caplog):
    api = build_api()
    api.get_remote_status.side_effect = ToyotaApiError("refresh exploded")
    service, _ = service_with(build_vehicle(api=api))
    with caplog.at_level(logging.ERROR, logger="backend.command_service"):
        assert await service._delayed_targeted_refresh(VIN, LockRemoteCommand("lock"), 0) is None
    assert "refresh exploded" in caplog.text

    service, _ = service_with(no_credentials=True)
    assert await service._delayed_targeted_refresh(VIN, LockRemoteCommand("lock"), 0) is None
    assert "credentials not configured" in caplog.text


@pytest.mark.asyncio
async def test_newer_command_cancels_sleeping_delayed_refresh(remote):
    """A sleeping refresh from an earlier command is cancelled when a newer command succeeds."""
    remote.update(auto_refresh_after_command=True, refresh_delay_seconds=60)
    await seed_cache()
    api = build_api(send_command=status_ok(), get_remote_status=lock_status(locked=True))
    service, _ = service_with(build_vehicle(api=api))

    await service.execute(VIN, LockRemoteCommand("lock", "doors"))
    first_task = service._vin_refresh_tasks[VIN]
    await asyncio.sleep(0)

    await service.execute(VIN, LockRemoteCommand("unlock", "doors"))
    second_task = service._vin_refresh_tasks[VIN]
    await asyncio.sleep(0)

    assert first_task.done()
    assert second_task is not first_task and not second_task.done()
    api.get_remote_status.assert_not_awaited()
    assert (await cached())["status"]["doors"]["front_left"]["locked"] is False

    second_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second_task


@pytest.mark.asyncio
async def test_inflight_delayed_refresh_cannot_overwrite_newer_command(remote):
    """An already-fetching refresh from command 1 must discard stale status after command 2 runs."""
    from backend.config import config_manager

    await seed_cache()
    config_manager.settings["mqtt"] = {"enabled": True}
    refresh_started = asyncio.Event()
    release_refresh = asyncio.Event()
    api = build_api(send_command=status_ok())

    async def slow_stale_status(*_args, **_kwargs):
        refresh_started.set()
        await release_refresh.wait()
        return lock_status(locked=True)

    api.get_remote_status.side_effect = slow_stale_status
    service, _ = service_with(build_vehicle(api=api))
    mqtt_handler = MagicMock()

    await service.execute(VIN, LockRemoteCommand("lock", "doors"))
    gen1 = service._vin_generations[VIN]
    refresh_task = asyncio.create_task(
        service._delayed_targeted_refresh(VIN, LockRemoteCommand("lock", "doors"), 0, mqtt_handler, generation=gen1)
    )
    await refresh_started.wait()

    # Newer unlock command completes while the old lock refresh is still awaiting Toyota's response.
    await service.execute(VIN, LockRemoteCommand("unlock", "doors"))
    assert (await cached())["status"]["doors"]["front_left"]["locked"] is False

    release_refresh.set()
    assert await refresh_task is None
    assert (await cached())["status"]["doors"]["front_left"]["locked"] is False
    mqtt_handler.publish.assert_not_called()


async def _start_refresh_behind_blocked_command(send_outcome):
    """Command 1 (unlock) succeeds; command 2 (lock) blocks mid-send while command 1's refresh comes due.

    Returns (service, api, refresh_task, command_2_task, release_event). The fake vehicle reports
    doors locked, so a refresh that commits flips the cached doors to locked=True.
    """
    await seed_cache()
    api = build_api(send_command=status_ok(), get_remote_status=lock_status(locked=True))
    service, _ = service_with(build_vehicle(api=api))
    await service.execute(VIN, LockRemoteCommand("unlock", "doors"))
    gen1 = service._vin_generations[VIN]

    release = asyncio.Event()

    async def blocked_send(*_args, **_kwargs):
        await release.wait()
        return send_outcome

    api.send_command.side_effect = blocked_send
    command_2 = asyncio.create_task(service.execute(VIN, LockRemoteCommand("lock", "doors")))
    await asyncio.sleep(0.01)
    assert service._vin_locks[VIN].locked()

    refresh = asyncio.create_task(
        service._delayed_targeted_refresh(VIN, LockRemoteCommand("unlock", "doors"), 0, generation=gen1)
    )
    await asyncio.sleep(0.01)
    assert not refresh.done(), "refresh must wait for the in-flight command's outcome"
    api.get_remote_status.assert_not_awaited()
    return service, api, refresh, command_2, release


@pytest.mark.asyncio
async def test_refresh_waiting_on_inflight_command_is_dropped_when_that_command_succeeds(remote):
    service, api, refresh, command_2, release = await _start_refresh_behind_blocked_command(status_ok())
    release.set()
    await command_2
    # Command 2 succeeded: its optimistic lock stands and command 1's refresh is superseded.
    assert await refresh is None
    api.get_remote_status.assert_not_awaited()
    assert (await cached())["status"]["doors"]["front_left"]["locked"] is True


@pytest.mark.asyncio
async def test_refresh_waiting_on_inflight_command_still_runs_when_that_command_is_rejected(remote):
    service, api, refresh, command_2, release = await _start_refresh_behind_blocked_command(
        climate_ack("118003", [{"description": "Driver door is open", "responseCode": "RC-LOCK"}])
    )
    assert (await cached())["status"]["doors"]["front_left"]["locked"] is False
    release.set()
    with pytest.raises(CommandPreconditionError):
        await command_2
    # Command 2 was rejected, so command 1's refresh must still confirm the real vehicle state.
    assert await refresh is not None
    api.get_remote_status.assert_awaited()
    assert (await cached())["status"]["doors"]["front_left"]["locked"] is True


@pytest.mark.asyncio
async def test_refresh_gives_up_when_vehicle_is_missing_from_cache(remote):
    """A missing cache entry must end the refresh instead of retrying the cache write forever."""
    api = build_api(get_remote_status=lock_status(locked=True))
    service, _ = service_with(build_vehicle(api=api))
    result = await asyncio.wait_for(
        service._delayed_targeted_refresh(VIN, LockRemoteCommand("lock", "doors"), 0, generation=None), timeout=2
    )
    assert result is None
