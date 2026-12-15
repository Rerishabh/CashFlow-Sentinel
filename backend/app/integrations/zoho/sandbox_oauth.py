from collections.abc import Callable, Iterable
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from urllib.parse import unquote, urlsplit

from fastapi import status
import httpx

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.integrations.zoho.sandbox_adapter import _sanitize_error_text

logger = get_logger(__name__)

_ORG_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
_DNS_HOSTNAME_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")
_PROD_ZOHO_HOST_PREFIXES = ("books.zoho.", "accounts.zoho.", "www.zohoapis.")


def parse_allowed_hosts(raw_hosts: str | Iterable[str]) -> frozenset[str]:
    """Parse comma-separated or iterable exact lowercase hostnames (rejecting wildcards)."""
    items = raw_hosts.split(",") if isinstance(raw_hosts, str) else list(raw_hosts)
    hosts: set[str] = set()
    for item in items:
        cleaned = item.strip().lower()
        if cleaned:
            hosts.add(cleaned)
    return frozenset(hosts)


def is_production_zoho_host(hostname: str) -> bool:
    """Return True if hostname matches known production Zoho endpoints."""
    host = hostname.strip().lower()
    return any(host.startswith(prefix) for prefix in _PROD_ZOHO_HOST_PREFIXES)


def _compute_credential_fingerprint(
    hmac_key: bytes, client_secret: str, refresh_token: str
) -> str:
    """Compute a non-reversible keyed HMAC-SHA256 fingerprint for cache isolation."""
    canonical = json.dumps(
        [client_secret, refresh_token], separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hmac.new(hmac_key, canonical, hashlib.sha256).hexdigest()


def validate_sandbox_url(
    raw_url: str,
    *,
    allowed_hosts: str | Iterable[str],
    label: str = "sandbox_url",
) -> str:
    """Validate a sandbox HTTPS URL against exact lowercase allowlisted hosts."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} is missing or empty.",
        )

    try:
        parsed = urlsplit(cleaned)
        port = parsed.port
    except ValueError as exc:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} is not a valid URL or port.",
        ) from exc

    if parsed.scheme.lower() != "https":
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} must use the 'https' scheme.",
        )

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} must not contain embedded URL credentials or userinfo.",
        )

    if parsed.query or "?" in cleaned:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} must not contain a query string.",
        )

    if parsed.fragment or "#" in cleaned:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} must not contain a URL fragment.",
        )

    path = parsed.path or ""
    candidate = path
    for _ in range(5):
        lowered_candidate = candidate.lower()
        if (
            ".." in candidate.split("/")
            or ".." in candidate
            or "\\" in candidate
            or "%2e" in lowered_candidate
            or "%2f" in lowered_candidate
            or "%5c" in lowered_candidate
            or "%25" in lowered_candidate
        ):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_url",
                message=f"{label} must not contain path traversal or encoded path separators.",
            )
        decoded = unquote(candidate)
        if decoded == candidate:
            break
        candidate = decoded
    else:
        if unquote(candidate) != candidate:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_url",
                message=f"{label} exceeds maximum URL percent-encoding depth.",
            )

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname or not _DNS_HOSTNAME_PATTERN.fullmatch(hostname):
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} does not contain a valid lowercase DNS hostname.",
        )

    if port not in (None, 443):
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} must use default HTTPS port 443.",
        )

    expected_netloc = hostname if port is None else f"{hostname}:{port}"
    if parsed.netloc != expected_netloc:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_url",
            message=f"{label} authority must be a lowercase DNS hostname (with optional :443).",
        )

    if is_production_zoho_host(hostname):
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="production_zoho_host_forbidden",
            message=f"{label} hostname '{hostname}' is a production Zoho host and is forbidden in sandbox mode.",
        )

    allowset = parse_allowed_hosts(allowed_hosts)
    if not allowset or hostname not in allowset or "*" in hostname:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="unallowlisted_sandbox_host",
            message=f"{label} hostname '{hostname}' is not in ZOHO_SANDBOX_ALLOWED_HOSTS.",
        )

    normalized_path = path.rstrip("/")
    return f"https://{hostname}{normalized_path}"


@dataclass(frozen=True)
class _CachedSandboxToken:
    access_token: str
    expires_at_monotonic: float


class SandboxOAuthTokenManager:
    """Isolated OAuth token manager/cache strictly for Zoho sandbox credentials.

    Never reads or falls back to production Zoho settings.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        refresh_buffer_seconds: int = 60,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._clock = clock
        self._refresh_buffer_seconds = refresh_buffer_seconds
        self._lock = threading.Lock()
        self._cache_hmac_key: bytes = secrets.token_bytes(32)
        self._cache: dict[tuple[str, str, str, str], _CachedSandboxToken] = {}

    def _validate_isolated_config(self) -> tuple[str, str, str, str, str]:
        if not self._settings.zoho_sandbox_enabled:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="sandbox_execution_disabled",
                message="ZOHO_SANDBOX_ENABLED is false; sandbox OAuth is disabled.",
            )

        org_id = self._settings.zoho_sandbox_organization_id.strip()
        if not org_id or not _ORG_ID_PATTERN.match(org_id):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_zoho_sandbox_organization_id",
                message="ZOHO_SANDBOX_ORGANIZATION_ID is missing or invalid.",
            )

        client_id = self._settings.zoho_sandbox_client_id.strip()
        client_secret = self._settings.zoho_sandbox_client_secret.strip()
        refresh_token = self._settings.zoho_sandbox_refresh_token.strip()
        if not client_id or not client_secret or not refresh_token:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="missing_sandbox_oauth_credentials",
                message="Dedicated sandbox OAuth credentials are required; production fallback is forbidden.",
            )

        accounts_url = validate_sandbox_url(
            self._settings.zoho_sandbox_accounts_url,
            allowed_hosts=self._settings.zoho_sandbox_allowed_hosts,
            label="ZOHO_SANDBOX_ACCOUNTS_URL",
        )
        return org_id, client_id, client_secret, refresh_token, accounts_url

    def get_access_token(self, *, force_refresh: bool = False) -> str:
        """Return a valid cached sandbox access token or refresh it via isolated transport."""
        org_id, client_id, client_secret, refresh_token, accounts_url = (
            self._validate_isolated_config()
        )
        cred_fingerprint = _compute_credential_fingerprint(
            self._cache_hmac_key, client_secret, refresh_token
        )
        cache_key = (org_id, client_id, accounts_url, cred_fingerprint)

        with self._lock:
            now = self._clock()
            cached = self._cache.get(cache_key)
            if (
                not force_refresh
                and cached is not None
                and now + self._refresh_buffer_seconds < cached.expires_at_monotonic
            ):
                return cached.access_token

            token_url = (
                accounts_url
                if accounts_url.endswith("/oauth/v2/token")
                else f"{accounts_url}/oauth/v2/token"
            )
            timeout = httpx.Timeout(
                connect=self._settings.zoho_sandbox_connect_timeout_seconds,
                read=self._settings.zoho_sandbox_read_timeout_seconds,
                write=self._settings.zoho_sandbox_connect_timeout_seconds,
                pool=self._settings.zoho_sandbox_connect_timeout_seconds,
            )

            try:
                with httpx.Client(
                    transport=self._transport,
                    follow_redirects=False,
                    timeout=timeout,
                ) as client:
                    response = client.post(
                        token_url,
                        data={
                            "grant_type": "refresh_token",
                            "client_id": client_id,
                            "client_secret": client_secret,
                            "refresh_token": refresh_token,
                        },
                    )
            except httpx.HTTPError as exc:
                logger.warning(
                    "Sandbox OAuth token request failed for org=%s (%s)",
                    org_id,
                    type(exc).__name__,
                )
                raise AppError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="sandbox_oauth_transport_error",
                    message=_sanitize_error_text(
                        f"Sandbox OAuth transport error ({type(exc).__name__})."
                    ),
                ) from exc

            if response.status_code != 200:
                logger.warning(
                    "Sandbox OAuth endpoint returned HTTP %s for org=%s",
                    response.status_code,
                    org_id,
                )
                raise AppError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="sandbox_oauth_rejected",
                    message=f"Sandbox OAuth endpoint rejected token request (HTTP {response.status_code}).",
                )

            try:
                data = response.json()
            except ValueError as exc:
                raise AppError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="sandbox_oauth_invalid_response",
                    message="Sandbox OAuth endpoint returned malformed JSON.",
                ) from exc

            if not isinstance(data, dict):
                raise AppError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="sandbox_oauth_invalid_response",
                    message="Sandbox OAuth response must be a JSON object.",
                )

            raw_token = data.get("access_token")
            if not isinstance(raw_token, str) or not raw_token.strip():
                raise AppError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="sandbox_oauth_missing_token",
                    message="Sandbox OAuth response did not include a non-empty string access_token.",
                )
            access_token = raw_token.strip()

            raw_expires = data.get("expires_in")
            if (
                not isinstance(raw_expires, int)
                or isinstance(raw_expires, bool)
                or raw_expires <= 0
            ):
                raise AppError(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    code="sandbox_oauth_invalid_expires_in",
                    message="Sandbox OAuth response 'expires_in' must be a positive integer.",
                )

            # Evict any prior credential-fingerprint entries for the same org/client/url
            for stale_key in [
                k for k in self._cache if k[:3] == (org_id, client_id, accounts_url) and k != cache_key
            ]:
                del self._cache[stale_key]

            self._cache[cache_key] = _CachedSandboxToken(
                access_token=access_token,
                expires_at_monotonic=self._clock() + raw_expires,
            )
            return access_token
