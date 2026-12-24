import importlib
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pytoyoda.api import Api
from pytoyoda.controller import Controller
from pytoyoda.exceptions import ToyotaApiError
from pytoyoda.utils.helpers import generate_hmac_sha256

import backend.toyota_interceptor  # Ensures monkeypatch is applied
from backend.config import ConfigManager, config_manager
from backend.raw_archive import current_poll_id, current_poll_updates, raw_archive
from backend.toyota_interceptor import DEFAULT_MIN_APP_VERSION, PatchedController


@pytest.mark.asyncio
async def test_patched_get_trips_filters_unsupported_kwargs():
    """Tests that _patched_get_trips filters out unsupported kwargs when underlying function doesn't accept them."""

    async def dummy_get_trips(self, vin, from_date, to_date, summary=True):
        return {"vin": vin, "summary": summary}

    with patch.object(
        backend.toyota_interceptor, "_orig_get_trips", autospec=dummy_get_trips
    ) as mock_orig:
        mock_orig.side_effect = dummy_get_trips
        mock_api_instance = Api.__new__(Api)

        result = await Api.get_trips(
            mock_api_instance,
            vin="TESTVIN123",
            from_date="2026-01-01",
            to_date="2026-01-02",
            route=False,
            summary=True,
        )
        assert result == {"vin": "TESTVIN123", "summary": True}


APIGW_403_MESSAGE = (
    'Request Failed. 403, { "status": { "messages": [ { "responseCode": "APIGW-403", '
    '"description": "Unauthorized", "detailedDescription": "Missing required field: x-osname" } ] } }.'
)


@pytest.fixture
def controller():
    ctrl = PatchedController(username="tester@example.com", password="secret")
    ctrl._token_info = SimpleNamespace(access_token="token", refresh_token="refresh", uuid="uuid-123")
    return ctrl


@pytest.fixture
def toyota_api_cfg(monkeypatch):
    """Provides a mutable toyota_api config section isolated per test."""
    cfg = {}
    monkeypatch.setitem(config_manager.settings, "toyota_api", cfg)
    return cfg


def _keys_matching(headers, name):
    return [k for k in headers if k.lower() == name.lower()]


def test_prepare_headers_injects_os_headers_and_keeps_pytoyoda_headers(controller, toyota_api_cfg):
    headers = controller._prepare_headers("VIN123")

    assert headers["x-osname"] == "Android"
    assert headers["x-osversion"] == "14"
    assert headers["vin"] == "VIN123"
    assert headers["x-channel"] == "ONEAPP"
    assert headers["x-api-key"]
    # pytoyoda's CLIENT_VERSION (2.14.0) is rejected by the gateway: bump it and keep x-client-ref paired
    assert headers["x-appversion"] == DEFAULT_MIN_APP_VERSION
    assert headers["x-client-ref"] == generate_hmac_sha256(DEFAULT_MIN_APP_VERSION, "uuid-123")


def test_prepare_headers_respects_additional_headers_case_insensitive(controller, toyota_api_cfg):
    headers = controller._prepare_headers(None, {"X-OSNAME": "iOS"})

    assert _keys_matching(headers, "x-osname") == ["X-OSNAME"]
    assert headers["X-OSNAME"] == "iOS"
    assert headers["x-osversion"] == "14"


def test_prepare_headers_respects_upstream_os_headers(controller, toyota_api_cfg, monkeypatch):
    monkeypatch.setattr(Controller, "_prepare_headers", lambda self, *a, **k: {"X-OsName": "iOS", "x-osversion": "17"})

    headers = controller._prepare_headers()

    assert headers == {
        "X-OsName": "iOS",
        "x-osversion": "17",
        "x-appversion": "2.26.1",
        "x-client-ref": generate_hmac_sha256("2.26.1", "uuid-123"),
    }


def test_prepare_headers_uses_config_values(controller, toyota_api_cfg):
    toyota_api_cfg.update({"os_name": "iOS", "os_version": 18})

    headers = controller._prepare_headers()

    assert headers["x-osname"] == "iOS"
    assert headers["x-osversion"] == "18"


def test_prepare_headers_config_overrides_upstream_but_not_caller(controller, toyota_api_cfg, monkeypatch):
    monkeypatch.setattr(
        Controller, "_prepare_headers",
        lambda self, vin=None, extra=None: {"x-osname": "Android", "x-osversion": "17", **(extra or {})},
    )
    toyota_api_cfg.update({"os_name": "iOS", "os_version": ""})

    configured = controller._prepare_headers()
    assert configured["x-osname"] == "iOS"
    assert configured["x-osversion"] == "17"

    from_caller = controller._prepare_headers(None, {"X-OSNAME": "Other"})
    assert _keys_matching(from_caller, "x-osname") == ["X-OSNAME"]
    assert from_caller["X-OSNAME"] == "Other"


def test_shipped_config_leaves_os_headers_to_pytoyoda(test_data_dir):
    shipped = ConfigManager().settings["toyota_api"]
    assert not shipped["os_name"] and not shipped["os_version"]


