"""Optional dashboard login wall: multi-user accounts, password hashing, signed sessions and rate limiting.

The login wall is active unless ``ALLOW_UNSECURE`` (alias ``ALLOW_INSECURE``) is truthy, or "Require login"
is switched off in the Home Assistant app (see ``addon_options``). Accounts live in
``data/dashboard_users.json`` with PBKDF2-SHA256 password hashes; ``admin`` accounts have full access and
``viewer`` accounts are view-only. Sessions are stateless HMAC-signed cookies that become invalid as soon as
the account's ``session_generation`` changes (password or role change) or the account is deleted.
"""

import base64
import datetime
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Dict, List, Optional

from . import config, security
from .addon_options import addon_options
from .ingress import IngressInspector

_LOGGER = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "mydashboard_session"
ROLE_ADMIN = "admin"
ROLE_VIEWER = "viewer"
VALID_ROLES = (ROLE_ADMIN, ROLE_VIEWER)
TRUTHY_ENV_VALUES = {"1", "true", "yes", "on"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# C-struct-like environment variable names consumed by the login wall.
AUTH_ENV = {
    "allow_unsecure": ("ALLOW_UNSECURE", "ALLOW_INSECURE"),
    "admin_user": "DASHBOARD_ADMIN_USER",
    "admin_password": "DASHBOARD_ADMIN_PASSWORD",
    "session_ttl_hours": "SESSION_TTL_HOURS",
}
# Why the login wall is off and how to turn it on, for messages; the Home Assistant app has no compose file.
LOGIN_OFF_TEXT = {
    "reason": "ALLOW_UNSECURE=true",
    "hint": "Set ALLOW_UNSECURE=false in your compose file",
}
LOGIN_OFF_TEXT_ADDON = {
    "reason": "'Require login' is off in Home Assistant",
    "hint": "Turn on 'Require login' on the app's Configuration tab in Home Assistant and restart the app",
}
SESSION_TTL_HOURS = {"default": 168, "min": 1, "max": 8760}
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
MIN_PASSWORD_LENGTH = 8
PBKDF2_ITERATIONS = 600_000


# --- Domain exceptions (each carries the HTTP status the API router answers with) --------------


class AuthError(Exception):
    """Base class of account and login failures."""

    http_status = 400


class AccountValidationError(AuthError, ValueError):
    """Invalid username/password/role, duplicate account or a refused last-admin change."""

    http_status = 400


class AccountNotFoundError(AuthError, LookupError):
    http_status = 404


class SetupClosedError(AuthError):
    """The one-time initial admin setup was attempted after an account already exists."""

    http_status = 403


# --- Password hashing --------------------------------------------------------------------------


class PasswordHasher:
    """PBKDF2-HMAC-SHA256 password hashing with a random per-account salt."""

    algorithm = "pbkdf2_sha256"
    iterations = PBKDF2_ITERATIONS
    salt_bytes = 16

    @staticmethod
    def validate_password(password) -> str:
        if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
            raise AccountValidationError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
        return password

    @classmethod
    def _derive(cls, password: str, salt: bytes, iterations: int) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)

    @classmethod
    def hash_password(cls, password: str) -> Dict[str, object]:
        """Returns the stored hash fields of a new password; the plaintext is never stored."""
        salt = secrets.token_bytes(cls.salt_bytes)
        iterations = cls.iterations
        return {
            "password_hash": cls._derive(password, salt, iterations).hex(),
            "salt": salt.hex(),
            "hash_algorithm": cls.algorithm,
            "iterations": iterations,
        }

    @classmethod
    def verify(cls, password: str, record: dict) -> bool:
        try:
            salt = bytes.fromhex(record["salt"])
            expected = bytes.fromhex(record["password_hash"])
            iterations = int(record.get("iterations") or cls.iterations)
        except (KeyError, TypeError, ValueError) as e:
            _LOGGER.error(f"Stored password hash of account '{record.get('username')}' is unreadable: {e}")
            return False
        return hmac.compare_digest(cls._derive(password or "", salt, iterations), expected)


# --- Account store -----------------------------------------------------------------------------


