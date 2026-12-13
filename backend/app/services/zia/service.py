from uuid import uuid4

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.models.financial import Evidence
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation, Investigation
from app.models.user import User
from app.models.validation import CatalystValidationResult
from app.models.zia import ZiaInsight
from app.services.zia.providers import DeterministicGroundedProvider, ExternalLLMProvider
from app.services.zia.sanitizer import sanitize_untrusted_text
from app.services.zia.types import GroundedContext, ZiaProvider
from app.services.zia.validator import validate_provider_output


class ZiaIntelligenceService:
    """Orchestrates grounded Zia advisory explanations with strict claim validation."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _default_provider(self) -> ZiaProvider:
        settings = get_settings()
        if settings.zia_external_provider_enabled:
            return ExternalLLMProvider()
        return DeterministicGroundedProvider()

    def _build_investigation_context(self, invst: Investigation) -> GroundedContext:
        ev_refs = list(invst.evidence_references or [])
        db_evidences = (
            list(
                self.db.scalars(
                    select(Evidence).where(Evidence.evidence_reference.in_(ev_refs))
                ).all()
            )
            if ev_refs
            else []
        )
        has_verified_ev = any(ev.verified for ev in db_evidences)
        has_missing_ev = len(db_evidences) == 0 or not has_verified_ev

        allowed_ids: set[str] = {
            invst.investigation_id,
            *(invst.invoice_references or []),
            *(invst.payment_references or []),
            *(invst.dispute_references or []),
            *(invst.evidence_references or []),
            *(invst.detection_references or []),
        }
        if invst.case_reference:
            allowed_ids.add(invst.case_reference)
        if invst.customer_reference:
            allowed_ids.add(invst.customer_reference)

        notes = [sanitize_untrusted_text(ev.description) for ev in db_evidences]

        return GroundedContext(
            target_type="investigation",
            target_id=invst.investigation_id,
            investigation_id=invst.investigation_id,
            investigation_status=invst.investigation_status,
            priority=invst.priority,
            customer_reference=invst.customer_reference,
            case_reference=invst.case_reference,
            decision_id=None,
            recommended_action=None,
            decision_status=None,
            recommendation_version=None,
            snapshot_digest=None,
            estimated_amount_paise=None,
            currency="INR",
            approval_reference=None,
            approval_status=None,
            validation_id=None,
            validation_outcome=None,
            finance_authorized=False,
            has_verified_evidence=has_verified_ev,
            has_missing_evidence=has_missing_ev,
            missing_information="No verified Evidence records." if has_missing_ev else None,
            sanitized_notes=notes,
            allowed_ids=frozenset(allowed_ids),
            allowed_amounts_paise=frozenset(),
            invoice_references=list(invst.invoice_references or []),
            payment_references=list(invst.payment_references or []),
            dispute_references=list(invst.dispute_references or []),
            evidence_references=list(invst.evidence_references or []),
            detection_references=list(invst.detection_references or []),
        )

    def _build_decision_context(self, dec: DecisionRecommendation) -> GroundedContext:
        invst = self.db.get(Investigation, dec.investigation_pk)
        if invst is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"Investigation '{dec.investigation_id}' not found.",
            )

        approval = self.db.scalar(
            select(FinanceApproval)
            .where(
                FinanceApproval.decision_pk == dec.id,
                FinanceApproval.status == "active",
            )
            .order_by(FinanceApproval.id.desc())
        )
        validation = self.db.scalar(
            select(CatalystValidationResult)
            .where(
                CatalystValidationResult.decision_pk == dec.id,
                CatalystValidationResult.is_current.is_(True),
            )
            .order_by(CatalystValidationResult.id.desc())
        )

        ev_refs = list(invst.evidence_references or [])
        db_evidences = (
            list(
                self.db.scalars(
                    select(Evidence).where(Evidence.evidence_reference.in_(ev_refs))
                ).all()
            )
            if ev_refs
            else []
        )
        has_verified_ev = any(ev.verified for ev in db_evidences)
        has_missing_ev = len(db_evidences) == 0 or not has_verified_ev

        allowed_ids: set[str] = {
            invst.investigation_id,
            dec.decision_id,
            *(invst.invoice_references or []),
            *(invst.payment_references or []),
            *(invst.dispute_references or []),
            *(dec.supporting_detection_ids or []),
            *(dec.supporting_evidence or []),
        }
        if invst.case_reference:
            allowed_ids.add(invst.case_reference)
        if invst.customer_reference:
            allowed_ids.add(invst.customer_reference)
        if approval is not None:
            allowed_ids.add(approval.approval_reference)
        if validation is not None:
            allowed_ids.add(validation.validation_id)

        allowed_amounts: set[int] = set()
        if dec.estimated_amount_paise is not None:
            allowed_amounts.add(dec.estimated_amount_paise)

        missing_info = sanitize_untrusted_text(
            str(dec.explanation.get("missing_information", ""))
        )
        notes = [sanitize_untrusted_text(ev.description) for ev in db_evidences]

        return GroundedContext(
            target_type="decision_recommendation",
            target_id=dec.decision_id,
            investigation_id=invst.investigation_id,
            investigation_status=invst.investigation_status,
            priority=invst.priority,
            customer_reference=invst.customer_reference,
            case_reference=invst.case_reference,
            decision_id=dec.decision_id,
            recommended_action=dec.recommended_action,
            decision_status=dec.decision_status,
            recommendation_version=dec.recommendation_version,
            snapshot_digest=dec.snapshot_digest,
            estimated_amount_paise=dec.estimated_amount_paise,
            currency=dec.currency,
            approval_reference=approval.approval_reference if approval else None,
            approval_status=approval.status if approval else None,
            validation_id=validation.validation_id if validation else None,
            validation_outcome=validation.validation_outcome if validation else None,
            finance_authorized=bool(validation.finance_authorized) if validation else False,
            has_verified_evidence=has_verified_ev,
            has_missing_evidence=has_missing_ev,
            missing_information=missing_info or None,
            sanitized_notes=notes,
            allowed_ids=frozenset(allowed_ids),
            allowed_amounts_paise=frozenset(allowed_amounts),
            invoice_references=list(invst.invoice_references or []),
            payment_references=list(invst.payment_references or []),
            dispute_references=list(invst.dispute_references or []),
            evidence_references=list(dec.supporting_evidence or []),
            detection_references=list(dec.supporting_detection_ids or []),
        )

    def _persist_insight(
        self,
        *,
        context: GroundedContext,
        provider_name: str,
        actor: User,
        provider: ZiaProvider,
    ) -> ZiaInsight:
        raw_output = provider.generate(context)
        validated = validate_provider_output(raw_output, context)

        # Mark prior current insights for this target as historical (preserve history)
        prior_rows = list(
            self.db.scalars(
                select(ZiaInsight).where(
                    ZiaInsight.target_type == context.target_type,
                    ZiaInsight.target_id == context.target_id,
                    ZiaInsight.is_current.is_(True),
                )
            ).all()
        )
        for row in prior_rows:
            row.is_current = False

        insight = ZiaInsight(
            insight_id=f"ZIA-{uuid4().hex[:10].upper()}",
            target_type=context.target_type,
            target_id=context.target_id,
            investigation_id=context.investigation_id,
            decision_id=context.decision_id,
            recommendation_version=context.recommendation_version,
            snapshot_digest=context.snapshot_digest,
            validation_id=context.validation_id,
            validation_outcome=context.validation_outcome,
            provider_name=provider_name,
            narrative=validated.narrative,
            validated_claims=[
                {
                    "statement": c.statement,
                    "verified": c.verified,
                    "referenced_ids": c.referenced_ids,
                    "referenced_amounts_paise": c.referenced_amounts_paise,
                }
                for c in validated.validated_claims
            ],
            rejected_claims_count=validated.rejected_claims_count,
            referenced_ids=validated.referenced_ids,
            referenced_amounts_paise=validated.referenced_amounts_paise,
            grounding_status=validated.grounding_status,
            is_current=True,
        )
        self.db.add(insight)

        self.db.add(
            AuditEvent(
                event_id=f"AUD-{uuid4().hex[:10].upper()}",
                actor_user_id=actor.id,
                actor_role=actor.role,
                actor_email=actor.email,
                event_type="zia.insight_generated",
                entity_type=context.target_type,
                entity_id=context.target_id,
                outcome="recorded",
                details_json={
                    "insight_id": insight.insight_id,
                    "provider_name": provider_name,
                    "grounding_status": validated.grounding_status,
                    "rejected_claims_count": validated.rejected_claims_count,
                },
                summary=(
                    f"Generated grounded Zia insight {insight.insight_id} for "
                    f"{context.target_type} {context.target_id} ({validated.grounding_status})."
                ),
            )
        )
        self.db.commit()
        self.db.refresh(insight)
        return insight

    def explain_investigation(
        self,
        investigation_id: str,
        *,
        actor: User,
        provider: ZiaProvider | None = None,
    ) -> ZiaInsight:
        invst = self.db.scalar(
            select(Investigation).where(Investigation.investigation_id == investigation_id)
        )
        if invst is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"Investigation '{investigation_id}' was not found.",
            )
        active_provider = provider or self._default_provider()
        context = self._build_investigation_context(invst)
        return self._persist_insight(
            context=context,
            provider_name=getattr(active_provider, "name", "custom_provider"),
            actor=actor,
            provider=active_provider,
        )

    def explain_decision(
        self,
        decision_id: str,
        *,
        actor: User,
        provider: ZiaProvider | None = None,
    ) -> ZiaInsight:
        dec = self.db.scalar(
            select(DecisionRecommendation).where(
                DecisionRecommendation.decision_id == decision_id
            )
        )
        if dec is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"DecisionRecommendation '{decision_id}' was not found.",
            )
        active_provider = provider or self._default_provider()
        context = self._build_decision_context(dec)
        return self._persist_insight(
            context=context,
            provider_name=getattr(active_provider, "name", "custom_provider"),
            actor=actor,
            provider=active_provider,
        )

    def is_insight_stale(self, insight: ZiaInsight) -> bool:
        """Return True if underlying recommendation or Catalyst validation changed."""
        if insight.decision_id:
            dec = self.db.scalar(
                select(DecisionRecommendation).where(
                    DecisionRecommendation.decision_id == insight.decision_id
                )
            )
            if dec is None:
                return True
            if (
                insight.recommendation_version != dec.recommendation_version
                or insight.snapshot_digest != dec.snapshot_digest
            ):
                return True
            current_val = self.db.scalar(
                select(CatalystValidationResult)
                .where(
                    CatalystValidationResult.decision_pk == dec.id,
                    CatalystValidationResult.is_current.is_(True),
                )
                .order_by(CatalystValidationResult.id.desc())
            )
            live_val_id = current_val.validation_id if current_val else None
            live_val_outcome = current_val.validation_outcome if current_val else None
            if (
                insight.validation_id != live_val_id
                or insight.validation_outcome != live_val_outcome
            ):
                return True
        return False
