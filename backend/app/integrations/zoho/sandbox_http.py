from dataclasses import dataclass
from decimal import Decimal
import json
import re
from typing import Any
from urllib.parse import unquote

from fastapi import status
import httpx

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.integrations.zoho.sandbox_adapter import _sanitize_error_text
from app.integrations.zoho.sandbox_governance import (
    enforce_sandbox_action_binding,
    enforce_sandbox_write_gate,
)
from app.integrations.zoho.sandbox_oauth import (
    SandboxOAuthTokenManager,
    validate_sandbox_url,
)

logger = get_logger(__name__)

ALLOWED_SANDBOX_HTTP_METHODS: frozenset[str] = frozenset({"GET", "POST"})
_ORG_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
_NORMALIZED_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "authorizationheader",
        "accesstoken",
        "refreshtoken",
        "clientsecret",
        "apikey",
        "password",
        "pwd",
        "secret",
        "token",
        "xauthtoken",
    }
)


def _normalize_payload_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def validate_sandbox_relative_path(raw_path: str) -> str:
    """Validate a relative Books API endpoint path against traversal and injection."""
    if not isinstance(raw_path, str) or not raw_path:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_path",
            message="Sandbox endpoint path must be a non-empty string.",
        )

    if any(ord(ch) < 32 or ch.isspace() for ch in raw_path):
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_path",
            message="Sandbox endpoint path must not contain whitespace or control characters.",
        )

    if not raw_path.startswith("/") or raw_path.startswith("//") or "://" in raw_path:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_path",
            message="Sandbox endpoint path must be a relative path starting with '/'.",
        )

    if "?" in raw_path or "#" in raw_path:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_path",
            message="Sandbox endpoint path must not contain query strings or fragments.",
        )

    candidate = raw_path
    for _ in range(5):
        lowered = candidate.lower()
        if (
            ".." in candidate.split("/")
            or ".." in candidate
            or "\\" in candidate
            or "%2e" in lowered
            or "%2f" in lowered
            or "%5c" in lowered
            or "%25" in lowered
        ):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_path",
                message="Sandbox endpoint path must not contain traversal or encoded separators.",
            )
        decoded = unquote(candidate)
        if decoded == candidate:
            break
        candidate = decoded
    else:
        if unquote(candidate) != candidate:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_path",
                message="Sandbox endpoint path exceeds maximum percent-encoding depth.",
            )

    return raw_path


def _serialize_decimal_json_fragment(obj: Any) -> str:
    """Serialize JSON preserving Decimal as an unquoted JSON number without binary float."""
    if isinstance(obj, Decimal):
        if not obj.is_finite():
            raise ValueError("Non-finite Decimal cannot be serialized to JSON.")
        return format(obj, "f")
    if isinstance(obj, dict):
        items = [
            f"{json.dumps(str(k))}:{_serialize_decimal_json_fragment(v)}"
            for k, v in obj.items()
        ]
        return "{" + ",".join(items) + "}"
    if isinstance(obj, (list, tuple)):
        return "[" + ",".join(_serialize_decimal_json_fragment(v) for v in obj) + "]"
    return json.dumps(obj)


def serialize_decimal_json_bytes(payload: dict[str, Any]) -> bytes:
    """Serialize payload dict to UTF-8 JSON bytes preserving Decimal precision."""
    return _serialize_decimal_json_fragment(payload).encode("utf-8")


@dataclass(frozen=True)
class SandboxTransportResponse:
    """Normalized HTTP transport outcome for Zoho Books sandbox calls."""

    status: str  # "OK" | "REJECTED" | "UNCERTAIN"
    http_status: int | None
    payload: dict[str, Any] | None
    sanitized_message: str


