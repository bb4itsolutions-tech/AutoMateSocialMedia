from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine

from app.config import settings


def _prepare_sqlite_path(database_url: str) -> None:
    """Ensure the parent directory for a file-based SQLite database exists."""
    if not database_url.startswith("sqlite:///"):
        return
    raw_path = database_url.removeprefix("sqlite:///")
    if not raw_path or raw_path == ":memory:":
        return
    Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


def _create_db_engine(database_url: str) -> Any:
    _prepare_sqlite_path(database_url)
    is_sqlite = database_url.startswith("sqlite")
    connect_args = {"check_same_thread": False} if is_sqlite else {}
    db_engine = create_engine(database_url, echo=False, connect_args=connect_args)

    if is_sqlite:
        @event.listens_for(db_engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            if ":memory:" not in database_url:
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    return db_engine


engine = _create_db_engine(settings.DATABASE_URL)


def create_db_and_tables() -> None:
    """Create all SQLModel database tables."""
    # Import models so SQLModel.metadata registers all table definitions.
    import app.models  # noqa: F401

    _prepare_sqlite_path(settings.DATABASE_URL)
    SQLModel.metadata.create_all(engine)


def get_session() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a SQLModel database session."""
    with Session(engine) as session:
        yield session
