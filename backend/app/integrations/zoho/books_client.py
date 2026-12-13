from dataclasses import dataclass, field
from datetime import datetime, timezone
import time
from typing import Any, Callable

import httpx

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.integrations.zoho.oauth import ZohoAuthError, ZohoOAuthManager
from app.integrations.zoho.regions import ZohoConfigError, resolve_zoho_endpoints

logger = get_logger(__name__)

# (url, headers, params, timeout) -> (status_code, response_headers, json_body)
HttpGetTransport = Callable[
    [str, dict[str, str], dict[str, Any], float],
    tuple[int, dict[str, str], dict[str, Any]],
]


class ZohoBooksApiError(Exception):
    """Sanitized Zoho Books read error (never contains tokens or secrets)."""

    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass
class ZohoFetchResult:
    fetch_status: str  # "success" | "partial" | "failed"
    authentication_state: str  # "authenticated" | "not_checked" | "reconnect_required"
    pages_fetched: int
    records_fetched: int
    items: list[dict[str, Any]] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    fetched_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def _default_http_get(
    url: str, headers: dict[str, str], params: dict[str, Any], timeout: float
) -> tuple[int, dict[str, str], dict[str, Any]]:
    resp = httpx.get(url, headers=headers, params=params, timeout=timeout)
    try:
        body = dict(resp.json())
    except Exception:
        body = {}
    return resp.status_code, dict(resp.headers), body


