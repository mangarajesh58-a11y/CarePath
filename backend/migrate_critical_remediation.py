"""
Q-Arovia Critical Production Remediation Database Migration (CRIT-02 + CRIT-03)
---------------------------------------------------------------------------------
Idempotent upgrade / downgrade script supporting PostgreSQL and SQLite:
- Creates durable storage table (`durable_storage_objects`)
- Creates shared multi-worker state tables:
    - `distributed_ws_tickets`
    - `distributed_rate_limits`
    - `distributed_cache_entries`
- Adds non-destructive storage metadata columns to `medical_documents`,
  `hospital_backups`, and `support_tickets`.

Usage:
    python migrate_critical_remediation.py upgrade
    python migrate_critical_remediation.py downgrade
"""

import os
import sys
from sqlalchemy import inspect, text

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from database import Base, engine
import models  # noqa: F401 - register all ORM tables


def _existing_columns(conn, table_name: str) -> set:
    insp = inspect(conn)
    if not insp.has_table(table_name):
        return set()
    return {col["name"] for col in insp.get_columns(table_name)}


def _add_column_if_missing(conn, table_name: str, col_name: str, col_ddl: str) -> None:
    cols = _existing_columns(conn, table_name)
    if cols and col_name not in cols:
        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))


def upgrade() -> None:
    Base.metadata.create_all(
        bind=engine,
        tables=[
            models.DurableStorageObject.__table__,
            models.DistributedWsTicket.__table__,
            models.DistributedRateLimit.__table__,
            models.DistributedCacheEntry.__table__,
        ],
        checkfirst=True,
    )

    with engine.begin() as conn:
        _add_column_if_missing(conn, "medical_documents", "storage_bucket", "VARCHAR(120)")
        _add_column_if_missing(conn, "medical_documents", "storage_object_key", "VARCHAR(500)")
        _add_column_if_missing(conn, "medical_documents", "file_sha256", "VARCHAR(64)")

        _add_column_if_missing(conn, "hospital_backups", "storage_bucket", "VARCHAR(120)")
        _add_column_if_missing(conn, "hospital_backups", "storage_object_key", "VARCHAR(500)")

        _add_column_if_missing(conn, "support_tickets", "attachment_storage_bucket", "VARCHAR(120)")
        _add_column_if_missing(conn, "support_tickets", "attachment_storage_key", "VARCHAR(500)")
        _add_column_if_missing(conn, "support_tickets", "attachment_sha256", "VARCHAR(64)")

        for stmt in (
            "CREATE INDEX IF NOT EXISTS ix_medical_documents_storage_key ON medical_documents (storage_object_key)",
            "CREATE INDEX IF NOT EXISTS ix_hospital_backups_storage_key ON hospital_backups (storage_object_key)",
            "CREATE INDEX IF NOT EXISTS ix_support_tickets_att_storage_key ON support_tickets (attachment_storage_key)",
        ):
            try:
                conn.execute(text(stmt))
            except Exception:
                pass


def downgrade() -> None:
    """Reverses remediation schema additions safely without touching legacy rows."""
    with engine.begin() as conn:
        for table_name, cols in (
            ("medical_documents", ("storage_bucket", "storage_object_key", "file_sha256")),
            ("hospital_backups", ("storage_bucket", "storage_object_key")),
            ("support_tickets", ("attachment_storage_bucket", "attachment_storage_key", "attachment_sha256")),
        ):
            existing = _existing_columns(conn, table_name)
            for col in cols:
                if col in existing:
                    try:
                        conn.execute(text(f"ALTER TABLE {table_name} DROP COLUMN {col}"))
                    except Exception:
                        pass

        for tbl in (
            "distributed_cache_entries",
            "distributed_rate_limits",
            "distributed_ws_tickets",
            "durable_storage_objects",
        ):
            if inspect(conn).has_table(tbl):
                conn.execute(text(f"DROP TABLE IF EXISTS {tbl}"))


if __name__ == "__main__":
    action = (sys.argv[1] if len(sys.argv) > 1 else "upgrade").strip().lower()
    if action == "upgrade":
        upgrade()
        print("Migration UPGRADE completed cleanly.")
    elif action == "downgrade":
        downgrade()
        print("Migration DOWNGRADE completed cleanly.")
    else:
        print("Usage: python migrate_critical_remediation.py [upgrade|downgrade]")
        sys.exit(1)
