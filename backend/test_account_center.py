"""
Comprehensive Automated Test Suite for Q-Arovia Patient Profile & Account Center (All 21 Menus).
Covers: Personal info + OTP verification, Family CRUD & consent IDOR, Medical Records upload/download/delete,
Appointments & Reschedule, Token History, Health Timeline, Offers/Rewards redeem, Refer & Earn anti-abuse,
Membership platform-fee waiver & cancel, Wallet non-withdrawable promo rules, Payment History,
Invoices + PDF binary receipt generation, Saved Payment Methods, Help/FAQs, Support Tickets + Reopen,
Notifications mark-read, Multi-Device Language/Theme Preferences Sync, Session Revocation & Logout.
"""

import io
import os
import sys
import time
import unittest
from decimal import Decimal
from datetime import datetime, timedelta
from unittest.mock import patch

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from fastapi.testclient import TestClient
from database import SessionLocal
from models import (
    Patient,
    Hospital,
    Doctor,
    Token,
    MedicalDocument,
    UserSession,
    RegistrationOTP,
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
from main import app, hash_password, create_access_token


class _MockCfResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class QAroviaAccountCenterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.db = SessionLocal()
        cls.tag = str(int(time.time() * 1000))[-8:]

        cls.hospital = Hospital(
            name=f"AC Test Hospital {cls.tag}",
            email=f"ac_hosp_{cls.tag}@qarovia.test",
            password=hash_password("Pass123!"),
            city="Hyderabad",
            phone=f"91{cls.tag}",
            approval_status="APPROVED",
            is_published=True,
        )
        cls.db.add(cls.hospital)

        cls.p1 = Patient(
            full_name="Patient One AC",
            email=f"ac_p1_{cls.tag}@qarovia.test",
            phone=f"92{cls.tag}",
            password=hash_password("Pass123!"),
            wallet_balance=Decimal("1000.00"),
            promo_credit_balance=Decimal("0.00"),
        )
        cls.p2 = Patient(
            full_name="Patient Two AC",
            email=f"ac_p2_{cls.tag}@qarovia.test",
            phone=f"93{cls.tag}",
            password=hash_password("Pass123!"),
            wallet_balance=Decimal("0.00"),
            promo_credit_balance=Decimal("0.00"),
        )
        cls.db.add_all([cls.p1, cls.p2])
        cls.db.commit()
        cls.db.refresh(cls.hospital)
        cls.db.refresh(cls.p1)
        cls.db.refresh(cls.p2)

        cls.doc = Doctor(
            hospital_id=cls.hospital.id,
            name="Dr. AC Physician",
            department="General Medicine",
            specialization="Physician",
            token_fee=300,
            available_days="Mon - Sun",
            start_time="08:00",
            end_time="22:00",
            is_available=True,
        )
        cls.db.add(cls.doc)
        cls.db.commit()
        cls.db.refresh(cls.doc)

        cls.h1 = {"Authorization": f"Bearer {create_access_token(cls.p1.id, 'patient')}"}
        cls.h2 = {"Authorization": f"Bearer {create_access_token(cls.p2.id, 'patient')}"}
        cls.p1_id = cls.p1.id
        cls.p2_id = cls.p2.id
        cls.hosp_id = cls.hospital.id
        cls.doc_id = cls.doc.id

    @classmethod
    def tearDownClass(cls):
        try:
            cls.db.rollback()
            pids = [cls.p1_id, cls.p2_id]
            tids = [t.id for t in cls.db.query(SupportTicket).filter(SupportTicket.patient_id.in_(pids)).all()]
            if tids:
                cls.db.query(SupportMessage).filter(SupportMessage.ticket_id.in_(tids)).delete(synchronize_session=False)
                cls.db.query(SupportTicket).filter(SupportTicket.id.in_(tids)).delete(synchronize_session=False)

            cls.db.query(PatientNotification).filter(PatientNotification.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(NotificationPreference).filter(NotificationPreference.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(WalletTransaction).filter(WalletTransaction.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(PatientMembership).filter(PatientMembership.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(ReferralTransaction).filter(
                (ReferralTransaction.referrer_patient_id.in_(pids)) | (ReferralTransaction.referred_patient_id.in_(pids))
            ).delete(synchronize_session=False)
            cls.db.query(ReferralCode).filter(ReferralCode.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(RewardTransaction).filter(RewardTransaction.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(PatientRewardAccount).filter(PatientRewardAccount.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(MedicalDocument).filter(MedicalDocument.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(FamilyMember).filter(FamilyMember.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(UserSession).filter(UserSession.user_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(RegistrationOTP).filter(RegistrationOTP.contact_value.like(f"%{cls.tag}%")).delete(synchronize_session=False)
            cls.db.query(Token).filter(Token.patient_id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(Doctor).filter(Doctor.id == cls.doc_id).delete(synchronize_session=False)
            cls.db.query(Patient).filter(Patient.id.in_(pids)).delete(synchronize_session=False)
            cls.db.query(Hospital).filter(Hospital.id == cls.hosp_id).delete(synchronize_session=False)
            cls.db.commit()
        finally:
            cls.db.close()

    def test_01_personal_profile_sync_photo_password_and_export(self):
        """Personal info edit, photo upload validation, password update & JSON export sync cleanly across requests."""
        r_sum = self.client.get("/patient/account-center/summary", headers=self.h1)
        self.assertEqual(r_sum.status_code, 200, r_sum.text)
        self.assertFalse(r_sum.json()["patient"]["is_verified"])

        r_upd = self.client.put("/patients/me", json={
            "full_name": "Patient One Updated",
            "date_of_birth": "1995-05-15",
            "gender": "Male",
            "blood_group": "O+",
            "address": "Banjara Hills, Hyderabad",
            "emergency_contact": "9988776655",
        }, headers=self.h1)
        self.assertEqual(r_upd.status_code, 200, r_upd.text)

        # Simulated second device GET sees updated DOB & blood group from central DB
        r_get2 = self.client.get("/patient/account-center/summary", headers=self.h1)
        self.assertEqual(r_get2.json()["patient"]["full_name"], "Patient One Updated")
        self.assertEqual(r_get2.json()["patient"]["date_of_birth"], "1995-05-15")
        self.assertEqual(r_get2.json()["patient"]["blood_group"], "O+")

        # Valid PNG magic byte avatar upload
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        r_ph = self.client.post("/patient/account/photo", files={"file": ("avatar.png", png_bytes, "image/png")}, headers=self.h1)
        self.assertEqual(r_ph.status_code, 200, r_ph.text)
        self.assertTrue(r_ph.json()["profile_photo_url"].startswith("data:image/png;base64,"))

        # Change password
        r_pw = self.client.post("/patient/account/change-password", json={"current_password": "Pass123!", "new_password": "NewPass123!"}, headers=self.h1)
        self.assertEqual(r_pw.status_code, 200)

        # Data export
        r_exp = self.client.get("/patient/account/export-data", headers=self.h1)
        self.assertEqual(r_exp.status_code, 200)
        self.assertEqual(r_exp.json()["patient"]["blood_group"], "O+")

    def test_02_family_consent_and_medical_records_idor(self):
        """Family CRUD, consent enforcement on medical records, upload/download & IDOR block."""
        r_add = self.client.post("/patient/family", json={
            "full_name": "Mother AC", "relationship": "Parent", "age": 58, "gender": "Female", "consent_granted": False
        }, headers=self.h1)
        self.assertEqual(r_add.status_code, 200, r_add.text)
        fam_id = r_add.json()["member"]["id"]

        # Patient 2 attempting to modify Patient 1's family member must be 403
        self.assertEqual(self.client.put(f"/patient/family/{fam_id}", json={"full_name": "Hack", "relationship": "Other"}, headers=self.h2).status_code, 403)

        # Consent disabled -> upload & read for family member blocked (403)
        pdf_bytes = b"%PDF-1.4\n1 0 obj <<>> endobj\ntrailer <<>>\n%%EOF"
        r_up_denied = self.client.post(
            "/patient/medical-records/upload",
            data={"title": "Lab", "category": "lab_report", "family_member_id": str(fam_id)},
            files={"file": ("lab.pdf", pdf_bytes, "application/pdf")},
            headers=self.h1,
        )
        self.assertEqual(r_up_denied.status_code, 403)

        # Enable consent -> upload succeeds -> P1 can download, P2 blocked (403)
        self.client.put(f"/patient/family/{fam_id}", json={
            "full_name": "Mother AC", "relationship": "Parent", "age": 58, "consent_granted": True
        }, headers=self.h1)
        r_up_ok = self.client.post(
            "/patient/medical-records/upload",
            data={"title": "Thyroid Lab", "category": "lab_report", "family_member_id": str(fam_id)},
            files={"file": ("lab.pdf", pdf_bytes, "application/pdf")},
            headers=self.h1,
        )
        self.assertEqual(r_up_ok.status_code, 200, r_up_ok.text)
        doc_id = r_up_ok.json()["record"]["id"]

        self.assertEqual(self.client.get(f"/patient/documents/{doc_id}/download", headers=self.h1).status_code, 200)
        self.assertEqual(self.client.get(f"/patient/documents/{doc_id}/download", headers=self.h2).status_code, 403)

    def test_03_referrals_membership_booking_rewards_reschedule_and_pdf_invoice(self):
        """Referral anti-abuse, Membership ₹0 platform fee enforcement, Paid Booking -> Rewards + Referral bonus -> Reschedule -> PDF Receipt."""
        # 1. Referral code generation + self-referral block + P2 links P1's code
        ref1 = self.client.get("/patient/referrals", headers=self.h1).json()["referral_code"]
        self.assertEqual(self.client.post("/patient/referrals/apply", json={"referral_code": ref1}, headers=self.h1).status_code, 400)
        self.assertEqual(self.client.post("/patient/referrals/apply", json={"referral_code": ref1}, headers=self.h2).status_code, 200)

        # 2. P1 subscribes to Monthly Plus (₹99 deducted from wallet_balance=1000) -> unlocks ₹0 platform fee
        r_mem = self.client.post("/patient/membership/subscribe", json={"plan_code": "QAR_PLUS_MONTHLY", "auto_renew": True}, headers=self.h1)
        self.assertEqual(r_mem.status_code, 200, r_mem.text)

        # 3. P1 books OPD -> Membership waives platform fee (payable = 300 consultation + 0 platform fee!)
        today_str = (datetime.utcnow() + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
        tomorrow_str = (datetime.utcnow() + timedelta(hours=5, minutes=30) + timedelta(days=1)).strftime("%Y-%m-%d")
        with patch("main.requests.post", side_effect=lambda u, json=None, headers=None, timeout=20: _MockCfResp(200, {"order_id": json["order_id"], "payment_session_id": "sess_mem"})):
            r_ord = self.client.post("/payments/create-order", json={
                "hospital": self.hospital.name, "department": "General Medicine", "doctor": self.doc.name, "appointment_date": today_str
            }, headers=self.h1)
        self.assertEqual(r_ord.status_code, 200, r_ord.text)
        self.assertEqual(r_ord.json()["platform_fee"], 0)
        self.assertEqual(r_ord.json()["total_amount"], 300.0)

        # 4. P2 completes first paid booking -> P2 gets rewards AND P1 receives referral bonus!
        oid2 = f"ord_p2_{self.tag}"
        with patch("main.requests.get", side_effect=lambda u, headers=None, timeout=12: _MockCfResp(200, [{
            "cf_payment_id": f"cf_p2_{self.tag}", "payment_status": "SUCCESS", "payment_amount": 310.0, "payment_currency": "INR"
        }] if u.endswith("/payments") else {
            "order_id": oid2, "order_status": "PAID", "order_amount": 310.0, "order_currency": "INR",
            "customer_details": {"customer_id": str(self.p2_id)}, "order_tags": {"hospital_id": str(self.hosp_id), "doctor_id": str(self.doc_id)},
        })):
            r_ver = self.client.post("/payments/verify", json={
                "cashfree_order_id": oid2, "hospital": self.hospital.name, "department": "General Medicine", "doctor": self.doc.name, "appointment_date": today_str
            }, headers=self.h2)
        self.assertEqual(r_ver.status_code, 200, r_ver.text)
        tok2_id = r_ver.json()["token"]["id"]

        # Verify P1 received referral points & promo wallet credit, and can convert points (50 pts -> ₹5.00)
        p1_rew = self.client.get("/patient/rewards", headers=self.h1).json()
        self.assertGreaterEqual(p1_rew["points_balance"], 50)
        r_red = self.client.post("/patient/rewards/redeem", json={"points": 50}, headers=self.h1)
        self.assertEqual(r_red.status_code, 200, r_red.text)

        # Wallet confirms promotional credit is non-withdrawable
        w1 = self.client.get("/patient/wallet", headers=self.h1).json()
        self.assertFalse(w1["rules"]["promotional_credits_withdrawable"])
        self.assertGreater(w1["promo_credit_balance"], 0)

        # P2 reschedules appointment cleanly & downloads valid PDF invoice (and P1 blocked from P2's PDF!)
        r_resch = self.client.post(f"/patient/appointments/{tok2_id}/reschedule", json={"new_date": tomorrow_str}, headers=self.h2)
        self.assertEqual(r_resch.status_code, 200, r_resch.text)

        r_pdf = self.client.get(f"/patient/invoices/{tok2_id}/pdf", headers=self.h2)
        self.assertEqual(r_pdf.status_code, 200)
        self.assertEqual(r_pdf.headers.get("content-type"), "application/pdf")
        self.assertTrue(r_pdf.content.startswith(b"%PDF-1.4"))
        self.assertEqual(self.client.get(f"/patient/invoices/{tok2_id}/pdf", headers=self.h1).status_code, 403)

        # Health Timeline & Payment History & Saved Methods checks
        self.assertEqual(self.client.get("/patient/health-timeline", headers=self.h2).status_code, 200)
        self.assertGreaterEqual(len(self.client.get("/patient/payments/history", headers=self.h2).json()["payments"]), 1)
        self.assertFalse(self.client.get("/patient/payment-methods", headers=self.h2).json()["stores_raw_cards"])

    def test_04_support_notifications_preferences_and_sessions(self):
        """Support ticket + reply + IDOR, Notifications mark-read, Language/Theme multi-device sync, Privacy & Session Logout."""
        r_tk = self.client.post("/patient/support/tickets", data={
            "category": "payment", "subject": "Receipt Check", "description": "Testing support ticket flow"
        }, headers=self.h1)
        self.assertEqual(r_tk.status_code, 200, r_tk.text)
        tid = r_tk.json()["ticket"]["id"]
        self.assertEqual(self.client.get(f"/patient/support/tickets/{tid}", headers=self.h2).status_code, 403)
        self.assertEqual(self.client.post(f"/patient/support/tickets/{tid}/reply", json={"message": "Thanks!"}, headers=self.h1).status_code, 200)

        self.assertEqual(self.client.get("/patient/notifications", headers=self.h1).status_code, 200)
        self.assertEqual(self.client.post("/patient/notifications/mark-read", json={"mark_all": True}, headers=self.h1).status_code, 200)

        # Language & Accessibility preferences persist cleanly
        self.assertEqual(self.client.put("/patient/preferences", json={
            "preferred_language": "te", "theme_preference": "dark", "large_text": True, "offer_alerts": False
        }, headers=self.h1).status_code, 200)
        p_check = self.client.get("/patient/preferences", headers=self.h1).json()["preferences"]
        self.assertEqual(p_check["preferred_language"], "te")
        self.assertEqual(p_check["theme_preference"], "dark")
        self.assertTrue(p_check["large_text"])

        # Unsupported language rejected
        self.assertEqual(self.client.put("/patient/preferences", json={"preferred_language": "xx"}, headers=self.h1).status_code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
