# app/security.py
import logging
from pathlib import Path
from typing import Optional
from cryptography.fernet import Fernet
from .config import DATA_DIR

_LOGGER = logging.getLogger(__name__)
KEY_FILE = DATA_DIR / "secrets.key"


class PasswordCipher:
    """Encapsulates Fernet key management and password encryption/decryption."""

    def __init__(self, key_file: Path = KEY_FILE):
        self.key_file = key_file
        self._fernet: Optional[Fernet] = None
        self._initialize()

    def _initialize(self):
        try:
            key = self.load_key()
            self._fernet = Fernet(key)
        except Exception as e:
            _LOGGER.critical(f"Could not load or generate encryption key: {e}", exc_info=True)
            self._fernet = None

    def generate_key(self) -> bytes:
        """Generates a new Fernet key and saves it to the key file."""
        key = Fernet.generate_key()
        with open(self.key_file, "wb") as f:
            f.write(key)
        _LOGGER.info("New encryption key generated and saved.")
        return key

    def load_key(self) -> bytes:
        """Loads the Fernet key from the key file, generating it if it doesn't exist."""
        if not self.key_file.exists():
            return self.generate_key()
        with open(self.key_file, "rb") as f:
            return f.read()

    def encrypt_password(self, password: str) -> Optional[str]:
        """Encrypts a password string."""
        if not self._fernet or not password:
            return None
        try:
            return self._fernet.encrypt(password.encode()).decode()
        except Exception as e:
            _LOGGER.error(f"Failed to encrypt password: {e}", exc_info=True)
            return None

    def decrypt_password(self, encrypted_password: str) -> Optional[str]:
        """Decrypts an encrypted password string."""
        if not self._fernet or not encrypted_password:
            return None
        try:
            return self._fernet.decrypt(encrypted_password.encode()).decode()
        except Exception as e:
            _LOGGER.error(f"Failed to decrypt password. The key may have changed or data is corrupt: {e}")
            return None


password_cipher = PasswordCipher()
generate_key = password_cipher.generate_key
load_key = password_cipher.load_key
encrypt_password = password_cipher.encrypt_password
decrypt_password = password_cipher.decrypt_password
