from functools import lru_cache
import secrets
from typing import List

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_SECRET_VALUES = frozenset(
    {"changeme", "secret", "default", "development", "test", "password", "admin"}
)


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    app_name: str = "CashFlow Sentinel"
    company_name: str = "Apex Logistics Pvt. Ltd."
    app_version: str = "0.1.0"
    environment: str = "development"
    debug: bool = False
    log_level: str = "INFO"

    api_v1_prefix: str = "/api/v1"
    cors_origins: List[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    database_url: str = "sqlite:///./cashflow_sentinel.db"

    auth_secret_key: str = ""
    auth_access_token_expire_minutes: int = 60

    # Stage 7: Optional external Zia LLM provider (disabled by default)
    zia_external_provider_enabled: bool = False
    zia_external_endpoint: str = ""
    zia_external_api_key: str = ""
    zia_external_timeout_seconds: float = 5.0

    # Stage 8A: Zoho OAuth & Regional Config (disabled by default)
    zoho_integration_enabled: bool = False
    zoho_sandbox_enabled: bool = False
    zoho_sandbox_write_enabled: bool = False
    zoho_sandbox_allowed_actions: str = ""
    zoho_sandbox_allowed_hosts: str = ""
    zoho_sandbox_accounts_url: str = ""
    zoho_sandbox_books_api_base_url: str = ""
    zoho_sandbox_client_id: str = ""
    zoho_sandbox_client_secret: str = ""
    zoho_sandbox_refresh_token: str = ""
    zoho_sandbox_organization_id: str = ""
    zoho_sandbox_gst_customer_code: str = ""
    zoho_sandbox_gst_treatment: str = ""
    zoho_sandbox_gst_no: str = ""
    zoho_sandbox_place_of_supply: str = ""
    zoho_sandbox_tax_id: str = ""
    zoho_sandbox_hsn_or_sac: str = ""
    zoho_sandbox_connect_timeout_seconds: float = 5.0
    zoho_sandbox_read_timeout_seconds: float = 15.0
    execution_recovery_fallback_path: str = "execution_recovery_fallback.jsonl"
    zoho_region: str = ""
    zoho_accounts_url: str = ""
    zoho_books_api_base_url: str = ""
    zoho_books_org_id: str = ""
    zoho_client_id: str = ""
    zoho_client_secret: str = ""
    zoho_refresh_token: str = ""
    zoho_token_refresh_buffer_seconds: int = 60
    zoho_http_timeout_seconds: float = 5.0

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> List[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        if isinstance(value, list):
            return [str(origin).strip() for origin in value if str(origin).strip()]
        return ["http://localhost:5173", "http://127.0.0.1:5173"]

    @model_validator(mode="after")
    def validate_auth_secret(self) -> "Settings":
        env = self.environment.strip().lower()
        key = self.auth_secret_key.strip()

        if env == "production":
            if not key or len(key) < 32 or key.lower() in _INSECURE_SECRET_VALUES:
                raise ValueError(
                    "AUTH_SECRET_KEY must be explicitly set to a strong random secret "
                    "(>= 32 characters) in production."
                )
            self.auth_secret_key = key
        else:
            if not key:
                self.auth_secret_key = secrets.token_urlsafe(32)

        region = self.zoho_region.strip().lower()
        if region and region not in {"in", "com", "eu", "com.au", "jp"}:
            raise ValueError(
                f"Unsupported ZOHO_REGION '{self.zoho_region}'. "
                "Supported regions: in, com, eu, com.au, jp."
            )
        self.zoho_region = region

        if env == "production" and self.zoho_integration_enabled:
            if not region:
                raise ValueError(
                    "ZOHO_REGION must be explicitly set in production when Zoho integration is enabled."
                )
            missing = [
                name
                for name, val in (
                    ("ZOHO_CLIENT_ID", self.zoho_client_id),
                    ("ZOHO_CLIENT_SECRET", self.zoho_client_secret),
                    ("ZOHO_REFRESH_TOKEN", self.zoho_refresh_token),
                    ("ZOHO_BOOKS_ORG_ID", self.zoho_books_org_id),
                )
                if not val.strip()
            ]
            if missing:
                raise ValueError(
                    f"Missing required Zoho configuration in production: {', '.join(missing)}"
                )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
