from uuid import uuid4

from fastapi import status
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.core.rbac import (
    PERM_APPROVE_DECISIONS,
    PERM_REJECT_DECISIONS,
    has_permission,
)
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.services.governance.snapshot import compute_snapshot_digest


class ApprovalService:
    """Transactional Finance approval/rejection state machine with immutable audit trail."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _record_audit(
        self,
        *,
        actor: User | None,
        event_type: str,
        entity_type: str,
        entity_id: str,
        outcome: str,
        summary: str,
        details: dict[str, object] | None = None,
    ) -> AuditEvent:
        evt = AuditEvent(
            event_id=f"AUD-{uuid4().hex[:10].upper()}",
            actor_user_id=actor.id if actor else None,
            actor_role=actor.role if actor else "SYSTEM",
            actor_email=actor.email if actor else None,
            event_type=event_type,
            entity_type=entity_type,
            entity_id=entity_id,
            outcome=outcome,
            details_json=details or {},
            summary=summary,
        )
        self.db.add(evt)
        return evt

    def _assert_finance_approver(
        self,
        *,
        reviewer: User,
        required_permission: str,
        decision_id: str,
    ) -> None:
        # Always verify against current DB user state
        db_user = self.db.scalar(select(User).where(User.id == reviewer.id))
        if db_user is None or not db_user.is_active:
            self._record_audit(
                actor=db_user or reviewer,
                event_type="decision.unauthorized_attempt",
                entity_type="decision_recommendation",
                entity_id=decision_id,
                outcome="denied",
                summary="Inactive or missing user attempted decision authorization.",
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                code="inactive_user",
                message="User account is inactive or does not exist.",
            )

        if db_user.role != "FINANCE_APPROVER" or not has_permission(
            db_user.role, required_permission
        ):
            self._record_audit(
                actor=db_user,
                event_type="decision.unauthorized_attempt",
                entity_type="decision_recommendation",
                entity_id=decision_id,
                outcome="denied",
                summary=f"Role '{db_user.role}' denied '{required_permission}' on {decision_id}.",
                details={"required_permission": required_permission},
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="forbidden",
                message=f"Role '{db_user.role}' is not authorized to perform '{required_permission}'.",
            )

    def _get_decision_or_404(self, decision_id: str) -> DecisionRecommendation:
        decision = self.db.scalar(
            select(DecisionRecommendation).where(
                DecisionRecommendation.decision_id == decision_id
            )
        )
        if decision is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"DecisionRecommendation '{decision_id}' was not found.",
            )
        return decision

    def _acquire_decision_lock(self, decision_id: str) -> DecisionRecommendation:
        """Acquire a database write lock before reading/mutating approval state."""
        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            if self.db.in_transaction():
                self.db.commit()
            self.db.execute(text("BEGIN IMMEDIATE"))
            return self._get_decision_or_404(decision_id)

        decision = self.db.scalar(
            select(DecisionRecommendation)
            .where(DecisionRecommendation.decision_id == decision_id)
            .with_for_update()
        )
        if decision is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"DecisionRecommendation '{decision_id}' was not found.",
            )
        return decision

    def approve_decision(
        self,
        *,
        decision_id: str,
        reviewer: User,
        reason: str | None = None,
        expected_version: int | None = None,
        expected_snapshot_digest: str | None = None,
    ) -> FinanceApproval:
        self._assert_finance_approver(
            reviewer=reviewer,
            required_permission=PERM_APPROVE_DECISIONS,
            decision_id=decision_id,
        )
        decision = self._acquire_decision_lock(decision_id)

        if expected_version is not None and decision.recommendation_version != expected_version:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="stale_recommendation_version",
                message=(
                    f"Stale recommendation version: expected v{expected_version}, "
                    f"current is v{decision.recommendation_version}."
                ),
            )

        if (
            expected_snapshot_digest is not None
            and decision.snapshot_digest != expected_snapshot_digest
        ):
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="snapshot_digest_mismatch",
                message="Recommendation snapshot digest has changed; refresh before approving.",
            )

        if decision.decision_status == "superseded":
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="decision_superseded",
                message="Cannot approve a superseded recommendation.",
            )

        existing_active = self.db.scalar(
            select(FinanceApproval).where(
                FinanceApproval.decision_pk == decision.id,
                FinanceApproval.status == "active",
            )
        )
        if existing_active is not None:
            self._record_audit(
                actor=reviewer,
                event_type="decision.duplicate_approval_blocked",
                entity_type="decision_recommendation",
                entity_id=decision.decision_id,
                outcome="denied",
                summary=f"Blocked duplicate active approval on {decision.decision_id}.",
                details={"existing_approval": existing_active.approval_reference},
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="duplicate_approval_blocked",
                message=(
                    f"Decision '{decision.decision_id}' already has an active "
                    f"{existing_active.outcome} record ({existing_active.approval_reference})."
                ),
            )

        expected_digest = compute_snapshot_digest(
            decision_id=decision.decision_id,
            recommendation_version=decision.recommendation_version,
            recommended_action=decision.recommended_action,
            estimated_amount_paise=decision.estimated_amount_paise,
            currency=decision.currency,
            supporting_detection_ids=list(decision.supporting_detection_ids),
            supporting_evidence=list(decision.supporting_evidence),
        )
        if decision.snapshot_digest != expected_digest:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="snapshot_digest_mismatch",
                message="Decision snapshot digest does not match current recommendation fields.",
            )

        approval = FinanceApproval(
            approval_reference=f"APR-{uuid4().hex[:10].upper()}",
            decision_pk=decision.id,
            investigation_pk=decision.investigation_pk,
            decision_id=decision.decision_id,
            investigation_id=decision.investigation_id,
            reviewer_user_id=reviewer.id,
            reviewer_role=reviewer.role,
            outcome="approved",
            reason=reason.strip() if reason else None,
            approved_amount_paise=decision.estimated_amount_paise,
            currency=decision.currency,
            recommendation_version=decision.recommendation_version,
            snapshot_digest=decision.snapshot_digest,
            status="active",
        )
        self.db.add(approval)
        decision.decision_status = "approved"

        self._record_audit(
            actor=reviewer,
            event_type="decision.approved",
            entity_type="decision_recommendation",
            entity_id=decision.decision_id,
            outcome="allowed",
            summary=(
                f"Approved {decision.decision_id} (v{decision.recommendation_version}) "
                f"via {approval.approval_reference}."
            ),
            details={
                "approval_reference": approval.approval_reference,
                "recommendation_version": decision.recommendation_version,
                "snapshot_digest": decision.snapshot_digest,
                "approved_amount_paise": decision.estimated_amount_paise,
            },
        )
        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="duplicate_approval_blocked",
                message=f"Decision '{decision.decision_id}' already has an active approval.",
            ) from exc
        self.db.refresh(approval)
        return approval

    def reject_decision(
        self,
        *,
        decision_id: str,
        reviewer: User,
        reason: str,
        expected_version: int | None = None,
        expected_snapshot_digest: str | None = None,
    ) -> FinanceApproval:
        self._assert_finance_approver(
            reviewer=reviewer,
            required_permission=PERM_REJECT_DECISIONS,
            decision_id=decision_id,
        )
        cleaned_reason = reason.strip() if reason else ""
        if not cleaned_reason:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="rejection_reason_required",
                message="A non-empty reason is required when rejecting a decision.",
            )

        decision = self._acquire_decision_lock(decision_id)
        if expected_version is not None and decision.recommendation_version != expected_version:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="stale_recommendation_version",
                message=(
                    f"Stale recommendation version: expected v{expected_version}, "
                    f"current is v{decision.recommendation_version}."
                ),
            )
        if (
            expected_snapshot_digest is not None
            and decision.snapshot_digest != expected_snapshot_digest
        ):
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="snapshot_digest_mismatch",
                message="Recommendation snapshot digest has changed; refresh before rejecting.",
            )
        if decision.decision_status == "superseded":
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="decision_superseded",
                message="Cannot reject a superseded recommendation.",
            )

        existing_active = self.db.scalar(
            select(FinanceApproval).where(
                FinanceApproval.decision_pk == decision.id,
                FinanceApproval.status == "active",
            )
        )
        if existing_active is not None:
            self._record_audit(
                actor=reviewer,
                event_type="decision.duplicate_approval_blocked",
                entity_type="decision_recommendation",
                entity_id=decision.decision_id,
                outcome="denied",
                summary=f"Blocked duplicate active review on {decision.decision_id}.",
                details={"existing_approval": existing_active.approval_reference},
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="duplicate_approval_blocked",
                message=(
                    f"Decision '{decision.decision_id}' already has an active "
                    f"{existing_active.outcome} record ({existing_active.approval_reference})."
                ),
            )

        rejection = FinanceApproval(
            approval_reference=f"APR-{uuid4().hex[:10].upper()}",
            decision_pk=decision.id,
            investigation_pk=decision.investigation_pk,
            decision_id=decision.decision_id,
            investigation_id=decision.investigation_id,
            reviewer_user_id=reviewer.id,
            reviewer_role=reviewer.role,
            outcome="rejected",
            reason=cleaned_reason,
            approved_amount_paise=decision.estimated_amount_paise,
            currency=decision.currency,
            recommendation_version=decision.recommendation_version,
            snapshot_digest=decision.snapshot_digest,
            status="active",
        )
        self.db.add(rejection)
        decision.decision_status = "rejected"

        self._record_audit(
            actor=reviewer,
            event_type="decision.rejected",
            entity_type="decision_recommendation",
            entity_id=decision.decision_id,
            outcome="allowed",
            summary=(
                f"Rejected {decision.decision_id} (v{decision.recommendation_version}) "
                f"via {rejection.approval_reference}."
            ),
            details={
                "approval_reference": rejection.approval_reference,
                "recommendation_version": decision.recommendation_version,
                "snapshot_digest": decision.snapshot_digest,
                "reason": cleaned_reason,
            },
        )
        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="duplicate_approval_blocked",
                message=f"Decision '{decision.decision_id}' already has an active review.",
            ) from exc
        self.db.refresh(rejection)
        return rejection

    def verify_approval_validity(self, approval_reference: str) -> tuple[bool, list[str]]:
        """Independently verify an approval record without trusting status == 'active' alone."""
        approval = self.db.scalar(
            select(FinanceApproval).where(
                FinanceApproval.approval_reference == approval_reference
            )
        )
        if approval is None:
            return False, [f"Approval '{approval_reference}' not found."]

        reasons: list[str] = []
        if approval.status != "active":
            reasons.append(f"Approval status is '{approval.status}', expected 'active'.")
        if approval.outcome != "approved":
            reasons.append(f"Approval outcome is '{approval.outcome}', expected 'approved'.")

        decision = self.db.get(DecisionRecommendation, approval.decision_pk)
        if decision is None:
            reasons.append("Linked DecisionRecommendation does not exist.")
        else:
            if decision.decision_status != "approved":
                reasons.append(
                    f"Decision status is '{decision.decision_status}', expected 'approved'."
                )
            if approval.recommendation_version != decision.recommendation_version:
                reasons.append(
                    f"Version mismatch: approval v{approval.recommendation_version} != "
                    f"decision v{decision.recommendation_version}."
                )
            live_digest = compute_snapshot_digest(
                decision_id=decision.decision_id,
                recommendation_version=decision.recommendation_version,
                recommended_action=decision.recommended_action,
                estimated_amount_paise=decision.estimated_amount_paise,
                currency=decision.currency,
                supporting_detection_ids=list(decision.supporting_detection_ids),
                supporting_evidence=list(decision.supporting_evidence),
            )
            if approval.snapshot_digest != decision.snapshot_digest:
                reasons.append("Approval snapshot_digest does not match decision.snapshot_digest.")
            if approval.snapshot_digest != live_digest:
                reasons.append("Approval snapshot_digest does not match recomputed live digest.")

        reviewer = self.db.get(User, approval.reviewer_user_id)
        if reviewer is None or not reviewer.is_active:
            reasons.append("Reviewer account is missing or inactive.")
        elif reviewer.role != "FINANCE_APPROVER":
            reasons.append(f"Reviewer role is '{reviewer.role}', expected 'FINANCE_APPROVER'.")

        return len(reasons) == 0, reasons
