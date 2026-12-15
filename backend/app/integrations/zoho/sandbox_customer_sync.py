from dataclasses import dataclass, field
import hashlib
import json
from typing import Any
from uuid import uuid4

from fastapi import status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.integrations.zoho.sandbox_http import SandboxBooksHttpTransport
from app.models.base import utc_now
from app.models.financial import Customer
from app.models.governance import AuditEvent
from app.models.user import User
from app.models.zoho import ZohoExternalMapping, ZohoSyncCheckpoint

_DELETED_EXTERNAL_STATUSES = frozenset({"void", "deleted", "inactive"})


def _pg_advisory_lock_keys(org_id: str, entity_type: str) -> tuple[int, int]:
    """Derive deterministic signed 32-bit advisory lock keys for PostgreSQL."""
    digest = hashlib.sha256(f"{org_id}:{entity_type}".encode("utf-8")).digest()
    k1 = int.from_bytes(digest[0:4], byteorder="big", signed=True)
    k2 = int.from_bytes(digest[4:8], byteorder="big", signed=True)
    return k1, k2


def _compute_mapping_fingerprint(
    *,
    amount_paise: int | None,
    currency: str | None,
    status_value: str | None,
    local_reference: str | None,
) -> str:
    payload = {
        "amount_paise": amount_paise,
        "currency": currency,
        "local_reference": local_reference,
        "status": status_value,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class SandboxCustomerSyncOutcome:
    organization_id: str
    checkpoint: ZohoSyncCheckpoint
    fetch_status: str
    pages_fetched: int
    records_fetched: int
    mappings_created: int
    mappings_updated: int
    mappings_unchanged: int
    deletions_inferred: int
    unmatched_count: int
    error_message: str | None = None
    warnings: list[str] = field(default_factory=list)


class SandboxCustomerSyncService:
    """Strictly read-only sandbox customer sync (GET /contacts) using sandbox credentials only."""

    def __init__(
        self,
        db: Session,
        *,
        settings: Settings,
        http_transport: SandboxBooksHttpTransport,
    ) -> None:
        self.db = db
        self.settings = settings
        self.http_transport = http_transport

    def _acquire_sync_lock(self, org_id: str) -> None:
        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            if self.db.in_transaction():
                self.db.commit()
            self.db.execute(text("BEGIN IMMEDIATE"))
            return

        if dialect == "postgresql":
            k1, k2 = _pg_advisory_lock_keys(org_id, "customers")
            self.db.execute(
                text("SELECT pg_advisory_xact_lock(:k1, :k2)"),
                {"k1": k1, "k2": k2},
            )

        existing = self.db.scalar(
            select(ZohoSyncCheckpoint)
            .where(
                ZohoSyncCheckpoint.organization_id == org_id,
                ZohoSyncCheckpoint.entity_type == "customers",
            )
            .with_for_update()
        )
        if existing is None:
            try:
                with self.db.begin_nested():
                    self.db.add(
                        ZohoSyncCheckpoint(
                            organization_id=org_id,
                            entity_type="customers",
                            fetch_status="not_run",
                        )
                    )
                    self.db.flush()
            except IntegrityError:
                pass
            self.db.scalars(
                select(ZohoSyncCheckpoint)
                .where(
                    ZohoSyncCheckpoint.organization_id == org_id,
                    ZohoSyncCheckpoint.entity_type == "customers",
                )
                .with_for_update()
            ).all()

    def _match_local_customer_code(self, raw_contact: dict[str, Any]) -> str | None:
        """Deterministic, non-fallthrough customer matching."""
        contact_number = str(raw_contact.get("contact_number") or "").strip()
        if contact_number:
            matches = list(
                self.db.scalars(
                    select(Customer).where(Customer.customer_code == contact_number)
                ).all()
            )
            return matches[0].customer_code if len(matches) == 1 else None

        email = str(raw_contact.get("email") or "").strip()
        if email:
            matches = list(
                self.db.scalars(
                    select(Customer).where(func.lower(Customer.email) == email.lower())
                ).all()
            )
            return matches[0].customer_code if len(matches) == 1 else None

        contact_name = str(raw_contact.get("contact_name") or "").strip()
        if contact_name:
            matches = list(
                self.db.scalars(
                    select(Customer).where(Customer.name == contact_name)
                ).all()
            )
            return matches[0].customer_code if len(matches) == 1 else None

        return None

    def sync_customers(
        self,
        *,
        actor: User | None,
    ) -> SandboxCustomerSyncOutcome:
        org_id = self.settings.zoho_sandbox_organization_id.strip()
        if not org_id:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_zoho_sandbox_organization_id",
                message="ZOHO_SANDBOX_ORGANIZATION_ID is missing or invalid.",
            )

        self._acquire_sync_lock(org_id)
        now = utc_now()
        next_cursor = now.isoformat()

        per_page = 200
        max_pages = 50
        page = 1
        pages_fetched = 0
        collected: list[dict[str, Any]] = []
        abort_reason: str | None = None

        while page <= max_pages:
            resp = self.http_transport.request(
                method="GET",
                path="/contacts",
                action_type="sandbox_customer_sync",
                params={"page": page, "per_page": per_page},
            )
            if resp.status != "OK" or not isinstance(resp.payload, dict):
                abort_reason = (
                    resp.sanitized_message
                    or f"Sandbox GET /contacts failed on page {page} with status={resp.status}."
                )
                break

            raw_contacts = resp.payload.get("contacts")
            if not isinstance(raw_contacts, list):
                abort_reason = f"Sandbox GET /contacts page {page} missing 'contacts' list."
                break

            page_context = resp.payload.get("page_context")
            if not isinstance(page_context, dict):
                abort_reason = f"Sandbox GET /contacts page {page} missing valid 'page_context' dict."
                break

            has_more = page_context.get("has_more_page")
            if not isinstance(has_more, bool):
                abort_reason = f"Sandbox GET /contacts page {page} has invalid 'has_more_page'."
                break

            resp_page = page_context.get("page")
            if not isinstance(resp_page, int) or isinstance(resp_page, bool) or resp_page != page:
                abort_reason = (
                    f"Sandbox GET /contacts page {page} has missing or mismatched 'page_context.page'."
                )
                break

            pages_fetched += 1
            for item in raw_contacts:
                if isinstance(item, dict):
                    collected.append(item)

            if not has_more:
                break
            page += 1
        else:
            abort_reason = f"Sandbox GET /contacts exceeded max_pages={max_pages} without has_more_page=False."

        cp = self.db.scalar(
            select(ZohoSyncCheckpoint).where(
                ZohoSyncCheckpoint.organization_id == org_id,
                ZohoSyncCheckpoint.entity_type == "customers",
            )
        )
        if cp is None:
            cp = ZohoSyncCheckpoint(
                organization_id=org_id,
                entity_type="customers",
                fetch_status="not_run",
            )
            self.db.add(cp)

        cp.last_attempted_cursor = next_cursor
        cp.last_attempted_at = now
        cp.pages_fetched = pages_fetched
        cp.records_fetched = len(collected)

        if abort_reason is not None:
            cp.fetch_status = "partial" if pages_fetched > 0 else "failed"
            cp.error_summary = abort_reason
            self.db.add(
                AuditEvent(
                    event_id=f"AUD-{uuid4().hex[:10].upper()}",
                    actor_user_id=actor.id if actor else None,
                    actor_role=actor.role if actor else "SYSTEM",
                    actor_email=actor.email if actor else None,
                    event_type="zoho_sandbox.customer_sync",
                    entity_type="zoho_sync_checkpoint",
                    entity_id=f"{org_id}:customers",
                    outcome="recorded",
                    details_json={
                        "organization_id": org_id,
                        "fetch_status": cp.fetch_status,
                        "pages_fetched": pages_fetched,
                        "records_fetched": len(collected),
                        "error_summary": abort_reason,
                    },
                    summary=f"Sandbox customer sync failed for {org_id}: {abort_reason}",
                )
            )
            self.db.commit()
            self.db.refresh(cp)
            return SandboxCustomerSyncOutcome(
                organization_id=org_id,
                checkpoint=cp,
                fetch_status=cp.fetch_status,
                pages_fetched=pages_fetched,
                records_fetched=len(collected),
                mappings_created=0,
                mappings_updated=0,
                mappings_unchanged=0,
                deletions_inferred=0,
                unmatched_count=0,
                error_message=abort_reason,
            )

        existing_maps = {
            m.zoho_entity_id: m
            for m in self.db.scalars(
                select(ZohoExternalMapping).where(
                    ZohoExternalMapping.organization_id == org_id,
                    ZohoExternalMapping.entity_type == "customers",
                )
            ).all()
        }

        seen_ids: set[str] = set()
        created_cnt = 0
        updated_cnt = 0
        unchanged_cnt = 0
        deletions_inferred = 0
        unmatched_cnt = 0
        warnings: list[str] = []

        for raw in collected:
            zoho_id = str(raw.get("contact_id") or "").strip()
            if not zoho_id:
                warnings.append("Skipped sandbox contact with missing contact_id.")
                continue

            seen_ids.add(zoho_id)
            ext_status = str(raw.get("status") or "").strip().lower() or None
            is_deleted = (ext_status in _DELETED_EXTERNAL_STATUSES) if ext_status else False
            currency = str(raw.get("currency_code") or "").strip().upper() or None
            local_ref = self._match_local_customer_code(raw)
            if local_ref is None:
                unmatched_cnt += 1

            fp = _compute_mapping_fingerprint(
                amount_paise=None,
                currency=currency,
                status_value=ext_status,
                local_reference=local_ref,
            )

            existing_m = existing_maps.get(zoho_id)
            if existing_m is None:
                self.db.add(
                    ZohoExternalMapping(
                        organization_id=org_id,
                        entity_type="customers",
                        zoho_entity_id=zoho_id,
                        local_reference=local_ref,
                        external_status=ext_status,
                        is_deleted_in_zoho=is_deleted,
                        amount_paise=None,
                        currency=currency,
                        fingerprint=fp,
                        last_seen_at=now,
                    )
                )
                created_cnt += 1
            else:
                existing_m.last_seen_at = now
                if existing_m.fingerprint == fp and existing_m.is_deleted_in_zoho == is_deleted:
                    unchanged_cnt += 1
                else:
                    existing_m.local_reference = local_ref
                    existing_m.external_status = ext_status
                    existing_m.is_deleted_in_zoho = is_deleted
                    existing_m.amount_paise = None
                    existing_m.currency = currency
                    existing_m.fingerprint = fp
                    updated_cnt += 1

        # Complete scan finished with has_more_page=False: infer deletion for absent rows
        for z_id, m in existing_maps.items():
            if z_id not in seen_ids and not m.is_deleted_in_zoho:
                m.is_deleted_in_zoho = True
                m.external_status = m.external_status or "deleted"
                updated_cnt += 1
                deletions_inferred += 1

        cp.fetch_status = "success"
        cp.error_summary = None
        cp.last_successful_cursor = next_cursor
        cp.last_successful_at = now

        self.db.add(
            AuditEvent(
                event_id=f"AUD-{uuid4().hex[:10].upper()}",
                actor_user_id=actor.id if actor else None,
                actor_role=actor.role if actor else "SYSTEM",
                actor_email=actor.email if actor else None,
                event_type="zoho_sandbox.customer_sync",
                entity_type="zoho_sync_checkpoint",
                entity_id=f"{org_id}:customers",
                outcome="recorded",
                details_json={
                    "organization_id": org_id,
                    "pages_fetched": pages_fetched,
                    "records_fetched": len(collected),
                    "mappings_created": created_cnt,
                    "mappings_updated": updated_cnt,
                    "mappings_unchanged": unchanged_cnt,
                    "deletions_inferred": deletions_inferred,
                    "unmatched_count": unmatched_cnt,
                },
                summary=(
                    f"Sandbox customer sync succeeded for {org_id}: "
                    f"created={created_cnt}, updated={updated_cnt}, unchanged={unchanged_cnt}, "
                    f"deletions_inferred={deletions_inferred}."
                ),
            )
        )
        self.db.commit()
        self.db.refresh(cp)

        return SandboxCustomerSyncOutcome(
            organization_id=org_id,
            checkpoint=cp,
            fetch_status="success",
            pages_fetched=pages_fetched,
            records_fetched=len(collected),
            mappings_created=created_cnt,
            mappings_updated=updated_cnt,
            mappings_unchanged=unchanged_cnt,
            deletions_inferred=deletions_inferred,
            unmatched_count=unmatched_cnt,
            warnings=warnings,
        )
