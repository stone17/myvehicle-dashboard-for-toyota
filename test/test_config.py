import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from backend.config import DEFAULT_DATA_DIR, ConfigManager, REDACTED_VALUE, config_manager, prepare_data_dir

REPO_ROOT = Path(__file__).resolve().parent.parent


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


@pytest.mark.parametrize(
    "channel, ha_extras, host",
    [
        ("addon", True, "core-mosquitto"),
        ("image", False, "192.168.1.200"),
        ("source", False, "192.168.1.200"),
        ("", False, "192.168.1.200"),
    ],
)
def test_mqtt_defaults_of_the_home_assistant_app(test_data_dir, channel, ha_extras, host):
    mqtt = ConfigManager({"APP_INSTALL_CHANNEL": channel}).settings["mqtt"]

    assert mqtt["ha_extras"] is ha_extras
    assert mqtt["host"] == host
    assert mqtt["enabled"] is False and mqtt["discovery_prefix"] == "homeassistant"


def test_addon_defaults_do_not_override_the_users_settings(test_data_dir):
    manager = ConfigManager({"APP_INSTALL_CHANNEL": "addon"})
    manager.merge_and_save({"mqtt": {"enabled": True}})
    assert manager.settings["mqtt"]["ha_extras"] is True

    manager.merge_and_save({"mqtt": {"ha_extras": False, "host": "mqtt.local"}})
    for settings in (manager.settings, ConfigManager({"APP_INSTALL_CHANNEL": "addon"}).settings):
        assert settings["mqtt"]["ha_extras"] is False
        assert settings["mqtt"]["host"] == "mqtt.local"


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


def test_remote_control_defaults_are_read_only(test_data_dir):
    """Write-back must stay off for existing and new installs until the user opts in."""
    settings = ConfigManager().settings

    assert settings["remote_control"] == {
        "enabled": False,
        "allow_locks": True,
        "allow_climate": True,
        "allow_mqtt_commands": False,
        "confirm_actions": True,
        "auto_refresh_after_command": True,
        "refresh_delay_seconds": 15,
    }


def test_new_mqtt_sensors_are_opt_in(test_data_dir):
    """New sensors are off by default so existing Domoticz/HA discovery stays unchanged."""
    enabled = ConfigManager().settings["mqtt"]["enabled_sensors"]

    for key in ("climate_status", "cabin_temperature", "climate_target_temperature", "last_notification"):
        assert enabled[key] is False


@pytest.mark.asyncio
async def test_remote_control_settings_round_trip_via_api(client, test_data_dir):
    response = await client.post(
        "/api/config", json={"remote_control": {"enabled": True, "allow_mqtt_commands": True, "refresh_delay_seconds": 30}}
    )
    assert response.status_code == 200

    remote = (await client.get("/api/config")).json()["remote_control"]
    assert remote["enabled"] is True and remote["allow_mqtt_commands"] is True
    assert remote["refresh_delay_seconds"] == 30
    assert remote["allow_locks"] is True


@pytest.mark.parametrize("environ", [{}, {"APP_DATA_DIR": ""}, {"APP_DATA_DIR": "  "}])
def test_data_dir_defaults_to_the_folder_next_to_the_code(environ):
    assert prepare_data_dir(environ) == DEFAULT_DATA_DIR.resolve()


def test_data_dir_from_environment_is_created(tmp_path):
    target = tmp_path / "nested" / "data"
    assert prepare_data_dir({"APP_DATA_DIR": f" {target} "}) == target.resolve()
    assert target.is_dir()


def test_unusable_data_dir_is_reported(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    with pytest.raises(OSError):
        prepare_data_dir({"APP_DATA_DIR": str(blocker / "data")})
    assert "Cannot use the data directory" in caplog.text and str(blocker) in caplog.text


def test_all_application_data_follows_the_environment(tmp_path):
    """A fresh process must keep every file it writes in APP_DATA_DIR."""
    code = (
        "from backend import auth, cache_manager, config, credentials_manager, database, security;"
        "print(config.DATA_DIR, database.DB_FILE.parent, security.KEY_FILE.parent,"
        " config.config_manager.user_config_path.parent, sep='|')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        env={**os.environ, "APP_DATA_DIR": str(tmp_path / "data")},
        capture_output=True,
        text=True,
        check=True,
    )
    assert set(result.stdout.strip().splitlines()[-1].split("|")) == {str((tmp_path / "data").resolve())}
