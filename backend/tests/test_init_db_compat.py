from collections.abc import Generator
from datetime import date, datetime, timezone
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.seed_demo import seed_demo_data
from app.database.session import create_db_engine, get_db
from app.main import create_app
from app.models.intelligence import DetectionResult
from app.models.user import User


def test_init_db_adds_detection_result_lifecycle_columns_idempotently(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_compat.db"

    # Create legacy scan_runs and detection_results tables without is_active / resolved_at
    raw = sqlite3.connect(db_path)
    raw.execute(
        """
        CREATE TABLE scan_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_reference VARCHAR(64) NOT NULL UNIQUE,
            rules_executed JSON NOT NULL,
            as_of_date DATE NOT NULL,
            total_findings INTEGER NOT NULL DEFAULT 0,
            new_findings_count INTEGER NOT NULL DEFAULT 0,
            updated_findings_count INTEGER NOT NULL DEFAULT 0,
            status VARCHAR(32) NOT NULL DEFAULT 'completed',
            executed_at DATETIME NOT NULL
        )
        """
    )
    raw.execute(
        """
        CREATE TABLE detection_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            detection_id VARCHAR(128) NOT NULL UNIQUE,
            scan_run_id INTEGER NOT NULL REFERENCES scan_runs(id),
            rule_code VARCHAR(64) NOT NULL,
            case_reference VARCHAR(64),
            invoice_reference VARCHAR(64),
            severity VARCHAR(32) NOT NULL,
            title VARCHAR(255) NOT NULL,
            description TEXT NOT NULL,
            detected_amount_paise INTEGER NOT NULL,
            currency VARCHAR(3) NOT NULL DEFAULT 'INR',
            evidence_references JSON NOT NULL,
            confidence VARCHAR(64) NOT NULL,
            recommended_action TEXT NOT NULL,
            detected_at DATETIME NOT NULL
        )
        """
    )
    now_str = datetime(2026, 2, 1, tzinfo=timezone.utc).isoformat()
    raw.execute(
        """
        INSERT INTO scan_runs (scan_reference, rules_executed, as_of_date, total_findings, status, executed_at)
        VALUES ('SCAN-LEGACY-001', '["RULE_5_OVERDUE_INVOICE"]', '2026-02-01', 1, 'completed', ?)
        """,
        (now_str,),
    )
    raw.execute(
        """
        INSERT INTO detection_results (
            detection_id, scan_run_id, rule_code, case_reference, invoice_reference,
            severity, title, description, detected_amount_paise, currency,
            evidence_references, confidence, recommended_action, detected_at
        )
        VALUES (
            'DET-LEGACY-001', 1, 'RULE_5_OVERDUE_INVOICE', 'CASE-LEGACY-001', 'INV-LEGACY-001',
            'medium', 'Legacy finding', 'Pre-existing detection row', 50000, 'INR',
            '["EV-LEGACY-1"]', '0.90', 'overdue_follow_up', ?
        )
        """,
        (now_str,),
    )
    raw.commit()
    raw.close()

    engine = create_db_engine(f"sqlite:///{db_path}")
    try:
        # Run init_db twice to verify idempotency
        init_db(target_engine=engine)
        init_db(target_engine=engine)

        inspector = inspect(engine)
        cols = {c["name"] for c in inspector.get_columns("detection_results")}
        assert "is_active" in cols
        assert "resolved_at" in cols

        indexes = {idx["name"] for idx in inspector.get_indexes("detection_results")}
        assert "ix_detection_results_is_active" in indexes

        factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        with factory() as db:
            legacy = db.scalar(
                select(DetectionResult).where(DetectionResult.detection_id == "DET-LEGACY-001")
            )
            assert legacy is not None
            assert legacy.is_active is True
            assert legacy.resolved_at is None

            seed_demo_data(db)
            db.add(
                User(
                    user_id="USR-COMPAT-ADM",
                    full_name="Compat Ops Admin",
                    email="compat.admin@apex.example.in",
                    password_hash=hash_password("CompatPass123!"),
                    role="OPS_ADMIN",
                    is_active=True,
                )
            )
            db.commit()

        app = create_app()

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db

        with TestClient(app) as client:
            login_resp = client.post(
                "/api/v1/auth/login",
                json={"email": "compat.admin@apex.example.in", "password": "CompatPass123!"},
            )
            assert login_resp.status_code == 200
            headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

            res_list = client.get("/api/v1/intelligence/results", headers=headers)
            assert res_list.status_code == 200
            assert any(
                item["detection_id"] == "DET-LEGACY-001" for item in res_list.json()["items"]
            )

            res_scan = client.post(
                "/api/v1/intelligence/scan",
                json={"as_of_date": date(2026, 2, 20).isoformat()},
                headers=headers,
            )
            assert res_scan.status_code == 200

            res_inv = client.post("/api/v1/investigations/run", headers=headers)
            assert res_inv.status_code == 200
        app.dependency_overrides.clear()
    finally:
        engine.dispose()
