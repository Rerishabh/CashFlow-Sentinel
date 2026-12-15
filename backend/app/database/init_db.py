from sqlalchemy import inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.core.logging import get_logger
from app.database.session import engine as default_engine
from app.models.base import Base
from app.models.investigation import DecisionRecommendation
from app.services.governance.snapshot import compute_snapshot_digest

logger = get_logger(__name__)


def _ensure_detection_result_lifecycle_columns(db_engine: Engine) -> None:
    """Ensure existing detection_results tables have is_active, its index, and resolved_at."""
    inspector = inspect(db_engine)
    if not inspector.has_table("detection_results"):
        return

    existing_cols = {col["name"] for col in inspector.get_columns("detection_results")}
    with db_engine.begin() as connection:
        if "is_active" not in existing_cols:
            connection.execute(
                text(
                    "ALTER TABLE detection_results "
                    "ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1"
                )
            )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_detection_results_is_active "
                "ON detection_results (is_active)"
            )
        )
        if "resolved_at" not in existing_cols:
            connection.execute(
                text(
                    "ALTER TABLE detection_results "
                    "ADD COLUMN resolved_at DATETIME"
                )
            )


def _ensure_decision_versioning_and_backfill(db_engine: Engine) -> None:
    """Ensure existing databases have recommendation_version, snapshot_digest, and backfilled digests."""
    inspector = inspect(db_engine)
    if not inspector.has_table("decision_recommendations"):
        return

    existing_cols = {col["name"] for col in inspector.get_columns("decision_recommendations")}
    with db_engine.begin() as connection:
        if "recommendation_version" not in existing_cols:
            connection.execute(
                text(
                    "ALTER TABLE decision_recommendations "
                    "ADD COLUMN recommendation_version INTEGER NOT NULL DEFAULT 1"
                )
            )
        if "snapshot_digest" not in existing_cols:
            connection.execute(
                text(
                    "ALTER TABLE decision_recommendations "
                    "ADD COLUMN snapshot_digest VARCHAR(64) NOT NULL DEFAULT ''"
                )
            )
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_decision_recommendations_snapshot_digest "
                    "ON decision_recommendations (snapshot_digest)"
                )
            )

    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db_engine)
    with session_factory() as db:
        rows = list(
            db.scalars(
                select(DecisionRecommendation).where(
                    (DecisionRecommendation.snapshot_digest == "")
                    | (DecisionRecommendation.snapshot_digest.is_(None))
                )
            ).all()
        )
        for row in rows:
            if not row.recommendation_version or row.recommendation_version < 1:
                row.recommendation_version = 1
            row.snapshot_digest = compute_snapshot_digest(
                decision_id=row.decision_id,
                recommendation_version=row.recommendation_version,
                recommended_action=row.recommended_action,
                estimated_amount_paise=row.estimated_amount_paise,
                currency=row.currency,
                supporting_detection_ids=list(row.supporting_detection_ids or []),
                supporting_evidence=list(row.supporting_evidence or []),
            )
        if rows:
            db.commit()


def init_db(target_engine: Engine | None = None) -> None:
    """Initialize database schema, compatibility columns, triggers, and verify connectivity."""
    db_engine = target_engine or default_engine
    Base.metadata.create_all(bind=db_engine)
    _ensure_detection_result_lifecycle_columns(db_engine)
    _ensure_decision_versioning_and_backfill(db_engine)

    with db_engine.begin() as connection:
        connection.execute(text("SELECT 1"))
        if db_engine.dialect.name == "sqlite":
            connection.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_finance_approvals_active_decision
                    ON finance_approvals (decision_pk)
                    WHERE status = 'active';
                    """
                )
            )
            connection.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_execution_intents_active_decision_idempotency
                    ON execution_intents (decision_id, idempotency_key)
                    WHERE status IN ('BLOCKED', 'READY_FOR_EXECUTION');
                    """
                )
            )
            connection.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_execution_attempts_unresolved_idempotency
                    ON execution_attempts (idempotency_key)
                    WHERE status IN ('PENDING', 'IN_PROGRESS', 'UNCERTAIN');
                    """
                )
            )
            connection.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_update
                    BEFORE UPDATE ON audit_events
                    BEGIN
                        SELECT RAISE(ABORT, 'AuditEvent records are immutable and cannot be updated.');
                    END;
                    """
                )
            )
            connection.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_audit_events_no_delete
                    BEFORE DELETE ON audit_events
                    BEGIN
                        SELECT RAISE(ABORT, 'AuditEvent records are immutable and cannot be deleted.');
                    END;
                    """
                )
            )
    logger.info("Database initialized successfully.")
