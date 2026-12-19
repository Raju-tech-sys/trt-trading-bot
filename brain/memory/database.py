"""Transactional SQLite database manager for T.R Technology AI Brain."""
from contextlib import contextmanager
import os
from typing import Generator
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from brain.memory.migrations.v1_initial import apply_initial_migration


class DatabaseManager:
    """Manages SQLAlchemy engine, WAL mode, foreign keys, and safe transactions."""

    def __init__(self, db_path: str = "database/tr_brain.db"):
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            url = f"sqlite:///{os.path.abspath(db_path)}"
        else:
            url = "sqlite:///:memory:"

        self.db_path = db_path
        self.engine: Engine = create_engine(
            url,
            future=True,
            connect_args={"check_same_thread": False},
        )
        self._configure_sqlite()
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)

    def _configure_sqlite(self) -> None:
        @event.listens_for(self.engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            if self.db_path != ":memory:":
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
