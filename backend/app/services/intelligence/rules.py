from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.base import utc_now
from app.models.financial import Dispute, Evidence, FinancialCase, Invoice, Payment, Refund
from app.services.intelligence.types import (
    OPEN_DISPUTE_STATUSES,
    RULE_CREDIT_NOTE_OPPORTUNITY,
    RULE_DUPLICATE_PAYMENT,
    RULE_OVERDUE_INVOICE,
    RULE_OVERPAYMENT,
    RULE_UNDERPAYMENT,
    RULE_UNMATCHED_PAYMENT,
    SETTLED_PAYMENT_STATUSES,
    SETTLED_REFUND_STATUSES,
    DetectionFinding,
)


def _case_map_by_invoice(db: Session) -> dict[int, str]:
    """Return mapping of invoice_id -> primary case_reference (if any)."""
    cases = db.scalars(select(FinancialCase).order_by(FinancialCase.id.asc())).all()
    mapping: dict[int, str] = {}
    for case in cases:
        mapping.setdefault(case.invoice_id, case.case_reference)
    return mapping


def _invoice_net_paid_paise(invoice: Invoice) -> int:
    """Compute net settled payment amount in integer paise for an invoice.

    Sums settled payment inflows and subtracts settled refunds on those settled
    payments so already-refunded payment rows are never double-subtracted.
    """
    settled_payments = [p for p in invoice.payments if p.status in SETTLED_PAYMENT_STATUSES]
    settled_inflow = sum(p.amount_paise for p in settled_payments)
    settled_payment_ids = {p.id for p in settled_payments}

    settled_refunds = sum(
        r.amount_paise
        for r in invoice.refunds
        if r.status in SETTLED_REFUND_STATUSES and r.payment_id in settled_payment_ids
    )
    return max(0, settled_inflow - settled_refunds)


def detect_duplicate_payments(
    db: Session, *, detected_at: datetime | None = None
) -> list[DetectionFinding]:
    """RULE 1: Identify confirmed duplicate references and potential duplicate payment tuples."""
    now = detected_at or utc_now()
    case_by_invoice = _case_map_by_invoice(db)
    payments = list(
        db.scalars(
            select(Payment).options(selectinload(Payment.invoice)).order_by(Payment.id.asc())
        ).all()
    )

    findings: list[DetectionFinding] = []
    flagged_payment_ids: set[int] = set()

    # 1a. Confirmed duplicate references (same payment_reference or explicitly duplicate_flagged)
    by_reference: dict[str, list[Payment]] = defaultdict(list)
    for payment in payments:
        by_reference[payment.payment_reference.strip().upper()].append(payment)

    for ref_key, group in by_reference.items():
        if len(group) > 1:
            primary_inv = group[0].invoice
            inv_ref = primary_inv.invoice_number if primary_inv else None
            case_ref = case_by_invoice.get(group[0].invoice_id) if group[0].invoice_id else None
            duplicate_amt = sum(p.amount_paise for p in group[1:])
            for p in group:
                flagged_payment_ids.add(p.id)
            findings.append(
                DetectionFinding(
                    detection_id=f"DET-DUP-REF-{ref_key}",
                    rule_code=RULE_DUPLICATE_PAYMENT,
                    case_reference=case_ref,
                    invoice_reference=inv_ref,
                    severity="critical",
                    title=f"Confirmed duplicate payment reference {ref_key}",
                    description=(
                        f"Found {len(group)} payment records sharing reference {ref_key} "
                        f"totaling {duplicate_amt} paise in excess."
                    ),
                    detected_amount_paise=duplicate_amt,
                    currency="INR",
                    evidence_references=[p.payment_reference for p in group],
                    confidence="high_confirmed_reference_match",
                    recommended_action=(
                        "Recommend Finance review and bank UTR verification before initiating "
                        "any refund. Do not auto-reverse payments."
                    ),
                    detected_at=now,
                )
            )

    for payment in payments:
        if payment.id in flagged_payment_ids:
            continue
        if payment.status == "duplicate_flagged":
            inv_ref = payment.invoice.invoice_number if payment.invoice else None
            case_ref = case_by_invoice.get(payment.invoice_id)
            flagged_payment_ids.add(payment.id)
            findings.append(
                DetectionFinding(
                    detection_id=f"DET-DUP-FLAG-{payment.payment_reference}",
                    rule_code=RULE_DUPLICATE_PAYMENT,
                    case_reference=case_ref,
                    invoice_reference=inv_ref,
                    severity="high",
                    title=f"Flagged duplicate payment {payment.payment_reference}",
                    description=(
                        f"Payment {payment.payment_reference} ({payment.amount_paise} paise) on "
                        f"invoice {inv_ref or 'UNKNOWN'} is flagged as a duplicate settlement."
                    ),
                    detected_amount_paise=payment.amount_paise,
                    currency="INR",
                    evidence_references=[payment.payment_reference],
                    confidence="high_flagged_payment_record",
                    recommended_action=(
                        "Recommend Finance verification of bank statement UTRs and customer "
                        "confirmation prior to refund authorization. Never auto-reverse."
                    ),
                    detected_at=now,
                )
            )

    # 1b. Potential duplicates: matching (invoice_id, amount_paise, payment_date)
    by_tuple: dict[tuple[int, int, date], list[Payment]] = defaultdict(list)
    for payment in payments:
        if payment.status in {"failed", "reversed", "refunded"}:
            continue
        by_tuple[(payment.invoice_id, payment.amount_paise, payment.payment_date)].append(payment)

    for (inv_id, amount_paise, pay_date), group in by_tuple.items():
        if len(group) < 2:
            continue
        if all(p.id in flagged_payment_ids for p in group[1:]):
            continue
        inv_ref = group[0].invoice.invoice_number if group[0].invoice else None
        case_ref = case_by_invoice.get(inv_id)
        excess_paise = amount_paise * (len(group) - 1)
        findings.append(
            DetectionFinding(
                detection_id=f"DET-DUP-TUPLE-{inv_ref or inv_id}-{amount_paise}-{pay_date.isoformat()}",
                rule_code=RULE_DUPLICATE_PAYMENT,
                case_reference=case_ref,
                invoice_reference=inv_ref,
                severity="high",
                title=f"Potential duplicate payment on {inv_ref or f'Invoice #{inv_id}'}",
                description=(
                    f"{len(group)} payments of {amount_paise} paise were recorded on "
                    f"{pay_date.isoformat()} for invoice {inv_ref or inv_id}."
                ),
                detected_amount_paise=excess_paise,
                currency="INR",
                evidence_references=[p.payment_reference for p in group],
                confidence="medium_matching_invoice_amount_date",
                recommended_action=(
                    "Recommend Finance reconciliation of payment references against bank feed "
                    "to confirm whether duplicate settlement occurred. Never auto-reverse."
                ),
                detected_at=now,
            )
        )

    return findings


