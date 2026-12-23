import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["/", "/trips", "/analytics", "/routes", "/logs", "/settings", "/notifications"])
async def test_frontend_pages_render(client, route):
    """Tests that all frontend HTML pages render cleanly from frontend/templates."""
    response = await client.get(route)
    assert response.status_code == 200
    assert "MyVehicle Dashboard" in response.text


@pytest.mark.asyncio
async def test_static_assets_mounted(client):
    """Tests that frontend static JS/CSS assets are served from frontend/static."""
    js_resp = await client.get("/static/js/apiClient.js")
    assert js_resp.status_code == 200
    assert "class ApiClient" in js_resp.text

    css_resp = await client.get("/static/css/variables.css")
    assert css_resp.status_code == 200
    assert "--bg-color" in css_resp.text


@pytest.mark.asyncio
async def test_get_config(client):
    """Tests the API endpoint for retrieving the configuration."""
    response = await client.get("/api/config")
    assert response.status_code == 200
    config = response.json()
    assert "web_server" in config
    assert "polling" in config["web_server"]


@pytest.mark.asyncio
async def test_force_poll_mocked(client):
    """Tests the force_poll endpoint by mocking the actual fetcher."""
    with patch("backend.fetcher.run_fetch_cycle", new_callable=AsyncMock) as mock_fetch:
        mock_fetch.return_value = [{"vin": "TESTVIN123"}]

        response = await client.post("/api/force_poll")

        assert response.status_code == 200
        assert response.json() == {"message": "Data poll completed successfully."}
        mock_fetch.assert_awaited_once()


@pytest.mark.asyncio
async def test_update_config(client, test_data_dir):
    """Tests updating the configuration via the API."""
    new_settings = {
        "web_server": {
            "polling": {
                "mode": "fixed_time",
                "fixed_time": "10:00",
            }
        }
    }
    response = await client.post("/api/config", json=new_settings)
    assert response.status_code == 200
    assert response.json() == {"message": "Settings saved successfully."}

    from backend.config import config_manager

    assert config_manager.settings["web_server"]["polling"]["mode"] == "fixed_time"

    user_config_path = test_data_dir / "user_config.yaml"
    assert user_config_path.exists()
    with open(user_config_path, "r") as f:
        saved_config = yaml.safe_load(f)
    assert saved_config["web_server"]["polling"]["mode"] == "fixed_time"


@pytest.mark.asyncio
async def test_log_stream_per_client_subscribers():
    """Tests that logs only queue when subscribers are connected and clean up on disconnect."""
    from backend.logging_config import log_stream_broker

    log_stream_broker.subscribers.clear()
    log_stream_broker.update_history_size(50)
    assert log_stream_broker.history.maxlen == 50

    logging.getLogger("test_logger").info("Test log without subscribers")
    assert any(
        "Test log without subscribers" in item["message"]
        for item in log_stream_broker.history
    )
    assert len(log_stream_broker.subscribers) == 0

    mock_request = MagicMock()
    disconnected = False

    async def is_disconnected():
        return disconnected

    mock_request.is_disconnected = is_disconnected

    gen = log_stream_broker.stream(mock_request)
    first_chunk = await gen.__anext__()
    assert first_chunk.startswith("event: history\n")
    assert len(log_stream_broker.subscribers) == 1

    logging.getLogger("test_logger").warning("Live streamed warning")
    await asyncio.sleep(0)

    second_chunk = await gen.__anext__()
    assert second_chunk.startswith("event: message\n")
    assert "Live streamed warning" in second_chunk

    disconnected = True
    await gen.aclose()
    assert len(log_stream_broker.subscribers) == 0