def test_prepare_headers_extra_headers_override_case_insensitive(controller, toyota_api_cfg):
    toyota_api_cfg["extra_headers"] = {"X-OSVERSION": 15, "x-custom": "abc", "x-empty": "", "USER-AGENT": "okhttp/4.12.0"}

    headers = controller._prepare_headers()

    assert headers["x-osversion"] == "15"
    assert _keys_matching(headers, "x-osversion") == ["x-osversion"]
    assert headers["user-agent"] == "okhttp/4.12.0"
    assert _keys_matching(headers, "user-agent") == ["user-agent"]
    assert headers["x-custom"] == "abc"
    assert "x-empty" not in headers


def test_prepare_headers_ignores_invalid_config(controller, monkeypatch):
    monkeypatch.setitem(config_manager.settings, "toyota_api", "not-a-dict")

    headers = controller._prepare_headers()

    assert headers["x-osname"] == "Android"
    assert headers["x-osversion"] == "14"


def _fake_upstream_headers(app_version, uuid="uuid-123"):
    def _prepare(self, vin=None, additional_headers=None):
        headers = {
            "x-guid": uuid,
            "guid": uuid,
            "x-client-ref": generate_hmac_sha256(app_version, uuid),
            "x-appversion": app_version,
            "x-channel": "ONEAPP",
        }
        headers.update(additional_headers or {})
        return headers

    return _prepare


def test_parse_version():
    assert PatchedController._parse_version("2.14.0") == (2, 14, 0)
    assert PatchedController._parse_version(" 2.26.1 ") == (2, 26, 1)
    assert PatchedController._parse_version("") is None
    assert PatchedController._parse_version(None) is None
    assert PatchedController._parse_version("2.x.0") is None
    assert PatchedController._compute_client_ref("2.26.1", "uuid-123") == generate_hmac_sha256("2.26.1", "uuid-123")


def test_prepare_headers_upgrades_pytoyoda_2_14_0(controller, toyota_api_cfg, monkeypatch):
    monkeypatch.setattr(Controller, "_prepare_headers", _fake_upstream_headers("2.14.0"))

    headers = controller._prepare_headers("VIN123")

    assert headers["x-appversion"] == "2.26.1"
    assert headers["x-client-ref"] == generate_hmac_sha256("2.26.1", "uuid-123")


def test_prepare_headers_keeps_newer_upstream_app_version(controller, toyota_api_cfg, monkeypatch):
    monkeypatch.setattr(Controller, "_prepare_headers", _fake_upstream_headers("2.30.0"))

    headers = controller._prepare_headers("VIN123")

    assert headers["x-appversion"] == "2.30.0"
    assert headers["x-client-ref"] == generate_hmac_sha256("2.30.0", "uuid-123")


def test_prepare_headers_config_min_app_version(controller, toyota_api_cfg, monkeypatch):
    monkeypatch.setattr(Controller, "_prepare_headers", _fake_upstream_headers("2.30.0"))
    toyota_api_cfg["min_app_version"] = "2.31.0"

    headers = controller._prepare_headers("VIN123")

    assert headers["x-appversion"] == "2.31.0"
    assert headers["x-client-ref"] == generate_hmac_sha256("2.31.0", "uuid-123")


def test_prepare_headers_config_app_version_pin(controller, toyota_api_cfg):
    toyota_api_cfg["app_version"] = "2.25.0"

    headers = controller._prepare_headers("VIN123")

    assert headers["x-appversion"] == "2.25.0"
    assert headers["x-client-ref"] == generate_hmac_sha256("2.25.0", "uuid-123")


def test_prepare_headers_extra_headers_app_version_recomputes_client_ref(controller, toyota_api_cfg):
    toyota_api_cfg["extra_headers"] = {"X-APPVERSION": "2.27.0"}

    headers = controller._prepare_headers("VIN123")

    assert _keys_matching(headers, "x-appversion") == ["x-appversion"]
    assert headers["x-appversion"] == "2.27.0"
    assert headers["x-client-ref"] == generate_hmac_sha256("2.27.0", "uuid-123")


def test_prepare_headers_extra_headers_explicit_client_ref_kept(controller, toyota_api_cfg):
    toyota_api_cfg["extra_headers"] = {"X-APPVERSION": "2.27.0", "X-Client-Ref": "custom-ref"}

    headers = controller._prepare_headers("VIN123")

    assert headers["x-appversion"] == "2.27.0"
    assert headers["x-client-ref"] == "custom-ref"
    assert _keys_matching(headers, "x-client-ref") == ["x-client-ref"]


def test_prepare_headers_caller_app_version_recomputes_client_ref(controller, toyota_api_cfg):
    headers = controller._prepare_headers("VIN123", {"x-appversion": "2.28.0"})

    assert headers["x-appversion"] == "2.28.0"
    assert headers["x-client-ref"] == generate_hmac_sha256("2.28.0", "uuid-123")

    headers = controller._prepare_headers(
        vin="VIN123", additional_headers={"x-appversion": "2.28.0", "x-client-ref": "caller-ref"}
    )

    assert headers["x-appversion"] == "2.28.0"
    assert headers["x-client-ref"] == "caller-ref"