class ZohoBooksReadClient:
    """Strictly read-only (GET-only) Zoho Books API client with retry and pagination."""

    def __init__(
        self,
        *,
        oauth_manager: ZohoOAuthManager | None = None,
        settings: Settings | None = None,
        transport: HttpGetTransport | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        max_retries: int = 2,
        max_pages: int = 50,
        per_page: int = 200,
    ) -> None:
        self._settings = settings
        self._oauth = oauth_manager or ZohoOAuthManager(settings=settings)
        self._transport = transport or _default_http_get
        self._sleep = sleep_fn or time.sleep
        self._max_retries = max_retries
        self._max_pages = max_pages
        self._per_page = per_page

    def _cfg(self) -> Settings:
        return self._settings or get_settings()

    def _get_with_retry(
        self,
        *,
        path: str,
        params: dict[str, Any],
    ) -> tuple[dict[str, Any], str]:
        cfg = self._cfg()
        if not cfg.zoho_integration_enabled:
            raise ZohoBooksApiError(
                "zoho_integration_disabled",
                "Zoho integration is disabled by configuration.",
            )

        org_id = cfg.zoho_books_org_id.strip()
        if not org_id:
            raise ZohoBooksApiError(
                "zoho_not_configured",
                "ZOHO_BOOKS_ORG_ID is not configured.",
            )

        try:
            endpoints = resolve_zoho_endpoints(
                cfg.zoho_region,
                accounts_override=cfg.zoho_accounts_url,
                books_override=cfg.zoho_books_api_base_url,
            )
        except ZohoConfigError as exc:
            raise ZohoBooksApiError(exc.code, exc.message) from exc

        try:
            access_token = self._oauth.get_access_token()
        except ZohoAuthError as exc:
            raise ZohoBooksApiError(
                exc.code,
                exc.message,
                status_code=401 if exc.requires_reconnect else None,
            ) from exc

        url = f"{endpoints.books_api_base_url.rstrip('/')}/{path.lstrip('/')}"
        query_params = {"organization_id": org_id, **params}
        headers = {
            "Authorization": f"Zoho-oauthtoken {access_token}",
            "Accept": "application/json",
        }

        attempt = 0
        while True:
            try:
                status_code, resp_headers, body = self._transport(
                    url, headers, query_params, cfg.zoho_http_timeout_seconds
                )
            except httpx.HTTPError as exc:
                if attempt < self._max_retries:
                    backoff = min(2.0 ** attempt * 0.25, 4.0)
                    self._sleep(backoff)
                    attempt += 1
                    continue
                logger.warning("Zoho Books GET %s transport failure (%s).", path, type(exc).__name__)
                raise ZohoBooksApiError(
                    "zoho_transport_error",
                    "Unable to reach Zoho Books API.",
                ) from exc

            if status_code == 200:
                return body, "authenticated"

            if status_code == 429:
                if attempt < self._max_retries:
                    raw_retry = resp_headers.get("Retry-After") or resp_headers.get("retry-after")
                    try:
                        delay = min(max(0.05, float(raw_retry)), 5.0) if raw_retry else 0.5
                    except ValueError:
                        delay = 0.5
                    self._sleep(delay)
                    attempt += 1
                    continue
                raise ZohoBooksApiError(
                    "zoho_rate_limited",
                    "Zoho Books API rate limit exceeded after retries.",
                    status_code=429,
                )

            if status_code >= 500:
                if attempt < self._max_retries:
                    backoff = min(2.0 ** attempt * 0.25, 4.0)
                    self._sleep(backoff)
                    attempt += 1
                    continue
                raise ZohoBooksApiError(
                    f"zoho_upstream_{status_code}",
                    f"Zoho Books API returned server error HTTP {status_code}.",
                    status_code=status_code,
                )

            # Non-retryable 401/403/404/4xx
            if status_code == 401:
                self._oauth.invalidate_token()
            logger.warning("Zoho Books GET %s failed with HTTP %d.", path, status_code)
            raise ZohoBooksApiError(
                f"zoho_http_{status_code}",
                f"Zoho Books API request failed with HTTP {status_code}.",
                status_code=status_code,
            )

    def get_organization(self) -> ZohoFetchResult:
        cfg = self._cfg()
        org_id = cfg.zoho_books_org_id.strip()
        try:
            body, auth_state = self._get_with_retry(
                path=f"organizations/{org_id}", params={}
            )
            org = body.get("organization")
            items = [org] if isinstance(org, dict) else []
            return ZohoFetchResult(
                fetch_status="success",
                authentication_state=auth_state,
                pages_fetched=1,
                records_fetched=len(items),
                items=items,
            )
        except ZohoBooksApiError as exc:
            auth_state = "reconnect_required" if exc.status_code == 401 else "not_checked"
            return ZohoFetchResult(
                fetch_status="failed",
                authentication_state=auth_state,
                pages_fetched=0,
                records_fetched=0,
                error_code=exc.code,
                error_message=exc.message,
            )

    def _fetch_paginated(self, *, path: str, list_key: str) -> ZohoFetchResult:
        collected: list[dict[str, Any]] = []
        pages_fetched = 0
        auth_state = "not_checked"

        for page in range(1, self._max_pages + 1):
            try:
                body, auth_state = self._get_with_retry(
                    path=path,
                    params={"page": page, "per_page": self._per_page},
                )
            except ZohoBooksApiError as exc:
                if exc.status_code == 401:
                    auth_state = "reconnect_required"
                return ZohoFetchResult(
                    fetch_status="partial" if pages_fetched > 0 else "failed",
                    authentication_state=auth_state,
                    pages_fetched=pages_fetched,
                    records_fetched=len(collected),
                    items=collected,
                    error_code=exc.code,
                    error_message=exc.message,
                )

            pages_fetched += 1
            raw_items = body.get(list_key, [])
            if isinstance(raw_items, list):
                collected.extend(item for item in raw_items if isinstance(item, dict))

            page_context = body.get("page_context")
            has_more = bool(page_context.get("has_more_page")) if isinstance(page_context, dict) else False
            if not has_more:
                break

        return ZohoFetchResult(
            fetch_status="success",
            authentication_state=auth_state,
            pages_fetched=pages_fetched,
            records_fetched=len(collected),
            items=collected,
        )

    def list_customers(self) -> ZohoFetchResult:
        return self._fetch_paginated(path="contacts", list_key="contacts")

    def list_invoices(self) -> ZohoFetchResult:
        return self._fetch_paginated(path="invoices", list_key="invoices")

    def list_payments(self) -> ZohoFetchResult:
        return self._fetch_paginated(path="customerpayments", list_key="customerpayments")

    def list_credit_notes(self) -> ZohoFetchResult:
        return self._fetch_paginated(path="creditnotes", list_key="creditnotes")

    def list_refunds(self) -> ZohoFetchResult:
        return self._fetch_paginated(path="creditnotes/refunds", list_key="refunds")
