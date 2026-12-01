"""
Reversible Database Migration for Q-Arovia Patient Profile & Account Center.
Supports: upgrade / downgrade safely without losing existing production data.
"""

import sys
import os
from sqlalchemy import text

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from database import engine, Base
from models import (
    FamilyMember,
    PatientRewardAccount,
    RewardTransaction,
    ReferralCode,
    ReferralTransaction,
    MembershipPlan,
    PatientMembership,
    WalletTransaction,
    SupportTicket,
    SupportMessage,
    NotificationPreference,
    PatientNotification,
)

ACCOUNT_CENTER_TABLES = [
    FamilyMember.__table__,
    PatientRewardAccount.__table__,
    RewardTransaction.__table__,
    ReferralCode.__table__,
    ReferralTransaction.__table__,
    MembershipPlan.__table__,
    PatientMembership.__table__,
    WalletTransaction.__table__,
    SupportTicket.__table__,
    SupportMessage.__table__,
    NotificationPreference.__table__,
    PatientNotification.__table__,
]


def upgrade():
    with engine.begin() as conn:
        patient_cols = [
            "ALTER TABLE patients ADD COLUMN IF NOT EXISTS date_of_birth DATE NULL",
            "ALTER TABLE patients ADD COLUMN IF NOT EXISTS profile_photo_url TEXT NULL",
            "ALTER TABLE patients ADD COLUMN IF NOT EXISTS is_verified BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE patients ADD COLUMN IF NOT EXISTS verification_method VARCHAR(40) NULL",
            "ALTER TABLE patients ADD COLUMN IF NOT EXISTS referred_by_code VARCHAR(40) NULL",
            "ALTER TABLE patients ADD COLUMN IF NOT EXISTS wallet_balance NUMERIC(12, 2) NOT NULL DEFAULT 0.00",
            "ALTER TABLE patients ADD COLUMN IF NOT EXISTS promo_credit_balance NUMERIC(12, 2) NOT NULL DEFAULT 0.00",
            "CREATE INDEX IF NOT EXISTS ix_patients_referred_by_code ON patients (referred_by_code)",
            "ALTER TABLE tokens ADD COLUMN IF NOT EXISTS family_member_id INTEGER NULL",
            "CREATE INDEX IF NOT EXISTS ix_tokens_family_member_id ON tokens (family_member_id)",
            "ALTER TABLE medical_documents ALTER COLUMN token_id DROP NOT NULL",
            "ALTER TABLE medical_documents ADD COLUMN IF NOT EXISTS family_member_id INTEGER NULL",
            "ALTER TABLE medical_documents ADD COLUMN IF NOT EXISTS document_category VARCHAR(40) DEFAULT 'consultation'",
            "ALTER TABLE medical_documents ADD COLUMN IF NOT EXISTS title VARCHAR(255) NULL",
            "ALTER TABLE medical_documents ADD COLUMN IF NOT EXISTS record_date DATE NULL",
            "CREATE INDEX IF NOT EXISTS ix_meddocs_family_member_id ON medical_documents (family_member_id)",
            "CREATE INDEX IF NOT EXISTS ix_meddocs_category ON medical_documents (document_category)",
        ]
        for stmt in patient_cols:
            conn.execute(text(stmt))

        # Auto-mark Google-verified accounts as verified cleanly
        conn.execute(text(
            "UPDATE patients SET is_verified = TRUE, verification_method = COALESCE(verification_method, 'google') "
            "WHERE google_id IS NOT NULL AND is_verified = FALSE"
        ))

    Base.metadata.create_all(bind=engine, tables=ACCOUNT_CENTER_TABLES, checkfirst=True)
    print("Account Center upgrade migration completed cleanly.")


def downgrade():
    Base.metadata.drop_all(bind=engine, tables=list(reversed(ACCOUNT_CENTER_TABLES)), checkfirst=True)
    with engine.begin() as conn:
        drops = [
            "ALTER TABLE medical_documents DROP COLUMN IF EXISTS record_date",
            "ALTER TABLE medical_documents DROP COLUMN IF EXISTS title",
            "ALTER TABLE medical_documents DROP COLUMN IF EXISTS document_category",
            "ALTER TABLE medical_documents DROP COLUMN IF EXISTS family_member_id",
            "ALTER TABLE tokens DROP COLUMN IF EXISTS family_member_id",
            "ALTER TABLE patients DROP COLUMN IF EXISTS promo_credit_balance",
            "ALTER TABLE patients DROP COLUMN IF EXISTS wallet_balance",
            "ALTER TABLE patients DROP COLUMN IF EXISTS referred_by_code",
            "ALTER TABLE patients DROP COLUMN IF EXISTS verification_method",
            "ALTER TABLE patients DROP COLUMN IF EXISTS is_verified",
            "ALTER TABLE patients DROP COLUMN IF EXISTS profile_photo_url",
            "ALTER TABLE patients DROP COLUMN IF EXISTS date_of_birth",
        ]
        for stmt in drops:
            conn.execute(text(stmt))
    print("Account Center downgrade migration completed cleanly.")


if __name__ == "__main__":
    action = sys.argv[1].lower() if len(sys.argv) > 1 else "upgrade"
    if action == "downgrade":
        downgrade()
    else:
        upgrade()
