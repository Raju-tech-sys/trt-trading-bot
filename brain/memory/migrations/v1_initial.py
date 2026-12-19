"""Initial schema migration for T.R Technology AI Brain SQLite memory."""
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from brain.memory.models import Base, SchemaMigration


MIGRATION_VERSION = "0001_initial_14_tables"


def apply_initial_migration(engine: Engine) -> None:
    """Create all 14 core Brain tables and record migration idempotently."""
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        existing = session.get(SchemaMigration, MIGRATION_VERSION)
        if existing is None:
            session.add(
                SchemaMigration(
                    version=MIGRATION_VERSION,
                    description="Initial 14-table AI Brain persistent memory schema",
                )
            )
            session.commit()
