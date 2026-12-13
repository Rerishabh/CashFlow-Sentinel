from pathlib import Path

from sqlalchemy import text

from app.database.init_db import init_db
from app.database.session import check_database_connection, create_db_engine


def test_database_initialization(tmp_path: Path) -> None:
    """Database initialization should create the SQLite DB and pass connectivity check."""
    db_file = tmp_path / "test_cashflow_sentinel.db"
    test_engine = create_db_engine(f"sqlite:///{db_file}")

    init_db(target_engine=test_engine)

    assert db_file.exists()
    assert check_database_connection(target_engine=test_engine) is True

    with test_engine.connect() as connection:
        result = connection.execute(text("SELECT 1")).scalar_one()
        assert result == 1

    test_engine.dispose()
