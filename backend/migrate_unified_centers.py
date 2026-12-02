"""
Reversible Database Migration for Q-Arovia Unified Hospital & Admin Control Centers.
Adds: HospitalBranch, HospitalStaff, HospitalSetting, HospitalAnnouncement,
ApiActivityLog, AdminSystemPreference, Admin RBAC columns, Patient status column,
and shared SupportTicket columns.
"""

import os
import sys
from sqlalchemy import text

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from database import engine, Base
from models import (
    HospitalBranch,
    HospitalStaff,
    HospitalSetting,
    HospitalAnnouncement,
    ApiActivityLog,
    AdminSystemPreference,
)

UNIFIED_TABLES = [
    HospitalBranch.__table__,
    HospitalStaff.__table__,
    HospitalSetting.__table__,
    HospitalAnnouncement.__table__,
    ApiActivityLog.__table__,
    AdminSystemPreference.__table__,
]


def upgrade():
    with engine.begin() as conn:
        stmts = [
            "ALTER TABLE patients ADD COLUMN IF NOT EXISTS account_status VARCHAR(30) NOT NULL DEFAULT 'ACTIVE'",
            "CREATE INDEX IF NOT EXISTS ix_patients_account_status ON patients (account_status)",
            "ALTER TABLE admins ADD COLUMN IF NOT EXISTS role VARCHAR(40) NOT NULL DEFAULT 'superadmin'",
            "ALTER TABLE admins ADD COLUMN IF NOT EXISTS permissions_json TEXT NULL",
            "ALTER TABLE admins ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
            "ALTER TABLE admins ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMP NULL",
            "DO $$ BEGIN IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='admins' AND column_name='password_hash') THEN ALTER TABLE admins ALTER COLUMN password_hash DROP NOT NULL; END IF; END $$;",
            "ALTER TABLE support_tickets ADD COLUMN IF NOT EXISTS requester_role VARCHAR(20) NOT NULL DEFAULT 'patient'",
            "ALTER TABLE support_tickets ALTER COLUMN patient_id DROP NOT NULL",
            "ALTER TABLE support_tickets ADD COLUMN IF NOT EXISTS hospital_id INTEGER NULL",
            "ALTER TABLE support_tickets ADD COLUMN IF NOT EXISTS assigned_admin_id INTEGER NULL",
            "CREATE INDEX IF NOT EXISTS ix_support_tickets_req_role ON support_tickets (requester_role)",
            "CREATE INDEX IF NOT EXISTS ix_support_tickets_hosp_id ON support_tickets (hospital_id)",
        ]
        for s in stmts:
            conn.execute(text(s))

    Base.metadata.create_all(bind=engine, tables=UNIFIED_TABLES, checkfirst=True)
    print("Unified Hospital & Admin Control Centers upgrade migration completed cleanly.")


def downgrade():
    Base.metadata.drop_all(bind=engine, tables=list(reversed(UNIFIED_TABLES)), checkfirst=True)
    with engine.begin() as conn:
        drops = [
            "ALTER TABLE support_tickets DROP COLUMN IF EXISTS assigned_admin_id",
            "ALTER TABLE support_tickets DROP COLUMN IF EXISTS hospital_id",
            "ALTER TABLE support_tickets DROP COLUMN IF EXISTS requester_role",
            "ALTER TABLE admins DROP COLUMN IF EXISTS last_login_at",
            "ALTER TABLE admins DROP COLUMN IF EXISTS is_active",
            "ALTER TABLE admins DROP COLUMN IF EXISTS permissions_json",
            "ALTER TABLE admins DROP COLUMN IF EXISTS role",
            "ALTER TABLE patients DROP COLUMN IF EXISTS account_status",
        ]
        for s in drops:
            conn.execute(text(s))
    print("Unified Hospital & Admin Control Centers downgrade migration completed cleanly.")


if __name__ == "__main__":
    action = sys.argv[1].lower() if len(sys.argv) > 1 else "upgrade"
    if action == "downgrade":
        downgrade()
    else:
        upgrade()
