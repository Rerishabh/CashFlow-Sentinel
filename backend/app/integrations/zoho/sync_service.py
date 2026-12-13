from dataclasses import dataclass
import hashlib
import json
from typing import Any
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.integrations.zoho.books_client import ZohoBooksReadClient, ZohoFetchResult
from app.integrations.zoho.mapper import (
    map_zoho_credit_note,
    map_zoho_customer,
    map_zoho_invoice,
    map_zoho_payment,
    map_zoho_refund,
)
from app.integrations.zoho.reconciliation import ZohoBooksReconciliationService
from app.models.base import utc_now
from app.models.financial import CreditNote, Customer, Invoice, Payment, Refund
from app.models.governance import AuditEvent
from app.models.user import User
from app.models.zoho import (
    ZohoExternalMapping,
    ZohoReconciliationSnapshot,
    ZohoSyncCheckpoint,
)

ALL_ZOHO_ENTITY_TYPES: tuple[str, ...] = (
    "organization",
    "customers",
    "invoices",
    "payments",
    "credit_notes",
    "refunds",
)

DELETED_EXTERNAL_STATUSES = frozenset({"void", "deleted", "inactive"})


def compute_external_fingerprint(
    *,
    amount_paise: int | None,
    currency: str | None,
    status: str | None,
    local_reference: str | None,
) -> str:
    """Compute deterministic SHA-256 fingerprint over normalized external fields."""
    payload = {
        "amount_paise": amount_paise,
        "currency": currency,
        "local_reference": local_reference,
        "status": status,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class ZohoSyncOutcome:
    checkpoints: list[ZohoSyncCheckpoint]
    reconciliation: ZohoReconciliationSnapshot
    mappings_created: int
    mappings_updated: int
    mappings_unchanged: int


class ZohoBooksSyncService:
    """Incremental, idempotent, read-only Zoho Books synchronization & reconciliation."""

    def __init__(
        self,
        db: Session,
        *,
        client: ZohoBooksReadClient | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.db = db
        self._settings = settings
        self.client = client or ZohoBooksReadClient(settings=settings)

    def _cfg(self) -> Settings:
        return self._settings or get_settings()

    def _acquire_sync_lock(self, org_id: str) -> None:
        """Acquire DB-level write lock to serialize concurrent sync runs."""
        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            if self.db.in_transaction():
                self.db.commit()
            self.db.execute(text("BEGIN IMMEDIATE"))
        else:
            self.db.scalars(
                select(ZohoSyncCheckpoint)
                .where(ZohoSyncCheckpoint.organization_id == org_id)
                .with_for_update()
            ).all()

    def run_incremental_sync(
        self,
        *,
        actor: User | None,
        entity_types: list[str] | None = None,
        full_refresh: bool = False,
    ) -> ZohoSyncOutcome:
        cfg = self._cfg()
        org_id = cfg.zoho_books_org_id.strip() or "unconfigured"
        targets = (
            [e for e in entity_types if e in ALL_ZOHO_ENTITY_TYPES]
            if entity_types is not None
            else list(ALL_ZOHO_ENTITY_TYPES)
        )

        self._acquire_sync_lock(org_id)
        now = utc_now()
        next_cursor = now.isoformat()

        fetch_map: dict[str, ZohoFetchResult] = {}
        fetchers = {
            "organization": self.client.get_organization,
            "customers": self.client.list_customers,
            "invoices": self.client.list_invoices,
            "payments": self.client.list_payments,
            "credit_notes": self.client.list_credit_notes,
            "refunds": self.client.list_refunds,
        }
        for etype in targets:
            fetch_map[etype] = fetchers[etype]()

        mappers = {
            "customers": map_zoho_customer,
            "invoices": map_zoho_invoice,
            "payments": map_zoho_payment,
            "credit_notes": map_zoho_credit_note,
            "refunds": map_zoho_refund,
        }

        existing_cps = {
            cp.entity_type: cp
            for cp in self.db.scalars(
                select(ZohoSyncCheckpoint).where(ZohoSyncCheckpoint.organization_id == org_id)
            ).all()
        }

        updated_cps: list[ZohoSyncCheckpoint] = []
        created_cnt = 0
        updated_cnt = 0
        unchanged_cnt = 0
        mapped_by_type: dict[str, list[dict[str, Any]]] = {
            k: [] for k in ("customers", "invoices", "payments", "credit_notes", "refunds")
        }

        for etype in targets:
            res = fetch_map[etype]
            cp = existing_cps.get(etype)
            prior_cursor = cp.last_successful_cursor if cp else None
            if cp is None:
                cp = ZohoSyncCheckpoint(
                    organization_id=org_id,
                    entity_type=etype,
                    fetch_status="not_run",
                )
                self.db.add(cp)

            cp.last_attempted_cursor = next_cursor
            cp.last_attempted_at = now
            cp.fetch_status = res.fetch_status
            cp.pages_fetched = res.pages_fetched
            cp.records_fetched = res.records_fetched
            cp.error_summary = res.error_message

            # Advance last_successful_cursor ONLY on complete success
            if res.fetch_status == "success":
                cp.last_successful_cursor = next_cursor
                cp.last_successful_at = now

            updated_cps.append(cp)

            if etype in mappers:
                mapped_items = [mappers[etype](raw) for raw in res.items]
                mapped_by_type[etype] = mapped_items

                existing_maps = {
                    m.zoho_entity_id: m
                    for m in self.db.scalars(
                        select(ZohoExternalMapping).where(
                            ZohoExternalMapping.organization_id == org_id,
                            ZohoExternalMapping.entity_type == etype,
                        )
                    ).all()
                }
                seen_ids: set[str] = set()

                for item in mapped_items:
                    z_id = str(item["zoho_id"])
                    seen_ids.add(z_id)
                    fp = compute_external_fingerprint(
                        amount_paise=item["amount_paise"],
                        currency=item["currency"],
                        status=item["status"],
                        local_reference=item["local_reference"],
                    )
                    is_deleted = str(item["status"] or "").lower() in DELETED_EXTERNAL_STATUSES
                    existing_m = existing_maps.get(z_id)

                    if existing_m is None:
                        self.db.add(
                            ZohoExternalMapping(
                                organization_id=org_id,
                                entity_type=etype,
                                zoho_entity_id=z_id,
                                local_reference=item["local_reference"],
                                external_status=item["status"],
                                is_deleted_in_zoho=is_deleted,
                                amount_paise=item["amount_paise"],
                                currency=item["currency"],
                                fingerprint=fp,
                                last_seen_at=now,
                            )
                        )
                        created_cnt += 1
                    else:
                        existing_m.last_seen_at = now
                        if (
                            existing_m.fingerprint == fp
                            and existing_m.is_deleted_in_zoho == is_deleted
                        ):
                            unchanged_cnt += 1
                        else:
                            existing_m.local_reference = item["local_reference"]
                            existing_m.external_status = item["status"]
                            existing_m.is_deleted_in_zoho = is_deleted
                            existing_m.amount_paise = item["amount_paise"]
                            existing_m.currency = item["currency"]
                            existing_m.fingerprint = fp
                            updated_cnt += 1

                # Only infer deletion from absence on a COMPLETE authoritative fetch
                authoritative_full = res.fetch_status == "success" and (
                    full_refresh or prior_cursor is None
                )
                if authoritative_full:
                    for z_id, m in existing_maps.items():
                        if z_id not in seen_ids and not m.is_deleted_in_zoho:
                            m.is_deleted_in_zoho = True
                            m.external_status = m.external_status or "deleted"
                            updated_cnt += 1

        # Build reconciliation snapshot for this sync run (read-only over local DB)
        all_statuses = {r.fetch_status for r in fetch_map.values()}
        if all_statuses == {"success"}:
            overall_fetch = "success"
            rec_status = "completed"
        elif all_statuses == {"failed"}:
            overall_fetch = "failed"
            rec_status = "failed"
        else:
            overall_fetch = "partial"
            rec_status = "partial"

        if any(r.authentication_state == "reconnect_required" for r in fetch_map.values()):
            auth_state = "reconnect_required"
        elif any(r.authentication_state == "authenticated" for r in fetch_map.values()):
            auth_state = "authenticated"
        else:
            auth_state = "not_checked"

        rec_helper = ZohoBooksReconciliationService(self.db, client=self.client)
        discrepancies: list[dict[str, Any]] = []
        compare_missing = overall_fetch == "success"
        if "customers" in fetch_map:
            rec_helper._compare_customers(
                mapped_by_type["customers"], discrepancies, compare_missing
            )
        entity_local_map = [
            ("invoices", "invoice", Invoice, "invoice_number", "total_amount_paise"),
            ("payments", "payment", Payment, "payment_reference", "amount_paise"),
            ("credit_notes", "credit_note", CreditNote, "credit_note_reference", "amount_paise"),
            ("refunds", "refund", Refund, "refund_reference", "amount_paise"),
        ]
        for key, rtype, model_cls, ref_attr, amt_attr in entity_local_map:
            if key in fetch_map:
                rec_helper._compare_amount_entities(
                    record_type=rtype,
                    mapped_items=mapped_by_type[key],
                    local_rows=list(self.db.scalars(select(model_cls)).all()),
                    local_ref_attr=ref_attr,
                    local_amount_attr=amt_attr,
                    discrepancies=discrepancies,
                    compare_missing_in_zoho=compare_missing,
                )

        if rec_status == "completed":
            for prev in self.db.scalars(
                select(ZohoReconciliationSnapshot).where(
                    ZohoReconciliationSnapshot.is_last_successful.is_(True)
                )
            ).all():
                prev.is_last_successful = False

        org_items = fetch_map["organization"].items if "organization" in fetch_map else []
        errors = [
            f"{r.error_code}: {r.error_message}"
            for r in fetch_map.values()
            if r.error_message
        ]

        snapshot = ZohoReconciliationSnapshot(
            run_reference=f"ZREC-{uuid4().hex[:10].upper()}",
            fetch_status=overall_fetch,
            reconciliation_status=rec_status,
            authentication_state=auth_state,
            pages_fetched=sum(r.pages_fetched for r in fetch_map.values()),
            record_counts={k: len(v) for k, v in mapped_by_type.items()},
            organization_data=org_items[0] if org_items else None,
            mapped_records=mapped_by_type,
            discrepancies=discrepancies,
            error_summary="; ".join(dict.fromkeys(errors)) if errors else None,
            is_last_successful=(rec_status == "completed"),
        )
        self.db.add(snapshot)

        self.db.add(
            AuditEvent(
                event_id=f"AUD-{uuid4().hex[:10].upper()}",
                actor_user_id=actor.id if actor else None,
                actor_role=actor.role if actor else "SYSTEM",
                actor_email=actor.email if actor else None,
                event_type="zoho.books_incremental_sync",
                entity_type="zoho_reconciliation",
                entity_id=snapshot.run_reference,
                outcome="recorded",
                details_json={
                    "fetch_status": overall_fetch,
                    "reconciliation_status": rec_status,
                    "mappings_created": created_cnt,
                    "mappings_updated": updated_cnt,
                    "mappings_unchanged": unchanged_cnt,
                },
                summary=(
                    f"Zoho Books incremental sync {snapshot.run_reference}: "
                    f"status={rec_status}, created={created_cnt}, updated={updated_cnt}, "
                    f"unchanged={unchanged_cnt}."
                ),
            )
        )
        self.db.commit()
        for cp in updated_cps:
            self.db.refresh(cp)
        self.db.refresh(snapshot)

        return ZohoSyncOutcome(
            checkpoints=updated_cps,
            reconciliation=snapshot,
            mappings_created=created_cnt,
            mappings_updated=updated_cnt,
            mappings_unchanged=unchanged_cnt,
        )
