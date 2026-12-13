from fastapi import APIRouter, Depends

from app.api.v1.auth_deps import require_permission
from app.core.config import get_settings
from app.core.rbac import PERM_READ_ZOHO_STATUS
from app.integrations.zoho.regions import ZohoConfigError, resolve_zoho_endpoints
from app.models.user import User
from app.schemas.zoho import ZohoConnectionStatusRead

router = APIRouter(prefix="/integrations/zoho", tags=["Zoho Integration"])


@router.get(
    "/status",
    response_model=ZohoConnectionStatusRead,
    summary="Get Zoho integration configuration and readiness status (no secrets)",
)
def get_zoho_status(
    _: User = Depends(require_permission(PERM_READ_ZOHO_STATUS)),
) -> ZohoConnectionStatusRead:
    cfg = get_settings()

    missing_fields = [
        name
        for name, val in (
            ("ZOHO_REGION", cfg.zoho_region),
            ("ZOHO_CLIENT_ID", cfg.zoho_client_id),
            ("ZOHO_CLIENT_SECRET", cfg.zoho_client_secret),
            ("ZOHO_REFRESH_TOKEN", cfg.zoho_refresh_token),
            ("ZOHO_BOOKS_ORG_ID", cfg.zoho_books_org_id),
        )
        if not val.strip()
    ]

    accounts_url: str | None = None
    books_url: str | None = None
    region_val: str | None = cfg.zoho_region.strip().lower() or None

    if region_val:
        try:
            endpoints = resolve_zoho_endpoints(
                region_val,
                accounts_override=cfg.zoho_accounts_url,
                books_override=cfg.zoho_books_api_base_url,
            )
            accounts_url = endpoints.accounts_url
            books_url = endpoints.books_api_base_url
        except ZohoConfigError:
            if "ZOHO_REGION" not in missing_fields:
                missing_fields.append("ZOHO_REGION")

    creds_ok = len(missing_fields) == 0

    if not cfg.zoho_integration_enabled:
        return ZohoConnectionStatusRead(
            integration_enabled=False,
            region=region_val,
            accounts_url=accounts_url,
            books_api_base_url=books_url,
            credentials_configured=creds_ok,
            missing_fields=missing_fields,
            configuration_state="disabled",
            authentication_state="not_checked",
            connection_state="disabled",
            message="Zoho integration is disabled (Stage 8B read-only sandbox mode).",
        )

    if not creds_ok:
        return ZohoConnectionStatusRead(
            integration_enabled=True,
            region=region_val,
            accounts_url=accounts_url,
            books_api_base_url=books_url,
            credentials_configured=False,
            missing_fields=missing_fields,
            configuration_state="incomplete",
            authentication_state="not_checked",
            connection_state="not_configured",
            message="Zoho integration is enabled but missing required configuration.",
        )

    return ZohoConnectionStatusRead(
        integration_enabled=True,
        region=region_val,
        accounts_url=accounts_url,
        books_api_base_url=books_url,
        credentials_configured=True,
        missing_fields=[],
        configuration_state="configured",
        authentication_state="not_checked",
        connection_state="ready",
        message=f"Zoho OAuth configuration is ready for region '.{region_val}'.",
    )
