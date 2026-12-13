import threading
import time
from typing import Any, Callable

import httpx

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.integrations.zoho.regions import ZohoConfigError, resolve_zoho_endpoints

logger = get_logger(__name__)

# Error codes returned by Zoho that indicate the refresh token is invalid/revoked
_TERMINAL_OAUTH_ERRORS = frozenset(
    {"invalid_grant", "invalid_client", "invalid_code", "access_denied", "unauthorized_client"}
)

HttpTokenTransport = Callable[[str, dict[str, str], float], dict[str, Any]]


class ZohoAuthError(Exception):
    """Sanitized Zoho OAuth error (never contains tokens or secrets)."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        requires_reconnect: bool = False,
    ) -> None:
        self.code = code
        self.message = message
        self.requires_reconnect = requires_reconnect
        super().__init__(message)


def _default_http_transport(
    token_url: str, form_data: dict[str, str], timeout_seconds: float
) -> dict[str, Any]:
    response = httpx.post(token_url, data=form_data, timeout=timeout_seconds)
    if response.status_code >= 400:
        try:
            body = response.json()
            err_code = str(body.get("error", f"http_{response.status_code}"))
        except Exception:
            err_code = f"http_{response.status_code}"
        raise ZohoAuthError(
            err_code,
            f"Zoho OAuth token request failed ({err_code}).",
            requires_reconnect=err_code in _TERMINAL_OAUTH_ERRORS or response.status_code in (400, 401),
        )
    return dict(response.json())


class ZohoOAuthManager:
    """Thread-safe, in-memory Zoho OAuth access-token manager using monotonic clock."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        transport: HttpTokenTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport or _default_http_transport
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._cached_access_token: str | None = None
        self._expires_at_monotonic: float = 0.0
        self._refresh_token_invalid: bool = False

    def _active_settings(self) -> Settings:
        return self._settings or get_settings()

    @property
    def requires_reconnect(self) -> bool:
        return self._refresh_token_invalid

    def invalidate_token(self) -> None:
        """Clear cached access token from memory."""
        with self._lock:
            self._cached_access_token = None
            self._expires_at_monotonic = 0.0

    def reset_reconnection_state(self) -> None:
        """Clear invalid-refresh-token lock after credentials have been rotated."""
        with self._lock:
            self._refresh_token_invalid = False
            self._cached_access_token = None
            self._expires_at_monotonic = 0.0

    def get_access_token(self) -> str:
        """Return a valid cached access token or refresh it safely under a lock."""
        cfg = self._active_settings()
        if not cfg.zoho_integration_enabled:
            raise ZohoAuthError(
                "zoho_integration_disabled",
                "Zoho integration is disabled by configuration.",
                requires_reconnect=False,
            )

        with self._lock:
            now = self._clock()
            buffer_sec = max(0, cfg.zoho_token_refresh_buffer_seconds)

            if (
                self._cached_access_token is not None
                and now < (self._expires_at_monotonic - buffer_sec)
            ):
                return self._cached_access_token

            if self._refresh_token_invalid:
                raise ZohoAuthError(
                    "zoho_reconnect_required",
                    "Zoho refresh token is invalid or revoked; explicit reconnection is required.",
                    requires_reconnect=True,
                )

            try:
                endpoints = resolve_zoho_endpoints(
                    cfg.zoho_region,
                    accounts_override=cfg.zoho_accounts_url,
                    books_override=cfg.zoho_books_api_base_url,
                )
            except ZohoConfigError as exc:
                raise ZohoAuthError(exc.code, exc.message, requires_reconnect=False) from exc

            missing = [
                name
                for name, val in (
                    ("ZOHO_CLIENT_ID", cfg.zoho_client_id),
                    ("ZOHO_CLIENT_SECRET", cfg.zoho_client_secret),
                    ("ZOHO_REFRESH_TOKEN", cfg.zoho_refresh_token),
                )
                if not val.strip()
            ]
            if missing:
                raise ZohoAuthError(
                    "zoho_not_configured",
                    f"Missing Zoho OAuth credentials: {', '.join(missing)}.",
                    requires_reconnect=False,
                )

            token_url = f"{endpoints.accounts_url}/oauth/v2/token"
            form_data = {
                "grant_type": "refresh_token",
                "client_id": cfg.zoho_client_id.strip(),
                "client_secret": cfg.zoho_client_secret.strip(),
                "refresh_token": cfg.zoho_refresh_token.strip(),
            }

            try:
                payload = self._transport(token_url, form_data, cfg.zoho_http_timeout_seconds)
            except ZohoAuthError as exc:
                self._cached_access_token = None
                self._expires_at_monotonic = 0.0
                if exc.requires_reconnect:
                    self._refresh_token_invalid = True
                logger.warning("Zoho OAuth token refresh failed (code=%s).", exc.code)
                raise
            except httpx.HTTPError as exc:
                self._cached_access_token = None
                self._expires_at_monotonic = 0.0
                logger.warning("Zoho OAuth HTTP error (%s).", type(exc).__name__)
                raise ZohoAuthError(
                    "zoho_transport_error",
                    "Unable to reach Zoho OAuth endpoint.",
                    requires_reconnect=False,
                ) from exc
            except Exception as exc:
                self._cached_access_token = None
                self._expires_at_monotonic = 0.0
                logger.warning("Zoho OAuth unexpected failure (%s).", type(exc).__name__)
                raise ZohoAuthError(
                    "zoho_token_error",
                    "Zoho OAuth token exchange failed.",
                    requires_reconnect=False,
                ) from exc

            if "error" in payload:
                err_code = str(payload["error"])
                self._cached_access_token = None
                self._expires_at_monotonic = 0.0
                is_terminal = err_code in _TERMINAL_OAUTH_ERRORS
                if is_terminal:
                    self._refresh_token_invalid = True
                logger.warning("Zoho OAuth rejected refresh (error=%s).", err_code)
                raise ZohoAuthError(
                    err_code,
                    f"Zoho OAuth rejected token refresh ({err_code}).",
                    requires_reconnect=is_terminal,
                )

            access_token = payload.get("access_token")
            expires_in = payload.get("expires_in", 3600)
            if not isinstance(access_token, str) or not access_token:
                self._cached_access_token = None
                self._expires_at_monotonic = 0.0
                raise ZohoAuthError(
                    "zoho_invalid_token_response",
                    "Zoho OAuth response did not include a valid access token.",
                    requires_reconnect=False,
                )

            try:
                ttl_seconds = max(1, int(expires_in))
            except (TypeError, ValueError):
                ttl_seconds = 3600

            self._cached_access_token = access_token
            self._expires_at_monotonic = self._clock() + ttl_seconds
            return access_token
