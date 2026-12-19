"""Transactional database manager for T.R Technology AI Brain (Cloud PostgreSQL + SQLite)."""
from contextlib import contextmanager
import os
from typing import Generator, Optional
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from brain.memory.migrations.v1_initial import apply_initial_migration


def resolve_database_url(db_path: Optional[str] = None) -> tuple[str, str]:
    """
    Resolve database URL with priority:
    1. Explicitly passed postgresql:// URL
    2. BRAIN_DATABASE_URL or DATABASE_URL env var (Cloud PostgreSQL)
    3. Local SQLite fallback
    """
    raw_env = (os.environ.get("BRAIN_DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
    target = db_path if (db_path and "://" in db_path) else (raw_env or db_path or "database/tr_brain.db")

    if "://" in target:
        url = target
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        return url, "CLOUD_POSTGRES" if url.startswith("postgresql") else "EXTERNAL_DB"

    if target == ":memory:":
        return "sqlite:///:memory:", "MEMORY_SQLITE"

    parent = os.path.dirname(os.path.abspath(target))
    if parent:
        os.makedirs(parent, exist_ok=True)
    return f"sqlite:///{os.path.abspath(target)}", "LOCAL_SQLITE"


class DatabaseManager:
    """Manages SQLAlchemy engine (Cloud PostgreSQL or SQLite) and safe transactions."""

    def __init__(self, db_path: str = "database/tr_brain.db"):
        self.db_path = db_path
        self.url, self.storage_backend = resolve_database_url(db_path)

        is_sqlite = self.url.startswith("sqlite")
        engine_kwargs = {"future": True, "pool_pre_ping": True}
        if is_sqlite:
            engine_kwargs["connect_args"] = {"check_same_thread": False}

        self.engine: Engine = create_engine(self.url, **engine_kwargs)
        if is_sqlite:
            self._configure_sqlite()
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)

    def _configure_sqlite(self) -> None:
        @event.listens_for(self.engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            if self.url != "sqlite:///:memory:":
                cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.close()

    def init_db(self) -> None:
        apply_initial_migration(self.engine)

    @contextmanager
    def session_scope(self) -> Generator[Session, None, None]:
        session: Session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
