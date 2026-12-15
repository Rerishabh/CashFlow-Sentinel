from collections.abc import Callable
from dataclasses import dataclass
import re
from typing import Any

from fastapi import status
import httpx
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.integrations.zoho.sandbox_governance import SandboxWriteGovernanceGuard
from app.models.execution import ExecutionAttempt

logger = get_logger(__name__)

_ORG_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
_SENSITIVE_TERMS = (
    "secret",
    "token",
    "password",
    "authorization",
    "bearer",
    "pwd=",
    "api_key=",
    "apikey=",
)


def _sanitize_error_text(raw: str) -> str:
    cleaned = re.sub(r"://[^/\s:@]+:[^/\s@]+@", "://***:***@", raw.strip())
    if len(cleaned) > 300:
        cleaned = cleaned[:300] + "..."
    lowered = cleaned.lower()
    if any(term in lowered for term in _SENSITIVE_TERMS):
        return "Sanitized error (sensitive details redacted)."
    return cleaned or "Execution error."


@dataclass(frozen=True)
class SandboxAdapterResult:
    """Normalized outcome from the Zoho sandbox execution adapter."""

    outcome: str  # "SUCCEEDED" | "FAILED" | "UNCERTAIN"
    external_reference_id: str | None
    sanitized_message: str


SandboxTransport = Callable[[dict[str, Any]], dict[str, Any]]


