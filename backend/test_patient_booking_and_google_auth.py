"""
Automated regression tests for Q-Arovia Patient Android fixes:
- Bug 1 backend support: doctor/hospital/fee/schedule hydration endpoints.
- Bug 2 backend support: Google ID token verification, duplicate prevention,
  existing patient account linking, email/password preservation, and invalid token rejection.
"""

import os
import sys
import time
import unittest
from unittest.mock import patch

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from fastapi.testclient import TestClient
from database import SessionLocal
from models import Patient, Hospital, Doctor, Token
from main import app, hash_password


class QAroviaPatientBookingAndGoogleAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.db = SessionLocal()
        cls.created_patient_ids = []
        cls.created_token_ids = []
        cls.created_doctor_ids = []
        cls.created_hospital_ids = []

        run_tag = str(int(time.time() * 1000))[-8:]
        # Create an isolated approved/published hospital & doctor for booking hydration tests
        cls.test_hospital = Hospital(
            name=f"Q-Arovia Test Booking Hospital {run_tag}",
            email=f"test_booking_hosp_{run_tag}@qarovia.test",
            password=hash_password("TestPass123!"),
            city="Hyderabad",
            phone=f"99{run_tag}",
            approval_status="APPROVED",
            is_published=True,
        )
        cls.db.add(cls.test_hospital)
        cls.db.commit()
        cls.db.refresh(cls.test_hospital)
        cls.created_hospital_ids.append(cls.test_hospital.id)

        cls.test_doctor = Doctor(
            hospital_id=cls.test_hospital.id,
            name="Dr. Test Booking",
            department="General Medicine",
            specialization="Physician",
            token_fee=60,
            available_days="Mon - Sat",
            start_time="09:00",
            end_time="17:00",
            is_available=True,
        )
        cls.db.add(cls.test_doctor)
        cls.db.commit()
        cls.db.refresh(cls.test_doctor)
        cls.created_doctor_ids.append(cls.test_doctor.id)

    @classmethod
    def tearDownClass(cls):
        cls.db.rollback()
        for tid in cls.created_token_ids:
            cls.db.query(Token).filter(Token.id == tid).delete()
        for did in cls.created_doctor_ids:
            cls.db.query(Doctor).filter(Doctor.id == did).delete()
        for hid in cls.created_hospital_ids:
            cls.db.query(Hospital).filter(Hospital.id == hid).delete()
        for pid in cls.created_patient_ids:
            cls.db.query(Patient).filter(Patient.id == pid).delete()
        cls.db.commit()
        cls.db.close()

    def test_01_booking_hydration_endpoints(self):
        res_doc = self.client.get(f"/doctors/{self.test_doctor.id}")
        self.assertEqual(res_doc.status_code, 200)
        doc_payload = res_doc.json()
        self.assertEqual(doc_payload["id"], self.test_doctor.id)
        self.assertEqual(doc_payload["hospital_id"], self.test_hospital.id)
        self.assertEqual(doc_payload["token_fee"], 60)
        self.assertEqual(doc_payload["department"], "General Medicine")

        res_hosp = self.client.get(f"/hospitals/{self.test_hospital.id}")
        self.assertEqual(res_hosp.status_code, 200)
        self.assertEqual(res_hosp.json()["name"], self.test_hospital.name)

        res_pf = self.client.get("/platform/fee")
        self.assertEqual(res_pf.status_code, 200)
        self.assertIn("platform_fee", res_pf.json())

    def test_02_new_google_account_registration_and_no_duplicates(self):
        claims = {
            "email": "new.android.patient@gmail.com",
            "sub": "google-sub-android-001",
            "name": "Android New Patient",
            "email_verified": True,
        }
        with patch("main.id_token.verify_oauth2_token", return_value=claims):
            res1 = self.client.post(
                "/auth/google",
                json={"credential": "fake-valid-android-id-token", "role": "patient"},
            )
        self.assertEqual(res1.status_code, 200)
        body1 = res1.json()
        self.assertTrue(body1["success"])
        self.assertEqual(body1["role"], "patient")
        self.assertTrue(body1["access_token"])
        self.assertTrue(body1["refresh_token"])
        pid1 = body1["patient"]["id"]
        self.created_patient_ids.append(pid1)

        # Second login with same Google account (even uppercase email or via /patients/google-login)
        claims2 = {
            "email": "NEW.ANDROID.PATIENT@gmail.com",
            "sub": "google-sub-android-001",
            "name": "Android New Patient",
            "email_verified": True,
        }
        with patch("main.id_token.verify_oauth2_token", return_value=claims2):
            res2 = self.client.post(
                "/auth/google",
                json={"credential": "fake-valid-android-id-token-2", "role": "patient"},
            )
            res3 = self.client.post(
                "/patients/google-login",
                json={"credential": "fake-valid-android-id-token-3"},
            )
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.json()["patient"]["id"], pid1)
        self.assertEqual(res3.status_code, 200)
        self.assertEqual(res3.json()["patient"]["id"], pid1)

        count = self.db.query(Patient).filter(Patient.google_id == "google-sub-android-001").count()
        self.assertEqual(count, 1)

    def test_03_existing_email_password_account_links_google_and_preserves_history(self):
        unique_suffix = str(int(time.time() * 1000))[-7:]
        existing = Patient(
            full_name="Existing Legacy Patient",
            email=f"legacy.sync.{unique_suffix}@gmail.com",
            phone=f"911{unique_suffix}",
            password=hash_password("SecretPass123!"),
        )
        self.db.add(existing)
        self.db.commit()
        self.db.refresh(existing)
        self.created_patient_ids.append(existing.id)

        tok = Token(
            token_number=7,
            patient_name=existing.full_name,
            patient_email=existing.email,
            patient_phone=existing.phone,
            hospital=self.test_hospital.name,
            department="General Medicine",
            doctor=self.test_doctor.name,
            appointment_date="2026-12-05",
            status="WAITING",
        )
        self.db.add(tok)
        self.db.commit()
        self.db.refresh(tok)
        self.created_token_ids.append(tok.id)

        # Login with email/password works before and after linking
        login_res = self.client.post(
            "/patients/login",
            json={"email": existing.email, "password": "SecretPass123!"},
        )
        self.assertEqual(login_res.status_code, 200)

        claims = {
            "email": existing.email,
            "sub": f"google-sub-legacy-{unique_suffix}",
            "name": "Legacy Google",
            "email_verified": True,
        }
        with patch("main.id_token.verify_oauth2_token", return_value=claims):
            g_res = self.client.post(
                "/auth/google",
                json={"credential": "legacy-google-token", "role": "patient"},
            )
        self.assertEqual(g_res.status_code, 200)
        data = g_res.json()
        self.assertEqual(data["patient"]["id"], existing.id)
        self.assertEqual(data["patient"]["phone"], existing.phone)

        # Email/password login STILL works after Google linking!
        login_res2 = self.client.post(
            "/patients/login",
            json={"email": existing.email, "password": "SecretPass123!"},
        )
        self.assertEqual(login_res2.status_code, 200)

        # Existing booking history is preserved and accessible with Google JWT
        hist_res = self.client.get(
            "/patient/tokens",
            headers={"Authorization": f"Bearer {data['access_token']}"},
        )
        self.assertEqual(hist_res.status_code, 200)
        raw_hist = hist_res.json()
        tokens_list = raw_hist.get("tokens", raw_hist) if isinstance(raw_hist, dict) else raw_hist
        self.assertTrue(any(t["id"] == tok.id for t in tokens_list))

    def test_04_unverified_or_invalid_google_token_rejected(self):
        unverified_claims = {
            "email": "spoof@gmail.com",
            "sub": "google-sub-spoof",
            "name": "Spoofer",
            "email_verified": False,
        }
        with patch("main.id_token.verify_oauth2_token", return_value=unverified_claims):
            res_unverified = self.client.post(
                "/auth/google",
                json={"credential": "unverified-token", "role": "patient"},
            )
        self.assertEqual(res_unverified.status_code, 401)

        with patch("main.id_token.verify_oauth2_token", side_effect=ValueError("Invalid token")):
            res_invalid = self.client.post(
                "/auth/google",
                json={"credential": "tampered-token", "role": "patient"},
            )
        self.assertEqual(res_invalid.status_code, 401)

    def test_05_payment_verify_creates_token_and_instant_idempotency(self):
        from unittest.mock import MagicMock
        import main as app_main

        unique_suffix = str(int(time.time() * 1000))[-7:]
        patient = Patient(
            full_name="Fast Pay Patient",
            email=f"fastpay.{unique_suffix}@gmail.com",
            phone=f"922{unique_suffix}",
            password=hash_password("FastPay123!"),
        )
        self.db.add(patient)
        self.db.commit()
        self.db.refresh(patient)
        self.created_patient_ids.append(patient.id)

        jwt_tok = app_main.create_access_token(user_id=patient.id, role="patient")
        order_id = f"qarovia_{self.test_hospital.id}_{unique_suffix}"
        pay_id = f"cf_pay_{unique_suffix}"
        pf_val = int(round(float(app_main.get_current_platform_fee(self.db))))
        expected_total = float(self.test_doctor.token_fee + pf_val)

        def mock_cf_get(url, *args, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("/payments"):
                resp.json.return_value = [{
                    "cf_payment_id": pay_id,
                    "payment_status": "SUCCESS",
                    "payment_amount": expected_total,
                    "payment_currency": "INR",
                }]
            else:
                resp.json.return_value = {
                    "order_id": order_id,
                    "order_status": "PAID",
                    "order_amount": expected_total,
                    "order_currency": "INR",
                    "customer_details": {"customer_id": str(patient.id)},
                    "order_tags": {
                        "hospital_id": str(self.test_hospital.id),
                        "doctor_id": str(self.test_doctor.id),
                    },
                }
            return resp

        with patch("main.requests.get", side_effect=mock_cf_get) as mock_get:
            res1 = self.client.post(
                "/payments/verify",
                headers={"Authorization": f"Bearer {jwt_tok}"},
                json={
                    "patient_name": patient.full_name,
                    "booking_for": "self",
                    "hospital": self.test_hospital.name,
                    "department": self.test_doctor.department,
                    "doctor": self.test_doctor.name,
                    "appointment_date": str(app_main.get_ist_today()),
                    "cashfree_order_id": order_id,
                },
            )
            self.assertEqual(mock_get.call_count, 2)

        self.assertEqual(res1.status_code, 200, res1.text)
        body1 = res1.json()
        self.assertTrue(body1["success"])
        self.assertIn("token", body1)
        tok_id = body1["token"]["id"]
        self.created_token_ids.append(tok_id)
        self.assertGreaterEqual(body1["token"]["token_number"], 1)

        # Second verify must hit instant DB fast-path (0 external Cashfree calls)
        with patch("main.requests.get", side_effect=AssertionError("Cashfree should not be called on cached token")):
            res2 = self.client.post(
                "/payments/verify",
                headers={"Authorization": f"Bearer {jwt_tok}"},
                json={"cashfree_order_id": order_id},
            )
        self.assertEqual(res2.status_code, 200, res2.text)
        self.assertEqual(res2.json()["token"]["id"], tok_id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
