import json
import logging
import os
from pathlib import Path
from typing import Optional

from . import config, security
from .config import config_manager

_LOGGER = logging.getLogger(__name__)


class CredentialsManager:
    """Manages loading and saving encrypted Toyota account credentials."""

    @property
    def credentials_file(self) -> Path:
        return config.DATA_DIR / "credentials.json"

    def save_credentials(self, username: str, password: str) -> None:
        """Encrypts and saves credentials to the credentials file."""
        encrypted_password = security.encrypt_password(password)
        if not encrypted_password:
            raise ValueError("Failed to encrypt password.")

        data = {"username": username, "password": encrypted_password}
        self.credentials_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.credentials_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        _LOGGER.info(f"Credentials saved for user: {username}")

    def load_credentials(self) -> tuple[Optional[str], Optional[str]]:
        """
        Loads credentials securely.
        Priority: Environment Vars > credentials.json > mytoyota_config.yaml.
        """
        _LOGGER.debug("Attempting to load credentials...")
        username_env = os.environ.get("MYT_USERNAME")
        password_env = os.environ.get("MYT_PASSWORD")
        if username_env and password_env:
            _LOGGER.info("Loading credentials from environment variables.")
            return username_env, password_env

        cred_path = self.credentials_file
        if cred_path.exists():
            try:
                with open(cred_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                username = data.get("username")
                encrypted_pass = data.get("password")
                if not encrypted_pass:
                    _LOGGER.warning("Password field is missing from credentials file.")

                password = security.decrypt_password(encrypted_pass)
                if not password:
                    _LOGGER.error("Password decryption failed.")

                if username and password:
                    _LOGGER.info("Successfully loaded credentials from secure file.")
                    return username, password
                _LOGGER.error("Failed to get username/password from secure file after processing.")
            except Exception as e:
                _LOGGER.error(f"Could not load/decrypt from {cred_path}: {e}", exc_info=True)

        config_creds = config_manager.settings.get("credentials", {})
        if config_creds.get("username") and config_creds.get("password"):
            _LOGGER.warning("Loading credentials from configuration file. Please migrate via Settings page.")
            return config_creds.get("username"), config_creds.get("password")

        _LOGGER.error("All credential sources exhausted. No credentials loaded.")
        return None, None

    def get_username(self) -> Optional[str]:
        """Loads just the username to display on the settings page."""
        username, _ = self.load_credentials()
        return username


credentials_manager = CredentialsManager()
save_credentials = credentials_manager.save_credentials
load_credentials = credentials_manager.load_credentials
get_username = credentials_manager.get_username