class UserRepository:
    """Dashboard accounts persisted in data/dashboard_users.json (atomic writes, thread-safe)."""

    def __init__(self, hasher: Optional[PasswordHasher] = None):
        self.hasher = hasher or PasswordHasher()
        self._lock = threading.RLock()

    @property
    def users_file(self) -> Path:
        return config.DATA_DIR / "dashboard_users.json"

    # --- Persistence ---

    def _read(self) -> List[dict]:
        path = self.users_file
        if not path.exists():
            return []
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            _LOGGER.error(f"Could not read dashboard accounts from {path}: {e}", exc_info=True)
            raise
        users = data.get("users") if isinstance(data, dict) else None
        return [user for user in users if isinstance(user, dict)] if isinstance(users, list) else []

    def _write(self, users: List[dict]) -> None:
        path = self.users_file
        tmp_path = path.with_name(f"{path.name}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump({"users": users}, f, indent=2)
            if os.name != "nt":
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
        except Exception as e:
            _LOGGER.error(f"Could not write dashboard accounts to {path}: {e}", exc_info=True)
            raise

    # --- Helpers ---

    @staticmethod
    def public_view(user: dict) -> dict:
        """Account fields safe to return over the API (never hashes or salts)."""
        return {"username": user.get("username"), "role": user.get("role"), "created_at": user.get("created_at")}

    @staticmethod
    def validate_username(username) -> str:
        if not isinstance(username, str) or not USERNAME_PATTERN.match(username.strip()):
            raise AccountValidationError(
                "Username must be 1-64 characters using letters, digits and . _ @ - only."
            )
        return username.strip()

    @staticmethod
    def validate_role(role) -> str:
        if role not in VALID_ROLES:
            raise AccountValidationError(f"Role must be one of: {', '.join(VALID_ROLES)}.")
        return role

    @staticmethod
    def _find(users: List[dict], username: str) -> Optional[dict]:
        key = str(username or "").strip().lower()
        return next((user for user in users if str(user.get("username", "")).lower() == key), None)

    @staticmethod
    def _admin_count(users: List[dict]) -> int:
        return sum(1 for user in users if user.get("role") == ROLE_ADMIN)

    # --- Queries ---

    def has_users(self) -> bool:
        with self._lock:
            return len(self._read()) > 0

    def get(self, username: str) -> Optional[dict]:
        with self._lock:
            user = self._find(self._read(), username)
            return dict(user) if user else None

    def list_users(self) -> List[dict]:
        with self._lock:
            return [self.public_view(user) for user in self._read()]

    def verify_credentials(self, username: str, password: str) -> Optional[dict]:
        """Returns the account when the password matches, otherwise None (constant work for unknown names)."""
        user = self.get(username)
        if user is None:
            self.hasher.verify(password, {"salt": "00" * 16, "password_hash": "00" * 32})
            return None
        return user if self.hasher.verify(password, user) else None

    # --- Mutations ---

    def create(self, username: str, password: str, role: str = ROLE_VIEWER, only_if_empty: bool = False) -> dict:
        """Adds an account; only_if_empty makes the initial setup atomic (refused once any account exists)."""
        username = self.validate_username(username)
        role = self.validate_role(role)
        self.hasher.validate_password(password)
        with self._lock:
            users = self._read()
            if only_if_empty and users:
                raise SetupClosedError("Initial setup is not available.")
            if self._find(users, username):
                raise AccountValidationError(f"An account named '{username}' already exists.")
            user = {
                "username": username,
                "role": role,
                **self.hasher.hash_password(password),
                "session_generation": 1,
                "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
            users.append(user)
            self._write(users)
        _LOGGER.info(f"Dashboard account '{username}' created with role '{role}'.")
        return self.public_view(user)

    def update(self, username: str, role: Optional[str] = None, password: Optional[str] = None) -> dict:
        """Changes the role and/or password; either change invalidates the account's existing sessions."""
        if role is not None:
            self.validate_role(role)
        if password is not None:
            self.hasher.validate_password(password)
        with self._lock:
            users = self._read()
            user = self._find(users, username)
            if user is None:
                raise AccountNotFoundError(f"Account '{username}' not found.")
            changed = False
            if role is not None and role != user.get("role"):
                if user.get("role") == ROLE_ADMIN and self._admin_count(users) <= 1:
                    raise AccountValidationError("Cannot remove full access from the last remaining admin account.")
                user["role"] = role
                changed = True
            if password is not None:
                user.update(self.hasher.hash_password(password))
                changed = True
            if changed:
                user["session_generation"] = int(user.get("session_generation") or 1) + 1
                self._write(users)
                _LOGGER.info(f"Dashboard account '{user['username']}' updated (role={user['role']}).")
            return dict(user)

    def delete(self, username: str) -> None:
        with self._lock:
            users = self._read()
            user = self._find(users, username)
            if user is None:
                raise AccountNotFoundError(f"Account '{username}' not found.")
            if user.get("role") == ROLE_ADMIN and self._admin_count(users) <= 1:
                raise AccountValidationError("Cannot delete the last remaining admin account.")
            users.remove(user)
            self._write(users)
        _LOGGER.info(f"Dashboard account '{user['username']}' deleted.")

    def delete_all(self) -> None:
        """Removes every account, also from an unreadable file; the next visitor creates a new admin."""
        with self._lock:
            self.users_file.unlink(missing_ok=True)

    def bootstrap_from_env(self) -> bool:
        """Seeds the initial admin from DASHBOARD_ADMIN_USER/PASSWORD when no account exists yet."""
        username = (os.environ.get(AUTH_ENV["admin_user"]) or "").strip()
        password = os.environ.get(AUTH_ENV["admin_password"]) or ""
        if not username or not password:
            return False
        try:
            self.create(username, password, ROLE_ADMIN, only_if_empty=True)
        except SetupClosedError:
            return False
        except AccountValidationError as e:
            _LOGGER.error(f"Could not bootstrap the dashboard admin account from the environment: {e}")
            return False
        _LOGGER.info(f"Bootstrapped dashboard admin account '{username}' from the environment.")
        return True


# --- Session tokens ----------------------------------------------------------------------------


class SessionTokenSigner:
    """Stateless HMAC-SHA256 signed session tokens: base64url(JSON payload) '.' base64url(signature)."""

    key_context = b"dashboard-session-v1"

    def __init__(self, cipher=None):
        self.cipher = cipher or security.password_cipher
        self._key: Optional[bytes] = None

    @property
    def key(self) -> bytes:
        """Domain-separated signing key derived from the dashboard's secrets.key."""
        if self._key is None:
            self._key = hmac.new(self.cipher.load_key(), self.key_context, hashlib.sha256).digest()
        return self._key

    @staticmethod
    def _b64encode(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    @staticmethod
    def _b64decode(text: str) -> bytes:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

    def _signature(self, body: str) -> str:
        return self._b64encode(hmac.new(self.key, body.encode("ascii"), hashlib.sha256).digest())

    def sign(self, user: dict, ttl_seconds: int, now: Optional[float] = None) -> str:
        issued = int(now if now is not None else time.time())
        payload = {
            "u": str(user["username"]).lower(),
            "iat": issued,
            "exp": issued + int(ttl_seconds),
            "gen": int(user.get("session_generation") or 1),
        }
        body = self._b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        return f"{body}.{self._signature(body)}"

    def verify(self, token: Optional[str], now: Optional[float] = None) -> Optional[dict]:
        """Returns the payload of a correctly signed, unexpired token, otherwise None."""
        if not token or token.count(".") != 1:
            return None
        body, signature = token.split(".")
        try:
            if not hmac.compare_digest(self._signature(body), signature):
                return None
            payload = json.loads(self._b64decode(body))
        except (ValueError, UnicodeError) as e:
            _LOGGER.warning(f"Rejected malformed dashboard session token: {e}")
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("exp"), int):
            return None
        if payload["exp"] <= (now if now is not None else time.time()):
            return None
        return payload


# --- Login rate limiting -----------------------------------------------------------------------


class LoginRateLimiter:
    """Per-client sliding window of failed logins (5 failures within 300 s block further attempts)."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 300):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._failures: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, client_id: str, now: float) -> List[float]:
        recent = [t for t in self._failures.get(client_id, []) if now - t < self.window_seconds]
        if recent:
            self._failures[client_id] = recent
        else:
            self._failures.pop(client_id, None)
        return recent

    def retry_after(self, client_id: str, now: Optional[float] = None) -> int:
        """Seconds until the client may try again, or 0 when not blocked."""
        now = now if now is not None else time.time()
        with self._lock:
            recent = self._recent(client_id, now)
            if len(recent) < self.max_attempts:
                return 0
            return max(1, int(recent[-self.max_attempts] + self.window_seconds - now) + 1)

    def record_failure(self, client_id: str, now: Optional[float] = None) -> None:
        now = now if now is not None else time.time()
        with self._lock:
            recent = self._recent(client_id, now)
            recent.append(now)
            self._failures[client_id] = recent

    def clear(self, client_id: str) -> None:
        with self._lock:
            self._failures.pop(client_id, None)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()


# --- Facade ------------------------------------------------------------------------------------


class AuthManager:
    """Login wall facade: mode, session cookies, authenticated user lookup and request safety checks."""

    def __init__(self):
        self.users = UserRepository()
        self.signer = SessionTokenSigner()
        self.rate_limiter = LoginRateLimiter()
        self.ingress = IngressInspector(lambda: addon_options.active, admin_role=ROLE_ADMIN)

    @property
    def allow_unsecure(self) -> bool:
        """True when the login wall is disabled (remote control is then refused)."""
        return not addon_options.require_login or any(
            (os.environ.get(name) or "").strip().lower() in TRUTHY_ENV_VALUES for name in AUTH_ENV["allow_unsecure"]
        )

    @property
    def login_off_text(self) -> dict:
        """The 'reason' the login wall is off and the 'hint' how to turn it on, for user-facing messages."""
        return LOGIN_OFF_TEXT_ADDON if addon_options.active else LOGIN_OFF_TEXT

    @property
    def configured(self) -> bool:
        """True once at least one account exists (seeding the env admin first if requested)."""
        if self.users.has_users():
            return True
        return self.users.bootstrap_from_env()

    @property
    def session_ttl_seconds(self) -> int:
        raw = os.environ.get(AUTH_ENV["session_ttl_hours"])
        hours = SESSION_TTL_HOURS["default"]
        if raw:
            try:
                hours = int(raw)
            except ValueError as e:
                _LOGGER.warning(f"Invalid {AUTH_ENV['session_ttl_hours']}='{raw}' ({e}); using {hours} hours.")
        return max(SESSION_TTL_HOURS["min"], min(SESSION_TTL_HOURS["max"], hours)) * 3600

    # --- Sessions & Ingress ---

    def is_ingress(self, request) -> bool:
        return self.ingress.is_ingress(request)

    def ingress_prefix(self, request) -> str:
        return self.ingress.prefix(request)

    def prefixed_path(self, request, path: str) -> str:
        return self.ingress.prefixed_path(request, path)

    def get_authenticated_user(self, request) -> Optional[dict]:
        """Returns {'username', 'role'} for a trusted Ingress request or valid session cookie, otherwise None."""
        ingress_user = self.ingress.authenticated_user(request)
        if ingress_user is not None:
            return ingress_user
        payload = self.signer.verify(request.cookies.get(SESSION_COOKIE_NAME))
        if payload is None:
            return None
        try:
            user = self.users.get(payload.get("u"))
        except Exception as e:
            _LOGGER.error(f"Could not look up the session's dashboard account: {e}", exc_info=True)
            return None
        if user is None or payload.get("gen") != user.get("session_generation"):
            return None
        return {"username": user["username"], "role": user["role"]}

    @staticmethod
    def is_https(request) -> bool:
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        return request.url.scheme == "https" or forwarded == "https"

    def set_session_cookie(self, response, request, user: dict) -> None:
        ttl = self.session_ttl_seconds
        response.set_cookie(
            SESSION_COOKIE_NAME,
            self.signer.sign(user, ttl),
            max_age=ttl,
            path="/",
            httponly=True,
            samesite="lax",
            secure=self.is_https(request),
        )

    def clear_session_cookie(self, response, request) -> None:
        response.delete_cookie(
            SESSION_COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=self.is_https(request)
        )

    # --- Request safety ---

    @staticmethod
    def client_id(request) -> str:
        return request.client.host if request.client else "unknown"

    @staticmethod
    def sanitize_next_path(next_param: Optional[str]) -> str:
        """Allows only same-site relative paths as post-login redirect targets (prevents open redirects)."""
        path = (next_param or "").strip()
        if (
            not path.startswith("/")
            or path.startswith("//")
            or path.startswith("/\\")
            or path.startswith("/login")
            or any(ch in path for ch in "\r\n\t")
        ):
            return "/"
        return path

    @staticmethod
    def check_same_origin(request) -> bool:
        """Rejects state-changing requests whose Origin header names a different host (CSRF guard)."""
        if request.method.upper() not in UNSAFE_METHODS:
            return True
        origin = request.headers.get("origin")
        if not origin:
            return True
        expected = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0]
        origin_host = urllib.parse.urlparse(origin).netloc
        return bool(origin_host) and origin_host.strip().lower() == expected.strip().lower()


auth_manager = AuthManager()