def detect_overpayments(
    db: Session, *, detected_at: datetime | None = None
) -> list[DetectionFinding]:
    """RULE 2: Compare net settled payments against invoice total in integer paise."""
    now = detected_at or utc_now()
    case_by_invoice = _case_map_by_invoice(db)
    invoices = list(
        db.scalars(
            select(Invoice)
            .options(selectinload(Invoice.payments), selectinload(Invoice.refunds))
            .order_by(Invoice.id.asc())
        ).all()
    )

    findings: list[DetectionFinding] = []
    for invoice in invoices:
        net_paid = _invoice_net_paid_paise(invoice)
        if net_paid > invoice.total_amount_paise:
            excess_paise = net_paid - invoice.total_amount_paise
            settled_refs = [
                p.payment_reference for p in invoice.payments if p.status in SETTLED_PAYMENT_STATUSES
            ]
            findings.append(
                DetectionFinding(
                    detection_id=f"DET-OVERPAY-{invoice.invoice_number}",
                    rule_code=RULE_OVERPAYMENT,
                    case_reference=case_by_invoice.get(invoice.id),
                    invoice_reference=invoice.invoice_number,
                    severity="high",
                    title=f"Overpayment detected on {invoice.invoice_number}",
                    description=(
                        f"Net settled payments ({net_paid} paise) exceed invoice total "
                        f"({invoice.total_amount_paise} paise) by {excess_paise} paise."
                    ),
                    detected_amount_paise=excess_paise,
                    currency="INR",
                    evidence_references=[invoice.invoice_number, *settled_refs],
                    confidence="high_deterministic_ledger_sum",
                    recommended_action=(
                        "Recommend Finance review of excess payment balance for customer refund "
                        "or adjustment against open receivables."
                    ),
                    detected_at=now,
                )
            )
    return findings


