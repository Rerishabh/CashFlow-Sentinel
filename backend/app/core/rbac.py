from typing import Literal

RoleName = Literal["SUPPORT_AGENT", "OPS_ADMIN", "FINANCE_APPROVER"]

VALID_ROLES: frozenset[str] = frozenset({"SUPPORT_AGENT", "OPS_ADMIN", "FINANCE_APPROVER"})

PERM_READ_FINANCIALS = "read:financials"
PERM_READ_INTELLIGENCE = "read:intelligence"
PERM_RUN_INTELLIGENCE = "run:intelligence"
PERM_READ_INVESTIGATIONS = "read:investigations"
PERM_RUN_INVESTIGATIONS = "run:investigations"
PERM_READ_DECISIONS = "read:decisions"
PERM_READ_APPROVALS = "read:approvals"
PERM_READ_AUDIT_EVENTS = "read:audit_events"
PERM_READ_VALIDATIONS = "read:validations"
PERM_RUN_VALIDATIONS = "run:validations"
PERM_READ_ZIA_INSIGHTS = "read:zia_insights"
PERM_GENERATE_ZIA_INSIGHTS = "generate:zia_insights"
PERM_READ_ZOHO_STATUS = "read:zoho_status"
PERM_MANAGE_ZOHO_CONNECTION = "manage:zoho_connection"
PERM_READ_ZOHO_BOOKS = "read:zoho_books"
PERM_SYNC_ZOHO_BOOKS_READONLY = "sync:zoho_books_readonly"
PERM_READ_EXECUTION_INTENTS = "read:execution_intents"
PERM_PREPARE_EXECUTION_INTENTS = "prepare:execution_intents"
PERM_EXECUTE_EXECUTION_INTENTS = "execute:execution_intents"
PERM_RECONCILE_EXECUTION_INTENTS = "reconcile:execution_intents"
PERM_APPROVE_DECISIONS = "approve:decisions"
PERM_REJECT_DECISIONS = "reject:decisions"
PERM_MANAGE_USERS = "manage:users"

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "SUPPORT_AGENT": frozenset(
        {
            PERM_READ_FINANCIALS,
            PERM_READ_INTELLIGENCE,
            PERM_READ_INVESTIGATIONS,
            PERM_READ_DECISIONS,
            PERM_READ_APPROVALS,
            PERM_READ_VALIDATIONS,
            PERM_READ_ZIA_INSIGHTS,
            PERM_READ_ZOHO_STATUS,
            PERM_READ_ZOHO_BOOKS,
            PERM_READ_EXECUTION_INTENTS,
        }
    ),
    "FINANCE_APPROVER": frozenset(
        {
            PERM_READ_FINANCIALS,
            PERM_READ_INTELLIGENCE,
            PERM_READ_INVESTIGATIONS,
            PERM_READ_DECISIONS,
            PERM_READ_APPROVALS,
            PERM_READ_AUDIT_EVENTS,
            PERM_READ_VALIDATIONS,
            PERM_RUN_VALIDATIONS,
            PERM_READ_ZIA_INSIGHTS,
            PERM_GENERATE_ZIA_INSIGHTS,
            PERM_READ_ZOHO_STATUS,
            PERM_READ_ZOHO_BOOKS,
            PERM_SYNC_ZOHO_BOOKS_READONLY,
            PERM_READ_EXECUTION_INTENTS,
            PERM_PREPARE_EXECUTION_INTENTS,
            PERM_EXECUTE_EXECUTION_INTENTS,
            PERM_RECONCILE_EXECUTION_INTENTS,
            PERM_APPROVE_DECISIONS,
            PERM_REJECT_DECISIONS,
        }
    ),
    "OPS_ADMIN": frozenset(
        {
            PERM_READ_FINANCIALS,
            PERM_READ_INTELLIGENCE,
            PERM_RUN_INTELLIGENCE,
            PERM_READ_INVESTIGATIONS,
            PERM_RUN_INVESTIGATIONS,
            PERM_READ_DECISIONS,
            PERM_READ_APPROVALS,
            PERM_READ_AUDIT_EVENTS,
            PERM_READ_VALIDATIONS,
            PERM_RUN_VALIDATIONS,
            PERM_READ_ZIA_INSIGHTS,
            PERM_GENERATE_ZIA_INSIGHTS,
            PERM_READ_ZOHO_STATUS,
            PERM_MANAGE_ZOHO_CONNECTION,
            PERM_READ_ZOHO_BOOKS,
            PERM_SYNC_ZOHO_BOOKS_READONLY,
            PERM_READ_EXECUTION_INTENTS,
            PERM_PREPARE_EXECUTION_INTENTS,
            PERM_MANAGE_USERS,
        }
    ),
}


def get_role_permissions(role: str) -> list[str]:
    """Return sorted list of permissions granted to a role."""
    return sorted(ROLE_PERMISSIONS.get(role, frozenset()))


def has_permission(role: str, permission: str) -> bool:
    """Return True if the given role grants the requested permission."""
    return permission in ROLE_PERMISSIONS.get(role, frozenset())
