"""
Reversible database migration for Q-Arovia Offers & Discounts Management System.
Usage:
  python migrate_offers_system.py upgrade   (default)
  python migrate_offers_system.py downgrade
"""
import sys
import logging
from sqlalchemy import text
from database import engine, Base
import models  # noqa: F401 - ensure all Offer models are registered on Base.metadata

logging.basicConfig(level=logging.INFO)

TOKEN_OFFER_COLUMNS = [
    ("offer_id", "INTEGER NULL"),
    ("coupon_code", "VARCHAR(64) NULL"),
    ("original_consultation_fee", "NUMERIC(10, 2) NULL"),
    ("hospital_discount", "NUMERIC(10, 2) DEFAULT 0.00"),
    ("platform_discount", "NUMERIC(10, 2) DEFAULT 0.00"),
    ("bank_discount", "NUMERIC(10, 2) DEFAULT 0.00"),
    ("total_discount", "NUMERIC(10, 2) DEFAULT 0.00"),
    ("commission_basis", "VARCHAR(64) NULL"),
]

OFFER_TABLES = [
    "offer_notifications",
    "offer_approval_history",
    "discount_ledger",
    "offer_redemptions",
    "offer_usage_limits",
    "sponsorship_records",
    "offer_funding",
    "offers",
    "offer_campaigns",
]


def upgrade():
    logging.info("Running Offers & Discounts upgrade migration...")
    # Create all new tables safely (checkfirst=True)
    offer_table_objs = [
        Base.metadata.tables[name]
        for name in reversed(OFFER_TABLES)
        if name in Base.metadata.tables
    ]
    Base.metadata.create_all(bind=engine, tables=offer_table_objs, checkfirst=True)

    with engine.connect() as conn:
        for col_name, col_def in TOKEN_OFFER_COLUMNS:
            conn.execute(text(f"ALTER TABLE tokens ADD COLUMN IF NOT EXISTS {col_name} {col_def};"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tokens_offer_id ON tokens (offer_id);"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tokens_coupon_code ON tokens (coupon_code);"))
        conn.commit()
    logging.info("Offers & Discounts upgrade migration completed cleanly.")


def downgrade():
    logging.info("Running Offers & Discounts downgrade migration...")
    with engine.connect() as conn:
        conn.execute(text("DROP INDEX IF EXISTS idx_tokens_offer_id;"))
        conn.execute(text("DROP INDEX IF EXISTS idx_tokens_coupon_code;"))
        for col_name, _ in TOKEN_OFFER_COLUMNS:
            conn.execute(text(f"ALTER TABLE tokens DROP COLUMN IF EXISTS {col_name};"))
        for table_name in OFFER_TABLES:
            conn.execute(text(f"DROP TABLE IF EXISTS {table_name} CASCADE;"))
        conn.commit()
    logging.info("Offers & Discounts downgrade migration completed cleanly.")


if __name__ == "__main__":
    action = sys.argv[1].strip().lower() if len(sys.argv) > 1 else "upgrade"
    if action == "downgrade":
        downgrade()
    else:
        upgrade()
