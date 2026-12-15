from collections.abc import Iterable
from dataclasses import dataclass
import re

from fastapi import status

from app.core.config import Settings
from app.core.exceptions import AppError

_ACTION_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_ORG_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,64}$")

_CREDIT_NOTE_LIST_PATH_RE = re.compile(r"^/creditnotes$")
_CREDIT_NOTE_DETAIL_PATH_RE = re.compile(r"^/creditnotes/[A-Za-z0-9_-]{1,64}$")
_CONTACTS_LIST_PATH_RE = re.compile(r"^/contacts$")


@dataclass(frozen=True)
class SandboxActionBinding:
    """Explicit contract binding a sandbox action to its allowed HTTP methods and paths."""

    allowed_methods: frozenset[str]
    allowed_path_patterns: tuple[re.Pattern[str], ...]
    execution_enabled: bool = True
    requires_write_enabled: bool = True


SANDBOX_ACTION_BINDINGS: dict[str, SandboxActionBinding] = {
    "credit_note_review": SandboxActionBinding(
        allowed_methods=frozenset({"GET"}),
        allowed_path_patterns=(_CREDIT_NOTE_LIST_PATH_RE, _CREDIT_NOTE_DETAIL_PATH_RE),
        execution_enabled=True,
        requires_write_enabled=False,
    ),
    "create_draft_credit_note": SandboxActionBinding(
        allowed_methods=frozenset({"POST"}),
        allowed_path_patterns=(_CREDIT_NOTE_LIST_PATH_RE,),
        execution_enabled=True,
        requires_write_enabled=True,
    ),
    "sandbox_customer_sync": SandboxActionBinding(
        allowed_methods=frozenset({"GET"}),
        allowed_path_patterns=(_CONTACTS_LIST_PATH_RE,),
        execution_enabled=True,
        requires_write_enabled=False,
    ),
}


def parse_allowed_sandbox_actions(raw_actions: str | Iterable[str]) -> frozenset[str]:
    """Parse exact lowercase sandbox action identifiers; reject wildcards and malformed names."""
    if raw_actions is None:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_allowed_actions",
            message="ZOHO_SANDBOX_ALLOWED_ACTIONS must not be None.",
        )
    if isinstance(raw_actions, str):
        items: list[object] = list(raw_actions.split(","))
    elif isinstance(raw_actions, Iterable) and not isinstance(raw_actions, (bytes, bytearray, dict)):
        items = list(raw_actions)
    else:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_sandbox_allowed_actions",
            message="ZOHO_SANDBOX_ALLOWED_ACTIONS must be a string or iterable of strings.",
        )

    actions: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_allowed_actions",
                message="Every sandbox allowed action entry must be a string.",
            )
        cleaned = item.strip().lower()
        if not cleaned:
            continue
        if "*" in cleaned or not _ACTION_IDENTIFIER_PATTERN.fullmatch(cleaned):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_allowed_actions",
                message=(
                    f"Invalid sandbox action identifier '{item.strip()}'. "
                    "Wildcards are forbidden; expected lowercase snake_case identifiers."
                ),
            )
        actions.add(cleaned)
    return frozenset(actions)


def enforce_sandbox_write_gate(
    *,
    settings: Settings,
    action_type: str,
    attempt_sandbox_mode: bool = True,
) -> str:
    """Fail-closed governance gate checked BEFORE sandbox OAuth or Books HTTP transport.

    Returns the validated sandbox organization_id if all checks pass.
    """
    if not attempt_sandbox_mode or not settings.zoho_sandbox_enabled:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            code="sandbox_execution_disabled",
            message="Sandbox execution is disabled; OAuth and transport calls are blocked.",
        )

    normalized_action = (action_type or "").strip().lower()
    binding = SANDBOX_ACTION_BINDINGS.get(normalized_action)
    requires_write = True if binding is None else binding.requires_write_enabled
    if requires_write and not settings.zoho_sandbox_write_enabled:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            code="sandbox_write_disabled",
            message="ZOHO_SANDBOX_WRITE_ENABLED is false; sandbox write operations are blocked.",
        )

    org_id = settings.zoho_sandbox_organization_id.strip()
    if not org_id or not _ORG_ID_PATTERN.fullmatch(org_id):
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_zoho_sandbox_organization_id",
            message="ZOHO_SANDBOX_ORGANIZATION_ID is missing or invalid.",
        )

    allowed_actions = parse_allowed_sandbox_actions(settings.zoho_sandbox_allowed_actions)
    if binding is not None and not binding.execution_enabled:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            code="sandbox_action_not_implemented",
            message=f"Sandbox action '{normalized_action}' is not implemented yet.",
        )

    if not normalized_action or normalized_action not in allowed_actions:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="sandbox_action_not_allowed",
            message=(
                f"Sandbox action '{action_type}' is not in ZOHO_SANDBOX_ALLOWED_ACTIONS."
            ),
        )

    return org_id


def enforce_sandbox_action_binding(
    *,
    action_type: str,
    method: str,
    path: str,
) -> None:
    """Enforce exact action-to-method-to-path binding before OAuth or HTTP dispatch."""
    normalized_action = (action_type or "").strip().lower()
    binding = SANDBOX_ACTION_BINDINGS.get(normalized_action)
    if binding is None:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="sandbox_action_not_allowed",
            message=f"Sandbox action '{action_type}' has no registered endpoint binding.",
        )

    if not binding.execution_enabled:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            code="sandbox_action_not_implemented",
            message=f"Sandbox action '{normalized_action}' is not implemented yet.",
        )

    normalized_method = method.strip().upper()
    if normalized_method not in binding.allowed_methods:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="sandbox_method_not_allowed_for_action",
            message=(
                f"HTTP method '{normalized_method}' is not permitted for sandbox action "
                f"'{normalized_action}'."
            ),
        )

    if not any(pattern.fullmatch(path) for pattern in binding.allowed_path_patterns):
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="sandbox_path_not_allowed_for_action",
            message=(
                f"Endpoint path '{path}' is not permitted for sandbox action "
                f"'{normalized_action}'."
            ),
        )


class SandboxWriteGovernanceGuard:
    """Injectable fail-closed governance guard for sandbox write actions."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def check(self, *, action_type: str, attempt_sandbox_mode: bool = True) -> str:
        return enforce_sandbox_write_gate(
            settings=self._settings,
            action_type=action_type,
            attempt_sandbox_mode=attempt_sandbox_mode,
        )
