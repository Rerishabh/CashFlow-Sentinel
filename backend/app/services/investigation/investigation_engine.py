from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.logging import get_logger
from app.models.financial import Invoice, Payment
from app.models.intelligence import DetectionResult
from app.models.investigation import Investigation

logger = get_logger(__name__)

PRIORITY_RANK: dict[str, int] = {
    "critical": 4,
    "high": 3,
    "medium": 2,
    "low": 1,
}


def _highest_priority(severities: list[str]) -> str:
    if not severities:
        return "low"
    return max(severities, key=lambda s: PRIORITY_RANK.get(s, 0))


@dataclass
class InvestigationRunStats:
    processed: int
    created: int
    updated: int
    closed: int
    investigations: list[Investigation]


class InvestigationEngine:
    """Groups active financial intelligence findings into persistent Investigation records."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def run(self) -> InvestigationRunStats:
        """Retrieve active DetectionResults, group by (customer, invoice), and upsert Investigations."""
        active_detections = list(
            self.db.scalars(
                select(DetectionResult)
                .where(DetectionResult.is_active.is_(True))
                .order_by(DetectionResult.id.asc())
            ).all()
        )

        # Preload invoices & related records for deterministic grouping
        invoices_by_number: dict[str, Invoice] = {}
        inv_numbers = {d.invoice_reference for d in active_detections if d.invoice_reference}
        if inv_numbers:
            inv_rows = self.db.scalars(
                select(Invoice)
                .where(Invoice.invoice_number.in_(inv_numbers))
                .options(
                    selectinload(Invoice.customer),
                    selectinload(Invoice.payments),
                    selectinload(Invoice.disputes),
                    selectinload(Invoice.evidences),
                    selectinload(Invoice.financial_cases),
                )
            ).all()
            invoices_by_number = {inv.invoice_number: inv for inv in inv_rows}

        # Group active detections by (customer_code, invoice_number) or isolate unmatched ones
        grouped: dict[str, list[DetectionResult]] = defaultdict(list)
        for det in active_detections:
            inv = invoices_by_number.get(det.invoice_reference) if det.invoice_reference else None
            if inv is not None:
                key = f"INVST-{inv.customer.customer_code}-{inv.invoice_number}"
            else:
                key = f"INVST-UNMATCHED-{det.detection_id}"
            grouped[key].append(det)

        existing_rows = list(self.db.scalars(select(Investigation)).all())
        existing_by_id = {row.investigation_id: row for row in existing_rows}

        created_count = 0
        updated_count = 0
        closed_count = 0
        active_investigations: list[Investigation] = []

        for invst_id, dets in sorted(grouped.items()):
            first_inv_ref = next((d.invoice_reference for d in dets if d.invoice_reference), None)
            inv = invoices_by_number.get(first_inv_ref) if first_inv_ref else None

            customer_id = inv.customer_id if inv is not None else None
            customer_ref = inv.customer.customer_code if inv is not None else None

            case_ref: str | None = None
            if inv is not None and inv.financial_cases:
                case_ref = sorted(c.case_reference for c in inv.financial_cases)[0]
            else:
                case_ref = next((d.case_reference for d in dets if d.case_reference), None)

            invoice_refs = sorted({inv.invoice_number}) if inv is not None else []
            detection_refs = sorted({d.detection_id for d in dets})

            # Collect payment, dispute, and evidence references strictly from DB & detections
            payment_ref_set: set[str] = set()
            dispute_ref_set: set[str] = set()
            evidence_ref_set: set[str] = set()

            if inv is not None:
                payment_ref_set.update(p.payment_reference for p in inv.payments)
                dispute_ref_set.update(dsp.dispute_reference for dsp in inv.disputes)
                evidence_ref_set.update(ev.evidence_reference for ev in inv.evidences)
            else:
                # For unmatched payments, include referenced payment records if present in DB
                det_ev_refs = {ref for d in dets for ref in d.evidence_references}
                if det_ev_refs:
                    matched_pays = self.db.scalars(
                        select(Payment).where(Payment.payment_reference.in_(det_ev_refs))
                    ).all()
                    payment_ref_set.update(p.payment_reference for p in matched_pays)

            for d in dets:
                evidence_ref_set.update(d.evidence_references)

            priority = _highest_priority([d.severity for d in dets])
            existing = existing_by_id.get(invst_id)

            if existing is None:
                row = Investigation(
                    investigation_id=invst_id,
                    case_reference=case_ref,
                    customer_id=customer_id,
                    customer_reference=customer_ref,
                    invoice_references=invoice_refs,
                    detection_references=detection_refs,
                    payment_references=sorted(payment_ref_set),
                    dispute_references=sorted(dispute_ref_set),
                    evidence_references=sorted(evidence_ref_set),
                    investigation_status="open",
                    priority=priority,
                )
                self.db.add(row)
                active_investigations.append(row)
                created_count += 1
            else:
                existing.case_reference = case_ref
                existing.customer_id = customer_id
                existing.customer_reference = customer_ref
                existing.invoice_references = invoice_refs
                existing.detection_references = detection_refs
                existing.payment_references = sorted(payment_ref_set)
                existing.dispute_references = sorted(dispute_ref_set)
                existing.evidence_references = sorted(evidence_ref_set)
                existing.investigation_status = "open"
                existing.priority = priority
                active_investigations.append(existing)
                updated_count += 1

        # Preserve history: close previously open investigations with no remaining active detections
        for invst_id, row in existing_by_id.items():
            if invst_id not in grouped and row.investigation_status == "open":
                row.investigation_status = "closed_resolved"
                closed_count += 1

        self.db.commit()
        for row in active_investigations:
            self.db.refresh(row)

        logger.info(
            "InvestigationEngine run complete (processed=%d, created=%d, updated=%d, closed=%d).",
            len(active_investigations),
            created_count,
            updated_count,
            closed_count,
        )
        return InvestigationRunStats(
            processed=len(active_investigations),
            created=created_count,
            updated=updated_count,
            closed=closed_count,
            investigations=active_investigations,
        )
