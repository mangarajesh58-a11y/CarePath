"""
Comprehensive Automated Test Suite for Q-Arovia Offers & Discounts Engine.
Covers: Financial Decimal Arithmetic (Q-Arovia, Hospital, Joint, Bank Unverified/Verified),
Admin 14 endpoints, Hospital Scoped Governance & Anti-Tamper, Patient Eligibility & Rate Limiting,
Cashfree Payment Order -> Verify -> Duplicate Idempotency -> Refund Reversal Ledger,
and Concurrent Reservation Locking (FOR UPDATE).
"""

import os
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest.mock import patch, MagicMock
from datetime import datetime, timedelta

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from fastapi.testclient import TestClient
from database import SessionLocal
from models import (
    Admin,
    Patient,
    Hospital,
    Doctor,
    Token,
    OfferCampaign,
    Offer,
    OfferFunding,
    OfferRedemption,
    OfferUsageLimit,
    DiscountLedger,
    OfferApprovalHistory,
    SponsorshipRecord,
    OfferNotification,
)
from main import (
    app,
    hash_password,
    create_access_token,
    execute_cashfree_refund,
)
from offer_service import (
    reserve_offer_redemption,
    compute_offer_financial_breakdown,
    ZERO,
)
from offer_routes import _COUPON_RATE_LIMITS