def detect_underpayments(
    db: Session,
    *,
    as_of_date: date | None = None,
    detected_at: datetime | None = None,
) -> list[DetectionFinding]:
    """RULE 3: Identify partially paid invoices and distinguish normal vs overdue underpayments."""
    ref_date = as_of_date or date.today()
    now = detected_at or utc_now()
    case_by_invoice = _case_map_by_invoice(db)
    invoices = list(
        db.scalars(
            select(Invoice)
            .options(selectinload(Invoice.payments), selectinload(Invoice.refunds))
            .order_by(Invoice.id.asc())
        ).all()
    )

    findings: list[DetectionFinding] = []
    for invoice in invoices:
        if invoice.status == "paid" or invoice.total_amount_paise <= 0:
            continue

        net_paid = _invoice_net_paid_paise(invoice)
        if 0 < net_paid < invoice.total_amount_paise:
            remaining_paise = invoice.total_amount_paise - net_paid
            is_overdue = invoice.due_date < ref_date
            settled_refs = [
                p.payment_reference for p in invoice.payments if p.status in SETTLED_PAYMENT_STATUSES
            ]
            findings.append(
                DetectionFinding(
                    detection_id=f"DET-UNDERPAY-{invoice.invoice_number}",
                    rule_code=RULE_UNDERPAYMENT,
                    case_reference=case_by_invoice.get(invoice.id),
                    invoice_reference=invoice.invoice_number,
                    severity="high" if is_overdue else "low",
                    title=(
                        f"Overdue underpayment on {invoice.invoice_number}"
                        if is_overdue
                        else f"Partial payment on {invoice.invoice_number}"
                    ),
                    description=(
                        f"Invoice {invoice.invoice_number} has {net_paid} paise settled out of "
                        f"{invoice.total_amount_paise} paise ({remaining_paise} paise remaining; "
                        f"due {invoice.due_date.isoformat()})."
                    ),
                    detected_amount_paise=remaining_paise,
                    currency="INR",
                    evidence_references=[invoice.invoice_number, *settled_refs],
                    confidence="high_deterministic_ledger_sum",
                    recommended_action=(
                        "Recommend Finance follow-up for overdue balance collection."
                        if is_overdue
                        else "Monitor remaining installment before invoice due date."
                    ),
                    detected_at=now,
                )
            )
    return findings


def detect_unmatched_payments(
    db: Session, *, detected_at: datetime | None = None
) -> list[DetectionFinding]:
    """RULE 4: Identify payments lacking reliable invoice association."""
    now = detected_at or utc_now()
    case_by_invoice = _case_map_by_invoice(db)
    payments = list(
        db.scalars(
            select(Payment).options(selectinload(Payment.invoice)).order_by(Payment.id.asc())
        ).all()
    )

    findings: list[DetectionFinding] = []
    for payment in payments:
        invoice = payment.invoice
        is_unmatched = (
            invoice is None
            or payment.customer_id != invoice.customer_id
            or payment.status in {"unmatched", "pending_reconciliation"}
        )
        if not is_unmatched:
            continue

        inv_ref = invoice.invoice_number if invoice else None
        case_ref = case_by_invoice.get(payment.invoice_id) if payment.invoice_id else None
        findings.append(
            DetectionFinding(
                detection_id=f"DET-UNMATCHED-{payment.payment_reference}",
                rule_code=RULE_UNMATCHED_PAYMENT,
                case_reference=case_ref,
                invoice_reference=inv_ref,
                severity="medium",
                title=f"Unmatched payment {payment.payment_reference}",
                description=(
                    f"Payment {payment.payment_reference} ({payment.amount_paise} paise) cannot "
                    "be reliably matched to a valid invoice/customer pair."
                ),
                detected_amount_paise=payment.amount_paise,
                currency="INR",
                evidence_references=[payment.payment_reference],
                confidence="medium_missing_or_mismatched_association",
                recommended_action=(
                    "Recommend Finance reconciliation review to verify invoice mapping. "
                    "Do not assume the payment is invalid."
                ),
                detected_at=now,
            )
        )
    return findings


