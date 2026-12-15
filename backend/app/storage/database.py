"""Database engine, session factory, and FastAPI dependency helpers."""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.app.core.config import Settings


class Base(DeclarativeBase):
    """Declarative base for TutorGPT ORM models."""


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def build_db_engine(settings: Settings) -> Engine:
    """Create a SQLAlchemy engine with bounded timeouts and SQLite FK enforcement."""
    connect_args: dict[str, object]
    if settings.database_url.startswith("sqlite://"):
        connect_args = {
            "timeout": settings.db_connect_timeout_seconds,
            "check_same_thread": False,
        }
    else:
        connect_args = {"connect_timeout": settings.db_connect_timeout_seconds}

    engine = create_engine(
        settings.database_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a configured SQLAlchemy sessionmaker."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    """Yield a transactional SQLAlchemy Session scoped to the current request."""
    session_factory: sessionmaker[Session] = request.app.state.db_session_factory
    db = session_factory()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
