from dataclasses import dataclass


class ZohoConfigError(Exception):
    """Raised when Zoho regional or credential configuration is missing or invalid."""

    def __init__(self, message: str, code: str = "zoho_config_error") -> None:
        self.message = message
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class ZohoRegionEndpoints:
    region: str
    accounts_url: str
    books_api_base_url: str


SUPPORTED_ZOHO_REGIONS: dict[str, ZohoRegionEndpoints] = {
    "in": ZohoRegionEndpoints(
        region="in",
        accounts_url="https://accounts.zoho.in",
        books_api_base_url="https://www.zohoapis.in/books/v3",
    ),
    "com": ZohoRegionEndpoints(
        region="com",
        accounts_url="https://accounts.zoho.com",
        books_api_base_url="https://www.zohoapis.com/books/v3",
    ),
    "eu": ZohoRegionEndpoints(
        region="eu",
        accounts_url="https://accounts.zoho.eu",
        books_api_base_url="https://www.zohoapis.eu/books/v3",
    ),
    "com.au": ZohoRegionEndpoints(
        region="com.au",
        accounts_url="https://accounts.zoho.com.au",
        books_api_base_url="https://www.zohoapis.com.au/books/v3",
    ),
    "jp": ZohoRegionEndpoints(
        region="jp",
        accounts_url="https://accounts.zoho.jp",
        books_api_base_url="https://www.zohoapis.jp/books/v3",
    ),
}


def resolve_zoho_endpoints(
    region: str,
    *,
    accounts_override: str = "",
    books_override: str = "",
) -> ZohoRegionEndpoints:
    """Resolve Zoho Accounts and Books API base URLs from an allowlisted region."""
    normalized = region.strip().lower()
    if normalized not in SUPPORTED_ZOHO_REGIONS:
        raise ZohoConfigError(
            f"Unsupported or missing Zoho region '{region}'. "
            f"Allowed: {', '.join(sorted(SUPPORTED_ZOHO_REGIONS))}.",
            code="unsupported_zoho_region",
        )

    defaults = SUPPORTED_ZOHO_REGIONS[normalized]
    accounts_url = accounts_override.strip().rstrip("/") or defaults.accounts_url
    books_url = books_override.strip().rstrip("/") or defaults.books_api_base_url

    if not accounts_url.startswith("https://") or not books_url.startswith("https://"):
        raise ZohoConfigError(
            "Zoho endpoint URLs must use HTTPS.",
            code="insecure_zoho_endpoint",
        )

    return ZohoRegionEndpoints(
        region=normalized,
        accounts_url=accounts_url,
        books_api_base_url=books_url,
    )