def detect_overdue_invoices(
    db: Session,
    *,
    as_of_date: date | None = None,
    detected_at: datetime | None = None,
) -> list[DetectionFinding]:
    """RULE 5: Identify unpaid or partially paid invoices past due_date."""
    ref_date = as_of_date or date.today()
    now = detected_at or utc_now()
    case_by_invoice = _case_map_by_invoice(db)
    invoices = list(
        db.scalars(
            select(Invoice)
            .options(selectinload(Invoice.payments), selectinload(Invoice.refunds))
            .order_by(Invoice.id.asc())
        ).all()
    )

    findings: list[DetectionFinding] = []
    for invoice in invoices:
        if invoice.status == "paid":
            continue
        net_paid = _invoice_net_paid_paise(invoice)
        if net_paid >= invoice.total_amount_paise:
            continue
        if invoice.due_date >= ref_date:
            continue

        remaining_paise = invoice.total_amount_paise - net_paid
        days_overdue = (ref_date - invoice.due_date).days
        findings.append(
            DetectionFinding(
                detection_id=f"DET-OVERDUE-{invoice.invoice_number}",
                rule_code=RULE_OVERDUE_INVOICE,
                case_reference=case_by_invoice.get(invoice.id),
                invoice_reference=invoice.invoice_number,
                severity="high" if days_overdue > 30 else "medium",
                title=f"Overdue invoice {invoice.invoice_number} ({days_overdue} days)",
                description=(
                    f"Invoice {invoice.invoice_number} was due on {invoice.due_date.isoformat()} "
                    f"and has {remaining_paise} paise unpaid as of {ref_date.isoformat()}."
                ),
                detected_amount_paise=remaining_paise,
                currency="INR",
                evidence_references=[invoice.invoice_number],
                confidence="high_deterministic_date_comparison",
                recommended_action=(
                    "Recommend Finance collections follow-up and review of any open disputes "
                    "blocking settlement."
                ),
                detected_at=now,
            )
        )
    return findings


def detect_credit_note_opportunities(
    db: Session, *, detected_at: datetime | None = None
) -> list[DetectionFinding]:
    """RULE 6: Identify open disputes and verified evidence justifying a credit-note recommendation."""
    now = detected_at or utc_now()
    case_by_invoice = _case_map_by_invoice(db)
    disputes = list(
        db.scalars(
            select(Dispute)
            .options(
                selectinload(Dispute.invoice).selectinload(Invoice.credit_notes),
                selectinload(Dispute.invoice).selectinload(Invoice.evidences),
                selectinload(Dispute.evidences),
            )
            .order_by(Dispute.id.asc())
        ).all()
    )

    findings: list[DetectionFinding] = []
    for dispute in disputes:
        if dispute.status not in OPEN_DISPUTE_STATUSES:
            continue

        invoice = dispute.invoice
        # Skip if an approved credit note already exists for the invoice
        if any(cn.status in {"approved", "issued"} for cn in invoice.credit_notes):
            continue

        # Gather actual DB evidence linked to dispute or invoice (never invent evidence)
        seen_refs: set[str] = set()
        evidences: list[Evidence] = []
        for ev in [*dispute.evidences, *invoice.evidences]:
            if ev.dispute_id in (None, dispute.id) and ev.evidence_reference not in seen_refs:
                seen_refs.add(ev.evidence_reference)
                evidences.append(ev)

        verified_refs = [ev.evidence_reference for ev in evidences if ev.verified]
        all_ev_refs = [ev.evidence_reference for ev in evidences]

        if verified_refs:
            confidence = "high_verified_evidence"
            severity = "medium"
        elif all_ev_refs:
            confidence = "medium_unverified_evidence"
            severity = "low"
        else:
            confidence = "low_no_supporting_evidence"
            severity = "low"

        findings.append(
            DetectionFinding(
                detection_id=f"DET-CN-{dispute.dispute_reference}",
                rule_code=RULE_CREDIT_NOTE_OPPORTUNITY,
                case_reference=case_by_invoice.get(invoice.id),
                invoice_reference=invoice.invoice_number,
                severity=severity,
                title=f"Credit-note opportunity for {dispute.dispute_reference}",
                description=(
                    f"Open {dispute.dispute_type} dispute on {invoice.invoice_number} for "
                    f"{dispute.disputed_amount_paise} paise ({len(verified_refs)} verified "
                    f"evidence record(s))."
                ),
                detected_amount_paise=dispute.disputed_amount_paise,
                currency="INR",
                evidence_references=[dispute.dispute_reference, *all_ev_refs],
                confidence=confidence,
                recommended_action=(
                    "Recommend Finance review for potential credit-note issuance. "
                    "Recommendation only; no credit note has been created."
                ),
                detected_at=now,
            )
        )
    return findings
