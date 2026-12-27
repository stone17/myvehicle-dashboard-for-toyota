"""Home Assistant Ingress detection, prefix sanitization and Supervisor user identity."""

from typing import Callable, Optional

SUPERVISOR_INGRESS_IP = "172.30.32.2"
DEFAULT_INGRESS_USER = "Home Assistant"
MAX_DISPLAY_NAME_LENGTH = 64

# C-struct-like header names set by Home Assistant Core and the Supervisor Ingress proxy.
# X-Forwarded-Prefix (Home Assistant 2026.12+) is preferred over deprecated X-Ingress-Path; never apply both.
INGRESS_HEADERS = {
    "prefixes": ("x-forwarded-prefix", "x-ingress-path"),
    "user_names": ("x-remote-user-display-name", "x-remote-user-name"),
}


class IngressInspector:
    """Validates requests coming through Home Assistant's Supervisor Ingress proxy (172.30.32.2)."""

    def __init__(self, is_addon_active: Callable[[], bool], admin_role: str = "admin"):
        self._is_addon_active = is_addon_active
        self._admin_role = admin_role

    def is_ingress(self, request) -> bool:
        """True only when running as a Home Assistant app and the TCP peer is the Supervisor proxy."""
        if not self._is_addon_active():
            return False
        client = getattr(request, "client", None)
        return bool(client) and client.host == SUPERVISOR_INGRESS_IP

    @staticmethod
    def sanitize_prefix(raw: Optional[str]) -> str:
        """Normalizes a forwarded URL prefix to '/segment/...' without a trailing slash, or '' if unsafe."""
        prefix = (raw or "").strip().rstrip("/")
        if (
            not prefix
            or not prefix.startswith("/")
            or prefix.startswith("//")
            or "\\" in prefix
            or any(ch in prefix for ch in "\r\n\t?# ")
        ):
            return ""
        return prefix

    def prefix(self, request) -> str:
        """The trusted Ingress base path (e.g. '/api/hassio_ingress/<token>'), or '' outside Ingress."""
        if not self.is_ingress(request):
            return ""
        for header in INGRESS_HEADERS["prefixes"]:
            raw = request.headers.get(header)
            if raw:
                return self.sanitize_prefix(raw.split(",")[0])
        return ""

    def prefixed_path(self, request, path: str) -> str:
        """Prepends the trusted Ingress base path (if any) to an app-root path starting with '/'."""
        target = path if path.startswith("/") else f"/{path}"
        base = self.prefix(request)
        return f"{base}{target}" if base else target

    def authenticated_user(self, request) -> Optional[dict]:
        """Returns the Home Assistant-authenticated admin identity for an Ingress request, else None."""
        if not self.is_ingress(request):
            return None
        username = DEFAULT_INGRESS_USER
        for header in INGRESS_HEADERS["user_names"]:
            candidate = (request.headers.get(header) or "").strip()
            if candidate and not any(ch in candidate for ch in "\r\n\t"):
                username = candidate[:MAX_DISPLAY_NAME_LENGTH]
                break
        return {"username": username, "role": self._admin_role, "ingress": True}
