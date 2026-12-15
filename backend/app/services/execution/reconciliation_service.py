from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.integrations.zoho.sandbox_adapter import _sanitize_error_text
from app.models.base import utc_now
from app.models.execution import ExecutionAttempt, ExecutionIntent, ExecutionRecoveryRecord
from app.models.financial import Customer, Invoice
from app.models.governance import AuditEvent
from app.models.investigation import Investigation
from app.models.user import User
from app.services.execution.dispatch_service import cross_process_fallback_lock
from app.services.execution.ledger_service import ExecutionLedgerService


@dataclass(frozen=True)
class FallbackImportSummary:
    imported_count: int
    skipped_count: int
    transitioned_to_uncertain_count: int
    recovery_ids: list[str]
    attempt_ids: list[str]


class ExecutionReconciliationService:
    """Controlled reconciliation for UNCERTAIN execution attempts and durable recovery records."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def reconcile_attempt(
        self,
        *,
        attempt_id: str,
        target_status: str,
        reconciliation_notes: str,
        actor: User | None,
        external_reference_id: str | None = None,
    ) -> ExecutionAttempt:
        """Resolve an UNCERTAIN attempt to RECONCILED_SUCCEEDED or RECONCILED_FAILED atomically."""
        if target_status not in {"RECONCILED_SUCCEEDED", "RECONCILED_FAILED"}:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_reconciliation_status",
                message="target_status must be 'RECONCILED_SUCCEEDED' or 'RECONCILED_FAILED'.",
            )

        ledger = ExecutionLedgerService(self.db)
        existing_attempt = self.db.scalar(
            select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == attempt_id)
        )
        if existing_attempt is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"ExecutionAttempt '{attempt_id}' was not found.",
            )

        cleaned_ext_ref = external_reference_id.strip() if external_reference_id else None
        if target_status == "RECONCILED_SUCCEEDED":
            has_existing_ref = bool(
                (existing_attempt.external_reference_id and existing_attempt.external_reference_id.strip())
                or any(
                    r.external_reference_id and r.external_reference_id.strip()
                    for r in existing_attempt.recovery_records
                )
            )
            if not cleaned_ext_ref and not has_existing_ref:
                raise AppError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="external_reference_required",
                    message=(
                        "A non-empty external_reference_id is required when reconciling "
                        "an attempt to RECONCILED_SUCCEEDED."
                    ),
                )

        attempt = ledger.transition_attempt(
            attempt_id=attempt_id,
            new_status=target_status,
            actor=actor,
            external_reference_id=cleaned_ext_ref,
            reconciliation_notes=reconciliation_notes,
            acquire_lock=True,
            auto_commit=False,
        )

        now = utc_now()
        recovery_status = (
            "RESOLVED_SUCCEEDED"
            if target_status == "RECONCILED_SUCCEEDED"
            else "RESOLVED_FAILED"
        )
        records = list(
            self.db.scalars(
                select(ExecutionRecoveryRecord).where(
                    ExecutionRecoveryRecord.attempt_pk == attempt.id,
                    ExecutionRecoveryRecord.recovery_status == "PENDING_RECONCILIATION",
                )
            ).all()
        )
        for rec in records:
            rec.recovery_status = recovery_status
            rec.reconciliation_notes = reconciliation_notes.strip()
            rec.resolved_by_user_id = actor.id if actor else None
            rec.resolved_at = now
            if cleaned_ext_ref is not None:
                rec.external_reference_id = cleaned_ext_ref

        self.db.add(
            AuditEvent(
                event_id=f"AUD-{uuid4().hex[:10].upper()}",
                actor_user_id=actor.id if actor else None,
                actor_role=actor.role if actor else "SYSTEM",
                actor_email=actor.email if actor else None,
                event_type="execution_reconciliation.resolved",
                entity_type="execution_attempt",
                entity_id=attempt.attempt_id,
                outcome="allowed",
                details_json={
                    "target_status": target_status,
                    "recovery_records_updated": len(records),
                    "external_reference_id": attempt.external_reference_id,
                },
                summary=(
                    f"Reconciled ExecutionAttempt {attempt.attempt_id} to {target_status} "
                    f"(updated {len(records)} recovery record(s))."
                ),
            )
        )
        self.db.commit()
        self.db.refresh(attempt)
        return attempt

    def reconcile_uncertain_from_sandbox(
        self,
        *,
        attempt_id: str,
        http_transport: Any,
        actor: User | None,
    ) -> ExecutionAttempt:
        """Query read-only GET /creditnotes to resolve an UNCERTAIN attempt only on exact 1-to-1 match."""
        attempt = self.db.scalar(
            select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == attempt_id)
        )
        if attempt is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"ExecutionAttempt '{attempt_id}' was not found.",
            )
        if attempt.status != "UNCERTAIN":
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="invalid_execution_transition",
                message=f"Attempt '{attempt_id}' status is '{attempt.status}', expected 'UNCERTAIN'.",
            )

        intent = self.db.get(ExecutionIntent, attempt.intent_pk)
        if intent is None:
            return attempt
        investigation = self.db.get(Investigation, intent.investigation_pk)
        if investigation is None or not investigation.invoice_references:
            return attempt
        invoice = self.db.scalar(
            select(Invoice).where(Invoice.invoice_number == investigation.invoice_references[0])
        )
        if invoice is None:
            return attempt
        customer = self.db.get(Customer, invoice.customer_id)
        if customer is None:
            return attempt

        from app.integrations.zoho.sandbox_credit_note import (
            paise_to_inr_decimal,
            resolve_sandbox_customer_id,
        )

        if attempt.currency != "INR" or attempt.amount_paise is None or attempt.amount_paise <= 0:
            return attempt
        expected_inr_total = paise_to_inr_decimal(attempt.amount_paise)

        settings = get_settings()
        expected_customer_id = resolve_sandbox_customer_id(
            self.db,
            organization_id=settings.zoho_sandbox_organization_id,
            customer_code=customer.customer_code,
        )

        per_page = 200
        max_pages = 50
        page = 1
        candidate_count = 0
        matches: list[dict[str, Any]] = []

        while page <= max_pages:
            resp = http_transport.request(
                method="GET",
                path="/creditnotes",
                action_type="credit_note_review",
                params={
                    "reference_number": attempt.intent_id,
                    "page": page,
                    "per_page": per_page,
                },
            )
            if resp.status != "OK" or not isinstance(resp.payload, dict):
                return attempt

            raw_list = resp.payload.get("creditnotes")
            if not isinstance(raw_list, list):
                return attempt

            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                if str(item.get("reference_number") or "").strip() != attempt.intent_id:
                    continue
                if str(item.get("customer_id") or "").strip() != expected_customer_id:
                    continue
                candidate_count += 1
                if str(item.get("status") or "").strip().lower() != "draft":
                    continue
                if not str(item.get("creditnote_id") or "").strip():
                    continue
                if str(item.get("currency_code") or "").strip().upper() != "INR":
                    continue

                raw_total = item.get("total")
                if raw_total is None or isinstance(raw_total, bool):
                    continue
                try:
                    dec_total = Decimal(str(raw_total).strip())
                    if not dec_total.is_finite():
                        continue
                    quantized_total = dec_total.quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                except (InvalidOperation, ValueError):
                    continue

                if quantized_total != expected_inr_total:
                    continue
                matches.append(item)

            page_context = resp.payload.get("page_context")
            if page_context is None:
                if page > 1 or len(raw_list) >= per_page:
                    return attempt
                break

            if not isinstance(page_context, dict):
                return attempt
            has_more = page_context.get("has_more_page")
            if not isinstance(has_more, bool):
                return attempt
            resp_page = page_context.get("page")
            if (
                not isinstance(resp_page, int)
                or isinstance(resp_page, bool)
                or resp_page != page
            ):
                return attempt

            if not has_more:
                break
            page += 1
        else:
            # Exceeded safe upper page bound without reaching has_more_page=False
            return attempt

        if candidate_count != 1 or len(matches) != 1:
            return attempt

        cn_id = str(matches[0]["creditnote_id"]).strip()
        return self.reconcile_attempt(
            attempt_id=attempt.attempt_id,
            target_status="RECONCILED_SUCCEEDED",
            reconciliation_notes=(
                f"Exact 1-to-1 match found via read-only GET /creditnotes ({cn_id})."
            ),
            external_reference_id=cn_id,
            actor=actor,
        )

    def mark_attempt_uncertain(
        self,
        *,
        attempt_id: str,
        recovery_notes: str,
        evidence_reference: str,
        actor: User | None,
        external_reference_id: str | None = None,
    ) -> ExecutionAttempt:
        """Explicitly transition a stranded IN_PROGRESS attempt to UNCERTAIN for reconciliation."""
        cleaned_notes = recovery_notes.strip()
        cleaned_evidence = evidence_reference.strip()
        if len(cleaned_notes) < 5:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="recovery_notes_required",
                message="Meaningful recovery_notes (at least 5 characters) are required.",
            )
        if len(cleaned_evidence) < 3:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="evidence_reference_required",
                message="A supporting evidence_reference (at least 3 characters) is required.",
            )

        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            if self.db.in_transaction():
                self.db.commit()
            self.db.execute(text("BEGIN IMMEDIATE"))
            attempt = self.db.scalar(
                select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == attempt_id)
            )
        else:
            attempt = self.db.scalar(
                select(ExecutionAttempt)
                .where(ExecutionAttempt.attempt_id == attempt_id)
                .with_for_update()
            )

        if attempt is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"ExecutionAttempt '{attempt_id}' was not found.",
            )

        if attempt.status != "IN_PROGRESS":
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="invalid_execution_transition",
                message=(
                    f"Only 'IN_PROGRESS' attempts can be marked UNCERTAIN via manual recovery; "
                    f"current status is '{attempt.status}'."
                ),
            )

        cleaned_ext_ref = (
            external_reference_id.strip()
            if external_reference_id and external_reference_id.strip()
            else None
        )
        sanitized_notes = _sanitize_error_text(cleaned_notes)
        ledger = ExecutionLedgerService(self.db)
        attempt = ledger.transition_attempt(
            attempt_id=attempt.attempt_id,
            new_status="UNCERTAIN",
            actor=actor,
            external_reference_id=cleaned_ext_ref,
            error_message=(
                f"Manually marked UNCERTAIN (evidence={cleaned_evidence}): {sanitized_notes}"
            ),
            acquire_lock=False,
            auto_commit=False,
        )

        existing_rec = self.db.scalar(
            select(ExecutionRecoveryRecord).where(
                ExecutionRecoveryRecord.attempt_pk == attempt.id,
                ExecutionRecoveryRecord.recovery_status == "PENDING_RECONCILIATION",
            )
        )
        if existing_rec is None:
            org_id = get_settings().zoho_sandbox_organization_id.strip() or "MANUAL_RECOVERY"
            rec = ExecutionRecoveryRecord(
                recovery_id=f"REC-{uuid4().hex[:10].upper()}",
                attempt_pk=attempt.id,
                attempt_id=attempt.attempt_id,
                intent_id=attempt.intent_id,
                idempotency_key=attempt.idempotency_key,
                organization_id=org_id,
                external_reference_id=cleaned_ext_ref or attempt.external_reference_id,
                adapter_outcome="MANUAL_STRANDED_RECOVERY",
                recovery_status="PENDING_RECONCILIATION",
                persistence_error=(
                    f"Manual stranded recovery (evidence={cleaned_evidence}): {sanitized_notes}"
                ),
            )
            self.db.add(rec)
            recovery_id = rec.recovery_id
        else:
            recovery_id = existing_rec.recovery_id

        self.db.add(
            AuditEvent(
                event_id=f"AUD-{uuid4().hex[:10].upper()}",
                actor_user_id=actor.id if actor else None,
                actor_role=actor.role if actor else "SYSTEM",
                actor_email=actor.email if actor else None,
                event_type="execution_recovery.marked_uncertain",
                entity_type="execution_attempt",
                entity_id=attempt.attempt_id,
                outcome="allowed",
                details_json={
                    "recovery_id": recovery_id,
                    "evidence_reference": cleaned_evidence,
                    "recovery_notes": sanitized_notes,
                    "external_reference_id": attempt.external_reference_id,
                },
                summary=(
                    f"Operator manually transitioned stranded IN_PROGRESS attempt "
                    f"{attempt.attempt_id} to UNCERTAIN (evidence={cleaned_evidence})."
                ),
            )
        )
        self.db.commit()
        self.db.refresh(attempt)
        return attempt

    def import_fallback_records(
        self,
        *,
        actor: User | None,
        fallback_path: Path | None = None,
    ) -> FallbackImportSummary:
        """Import out-of-band JSONL fallback records into the restored DB safely.

        Transitions any matching stranded IN_PROGRESS attempts to UNCERTAIN (never SUCCEEDED
        or FAILED automatically) and creates ExecutionRecoveryRecord rows idempotently.
        """
        target_path = fallback_path or Path(get_settings().execution_recovery_fallback_path)
        if not target_path.exists():
            return FallbackImportSummary(
                imported_count=0,
                skipped_count=0,
                transitioned_to_uncertain_count=0,
                recovery_ids=[],
                attempt_ids=[],
            )

        with cross_process_fallback_lock(target_path):
            raw_lines = target_path.read_text(encoding="utf-8").splitlines()

        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            if self.db.in_transaction():
                self.db.commit()
            self.db.execute(text("BEGIN IMMEDIATE"))

        ledger = ExecutionLedgerService(self.db)
        imported = 0
        skipped = 0
        transitioned = 0
        recovery_ids: list[str] = []
        attempt_ids: list[str] = []

        for line in raw_lines:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if not isinstance(data, dict):
                skipped += 1
                continue

            attempt_id = str(data.get("attempt_id") or "").strip()
            org_id = str(data.get("organization_id") or "").strip()
            if not attempt_id or not org_id:
                skipped += 1
                continue

            attempt = self.db.scalar(
                select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == attempt_id)
            )
            if attempt is None:
                skipped += 1
                continue

            ext_ref = str(data.get("external_reference_id") or "").strip() or None
            if attempt.status == "IN_PROGRESS":
                attempt = ledger.transition_attempt(
                    attempt_id=attempt.attempt_id,
                    new_status="UNCERTAIN",
                    actor=actor,
                    external_reference_id=ext_ref,
                    error_message=(
                        "Imported from out-of-band recovery fallback; awaiting explicit reconciliation."
                    ),
                    acquire_lock=False,
                    auto_commit=False,
                )
                transitioned += 1

            existing_rec = self.db.scalar(
                select(ExecutionRecoveryRecord).where(
                    ExecutionRecoveryRecord.attempt_pk == attempt.id,
                    ExecutionRecoveryRecord.recovery_status == "PENDING_RECONCILIATION",
                )
            )
            if existing_rec is not None:
                skipped += 1
                continue

            rec = ExecutionRecoveryRecord(
                recovery_id=f"REC-{uuid4().hex[:10].upper()}",
                attempt_pk=attempt.id,
                attempt_id=attempt.attempt_id,
                intent_id=attempt.intent_id,
                idempotency_key=attempt.idempotency_key,
                organization_id=org_id,
                external_reference_id=ext_ref,
                adapter_outcome=str(data.get("adapter_outcome") or "SUCCEEDED"),
                recovery_status="PENDING_RECONCILIATION",
                persistence_error=_sanitize_error_text(
                    str(data.get("persistence_error") or "Imported from fallback JSONL.")
                ),
            )
            self.db.add(rec)
            self.db.add(
                AuditEvent(
                    event_id=f"AUD-{uuid4().hex[:10].upper()}",
                    actor_user_id=actor.id if actor else None,
                    actor_role=actor.role if actor else "SYSTEM",
                    actor_email=actor.email if actor else None,
                    event_type="execution_recovery.imported",
                    entity_type="execution_attempt",
                    entity_id=attempt.attempt_id,
                    outcome="recorded",
                    details_json={
                        "recovery_id": rec.recovery_id,
                        "external_reference_id": ext_ref,
                        "attempt_status": attempt.status,
                    },
                    summary=(
                        f"Imported fallback recovery record {rec.recovery_id} for attempt "
                        f"{attempt.attempt_id} (status={attempt.status})."
                    ),
                )
            )
            imported += 1
            recovery_ids.append(rec.recovery_id)
            attempt_ids.append(attempt.attempt_id)

        self.db.commit()
        return FallbackImportSummary(
            imported_count=imported,
            skipped_count=skipped,
            transitioned_to_uncertain_count=transitioned,
            recovery_ids=recovery_ids,
            attempt_ids=attempt_ids,
        )
