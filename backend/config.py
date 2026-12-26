import logging
import os
from pathlib import Path
from typing import Callable, List, Mapping, Optional
import yaml

from .build_info import CHANNEL_ADDON, install_channel

_LOGGER = logging.getLogger(__name__)

DATA_DIR_ENV = "APP_DATA_DIR"
DEFAULT_DATA_DIR = Path(__file__).parent.parent / "data"


def prepare_data_dir(environ: Optional[Mapping[str, str]] = None) -> Path:
    """Returns the data directory (APP_DATA_DIR, or data/ next to the code) and ensures it exists."""
    configured = ((os.environ if environ is None else environ).get(DATA_DIR_ENV) or "").strip()
    data_dir = (Path(configured).expanduser() if configured else DEFAULT_DATA_DIR).resolve()
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _LOGGER.critical(f"Cannot use the data directory {data_dir} (set by {DATA_DIR_ENV} or the default): {e}")
        raise
    return data_dir


# The one place that defines where all application data is stored.
DATA_DIR = prepare_data_dir()

# Shipped with the code, not in DATA_DIR: a volume mounted there would hide it in the Docker image.
DEFAULT_CONFIG_PATH = Path(__file__).parent.resolve() / "default_config.yaml"
# Defaults that differ in the Home Assistant app (add-on), applied on top of the ones above.
ADDON_DEFAULT_CONFIG_PATH = DEFAULT_CONFIG_PATH.with_name("addon_default_config.yaml")
LEGACY_DEFAULT_CONFIG_NAME = "mytoyota_config.yaml"
REDACTED_VALUE = "***REDACTED***"

SENSITIVE_EXACT_KEYS = {
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "opencage_api_key",
    "google_maps_api_key",
    "credentials",
}
SENSITIVE_KEY_SUFFIXES = ("_api_key", "_apikey", "_password", "_secret", "_token")


class ConfigManager:
    """Manages loading, sanitizing, merging, updating, and observing application configuration."""

    def __init__(self, environ: Optional[Mapping[str, str]] = None):
        self.settings: dict = {}
        self._is_addon = install_channel(environ) == CHANNEL_ADDON
        self._listeners: List[Callable[[dict], None]] = []
        if logging.getLogger().handlers:
            self.warn_about_legacy_default_config()
        self.load()

    @property
    def user_config_path(self) -> Path:
        """Returns the dynamically calculated path to the user config file."""
        return DATA_DIR / "user_config.yaml"

    @staticmethod
    def warn_about_legacy_default_config() -> None:
        """Older versions read the defaults from the data directory; changes made there no longer apply."""
        legacy_path = DATA_DIR / LEGACY_DEFAULT_CONFIG_NAME
        if legacy_path.exists():
            _LOGGER.warning(
                f"{legacy_path} is no longer used. Move any changes you made there to user_config.yaml, then delete it."
            )

    def register_listener(self, callback: Callable[[dict], None]) -> None:
        """Registers a callback invoked whenever configuration is saved and reloaded."""
        if callback not in self._listeners:
            self._listeners.append(callback)

    def unregister_listener(self, callback: Callable[[dict], None]) -> None:
        """Removes a previously registered configuration listener."""
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify_listeners(self) -> None:
        for listener in list(self._listeners):
            try:
                listener(self.settings)
            except Exception as e:
                _LOGGER.error(f"Error executing configuration change listener: {e}", exc_info=True)

    @staticmethod
    def is_sensitive_key(key: str) -> bool:
        """Determines whether a configuration key holds secret material."""
        key_lower = str(key).lower()
        return key_lower in SENSITIVE_EXACT_KEYS or key_lower.endswith(SENSITIVE_KEY_SUFFIXES)

    @classmethod
    def sanitize(cls, value):
        """Returns a deep copy of a configuration structure with sensitive values redacted."""
        if isinstance(value, dict):
            sanitized = {}
            for key, child_value in value.items():
                if cls.is_sensitive_key(key):
                    sanitized[key] = REDACTED_VALUE if child_value else ""
                else:
                    sanitized[key] = cls.sanitize(child_value)
            return sanitized
        if isinstance(value, list):
            return [cls.sanitize(item) for item in value]
        return value

    @classmethod
    def strip_redacted(cls, value):
        """Returns a copy with REDACTED_VALUE placeholders omitted so existing secrets are preserved."""
        if isinstance(value, dict):
            cleaned = {}
            for key, child_value in value.items():
                if child_value == REDACTED_VALUE:
                    continue
                cleaned_child = cls.strip_redacted(child_value)
                cleaned[key] = cleaned_child
            return cleaned
        if isinstance(value, list):
            return [cls.strip_redacted(item) for item in value if item != REDACTED_VALUE]
        return value

    def _deep_merge(self, source: dict, destination: dict) -> dict:
        """Recursively merges 'source' dictionary values into 'destination'."""
        for key, value in source.items():
            if isinstance(value, dict) and key in destination and isinstance(destination[key], dict):
                self._deep_merge(value, destination[key])
            else:
                destination[key] = value
        return destination

    def _read_yaml_file(self, path: Path, is_default: bool = False) -> dict:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except FileNotFoundError as e:
            if is_default:
                _LOGGER.warning(f"Default config file not found at {path} ({e}). Using empty defaults.")
            else:
                _LOGGER.debug(f"User config file not found at {path} ({e}).")
            return {}
        except Exception as e:
            _LOGGER.error(f"Failed to parse YAML file at {path}: {e}", exc_info=True)
            raise

    def _read_default_settings(self) -> dict:
        """Returns the shipped defaults, with the Home Assistant app's own ones applied when running as such."""
        defaults = self._read_yaml_file(DEFAULT_CONFIG_PATH, is_default=True)
        if self._is_addon:
            self._deep_merge(self._read_yaml_file(ADDON_DEFAULT_CONFIG_PATH, is_default=True), defaults)
        return defaults

    def load(self) -> None:
        """Loads default config and overlays user_config.yaml settings."""
        default_settings = self._read_default_settings()
        user_settings = self._read_yaml_file(self.user_config_path, is_default=False)
        self.settings = self._deep_merge(
            source=user_settings,
            destination=default_settings,
        )
        _LOGGER.info("Configuration loaded successfully.")

    def merge_and_save(self, new_settings: dict) -> bool:
        """Merges new settings (ignoring redacted placeholders) into user_config.yaml and reloads."""
        try:
            sanitized_incoming = self.strip_redacted(new_settings)
            current_user_config = self._read_yaml_file(self.user_config_path, is_default=False)
            updated_user_config = self._deep_merge(sanitized_incoming, current_user_config)

            self.user_config_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.user_config_path, "w", encoding="utf-8") as f:
                yaml.dump(updated_user_config, f, default_flow_style=False, sort_keys=False)

            self.load()
            self._notify_listeners()
            return True
        except Exception as e:
            _LOGGER.error(f"Error merging and saving user config: {e}", exc_info=True)
            raise

    def update_and_reload(self, path_keys: list, new_value) -> bool:
        """Updates a nested setting path in user_config.yaml and reloads configuration."""
        try:
            nested_payload = {}
            cursor = nested_payload
            for key in path_keys[:-1]:
                cursor = cursor.setdefault(key, {})
            cursor[path_keys[-1]] = new_value

            self.merge_and_save(nested_payload)
            _LOGGER.info(f"Settings updated and reloaded: {'.'.join(path_keys)} set to {new_value}")
            return True
        except Exception as e:
            _LOGGER.error(f"Error updating settings for {'.'.join(path_keys)}: {e}", exc_info=True)
            return False


config_manager = ConfigManager()
