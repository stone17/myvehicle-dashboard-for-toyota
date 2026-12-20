import pytest
import yaml

from backend.config import ConfigManager, REDACTED_VALUE, config_manager


def test_strip_redacted_preserves_existing_secrets(test_data_dir):
    """Saving settings containing REDACTED_VALUE must preserve real secrets in user_config.yaml."""
    config_manager.merge_and_save(
        {
            "mqtt": {"password": "real-mqtt-secret", "broker": "mqtt.local"},
            "reverse_geocoding": {
                "opencage": {"api_key": "real-opencage-key"},
                "google_maps": {"api_key": "real-gmaps-key"},
            },
            "web_server": {"api_key": "real-web-api-key"},
        }
    )

    sanitized_payload = ConfigManager.sanitize(config_manager.settings)
    assert sanitized_payload["mqtt"]["password"] == REDACTED_VALUE
    assert sanitized_payload["reverse_geocoding"]["opencage"]["api_key"] == REDACTED_VALUE
    assert sanitized_payload["web_server"]["api_key"] == REDACTED_VALUE

    # Modify a non-sensitive field while submitting redacted placeholders back
    sanitized_payload["mqtt"]["broker"] = "updated.mqtt.local"
    config_manager.merge_and_save(sanitized_payload)

    user_config_path = test_data_dir / "user_config.yaml"
    with open(user_config_path, "r") as f:
        saved = yaml.safe_load(f)

    assert saved["mqtt"]["broker"] == "updated.mqtt.local"
    assert saved["mqtt"]["password"] == "real-mqtt-secret"
    assert saved["reverse_geocoding"]["opencage"]["api_key"] == "real-opencage-key"
    assert saved["reverse_geocoding"]["google_maps"]["api_key"] == "real-gmaps-key"
    assert saved["web_server"]["api_key"] == "real-web-api-key"


def test_config_listener_notified_on_save(test_data_dir):
    """Listeners registered with ConfigManager are invoked on config save."""
    notifications = []

    def listener(settings):
        notifications.append(settings["web_server"]["polling"]["interval_seconds"])

    config_manager.register_listener(listener)
    try:
        config_manager.update_and_reload(
            ["web_server", "polling"],
            {"mode": "interval", "interval_seconds": 1200},
        )
        assert notifications == [1200]
    finally:
        config_manager.unregister_listener(listener)


@pytest.mark.asyncio
async def test_post_config_preserves_redacted_secrets_e2e(client, test_data_dir):
    """POST /api/config with sanitized GET /api/config payload preserves secrets."""
    config_manager.merge_and_save({"mqtt": {"password": "super-secret-password"}})

    get_resp = await client.get("/api/config")
    assert get_resp.status_code == 200
    payload = get_resp.json()
    assert payload["mqtt"]["password"] == REDACTED_VALUE

    payload["mqtt"]["port"] = 8883
    post_resp = await client.post("/api/config", json=payload)
    assert post_resp.status_code == 200

    assert config_manager.settings["mqtt"]["password"] == "super-secret-password"
    assert config_manager.settings["mqtt"]["port"] == 8883


def test_shipped_defaults_load_with_an_empty_data_dir(test_data_dir):
    """A volume mounted on the data directory must not hide the defaults (Docker image)."""
    settings = ConfigManager().settings

    assert settings["mqtt"]["discovery_prefix"] == "homeassistant"
    assert settings["web_server"]["polling"]["mode"] == "interval"


def test_legacy_default_config_is_reported_and_ignored(test_data_dir, caplog):
    ConfigManager()
    assert "is no longer used" not in caplog.text

    (test_data_dir / "mytoyota_config.yaml").write_text("unit_system: imperial_uk\n", encoding="utf-8")
    settings = ConfigManager().settings

    assert settings["unit_system"] == "metric"
    assert "is no longer used" in caplog.text


def test_legacy_default_config_warning_reaches_web_logs(test_data_dir):
    """Startup logging must record the legacy config warning in the web UI log buffer."""
    import logging
    from backend.logging_config import log_stream_broker, setup_logging, web_log_handler

    (test_data_dir / "mytoyota_config.yaml").write_text("unit_system: imperial_uk\n", encoding="utf-8")
    root_logger = logging.getLogger()
    root_logger.removeHandler(web_log_handler)
    log_stream_broker.history.clear()

    setup_logging()

    assert any(
        entry["level"] == "WARNING" and "mytoyota_config.yaml is no longer used" in entry["message"]
        for entry in log_stream_broker.history
    )
