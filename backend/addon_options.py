"""Options of the Home Assistant app (add-on): the switches on its Configuration tab.

Home Assistant writes them to options.json in the data directory before every start, so they are read
once. Outside Home Assistant (see APP_INSTALL_CHANNEL) the file is ignored and the defaults apply.
"""

import json
import logging
from pathlib import Path
from typing import Mapping, Optional

from . import config
from .build_info import CHANNEL_ADDON, install_channel

_LOGGER = logging.getLogger(__name__)

OPTIONS_FILENAME = "options.json"
RESET_MARKER_FILENAME = "accounts_reset_done"
# Option names as in the app's config.yaml. A login is required whenever the setting is unclear.
DEFAULT_OPTIONS = {"require_login": True, "reset_accounts": False}


class AddonOptions:
    """Reads the switches set in Home Assistant."""

    def __init__(self, environ: Optional[Mapping[str, str]] = None):
        self._environ = environ
        self._active: Optional[bool] = None
        self._options: Optional[dict] = None

    @property
    def active(self) -> bool:
        """True when running as a Home Assistant app."""
        if self._active is None:
            self._active = install_channel(self._environ) == CHANNEL_ADDON
        return self._active

    @property
    def require_login(self) -> bool:
        return self._get("require_login")

    @property
    def reset_accounts(self) -> bool:
        return self._get("reset_accounts")

    def _get(self, name: str) -> bool:
        if self._options is None:
            self._options = self._load() if self.active else dict(DEFAULT_OPTIONS)
        return self._options[name]

    @staticmethod
    def _load() -> dict:
        options = dict(DEFAULT_OPTIONS)
        path = config.DATA_DIR / OPTIONS_FILENAME
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(stored, dict):
                raise ValueError(f"expected an object, got {type(stored).__name__}")
        except (OSError, ValueError) as e:
            _LOGGER.error(f"Could not read the Home Assistant app options from {path}, using the defaults: {e}")
            return options
        for name, default in DEFAULT_OPTIONS.items():
            value = stored.get(name, default)
            if isinstance(value, bool):
                options[name] = value
            else:
                _LOGGER.error(f"Ignoring invalid Home Assistant app option {name}={value!r}, using {default}.")
        return options


class AccountReset:
    """Deletes the dashboard accounts once each time the "Reset accounts" switch is turned on.

    A marker file remembers that it was done, so leaving the switch on does not delete the new accounts
    at every restart. Turning the switch off removes the marker.
    """

    def __init__(self, options: AddonOptions, users):
        self.options = options
        self.users = users

    @property
    def marker_path(self) -> Path:
        return config.DATA_DIR / RESET_MARKER_FILENAME

    def run(self) -> bool:
        """Applies the switch at startup; returns True if the accounts were deleted."""
        if not self.options.active:
            return False
        try:
            if not self.options.reset_accounts:
                self.marker_path.unlink(missing_ok=True)
                return False
            if self.marker_path.exists():
                _LOGGER.info("The dashboard accounts were already reset. You can turn off 'Reset accounts' again.")
                return False
            # Marker first: if it cannot be written, every restart would delete the accounts again.
            self.marker_path.touch()
            try:
                self.users.delete_all()
            except Exception:
                self.marker_path.unlink(missing_ok=True)
                raise
        except Exception as e:
            _LOGGER.error(f"Could not apply the 'Reset accounts' switch: {e}", exc_info=True)
            return False
        _LOGGER.warning(
            "All dashboard accounts were deleted because 'Reset accounts' is on. "
            "Open the dashboard to create a new admin account, then turn the switch off."
        )
        return True


addon_options = AddonOptions()