class SandboxBooksHttpTransport:
    """Host-validated Zoho Books sandbox HTTP transport (zero auto-retries, no redirect following)."""

    def __init__(
        self,
        settings: Settings,
        token_manager: SandboxOAuthTokenManager,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._token_manager = token_manager
        self._transport = transport

    def _sanitize_string_value(self, text: str, *, access_token: str | None = None) -> str:
        # 1. Redact full Authorization headers (including optional auth scheme + token) in one pass
        scrubbed = re.sub(
            r"(?i)\bAuthorization\s*[:=]\s*(?:(?:Zoho-oauthtoken|Bearer|Basic)\s+)?\S+",
            "Authorization: [REDACTED]",
            text,
        )
        # 2. Redact standalone scheme + credential tokens
        scrubbed = re.sub(
            r"(?i)\b(?:Zoho-oauthtoken|Bearer|Basic)\s+\S+",
            "[REDACTED]",
            scrubbed,
        )
        # 3. Redact secret-like key=value / key:value assignments while preserving business text
        scrubbed = re.sub(
            r"(?i)\b(client_secret|refresh_token|access_token|api_key|apikey|password|pwd|secret|token)\s*([:=])\s*\S+",
            r"\1\2[REDACTED]",
            scrubbed,
        )
        # 4. Scrub any exact configured/active credential values
        for secret in (
            access_token,
            self._settings.zoho_sandbox_client_secret,
            self._settings.zoho_sandbox_refresh_token,
        ):
            if secret and secret.strip():
                scrubbed = scrubbed.replace(secret.strip(), "[REDACTED]")
        return scrubbed

    def _scrub_secrets(self, text: str, *, access_token: str | None = None) -> str:
        scrubbed = self._sanitize_string_value(text, access_token=access_token)
        return _sanitize_error_text(scrubbed)

    def _sanitize_payload(self, obj: Any, *, access_token: str | None = None) -> Any:
        if isinstance(obj, dict):
            sanitized: dict[str, Any] = {}
            for key, value in obj.items():
                key_str = str(key)
                if _normalize_payload_key(key_str) in _NORMALIZED_SENSITIVE_KEYS:
                    sanitized[key_str] = "[REDACTED]"
                else:
                    sanitized[key_str] = self._sanitize_payload(
                        value, access_token=access_token
                    )
            return sanitized
        if isinstance(obj, list):
            return [self._sanitize_payload(item, access_token=access_token) for item in obj]
        if isinstance(obj, str):
            return self._sanitize_string_value(obj, access_token=access_token)
        return obj

    def request(
        self,
        *,
        method: str,
        path: str,
        action_type: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> SandboxTransportResponse:
        """Execute a validated sandbox HTTP request and classify OK / REJECTED / UNCERTAIN."""
        if not isinstance(action_type, str) or not action_type.strip():
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="sandbox_action_not_allowed",
                message="A non-empty string action_type is required for every sandbox HTTP request.",
            )

        enforce_sandbox_write_gate(
            settings=self._settings,
            action_type=action_type,
            attempt_sandbox_mode=True,
        )

        normalized_method = method.strip().upper()
        if normalized_method not in ALLOWED_SANDBOX_HTTP_METHODS:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="disallowed_sandbox_http_method",
                message=f"HTTP method '{normalized_method}' is not permitted on sandbox Books transport.",
            )

        rel_path = validate_sandbox_relative_path(path)
        enforce_sandbox_action_binding(
            action_type=action_type,
            method=normalized_method,
            path=rel_path,
        )

        base_url = validate_sandbox_url(
            self._settings.zoho_sandbox_books_api_base_url,
            allowed_hosts=self._settings.zoho_sandbox_allowed_hosts,
            label="ZOHO_SANDBOX_BOOKS_API_BASE_URL",
        )

        org_id = self._settings.zoho_sandbox_organization_id.strip()
        if not org_id or not _ORG_ID_PATTERN.match(org_id):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_zoho_sandbox_organization_id",
                message="ZOHO_SANDBOX_ORGANIZATION_ID is missing or invalid.",
            )

        access_token = self._token_manager.get_access_token()
        target_url = f"{base_url}{rel_path}"

        headers: dict[str, str] = {
            "Authorization": f"Zoho-oauthtoken {access_token}",
            "Accept": "application/json",
        }
        if idempotency_key and idempotency_key.strip():
            headers["X-Idempotency-Key"] = idempotency_key.strip()

        merged_params: dict[str, Any] = {**(params or {}), "organization_id": org_id}
        timeout = httpx.Timeout(
            connect=self._settings.zoho_sandbox_connect_timeout_seconds,
            read=self._settings.zoho_sandbox_read_timeout_seconds,
            write=self._settings.zoho_sandbox_connect_timeout_seconds,
            pool=self._settings.zoho_sandbox_connect_timeout_seconds,
        )

        try:
            body_bytes = (
                serialize_decimal_json_bytes(json_body) if json_body is not None else None
            )
            if body_bytes is not None:
                headers["Content-Type"] = "application/json"
            with httpx.Client(
                transport=self._transport,
                follow_redirects=False,
                timeout=timeout,
            ) as client:
                response = client.request(
                    method=normalized_method,
                    url=target_url,
                    params=merged_params,
                    headers=headers,
                    content=body_bytes,
                )
        except httpx.HTTPError as exc:
            logger.warning(
                "Sandbox Books HTTP transport error on %s %s (%s)",
                normalized_method,
                rel_path,
                type(exc).__name__,
            )
            return SandboxTransportResponse(
                status="UNCERTAIN",
                http_status=None,
                payload=None,
                sanitized_message=self._scrub_secrets(
                    f"Sandbox Books transport error ({type(exc).__name__}); outcome is UNCERTAIN.",
                    access_token=access_token,
                ),
            )

        code = response.status_code

        # Redirects are never followed and always treated as ambiguous (UNCERTAIN)
        if 300 <= code < 400:
            return SandboxTransportResponse(
                status="UNCERTAIN",
                http_status=code,
                payload=None,
                sanitized_message=(
                    f"Sandbox Books endpoint returned HTTP {code} redirect (not followed); "
                    "outcome is UNCERTAIN."
                ),
            )

        if code >= 500:
            return SandboxTransportResponse(
                status="UNCERTAIN",
                http_status=code,
                payload=None,
                sanitized_message=(
                    f"Sandbox Books endpoint returned HTTP {code}; outcome is UNCERTAIN."
                ),
            )

        if 200 <= code < 300:
            if not response.content:
                return SandboxTransportResponse(
                    status="UNCERTAIN",
                    http_status=code,
                    payload=None,
                    sanitized_message="Sandbox Books endpoint returned an empty 2xx body; outcome is UNCERTAIN.",
                )
            try:
                parsed = json.loads(response.content.decode("utf-8"), parse_float=Decimal)
            except (UnicodeDecodeError, json.JSONDecodeError):
                return SandboxTransportResponse(
                    status="UNCERTAIN",
                    http_status=code,
                    payload=None,
                    sanitized_message="Sandbox Books endpoint returned non-JSON 2xx body; outcome is UNCERTAIN.",
                )
            if not isinstance(parsed, dict):
                return SandboxTransportResponse(
                    status="UNCERTAIN",
                    http_status=code,
                    payload=None,
                    sanitized_message="Sandbox Books endpoint returned non-object 2xx JSON; outcome is UNCERTAIN.",
                )
            return SandboxTransportResponse(
                status="OK",
                http_status=code,
                payload=self._sanitize_payload(parsed, access_token=access_token),
                sanitized_message="OK",
            )

        if 400 <= code < 500:
            if code in {408, 429}:
                return SandboxTransportResponse(
                    status="UNCERTAIN",
                    http_status=code,
                    payload=None,
                    sanitized_message=(
                        f"Sandbox Books endpoint returned HTTP {code}; outcome is UNCERTAIN."
                    ),
                )

            try:
                err_json = json.loads(response.content.decode("utf-8"), parse_float=Decimal)
            except (UnicodeDecodeError, json.JSONDecodeError):
                return SandboxTransportResponse(
                    status="UNCERTAIN",
                    http_status=code,
                    payload=None,
                    sanitized_message=(
                        f"Sandbox Books endpoint returned non-JSON HTTP {code}; outcome is UNCERTAIN."
                    ),
                )

            if not isinstance(err_json, dict):
                return SandboxTransportResponse(
                    status="UNCERTAIN",
                    http_status=code,
                    payload=None,
                    sanitized_message=(
                        f"Sandbox Books endpoint returned non-object HTTP {code}; outcome is UNCERTAIN."
                    ),
                )

            raw_msg = err_json.get("message") or err_json.get("error")
            raw_err = raw_msg if isinstance(raw_msg, str) else ""
            lowered_err = raw_err.lower()
            if "already exists" in lowered_err or "duplicate" in lowered_err:
                return SandboxTransportResponse(
                    status="UNCERTAIN",
                    http_status=code,
                    payload=None,
                    sanitized_message=self._scrub_secrets(
                        raw_err, access_token=access_token
                    ),
                )

            cleaned_err = self._scrub_secrets(
                raw_err or f"Sandbox Books request rejected with HTTP {code}.",
                access_token=access_token,
            )
            logger.warning(
                "Sandbox Books request rejected with HTTP %s on %s %s",
                code,
                normalized_method,
                rel_path,
            )
            return SandboxTransportResponse(
                status="REJECTED",
                http_status=code,
                payload=None,
                sanitized_message=cleaned_err,
            )

        return SandboxTransportResponse(
            status="UNCERTAIN",
            http_status=code,
            payload=None,
            sanitized_message=f"Unexpected HTTP {code} from sandbox Books endpoint; outcome is UNCERTAIN.",
        )
