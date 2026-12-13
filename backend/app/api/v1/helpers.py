from typing import Any, TypeVar

from fastapi import status
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppError

ModelT = TypeVar("ModelT")


def paginate_query(
    db: Session,
    model: type[ModelT],
    stmt: Select[tuple[ModelT]],
    page: int,
    page_size: int,
) -> tuple[list[ModelT], int]:
    """Execute a paginated SQLAlchemy select and return (items, total_count)."""
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = int(db.scalar(count_stmt) or 0)
    offset = (page - 1) * page_size
    items = list(db.scalars(stmt.order_by(model.id.asc()).offset(offset).limit(page_size)).all())  # type: ignore[attr-defined]
    return items, total


def get_or_404(db: Session, model: type[ModelT], record_id: int, label: str) -> ModelT:
    """Fetch a record by primary key or raise a structured 404 AppError."""
    record: Any = db.get(model, record_id)
    if record is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"{label} with id {record_id} was not found.",
        )
    return record
