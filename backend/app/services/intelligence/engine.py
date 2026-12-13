from datetime import date, datetime
from typing import Callable, Iterable
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.base import utc_now
from app.models.intelligence import DetectionResult, ScanRun
from app.services.intelligence.rules import (
    detect_credit_note_opportunities,
    detect_duplicate_payments,
    detect_overdue_invoices,
    detect_overpayments,
    detect_underpayments,
    detect_unmatched_payments,
)
from app.services.intelligence.types import (
    ALL_RULE_CODES,
    RULE_CREDIT_NOTE_OPPORTUNITY,
    RULE_DUPLICATE_PAYMENT,
    RULE_OVERDUE_INVOICE,
    RULE_OVERPAYMENT,
    RULE_UNDERPAYMENT,
    RULE_UNMATCHED_PAYMENT,
    DetectionFinding,
)

logger = get_logger(__name__)


class FinancialIntelligenceEngine:
    """Central deterministic financial investigation engine."""

    def __init__(self, db: Session, *, as_of_date: date | None = None) -> None:
        self.db = db
        self.as_of_date = as_of_date or date.today()

    def _rule_runners(self, detected_at: datetime) -> dict[str, Callable[[], list[DetectionFinding]]]:
        return {
            RULE_DUPLICATE_PAYMENT: lambda: detect_duplicate_payments(
                self.db, detected_at=detected_at
            ),
            RULE_OVERPAYMENT: lambda: detect_overpayments(self.db, detected_at=detected_at),
            RULE_UNDERPAYMENT: lambda: detect_underpayments(
                self.db, as_of_date=self.as_of_date, detected_at=detected_at
            ),
            RULE_UNMATCHED_PAYMENT: lambda: detect_unmatched_payments(
                self.db, detected_at=detected_at
            ),
            RULE_OVERDUE_INVOICE: lambda: detect_overdue_invoices(
                self.db, as_of_date=self.as_of_date, detected_at=detected_at
            ),
            RULE_CREDIT_NOTE_OPPORTUNITY: lambda: detect_credit_note_opportunities(
                self.db, detected_at=detected_at
            ),
        }

    def run_rule(
        self, rule_code: str, *, detected_at: datetime | None = None
    ) -> list[DetectionFinding]:
        """Run a single deterministic detection rule without persisting."""
        now = detected_at or utc_now()
        runners = self._rule_runners(now)
        if rule_code not in runners:
            raise ValueError(f"Unknown detection rule code: {rule_code}")
        return runners[rule_code]()

    def run_all_rules(
        self,
        rule_codes: Iterable[str] | None = None,
        *,
        detected_at: datetime | None = None,
    ) -> tuple[list[str], list[DetectionFinding]]:
        """Run selected (or all) detection rules and return (executed_rules, findings)."""
        now = detected_at or utc_now()
        selected_rules = list(rule_codes) if rule_codes is not None else list(ALL_RULE_CODES)
        findings: list[DetectionFinding] = []
        for code in selected_rules:
            findings.extend(self.run_rule(code, detected_at=now))
        return selected_rules, findings

    def scan(self, rule_codes: Iterable[str] | None = None) -> tuple[ScanRun, list[DetectionResult]]:
        """Execute detection rules, record ScanRun metadata, and upsert DetectionResult rows."""
        now = utc_now()
        executed_rules, findings = self.run_all_rules(rule_codes, detected_at=now)

        scan_run = ScanRun(
            scan_reference=f"SCAN-{uuid4().hex[:10].upper()}",
            rules_executed=executed_rules,
            as_of_date=self.as_of_date,
            total_findings=len(findings),
            new_findings_count=0,
            updated_findings_count=0,
            status="completed",
            executed_at=now,
        )
        self.db.add(scan_run)
        self.db.flush()

        existing_by_det_id: dict[str, DetectionResult] = {}
        active_for_rules = self.db.scalars(
            select(DetectionResult).where(DetectionResult.rule_code.in_(executed_rules))
        ).all()
        existing_by_det_id = {row.detection_id: row for row in active_for_rules}

        persisted_results: list[DetectionResult] = []
        new_count = 0
        updated_count = 0
        current_det_ids: set[str] = set()

        for finding in findings:
            current_det_ids.add(finding.detection_id)
            existing = existing_by_det_id.get(finding.detection_id)
            if existing is None:
                row = DetectionResult(
                    detection_id=finding.detection_id,
                    scan_run_id=scan_run.id,
                    rule_code=finding.rule_code,
                    case_reference=finding.case_reference,
                    invoice_reference=finding.invoice_reference,
                    severity=finding.severity,
                    title=finding.title,
                    description=finding.description,
                    detected_amount_paise=finding.detected_amount_paise,
                    currency=finding.currency,
                    evidence_references=finding.evidence_references,
                    confidence=finding.confidence,
                    recommended_action=finding.recommended_action,
                    is_active=True,
                    resolved_at=None,
                    detected_at=finding.detected_at,
                )
                self.db.add(row)
                persisted_results.append(row)
                new_count += 1
            else:
                existing.scan_run_id = scan_run.id
                existing.case_reference = finding.case_reference
                existing.invoice_reference = finding.invoice_reference
                existing.severity = finding.severity
                existing.title = finding.title
                existing.description = finding.description
                existing.detected_amount_paise = finding.detected_amount_paise
                existing.evidence_references = finding.evidence_references
                existing.confidence = finding.confidence
                existing.recommended_action = finding.recommended_action
                existing.is_active = True
                existing.resolved_at = None
                existing.detected_at = finding.detected_at
                persisted_results.append(existing)
                updated_count += 1

        # Deactivate stale findings for the executed rules that are no longer valid
        resolved_count = 0
        for det_id, row in existing_by_det_id.items():
            if row.is_active and det_id not in current_det_ids:
                row.is_active = False
                row.resolved_at = now
                resolved_count += 1

        scan_run.new_findings_count = new_count
        scan_run.updated_findings_count = updated_count
        self.db.commit()
        self.db.refresh(scan_run)

        logger.info(
            "Intelligence scan %s completed (as_of=%s, total=%d, new=%d, updated=%d, resolved=%d).",
            scan_run.scan_reference,
            self.as_of_date.isoformat(),
            len(persisted_results),
            new_count,
            updated_count,
            resolved_count,
        )
        return scan_run, persisted_results
