"""Restart-resistant PostgreSQL-backed global resource budget enforcement."""

from datetime import timedelta

from backend.app.core.errors import RateLimitError
from backend.app.core.security import ensure_utc
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings
from backend.app.storage.models import GlobalBudgetWindowRecord, utc_now


def consume_persistent_global_budget_in_tx(
    db: Session,
    *,
    budget_key: str,
    limit: int,
    window_seconds: int,
    cost: int = 1,
    error_message: str,
) -> int:
    """Atomically reserve persistent global quota inside an open transaction."""
    if cost <= 0:
        return limit

    now = utc_now()
    dialect_name = db.bind.dialect.name if db.bind is not None else ""
    if dialect_name == "postgresql":
        stmt = (
            pg_insert(GlobalBudgetWindowRecord)
            .values(
                budget_key=budget_key,
                window_started_at=now,
                window_seconds=window_seconds,
                used_count=0,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["budget_key"])
        )
        db.execute(stmt)
    else:
        existing = db.scalar(
            select(GlobalBudgetWindowRecord).where(
                GlobalBudgetWindowRecord.budget_key == budget_key
            )
        )
        if existing is None:
            db.add(
                GlobalBudgetWindowRecord(
                    budget_key=budget_key,
                    window_started_at=now,
                    window_seconds=window_seconds,
                    used_count=0,
                    updated_at=now,
                )
            )
            try:
                db.flush()
            except IntegrityError:
                db.rollback()

    row = db.scalar(
        select(GlobalBudgetWindowRecord)
        .where(GlobalBudgetWindowRecord.budget_key == budget_key)
        .with_for_update()
    )
    if row is None:
        row = GlobalBudgetWindowRecord(
            budget_key=budget_key,
            window_started_at=now,
            window_seconds=window_seconds,
            used_count=0,
            updated_at=now,
        )
        db.add(row)
        db.flush()

    window_end = ensure_utc(row.window_started_at) + timedelta(seconds=window_seconds)
    if now >= window_end or row.window_seconds != window_seconds:
        row.window_started_at = now
        row.window_seconds = window_seconds
        row.used_count = 0
        window_end = now + timedelta(seconds=window_seconds)

    if row.used_count + cost > limit:
        retry_after = max(1, int((window_end - now).total_seconds()) + 1)
        raise RateLimitError(
            f"{error_message} Retry after {retry_after}s or use Retrieval-Only Excerpts.",
            retry_after_seconds=retry_after,
        )

    row.used_count += cost
    row.updated_at = now
    return limit - row.used_count


def consume_persistent_global_budget(
    session_factory: sessionmaker[Session],
    *,
    budget_key: str,
    limit: int,
    window_seconds: int,
    cost: int = 1,
    error_message: str,
) -> int:
    """Open a short dedicated transaction to reserve persistent global quota."""
    with session_factory() as db:
        remaining = consume_persistent_global_budget_in_tx(
            db,
            budget_key=budget_key,
            limit=limit,
            window_seconds=window_seconds,
            cost=cost,
            error_message=error_message,
        )
        db.commit()
        return remaining


def consume_persistent_llm_budgets_in_tx(db: Session, settings: Settings) -> None:
    """Reserve one HTTP attempt across all enabled windows in one transaction."""
    windows = [
        (
            "global:outbound_llm",
            settings.llm_server_outbound_limit,
            settings.llm_rate_limit_window_seconds,
            "Shared AI request budget reached.",
        ),
        (
            "global:outbound_llm_daily",
            settings.llm_daily_outbound_limit,
            86400,
            "Shared daily AI request budget reached.",
        ),
        (
            "global:outbound_llm_minute",
            settings.llm_minute_outbound_limit,
            60,
            "Shared per-minute AI request budget reached.",
        ),
    ]
    for key, limit, seconds, message in windows:
        if limit is not None:
            consume_persistent_global_budget_in_tx(
                db,
                budget_key=key,
                limit=limit,
                window_seconds=seconds,
                error_message=message,
            )