@pytest.mark.asyncio
async def test_request_json_archives_apigw_403_and_reraises(controller, test_data_dir, monkeypatch):
    monkeypatch.setitem(config_manager.settings, "save_raw_responses", True)
    monkeypatch.setattr(Controller, "request_raw", AsyncMock(side_effect=ToyotaApiError(APIGW_403_MESSAGE)))
    current_poll_id.set("20261216_070000_fetch")
    updates = {"trips": [], "warnings": []}
    current_poll_updates.set(updates)

    with pytest.raises(ToyotaApiError, match="APIGW-403"):
        await controller.request_json("GET", "/v2/vehicle/guid")

    error_files = list((test_data_dir / "raw_responses" / "20261216_070000_fetch").glob("*_error.json"))
    assert len(error_files) == 1
    saved = json.loads(error_files[0].read_text())
    assert saved["status_code"] == 403
    assert saved["method"] == "GET"
    assert saved["endpoint"] == "/v2/vehicle/guid"
    assert saved["response_body"]["status"]["messages"][0]["detailedDescription"] == "Missing required field: x-osname"
    assert len(updates["warnings"]) == 1
    assert updates["warnings"][0].startswith("GET /v2/vehicle/guid failed: Request Failed. 403")


def test_build_error_payload_handles_non_json_and_unknown_formats():
    raw = PatchedController._build_error_payload(ToyotaApiError("Request Failed. 502, Bad Gateway."), "GET", "/x")
    assert raw["status_code"] == 502
    assert raw["response_body"] == "Bad Gateway"

    other = PatchedController._build_error_payload(RuntimeError("boom"), "POST", "/y")
    assert other == {"error": "boom", "method": "POST", "endpoint": "/y"}


@pytest.mark.asyncio
async def test_request_json_logs_archive_failure_and_still_reraises(controller, monkeypatch, caplog):
    monkeypatch.setattr(Controller, "request_raw", AsyncMock(side_effect=ToyotaApiError(APIGW_403_MESSAGE)))
    monkeypatch.setattr(raw_archive, "save_raw_response", AsyncMock(side_effect=OSError("disk full")))

    with caplog.at_level(logging.WARNING, logger="backend.toyota_interceptor"):
        with pytest.raises(ToyotaApiError):
            await controller.request_json("GET", "/v2/vehicle/guid")

    assert "disk full" in caplog.text


@pytest.mark.asyncio
async def test_request_json_logs_success_archive_failure(controller, monkeypatch, caplog):
    response = SimpleNamespace(content=b"{}", json=lambda: {"payload": [{"vin": "VIN1"}]})
    monkeypatch.setattr(Controller, "request_raw", AsyncMock(return_value=response))
    monkeypatch.setattr(raw_archive, "save_raw_response", AsyncMock(side_effect=OSError("read-only")))

    with caplog.at_level(logging.WARNING, logger="backend.toyota_interceptor"):
        result = await controller.request_json("GET", "/v2/vehicle/guid")

    assert result == {"payload": [{"vin": "VIN1", "remoteDisplay": None}]}
    assert "read-only" in caplog.text


@pytest.mark.asyncio
async def test_request_raw_fallback_when_prepare_headers_missing(monkeypatch, caplog, toyota_api_cfg):
    """If pytoyoda ever drops _prepare_headers, headers are injected via request_raw instead."""
    module = backend.toyota_interceptor
    original_get_trips = module._orig_get_trips
    mock_request_raw = AsyncMock(return_value="response")
    monkeypatch.setattr(Controller, "request_raw", mock_request_raw)
    monkeypatch.delattr(Controller, "_prepare_headers")
    try:
        Api.get_trips = original_get_trips
        with caplog.at_level(logging.WARNING, logger="backend.toyota_interceptor"):
            fallback_module = importlib.reload(module)
        assert "_prepare_headers" in caplog.text

        ctrl = fallback_module.PatchedController(username="tester@example.com", password="secret")
        assert await ctrl.request_raw("GET", "/v2/vehicle/guid", "VIN1", headers={"X-OSNAME": "iOS"}) == "response"

        sent_headers = mock_request_raw.await_args.args[5]
        assert sent_headers == {"X-OSNAME": "iOS", "x-osversion": "14", "x-appversion": "2.26.1"}

        ctrl._token_info = SimpleNamespace(access_token="token", refresh_token="refresh", uuid="uuid-123")
        await ctrl.request_raw("GET", "/v2/vehicle/guid", "VIN1")
        sent_headers = mock_request_raw.await_args.args[5]
        assert sent_headers["x-appversion"] == "2.26.1"
        assert sent_headers["x-client-ref"] == generate_hmac_sha256("2.26.1", "uuid-123")
    finally:
        monkeypatch.undo()
        Api.get_trips = original_get_trips
        importlib.reload(module)