class _MockResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class QAroviaOffersSystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.db = SessionLocal()
        cls.run_tag = str(int(time.time() * 1000))[-8:]
        cls.created_offer_ids = []
        cls.created_campaign_ids = []
        cls.created_token_ids = []
        cls.created_spon_ids = []

        cls.admin = cls.db.query(Admin).first()
        cls.admin_id = cls.admin.id if cls.admin else 1
        cls.admin_email = cls.admin.email if cls.admin else f"offer_admin_{cls.run_tag}@qarovia.test"

        cls.hospital = Hospital(
            name=f"Offer Test Hospital {cls.run_tag}",
            email=f"offer_hosp_{cls.run_tag}@qarovia.test",
            password=hash_password("HospPass123!"),
            city="Bhubaneswar",
            phone=f"98{cls.run_tag}",
            approval_status="APPROVED",
            is_published=True,
        )
        cls.hospital2 = Hospital(
            name=f"Other Hospital {cls.run_tag}",
            email=f"offer_hosp2_{cls.run_tag}@qarovia.test",
            password=hash_password("HospPass123!"),
            city="Cuttack",
            phone=f"97{cls.run_tag}",
            approval_status="APPROVED",
            is_published=True,
        )
        cls.db.add_all([cls.hospital, cls.hospital2])

        cls.patient = Patient(
            full_name="Offer Test Patient",
            email=f"offer_pat_{cls.run_tag}@qarovia.test",
            password=hash_password("PatPass123!"),
            phone=f"96{cls.run_tag}",
        )
        cls.patient2 = Patient(
            full_name="Offer Second Patient",
            email=f"offer_pat2_{cls.run_tag}@qarovia.test",
            password=hash_password("PatPass123!"),
            phone=f"95{cls.run_tag}",
        )
        cls.db.add_all([cls.patient, cls.patient2])
        cls.db.commit()

        for obj in (cls.hospital, cls.hospital2, cls.patient, cls.patient2):
            cls.db.refresh(obj)

        cls.doctor = Doctor(
            hospital_id=cls.hospital.id,
            name="Dr. Offer Specialist",
            department="Cardiology",
            specialization="Cardiologist",
            token_fee=500,
            available_days="Mon - Sun",
            start_time="08:00",
            end_time="22:00",
            is_available=True,
        )
        cls.doctor2 = Doctor(
            hospital_id=cls.hospital2.id,
            name="Dr. Foreign Doctor",
            department="Orthopedics",
            specialization="Ortho",
            token_fee=400,
            available_days="Mon - Sun",
            start_time="08:00",
            end_time="22:00",
            is_available=True,
        )
        cls.db.add_all([cls.doctor, cls.doctor2])
        cls.db.commit()
        cls.db.refresh(cls.doctor)
        cls.db.refresh(cls.doctor2)

        cls.hospital_id = cls.hospital.id
        cls.hospital2_id = cls.hospital2.id
        cls.patient_id = cls.patient.id
        cls.patient2_id = cls.patient2.id
        cls.doctor_id = cls.doctor.id
        cls.doctor2_id = cls.doctor2.id

        cls.admin_headers = {
            "Authorization": f"Bearer {create_access_token(cls.admin_id, 'admin')}"
        }
        cls.hosp_headers = {
            "Authorization": f"Bearer {create_access_token(cls.hospital.id, 'hospital')}"
        }
        cls.hosp2_headers = {
            "Authorization": f"Bearer {create_access_token(cls.hospital2.id, 'hospital')}"
        }
        cls.pat_headers = {
            "Authorization": f"Bearer {create_access_token(cls.patient.id, 'patient')}"
        }
        cls.pat2_headers = {
            "Authorization": f"Bearer {create_access_token(cls.patient2.id, 'patient')}"
        }

    @classmethod
    def tearDownClass(cls):
        try:
            cls.db.rollback()
            h_ids = [cls.hospital.id, cls.hospital2.id]
            p_ids = [cls.patient.id, cls.patient2.id]
            d_ids = [cls.doctor.id, cls.doctor2.id]

            # Track any offers/campaigns created via API during test
            api_offers = cls.db.query(Offer).filter(
                (Offer.code.like(f"%{cls.run_tag}%")) | (Offer.id.in_(cls.created_offer_ids or [-1]))
            ).all()
            o_ids = list({o.id for o in api_offers} | set(cls.created_offer_ids))
            c_ids = list({o.campaign_id for o in api_offers if o.campaign_id} | set(cls.created_campaign_ids))

            if o_ids:
                cls.db.query(DiscountLedger).filter(DiscountLedger.offer_id.in_(o_ids)).delete(synchronize_session=False)
                cls.db.query(OfferNotification).filter(OfferNotification.offer_id.in_(o_ids)).delete(synchronize_session=False)
                cls.db.query(OfferApprovalHistory).filter(OfferApprovalHistory.offer_id.in_(o_ids)).delete(synchronize_session=False)
                cls.db.query(SponsorshipRecord).filter(SponsorshipRecord.offer_id.in_(o_ids)).delete(synchronize_session=False)
                cls.db.query(OfferRedemption).filter(OfferRedemption.offer_id.in_(o_ids)).delete(synchronize_session=False)
                cls.db.query(OfferUsageLimit).filter(OfferUsageLimit.offer_id.in_(o_ids)).delete(synchronize_session=False)
                cls.db.query(OfferFunding).filter(OfferFunding.offer_id.in_(o_ids)).delete(synchronize_session=False)
                cls.db.query(Offer).filter(Offer.id.in_(o_ids)).delete(synchronize_session=False)
            if c_ids:
                cls.db.query(OfferCampaign).filter(OfferCampaign.id.in_(c_ids)).delete(synchronize_session=False)
            if cls.created_spon_ids:
                cls.db.query(SponsorshipRecord).filter(SponsorshipRecord.id.in_(cls.created_spon_ids)).delete(synchronize_session=False)

            cls.db.query(Token).filter(Token.patient_id.in_(p_ids)).delete(synchronize_session=False)
            cls.db.query(Doctor).filter(Doctor.id.in_(d_ids)).delete(synchronize_session=False)
            cls.db.query(Patient).filter(Patient.id.in_(p_ids)).delete(synchronize_session=False)
            cls.db.query(Hospital).filter(Hospital.id.in_(h_ids)).delete(synchronize_session=False)
            cls.db.commit()
        finally:
            cls.db.close()

    def test_01_decimal_funding_math_rules(self):
        """Verify Q-Arovia, Hospital, Joint (60/40), and Cap calculations preserve commission & hospital settlement."""
        # 1. Q-Arovia 100% funded: consult 500, discount 100, comm 10% -> comm basis = 500, comm = 50, hosp_settlement = 450
        plat_offer = Offer(
            code=f"PLATTEST{self.run_tag}", title="Plat 100", discount_type="fixed", discount_value=Decimal("100.00"),
            funding_model="platform", hospital_share_pct=Decimal("0"), platform_share_pct=Decimal("100"), bank_share_pct=Decimal("0"),
            status="active", is_active=True, approval_status="APPROVED",
        )
        b_plat = compute_offer_financial_breakdown(self.db, Decimal("500"), plat_offer, Decimal("10"), Decimal("10"))
        self.assertEqual(b_plat["total_discount"], Decimal("100.00"))
        self.assertEqual(b_plat["platform_discount"], Decimal("100.00"))
        self.assertEqual(b_plat["hospital_discount"], Decimal("0.00"))
        self.assertEqual(b_plat["payable_consultation_amount"], Decimal("400.00"))
        self.assertEqual(b_plat["final_payable_amount"], Decimal("410.00"))
        self.assertEqual(b_plat["commission_basis_amount"], Decimal("500.00"))
        self.assertEqual(b_plat["hospital_settlement_amount"], Decimal("450.00"))

        # 2. Hospital 100% funded: discount 100 -> comm basis = 400, comm = 40, hosp_settlement = 360
        hosp_offer = Offer(
            code=f"HOSPTEST{self.run_tag}", title="Hosp 100", discount_type="fixed", discount_value=Decimal("100.00"),
            funding_model="hospital", hospital_share_pct=Decimal("100"), platform_share_pct=Decimal("0"), bank_share_pct=Decimal("0"),
            status="active", is_active=True, approval_status="APPROVED",
        )
        b_hosp = compute_offer_financial_breakdown(self.db, Decimal("500"), hosp_offer, Decimal("10"), Decimal("10"))
        self.assertEqual(b_hosp["hospital_discount"], Decimal("100.00"))
        self.assertEqual(b_hosp["commission_basis_amount"], Decimal("400.00"))
        self.assertEqual(b_hosp["commission_amount"], Decimal("40.00"))
        self.assertEqual(b_hosp["hospital_settlement_amount"], Decimal("360.00"))

        # 3. Joint 60/40 funded percentage 25% capped at 100 -> discount = 100, H=60, P=40 -> comm basis = 440, comm = 44, settle = 396
        joint_offer = Offer(
            code=f"JOINTTEST{self.run_tag}", title="Joint 25% Cap 100", discount_type="percentage", discount_value=Decimal("25.00"),
            max_discount_amount=Decimal("100.00"), funding_model="joint",
            hospital_share_pct=Decimal("60"), platform_share_pct=Decimal("40"), bank_share_pct=Decimal("0"),
            status="active", is_active=True, approval_status="APPROVED",
        )
        b_joint = compute_offer_financial_breakdown(self.db, Decimal("500"), joint_offer, Decimal("10"), Decimal("10"))
        self.assertEqual(b_joint["total_discount"], Decimal("100.00"))
        self.assertEqual(b_joint["hospital_discount"], Decimal("60.00"))
        self.assertEqual(b_joint["platform_discount"], Decimal("40.00"))
        self.assertEqual(b_joint["commission_basis_amount"], Decimal("440.00"))
        self.assertEqual(b_joint["commission_amount"], Decimal("44.00"))
        self.assertEqual(b_joint["hospital_settlement_amount"], Decimal("396.00"))

        # 4. Fixed discount exceeding fee must clamp safely at 0 payable consultation (no negative payable)
        over_offer = Offer(
            code=f"OVERTEST{self.run_tag}", title="Over Discount", discount_type="fixed", discount_value=Decimal("900.00"),
            funding_model="platform", hospital_share_pct=Decimal("0"), platform_share_pct=Decimal("100"), bank_share_pct=Decimal("0"),
            status="active", is_active=True, approval_status="APPROVED",
        )
        b_over = compute_offer_financial_breakdown(self.db, Decimal("500"), over_offer, Decimal("10"), Decimal("10"))
        self.assertEqual(b_over["total_discount"], Decimal("500.00"))
        self.assertEqual(b_over["payable_consultation_amount"], Decimal("0.00"))
        self.assertEqual(b_over["final_payable_amount"], Decimal("10.00"))

    def test_02_admin_14_endpoints_and_high_value_guard(self):
        """Admin high-value confirmation check, funding split config, overview, analytics, reports & CSV export."""
        code_hv = f"QAROHV{self.run_tag}"
        payload = {
            "code": code_hv,
            "title": "High Value Campaign",
            "discount_type": "fixed",
            "discount_value": 50,
            "funding_model": "platform",
            "hospital_share_pct": 0,
            "platform_share_pct": 100,
            "bank_share_pct": 0,
            "budget_limit": 25000,
            "confirm_high_value": False,
        }
        r_fail = self.client.post("/admin/offers", json=payload, headers=self.admin_headers)
        self.assertEqual(r_fail.status_code, 400)

        payload["confirm_high_value"] = True
        r_ok = self.client.post("/admin/offers", json=payload, headers=self.admin_headers)
        self.assertEqual(r_ok.status_code, 200, r_ok.text)
        offer_id = r_ok.json()["offer"]["id"]
        self.created_offer_ids.append(offer_id)

        # Verify all Admin GET dashboards return 200 cleanly
        for url in (
            "/admin/offers/overview",
            "/admin/offers?status=active",
            "/admin/offers/bank-sponsorships",
            "/admin/offers/redemptions",
            "/admin/offers/ledger",
            "/admin/offers/analytics",
            "/admin/offers/hospital-reports",
        ):
            r = self.client.get(url, headers=self.admin_headers)
            self.assertEqual(r.status_code, 200, f"GET {url} failed: {r.text}")

        r_csv = self.client.get("/admin/offers/export-csv", headers=self.admin_headers)
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn("text/csv", r_csv.headers.get("content-type", ""))

    def test_03_hospital_governance_approval_and_anti_tamper(self):
        """Hospitals cannot grant platform share, cannot modify other hospital offers, and need Admin approval."""
        # Patient or Hospital hitting Admin routes must be blocked
        self.assertIn(self.client.get("/admin/offers/overview", headers=self.hosp_headers).status_code, (401, 403))
        self.assertIn(self.client.get("/admin/offers/overview", headers=self.pat_headers).status_code, (401, 403))

        # Hospital cannot target foreign doctor
        bad_doc = self.client.post("/hospital/offers", json={
            "code": f"BADDOG{self.run_tag}",
            "title": "Foreign Doc",
            "discount_type": "fixed",
            "discount_value": 50,
            "funding_model": "hospital",
            "target_doctor_id": self.doctor2.id,
        }, headers=self.hosp_headers)
        self.assertEqual(bad_doc.status_code, 403)

        # Hospital requests Joint Offer (60/40) -> starts PENDING & hidden from /offers/available
        j_code = f"HOSPJ{self.run_tag}"
        r_req = self.client.post("/hospital/offers", json={
            "code": j_code,
            "title": "Cardiology Joint Special",
            "discount_type": "fixed",
            "discount_value": 100,
            "funding_model": "joint",
            "hospital_share_pct": 60,
            "platform_share_pct": 40,
            "target_doctor_id": self.doctor.id,
            "budget_limit": 5000,
        }, headers=self.hosp_headers)
        self.assertEqual(r_req.status_code, 200, r_req.text)
        j_id = r_req.json()["offer"]["id"]
        self.created_offer_ids.append(j_id)
        self.assertEqual(r_req.json()["offer"]["approval_status"], "PENDING")

        # Not visible to patient before approval
        avail_before = self.client.get(f"/offers/available?hospital_id={self.hospital.id}").json()["offers"]
        self.assertFalse(any(o["code"] == j_code for o in avail_before))

        # Hospital attempt to tamper with platform_share_pct must return 403
        r_tamper = self.client.put(f"/hospital/offers/{j_id}", json={"platform_share_pct": 95}, headers=self.hosp_headers)
        self.assertEqual(r_tamper.status_code, 403)

        # Hospital 2 cannot toggle Hospital 1 offer
        r_idor = self.client.patch(f"/hospital/offers/{j_id}/toggle", headers=self.hosp2_headers)
        self.assertEqual(r_idor.status_code, 403)

        # Admin approves -> becomes ACTIVE & visible to patient
        r_app = self.client.post(f"/admin/offers/{j_id}/approve", json={"remarks": "Approved 60/40"}, headers=self.admin_headers)
        self.assertEqual(r_app.status_code, 200, r_app.text)
        avail_after = self.client.get(f"/offers/available?hospital_id={self.hospital.id}").json()["offers"]
        self.assertTrue(any(o["code"] == j_code for o in avail_after))

    def test_04_end_to_end_payment_verify_idempotency_and_refund_ledger(self):
        """Full Cashfree checkout cycle with coupon apply -> create-order -> verify -> duplicate verify -> refund reversal."""
        code = f"PAYFLOW{self.run_tag}"
        r_cr = self.client.post("/admin/offers", json={
            "code": code,
            "title": "Flat ₹100 Joint E2E",
            "discount_type": "fixed",
            "discount_value": 100,
            "min_consultation_amount": 200,
            "funding_model": "joint",
            "hospital_share_pct": 60,
            "platform_share_pct": 40,
            "target_hospital_id": self.hospital.id,
            "target_doctor_id": self.doctor.id,
            "first_booking_only": True,
            "per_patient_limit": 1,
            "budget_limit": 1000,
        }, headers=self.admin_headers)
        self.assertEqual(r_cr.status_code, 200, r_cr.text)
        self.created_offer_ids.append(r_cr.json()["offer"]["id"])

        # Validate & Apply coupon at checkout
        r_val = self.client.post("/patient/offers/apply", json={
            "coupon_code": code,
            "hospital_id": self.hospital.id,
            "doctor_id": self.doctor.id,
            "consultation_amount": 500,
        }, headers=self.pat_headers)
        self.assertEqual(r_val.status_code, 200, r_val.text)
        expected_payable = r_val.json()["breakdown"]["final_payable_amount"]
        self.assertEqual(r_val.json()["breakdown"]["total_discount"], 100.0)
        # 500 consult + current platform fee (default 10) - 100 discount = 410 (or 400 + plat_fee)
        plat_fee = r_val.json()["breakdown"]["platform_fee"]
        self.assertAlmostEqual(expected_payable, 400.0 + plat_fee, places=2)

        # Create Cashfree Order (Mock external HTTP call cleanly)
        captured_cf_payload = {}
        def fake_cf_post(url, json=None, headers=None, timeout=20):
            captured_cf_payload.update(json or {})
            return _MockResp(200, {
                "order_id": json["order_id"],
                "payment_session_id": f"session_test_{self.run_tag}",
            })

        with patch("main.requests.post", side_effect=fake_cf_post):
            r_ord = self.client.post("/payments/create-order", json={
                "hospital": self.hospital.name,
                "department": "Cardiology",
                "doctor": self.doctor.name,
                "appointment_date": (datetime.utcnow() + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d"),
                "coupon_code": code,
            }, headers=self.pat_headers)
        self.assertEqual(r_ord.status_code, 200, r_ord.text)
        ord_data = r_ord.json()
        order_id = ord_data["order_id"]
        self.assertAlmostEqual(captured_cf_payload["order_amount"], expected_payable, places=2)

        # Verify payment & create OPD token
        def fake_cf_get(url, headers=None, timeout=12):
            if url.endswith("/payments"):
                return _MockResp(200, [{
                    "cf_payment_id": f"cf_pay_{self.run_tag}",
                    "payment_status": "SUCCESS",
                    "payment_amount": expected_payable,
                    "payment_currency": "INR",
                }])
            return _MockResp(200, {
                "order_id": order_id,
                "order_status": "PAID",
                "order_amount": expected_payable,
                "order_currency": "INR",
                "customer_details": {"customer_id": str(self.patient.id)},
                "order_tags": {"hospital_id": str(self.hospital.id), "doctor_id": str(self.doctor.id)},
            })

        verify_payload = {
            "cashfree_order_id": order_id,
            "hospital": self.hospital.name,
            "department": "Cardiology",
            "doctor": self.doctor.name,
            "appointment_date": (datetime.utcnow() + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d"),
        }
        with patch("main.requests.get", side_effect=fake_cf_get):
            r_ver1 = self.client.post("/payments/verify", json=verify_payload, headers=self.pat_headers)
            r_ver2 = self.client.post("/payments/verify", json=verify_payload, headers=self.pat_headers)
        self.assertEqual(r_ver1.status_code, 200, r_ver1.text)
        self.assertEqual(r_ver2.status_code, 200, r_ver2.text)
        tok_dict = r_ver1.json()["token"]
        self.assertEqual(tok_dict["coupon_code"], code)
        self.assertEqual(tok_dict["total_discount"], 100.0)
        self.assertEqual(tok_dict["hospital_discount"], 60.0)
        self.assertEqual(tok_dict["platform_discount"], 40.0)
        self.assertEqual(tok_dict["commission_basis"], "net_after_hospital_discount")

        # Duplicate verify must NOT create duplicate ledger entries
        self.db.expire_all()
        ledger_cnt_before_refund = self.db.query(DiscountLedger).filter(
            DiscountLedger.cashfree_order_id == order_id,
            DiscountLedger.entry_type.in_(["PLATFORM_EXPENSE", "HOSPITAL_CONTRIBUTION"]),
        ).count()
        self.assertEqual(ledger_cnt_before_refund, 2)

        # Same patient attempting second first-booking coupon use must be rejected
        r_dup_pat = self.client.post("/patient/offers/validate", json={
            "coupon_code": code, "hospital_id": self.hospital.id, "doctor_id": self.doctor.id, "consultation_amount": 500
        }, headers=self.pat_headers)
        self.assertEqual(r_dup_pat.status_code, 400)

        # Refund must create immutable REFUND_REVERSAL compensating ledger entries without deleting originals
        tok_obj = self.db.query(Token).filter(Token.id == tok_dict["id"]).first()
        with patch("main.requests.post", return_value=_MockResp(200, {"refund_status": "SUCCESS", "cf_refund_id": f"ref_{self.run_tag}"})):
            ref_res = execute_cashfree_refund(self.db, tok_obj, "Patient cancelled booking")
        self.assertTrue(ref_res["success"])
        self.db.expire_all()
        reversals = self.db.query(DiscountLedger).filter(
            DiscountLedger.cashfree_order_id == order_id,
            DiscountLedger.entry_type == "REFUND_REVERSAL",
        ).count()
        self.assertGreaterEqual(reversals, 2)

    def test_05_concurrent_reservation_prevents_over_redemption(self):
        """Concurrent threads trying to reserve a 1-use global coupon must strictly allow only 1 reservation."""
        code = f"RACE1USE{self.run_tag}"
        r_cr = self.client.post("/admin/offers", json={
            "code": code,
            "title": "Single Global Use Flash Offer",
            "discount_type": "fixed",
            "discount_value": 50,
            "funding_model": "platform",
            "hospital_share_pct": 0,
            "platform_share_pct": 100,
            "bank_share_pct": 0,
            "total_redemption_limit": 1,
            "budget_limit": 50,
        }, headers=self.admin_headers)
        self.assertEqual(r_cr.status_code, 200, r_cr.text)
        self.created_offer_ids.append(r_cr.json()["offer"]["id"])

        p1_id, p2_id = self.patient_id, self.patient2_id
        h_id, d_id = self.hospital_id, self.doctor_id
        tag = self.run_tag

        def worker(idx: int):
            s = SessionLocal()
            try:
                reserve_offer_redemption(
                    db=s,
                    coupon_code=code,
                    patient_id=p2_id if idx % 2 == 0 else p1_id,
                    hospital_id=h_id,
                    doctor_id=d_id,
                    original_consultation=Decimal("500"),
                    platform_fee=Decimal("10"),
                    commission_percentage=Decimal("10"),
                    cashfree_order_id=f"race_ord_{tag}_{idx}",
                )
                s.commit()
                return "RESERVED"
            except ValueError:
                s.rollback()
                return "REJECTED"
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(worker, range(6)))

        self.assertEqual(outcomes.count("RESERVED"), 1, f"Expected strictly 1 winner, got {outcomes}")
        self.assertEqual(outcomes.count("REJECTED"), 5)

    def test_06_bank_sponsorship_receivable_vs_verified_and_rate_limit(self):
        """Unverified bank discount accrues BANK_RECEIVABLE; Verify endpoint reconciles cleanly; Rate limiter triggers 429."""
        code = f"HDFC{self.run_tag}"
        r_cr = self.client.post("/admin/offers", json={
            "code": code,
            "title": "HDFC Card Discount",
            "discount_type": "fixed",
            "discount_value": 75,
            "funding_model": "bank",
            "hospital_share_pct": 0,
            "platform_share_pct": 0,
            "bank_share_pct": 100,
            "bank_name": "HDFC Bank",
            "external_campaign_id": f"HDFC-EXT-{self.run_tag}",
            "promised_sponsorship_amount": 5000,
        }, headers=self.admin_headers)
        self.assertEqual(r_cr.status_code, 200, r_cr.text)
        o_id = r_cr.json()["offer"]["id"]
        self.created_offer_ids.append(o_id)

        spon = self.db.query(SponsorshipRecord).filter(SponsorshipRecord.offer_id == o_id).first()
        self.assertIsNotNone(spon)
        self.assertEqual(spon.verification_status, "UNVERIFIED")

        # Verify sponsorship via Admin API
        r_v = self.client.post(f"/admin/offers/bank-sponsorships/{spon.id}/verify", json={
            "verified_amount": 5000,
            "reconciled_amount": 0,
            "verification_status": "VERIFIED",
            "settlement_reference": f"UTR-HDFC-{self.run_tag}",
        }, headers=self.admin_headers)
        self.assertEqual(r_v.status_code, 200, r_v.text)
        self.db.expire_all()
        spon_after = self.db.query(SponsorshipRecord).filter(SponsorshipRecord.id == spon.id).first()
        self.assertEqual(spon_after.verification_status, "VERIFIED")

        # Coupon validation rate-limit check (concurrent burst 28 times within 60s window -> triggers 429)
        _COUPON_RATE_LIMITS.clear()
        def _burst(_i):
            c = TestClient(app, raise_server_exceptions=False)
            return c.post("/patient/offers/validate", json={
                "coupon_code": code, "hospital_id": self.hospital_id, "doctor_id": self.doctor_id, "consultation_amount": 500
            }, headers=self.pat2_headers).status_code

        with ThreadPoolExecutor(max_workers=7) as rl_pool:
            statuses = list(rl_pool.map(_burst, range(28)))
        _COUPON_RATE_LIMITS.clear()
        self.assertIn(429, statuses)


if __name__ == "__main__":
    unittest.main(verbosity=2)