class ZohoSandboxExecutionAdapter:
    """Strictly sandbox-gated Zoho execution adapter using an injectable transport."""

    def __init__(
        self,
        *,
        sandbox_enabled: bool,
        organization_id: str,
        transport: SandboxTransport | None,
        write_guard: SandboxWriteGovernanceGuard | None = None,
        http_transport: Any | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.sandbox_enabled = sandbox_enabled
        self.organization_id = organization_id
        self.transport = transport
        self.write_guard = write_guard
        self.http_transport = http_transport
        self.settings = settings

    def validate_write_gate(self, *, action_type: str, attempt_sandbox_mode: bool) -> str:
        if self.write_guard is None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="sandbox_governance_missing",
                message="SandboxWriteGovernanceGuard is required; governance validation cannot be skipped.",
            )
        return self.write_guard.check(
            action_type=action_type,
            attempt_sandbox_mode=attempt_sandbox_mode,
        )

    def validate_sandbox_config(self, *, attempt_sandbox_mode: bool) -> str:
        """Verify explicit sandbox gating and organization_id before any dispatch."""
        if not self.sandbox_enabled or not attempt_sandbox_mode:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="sandbox_execution_disabled",
                message="Sandbox execution is disabled; live or unconfigured execution is not permitted.",
            )

        org_id = self.organization_id.strip()
        if not org_id or not _ORG_ID_PATTERN.match(org_id):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_zoho_sandbox_organization_id",
                message="Zoho sandbox organization_id is missing or invalid for sandbox execution.",
            )

        if self.transport is None and self.http_transport is None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="sandbox_transport_missing",
                message="Injectable sandbox transport is required; live network dispatch is disabled.",
            )
        return org_id

    def execute(
        self, attempt: ExecutionAttempt, *, db: Session | None = None
    ) -> SandboxAdapterResult:
        """Invoke the injected sandbox transport and normalize SUCCEEDED / FAILED / UNCERTAIN."""
        self.validate_write_gate(
            action_type=attempt.action_type,
            attempt_sandbox_mode=attempt.sandbox_mode,
        )
        org_id = self.validate_sandbox_config(attempt_sandbox_mode=attempt.sandbox_mode)

        if attempt.action_type == "create_draft_credit_note" and self.http_transport is not None:
            if db is None or self.settings is None:
                raise AppError(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    code="sandbox_adapter_misconfigured",
                    message="DB session and Settings are required for create_draft_credit_note.",
                )
            from app.integrations.zoho.sandbox_credit_note import (
                DraftCreditNotePayloadBuilder,
                parse_draft_credit_note_response,
            )

            req_model = DraftCreditNotePayloadBuilder(db, self.settings).build(attempt=attempt)
            http_resp = self.http_transport.request(
                method="POST",
                path="/creditnotes",
                action_type="create_draft_credit_note",
                json_body=req_model.model_dump(),
                idempotency_key=attempt.idempotency_key,
            )
            if http_resp.status == "OK":
                return parse_draft_credit_note_response(http_resp.payload, attempt=attempt)
            if http_resp.status == "REJECTED":
                return SandboxAdapterResult(
                    outcome="FAILED",
                    external_reference_id=None,
                    sanitized_message=http_resp.sanitized_message,
                )
            return SandboxAdapterResult(
                outcome="UNCERTAIN",
                external_reference_id=None,
                sanitized_message=http_resp.sanitized_message,
            )

        if attempt.currency != "INR":
            return SandboxAdapterResult(
                outcome="FAILED",
                external_reference_id=None,
                sanitized_message=f"Unsupported currency '{attempt.currency}'; expected 'INR'.",
            )
        if attempt.amount_paise is None or attempt.amount_paise < 0:
            return SandboxAdapterResult(
                outcome="FAILED",
                external_reference_id=None,
                sanitized_message="Execution amount in INR paise is missing or negative.",
            )

        payload: dict[str, Any] = {
            "sandbox": True,
            "organization_id": org_id,
            "attempt_id": attempt.attempt_id,
            "intent_id": attempt.intent_id,
            "decision_id": attempt.decision_id,
            "idempotency_key": attempt.idempotency_key,
            "action_type": attempt.action_type,
            "amount_paise": attempt.amount_paise,
            "currency": attempt.currency,
        }

        try:
            assert self.transport is not None
            response = self.transport(payload)
        except (TimeoutError, httpx.TimeoutException, httpx.ConnectError, ConnectionError, OSError) as exc:
            logger.warning(
                "Sandbox transport interrupted for attempt=%s (%s)",
                attempt.attempt_id,
                type(exc).__name__,
            )
            return SandboxAdapterResult(
                outcome="UNCERTAIN",
                external_reference_id=None,
                sanitized_message=(
                    f"Sandbox transport timeout/connection error ({type(exc).__name__}); "
                    "outcome is UNCERTAIN and must be reconciled before any retry."
                ),
            )
        except Exception as exc:
            return SandboxAdapterResult(
                outcome="FAILED",
                external_reference_id=None,
                sanitized_message=_sanitize_error_text(str(exc)),
            )

        if not isinstance(response, dict):
            return SandboxAdapterResult(
                outcome="UNCERTAIN",
                external_reference_id=None,
                sanitized_message="Malformed non-object sandbox response; outcome is UNCERTAIN.",
            )

        http_status = response.get("http_status")
        if isinstance(http_status, int) and http_status >= 500:
            return SandboxAdapterResult(
                outcome="UNCERTAIN",
                external_reference_id=None,
                sanitized_message=f"Sandbox returned HTTP {http_status}; outcome is UNCERTAIN.",
            )

        outcome = str(response.get("status") or "").strip().lower()
        if outcome == "succeeded":
            ext_ref = str(response.get("external_reference_id") or "").strip()
            if not ext_ref or ext_ref in {attempt.attempt_id, attempt.intent_id, attempt.decision_id}:
                return SandboxAdapterResult(
                    outcome="UNCERTAIN",
                    external_reference_id=None,
                    sanitized_message=(
                        "Sandbox reported success without a distinct external_reference_id; "
                        "marked UNCERTAIN for reconciliation."
                    ),
                )
            return SandboxAdapterResult(
                outcome="SUCCEEDED",
                external_reference_id=ext_ref,
                sanitized_message=str(
                    response.get("message") or f"Sandbox execution succeeded ({ext_ref})."
                ),
            )

        if outcome == "failed":
            err_msg = _sanitize_error_text(
                str(response.get("error") or response.get("message") or "Sandbox rejected execution.")
            )
            return SandboxAdapterResult(
                outcome="FAILED",
                external_reference_id=None,
                sanitized_message=err_msg,
            )

        return SandboxAdapterResult(
            outcome="UNCERTAIN",
            external_reference_id=None,
            sanitized_message="Ambiguous sandbox response status; outcome is UNCERTAIN.",
        )
