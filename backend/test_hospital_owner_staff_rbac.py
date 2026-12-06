"""
Q-Arovia Hospital Owner & Hospital Staff Role RBAC Verification Suite
Covers all 15 required security, queue, CRUD, refresh, WebSocket, and isolation scenarios.
"""

import os
import sys
import uuid
import time
import unittest
from datetime import datetime, timedelta

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from database import SessionLocal
from models import (
    AdminAuditLog,
    Doctor,
    Hospital,
    HospitalBranch,
    HospitalSetting,
    HospitalStaff,
    Patient,
    Token,
    UserSession,
)
from main import (
    app,
    create_access_token,
    hash_password,
    _LOGIN_ATTEMPTS,
)


class HospitalOwnerStaffRbacTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.db = SessionLocal()
        cls.tag = f"{int(time.time())}_{uuid.uuid4().hex[:6]}"
        _LOGIN_ATTEMPTS.clear()

        cls.owner_email = f"owner_a_{cls.tag}@example.com"
        cls.owner_pwd = "OwnerPass123!"
        cls.hosp_a = Hospital(
            name=f"RBAC Hospital A {cls.tag}",
            email=cls.owner_email,
            phone="9000001101",
            city="Hyderabad",
            address="10 Health Rd",
            token_fee=100,
            daily_token_limit=100,
            password=hash_password(cls.owner_pwd),
            approval_status="APPROVED",
            is_published=True,
            is_deleted=False,
            account_status="ACTIVE",
            payment_account_number="123456789012",
            payment_ifsc="HDFC0001234",
            payment_upi="hosp_a@hdfcbank",
        )
        cls.hosp_b = Hospital(
            name=f"RBAC Hospital B {cls.tag}",
            email=f"owner_b_{cls.tag}@example.com",
            phone="9000001102",
            city="Chennai",
            address="20 Care Ave",
            token_fee=150,
            daily_token_limit=100,
            password=hash_password("OwnerBPass123!"),
            approval_status="APPROVED",
            is_published=True,
            is_deleted=False,
            account_status="ACTIVE",
            payment_account_number="987654321098",
            payment_ifsc="ICIC0004321",
        )
        cls.db.add_all([cls.hosp_a, cls.hosp_b])
        cls.db.commit()
        cls.db.refresh(cls.hosp_a)
        cls.db.refresh(cls.hosp_b)

        cls.doc_a = Doctor(
            hospital_id=cls.hosp_a.id,
            name=f"Dr OwnerA {cls.tag}",
            department="General Medicine",
            specialization="Physician",
            room_number="101",
            token_fee=100,
            is_available=True,
        )
        cls.doc_b = Doctor(
            hospital_id=cls.hosp_b.id,
            name=f"Dr OtherB {cls.tag}",
            department="Cardiology",
            room_number="202",
            token_fee=150,
            is_available=True,
        )
        cls.db.add_all([cls.doc_a, cls.doc_b])

        cls.patient = Patient(
            full_name=f"RBAC Patient {cls.tag}",
            email=f"pat_{cls.tag}@example.com",
            phone=f"98765{str(int(time.time()))[-5:]}",
            password=hash_password("PatPass123!"),
        )
        cls.db.add(cls.patient)
        cls.db.commit()
        cls.db.refresh(cls.doc_a)
        cls.db.refresh(cls.doc_b)
        cls.db.refresh(cls.patient)

        cls.owner_token = None
        cls.staff1_email = f"staff1_{cls.tag}@example.com"
        cls.staff2_email = f"staff2_{cls.tag}@example.com"
        cls.staff1_pwd = "StaffOnePass123!"
        cls.staff1_new_pwd = "StaffOneNew999!"
        cls.staff1_id = None
        cls.staff2_id = None
        cls.staff1_token = None
        cls.staff1_refresh = None

    @classmethod
    def tearDownClass(cls):
        try:
            _LOGIN_ATTEMPTS.clear()
            hosp_ids = [cls.hosp_a.id, cls.hosp_b.id]
            staff_ids = [
                r[0]
                for r in cls.db.query(HospitalStaff.id)
                .filter(HospitalStaff.hospital_id.in_(hosp_ids))
                .all()
            ]
            cls.db.query(Token).filter(Token.hospital_id.in_(hosp_ids)).delete(synchronize_session=False)
            cls.db.query(Doctor).filter(Doctor.hospital_id.in_(hosp_ids)).delete(synchronize_session=False)
            cls.db.query(HospitalBranch).filter(HospitalBranch.hospital_id.in_(hosp_ids)).delete(synchronize_session=False)
            cls.db.query(HospitalSetting).filter(HospitalSetting.hospital_id.in_(hosp_ids)).delete(synchronize_session=False)
            cls.db.query(HospitalStaff).filter(HospitalStaff.hospital_id.in_(hosp_ids)).delete(synchronize_session=False)
            cls.db.query(UserSession).filter(UserSession.user_id.in_(hosp_ids), UserSession.role == "hospital").delete(synchronize_session=False)
            cls.db.query(UserSession).filter(UserSession.user_id == cls.patient.id, UserSession.role == "patient").delete(synchronize_session=False)
            if staff_ids:
                cls.db.query(AdminAuditLog).filter(
                    AdminAuditLog.target_type == "hospital_staff",
                    AdminAuditLog.target_id.in_([str(s) for s in staff_ids]),
                ).delete(synchronize_session=False)
            cls.db.query(Patient).filter(Patient.id == cls.patient.id).delete(synchronize_session=False)
            cls.db.query(Hospital).filter(Hospital.id.in_(hosp_ids)).delete(synchronize_session=False)
            cls.db.commit()
        finally:
            cls.db.close()

    def setUp(self):
        _LOGIN_ATTEMPTS.clear()

    def _owner_headers(self):
        return {"Authorization": f"Bearer {self.__class__.owner_token}"}

    def _staff_headers(self):
        return {"Authorization": f"Bearer {self.__class__.staff1_token}"}

    def test_01_owner_login_and_legacy_owner_compatibility(self):
        res = self.client.post(
            "/hospitals/login",
            json={"email": self.owner_email, "password": self.owner_pwd},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body.get("account_role"), "hospital_owner")
        self.assertIn("access_token", body)
        self.assertNotIn("password", body["hospital"])
        self.__class__.owner_token = body["access_token"]

        # /hospitals/me reflects hospital_owner and finance info
        me = self.client.get("/hospitals/me", headers=self._owner_headers())
        self.assertEqual(me.status_code, 200, me.text)
        self.assertEqual(me.json().get("account_role"), "hospital_owner")
        self.assertFalse(me.json().get("is_staff"))
        self.assertEqual(me.json().get("payment_account_number"), "123456789012")

        # Legacy owner JWT without account_role claim continues working
        legacy_owner_jwt = create_access_token(self.hosp_a.id, "hospital")
        me_legacy = self.client.get("/hospitals/me", headers={"Authorization": f"Bearer {legacy_owner_jwt}"})
        self.assertEqual(me_legacy.status_code, 200, me_legacy.text)
        self.assertEqual(me_legacy.json().get("account_role"), "hospital_owner")

    def test_02_owner_manages_profile_and_doctors(self):
        # Update hospital profile
        up_h = self.client.put(
            f"/hospitals/{self.hosp_a.id}",
            headers=self._owner_headers(),
            json={"city": "Hyderabad", "daily_token_limit": 120},
        )
        self.assertEqual(up_h.status_code, 200, up_h.text)

        # Create, update, toggle-availability, and delete temporary doctor
        c_doc = self.client.post(
            "/doctors",
            headers=self._owner_headers(),
            json={
                "hospital_id": self.hosp_a.id,
                "name": f"Dr Temp {self.tag}",
                "department": "Orthopedics",
                "room_number": "305",
                "token_fee": 200,
                "is_available": True,
            },
        )
        self.assertEqual(c_doc.status_code, 200, c_doc.text)
        temp_doc_id = c_doc.json()["doctor"]["id"]

        u_doc = self.client.patch(
            f"/doctors/{temp_doc_id}",
            headers=self._owner_headers(),
            json={"room_number": "306", "token_fee": 220},
        )
        self.assertEqual(u_doc.status_code, 200, u_doc.text)
        self.assertEqual(u_doc.json()["doctor"]["room_number"], "306")

        t_doc = self.client.post(
            f"/doctors/{temp_doc_id}/toggle-availability",
            headers=self._owner_headers(),
        )
        self.assertEqual(t_doc.status_code, 200, t_doc.text)

        d_doc = self.client.delete(
            f"/doctors/{temp_doc_id}",
            headers=self._owner_headers(),
        )
        self.assertEqual(d_doc.status_code, 200, d_doc.text)

    def test_03_owner_creates_multiple_staff_with_validation_and_audit(self):
        # Invalid email rejected (400)
        bad_email = self.client.post(
            "/hospital/staff",
            headers=self._owner_headers(),
            json={
                "full_name": "Bad Email Staff",
                "email": "not-an-email",
                "password": "StaffPass123!",
                "confirm_password": "StaffPass123!",
            },
        )
        self.assertEqual(bad_email.status_code, 400, bad_email.text)

        # Password mismatch rejected (400)
        mismatch = self.client.post(
            "/hospital/staff",
            headers=self._owner_headers(),
            json={
                "full_name": "Mismatch Staff",
                "email": self.staff1_email,
                "password": "StaffPass123!",
                "confirm_password": "DifferentPass123!",
            },
        )
        self.assertEqual(mismatch.status_code, 400, mismatch.text)

        # Create Staff 1 (defaults to role hospital_staff, auto-linked to hosp_a)
        s1 = self.client.post(
            "/hospital/staff",
            headers=self._owner_headers(),
            json={
                "full_name": "Front Desk One",
                "email": self.staff1_email,
                "password": self.staff1_pwd,
                "confirm_password": self.staff1_pwd,
            },
        )
        self.assertEqual(s1.status_code, 200, s1.text)
        s1_data = s1.json()["staff"]
        self.assertEqual(s1_data["role"], "hospital_staff")
        self.assertNotIn("password", s1_data)
        self.assertNotIn("password_hash", s1_data)
        self.__class__.staff1_id = s1_data["id"]

        # Duplicate email rejected (409)
        dup = self.client.post(
            "/hospital/staff",
            headers=self._owner_headers(),
            json={
                "full_name": "Dup Staff",
                "email": self.staff1_email.upper(),
                "password": self.staff1_pwd,
                "confirm_password": self.staff1_pwd,
            },
        )
        self.assertEqual(dup.status_code, 409, dup.text)

        # Owner email cannot be reused as staff email
        owner_dup = self.client.post(
            "/hospital/staff",
            headers=self._owner_headers(),
            json={
                "full_name": "Owner Email Staff",
                "email": self.owner_email,
                "password": self.staff1_pwd,
                "confirm_password": self.staff1_pwd,
            },
        )
        self.assertEqual(owner_dup.status_code, 409, owner_dup.text)

        # Create Staff 2
        s2 = self.client.post(
            "/hospital/staff",
            headers=self._owner_headers(),
            json={
                "full_name": "Queue Counter Two",
                "email": self.staff2_email,
                "password": "StaffTwoPass123!",
                "confirm_password": "StaffTwoPass123!",
            },
        )
        self.assertEqual(s2.status_code, 200, s2.text)
        self.__class__.staff2_id = s2.json()["staff"]["id"]

        # Owner views staff list
        listing = self.client.get("/hospital/staff", headers=self._owner_headers())
        self.assertEqual(listing.status_code, 200, listing.text)
        emails = {row["email"] for row in listing.json()["staff"]}
        self.assertIn(self.staff1_email, emails)
        self.assertIn(self.staff2_email, emails)

        # Audit log created
        audit = (
            self.db.query(AdminAuditLog)
            .filter(
                AdminAuditLog.action == "HOSPITAL_STAFF_CREATED",
                AdminAuditLog.target_id == str(self.__class__.staff1_id),
            )
            .first()
        )
        self.assertIsNotNone(audit)

    def test_04_staff_login_dashboard_and_queue_operations(self):
        # Wrong password rejected (401)
        bad_login = self.client.post(
            "/hospital-staff/login",
            json={"email": self.staff1_email, "password": "WrongPassword999"},
        )
        self.assertEqual(bad_login.status_code, 401, bad_login.text)

        # Valid staff login returns hospital_staff + redacted finance
        res = self.client.post(
            "/hospital-staff/login",
            json={"email": self.staff1_email, "password": self.staff1_pwd},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body.get("account_role"), "hospital_staff")
        self.assertEqual(body["hospital"]["id"], self.hosp_a.id)
        self.assertIsNone(body["hospital"].get("payment_account_number"))
        self.assertIsNone(body["hospital"].get("payment_ifsc"))
        self.assertIsNone(body["hospital"].get("payment_upi"))
        self.__class__.staff1_token = body["access_token"]
        self.__class__.staff1_refresh = body["refresh_token"]

        # /hospitals/me & /hospital/center/summary identify hospital_staff & redact finance
        me = self.client.get("/hospitals/me", headers=self._staff_headers())
        self.assertEqual(me.status_code, 200, me.text)
        self.assertEqual(me.json().get("account_role"), "hospital_staff")
        self.assertTrue(me.json().get("is_staff"))
        self.assertIsNone(me.json().get("payment_account_number"))

        summary = self.client.get("/hospital/center/summary", headers=self._staff_headers())
        self.assertEqual(summary.status_code, 200, summary.text)
        self.assertEqual(summary.json().get("account_role"), "hospital_staff")
        self.assertTrue(summary.json()["actor"]["is_staff"])
        self.assertIsNone(summary.json()["hospital"].get("payment_account_number"))

        # View doctors & queues
        docs = self.client.get(f"/hospitals/{self.hosp_a.id}/doctors", headers=self._staff_headers())
        self.assertEqual(docs.status_code, 200, docs.text)
        self.assertTrue(any(d["id"] == self.doc_a.id for d in docs.json()))

        # Walk-in token creation
        w1 = self.client.post(
            "/hospital/walk-in-tokens",
            headers=self._staff_headers(),
            json={
                "patient_name": "WalkIn Alpha",
                "department": "General Medicine",
                "doctor": self.doc_a.name,
                "patient_phone": "9001122334",
            },
        )
        self.assertEqual(w1.status_code, 200, w1.text)
        tok1_id = w1.json()["token"]["id"]

        w2 = self.client.post(
            "/hospital/walk-in-tokens",
            headers=self._staff_headers(),
            json={
                "patient_name": "WalkIn Beta",
                "department": "General Medicine",
                "doctor": self.doc_a.name,
                "patient_phone": "9001122335",
            },
        )
        self.assertEqual(w2.status_code, 200, w2.text)
        tok2_id = w2.json()["token"]["id"]

        # View tokens
        toks = self.client.get(f"/hospitals/{self.hosp_a.id}/tokens", headers=self._staff_headers())
        self.assertEqual(toks.status_code, 200, toks.text)
        self.assertGreaterEqual(len(toks.json()), 2)

        # Call Next Patient
        nxt = self.client.post(
            f"/next-patient?department=General%20Medicine&doctor={self.doc_a.name}",
            headers=self._staff_headers(),
        )
        self.assertEqual(nxt.status_code, 200, nxt.text)

        # Call & Complete tok1
        c1 = self.client.put(f"/tokens/{tok1_id}/call", headers=self._staff_headers())
        self.assertEqual(c1.status_code, 200, c1.text)
        comp1 = self.client.put(f"/tokens/{tok1_id}/complete", headers=self._staff_headers())
        self.assertEqual(comp1.status_code, 200, comp1.text)
        self.assertEqual(comp1.json()["token"]["status"], "completed")

        # Update token number + Skip tok2
        num2 = self.client.put(
            f"/tokens/{tok2_id}/number",
            headers=self._staff_headers(),
            json={"token_number": 99},
        )
        self.assertEqual(num2.status_code, 200, num2.text)
        skp2 = self.client.put(f"/tokens/{tok2_id}/skip", headers=self._staff_headers())
        self.assertEqual(skp2.status_code, 200, skp2.text)
        self.assertEqual(skp2.json()["token"]["status"], "skipped")

    def test_05_staff_refresh_preserves_staff_role_no_escalation(self):
        ref = self.client.post(
            "/auth/refresh",
            json={"refresh_token": self.staff1_refresh},
        )
        self.assertEqual(ref.status_code, 200, ref.text)
        new_access = ref.json()["access_token"]
        me = self.client.get("/hospitals/me", headers={"Authorization": f"Bearer {new_access}"})
        self.assertEqual(me.status_code, 200, me.text)
        self.assertEqual(me.json().get("account_role"), "hospital_staff")
        self.assertTrue(me.json().get("is_staff"))
        # Update stored tokens for subsequent tests
        self.__class__.staff1_token = new_access
        self.__class__.staff1_refresh = ref.json()["refresh_token"]

    def test_06_staff_blocked_with_403_on_all_owner_and_cross_hospital_routes(self):
        h = self._staff_headers()

        # Hospital profile / location / payment-account / closure / purge
        self.assertEqual(self.client.put(f"/hospitals/{self.hosp_a.id}", headers=h, json={"city": "HackedCity"}).status_code, 403)
        self.assertEqual(self.client.put(f"/hospitals/{self.hosp_a.id}/location?latitude=17.4&longitude=78.4", headers=h).status_code, 403)
        self.assertEqual(self.client.put(f"/hospitals/{self.hosp_a.id}/payment-account", headers=h, json={"payment_upi": "hacker@upi"}).status_code, 403)
        self.assertEqual(self.client.post(f"/hospitals/{self.hosp_a.id}/tokens/purge-expired", headers=h).status_code, 403)
        self.assertEqual(self.client.post(f"/hospitals/{self.hosp_a.id}/closures", headers=h, json={"closure_date": "2030-01-01", "reason": "Test"}).status_code, 403)

        # Doctor create / edit / toggle-availability / leave / delete
        self.assertEqual(
            self.client.post(
                "/doctors",
                headers=h,
                json={"hospital_id": self.hosp_a.id, "name": "Hacker Doc", "department": "ENT"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/hospitals/{self.hosp_a.id}/doctors",
                headers=h,
                json={"name": "Hacker Doc 2", "department": "ENT"},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.patch(f"/doctors/{self.doc_a.id}", headers=h, json={"room_number": "999"}).status_code, 403)
        self.assertEqual(self.client.put(f"/hospitals/{self.hosp_a.id}/doctors/{self.doc_a.id}", headers=h, json={"room_number": "999"}).status_code, 403)
        self.assertEqual(self.client.post(f"/doctors/{self.doc_a.id}/toggle-availability", headers=h).status_code, 403)
        self.assertEqual(self.client.post(f"/hospitals/{self.hosp_a.id}/doctors/{self.doc_a.id}/toggle-availability", headers=h).status_code, 403)
        self.assertEqual(self.client.post(f"/hospitals/{self.hosp_a.id}/doctors/{self.doc_a.id}/leave", headers=h, json={"leave_date": "2030-01-05", "reason": "Test"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/doctors/{self.doc_a.id}", headers=h).status_code, 403)

        # Hospital settings / branches
        self.assertEqual(self.client.put("/hospital/settings", headers=h, json={"token_prefix": "Z"}).status_code, 403)
        self.assertEqual(self.client.post("/hospital/branches", headers=h, json={"branch_name": "Rogue Branch"}).status_code, 403)

        # Staff management (owner only)
        self.assertEqual(self.client.get("/hospital/staff", headers=h).status_code, 403)
        self.assertEqual(
            self.client.post(
                "/hospital/staff",
                headers=h,
                json={"full_name": "Self Esc", "email": f"esc_{self.tag}@example.com", "password": "Password123!"},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.put(f"/hospital/staff/{self.staff1_id}", headers=h, json={"role": "manager", "permissions": ["*"]}).status_code, 403)
        self.assertEqual(self.client.post(f"/hospital/staff/{self.staff2_id}/reset-password", headers=h, json={"new_password": "Password123!"}).status_code, 403)
        self.assertEqual(self.client.delete(f"/hospital/staff/{self.staff2_id}", headers=h).status_code, 403)

        # Finance / collection summary / offers / ads
        self.assertEqual(self.client.get("/hospital/finance/overview", headers=h).status_code, 403)
        self.assertEqual(self.client.get("/hospital/finance/transactions", headers=h).status_code, 403)
        self.assertEqual(self.client.get("/hospital/finance/settlements", headers=h).status_code, 403)
        self.assertEqual(self.client.get("/hospital/finance/statement-csv", headers=h).status_code, 403)
        self.assertEqual(self.client.get(f"/hospitals/{self.hosp_a.id}/collection-summary", headers=h).status_code, 403)
        self.assertEqual(self.client.get("/hospital/offers", headers=h).status_code, 403)
        self.assertEqual(self.client.get("/hospital/offers/overview", headers=h).status_code, 403)
        self.assertEqual(self.client.get(f"/hospitals/{self.hosp_a.id}/ads", headers=h).status_code, 403)

        # Cross-hospital isolation (Hospital B)
        self.assertEqual(self.client.get(f"/hospitals/{self.hosp_b.id}/tokens", headers=h).status_code, 403)
        self.assertEqual(self.client.post(f"/next-patient?hospital_id={self.hosp_b.id}&department=Cardiology&doctor={self.doc_b.name}", headers=h).status_code, 403)

    def test_07_owner_reset_password_and_deactivate_activate_and_ws_rejection(self):
        # Owner resets Staff 1 password
        rst = self.client.post(
            f"/hospital/staff/{self.staff1_id}/reset-password",
            headers=self._owner_headers(),
            json={"new_password": self.staff1_new_pwd, "confirm_password": self.staff1_new_pwd},
        )
        self.assertEqual(rst.status_code, 200, rst.text)

        # Old password rejected, new password works
        self.assertEqual(
            self.client.post("/hospital-staff/login", json={"email": self.staff1_email, "password": self.staff1_pwd}).status_code,
            401,
        )
        relogin = self.client.post("/hospital-staff/login", json={"email": self.staff1_email, "password": self.staff1_new_pwd})
        self.assertEqual(relogin.status_code, 200, relogin.text)
        active_tok = relogin.json()["access_token"]
        active_ref = relogin.json()["refresh_token"]

        # Active staff WebSocket ticket works
        ws_ok = self.client.post("/ws/ticket", headers={"Authorization": f"Bearer {active_tok}"})
        self.assertEqual(ws_ok.status_code, 200, ws_ok.text)

        # Owner deactivates Staff 1
        deact = self.client.put(
            f"/hospital/staff/{self.staff1_id}",
            headers=self._owner_headers(),
            json={"is_active": False},
        )
        self.assertEqual(deact.status_code, 200, deact.text)
        self.assertFalse(deact.json()["is_active"])

        # Deactivated staff cannot log in
        self.assertEqual(
            self.client.post("/hospital-staff/login", json={"email": self.staff1_email, "password": self.staff1_new_pwd}).status_code,
            403,
        )
        # Deactivated staff existing JWT, refresh token, and WebSocket are immediately rejected
        self.assertEqual(self.client.get("/hospitals/me", headers={"Authorization": f"Bearer {active_tok}"}).status_code, 401)
        self.assertEqual(self.client.post("/auth/refresh", json={"refresh_token": active_ref}).status_code, 401)
        self.assertEqual(self.client.post("/ws/ticket", headers={"Authorization": f"Bearer {active_tok}"}).status_code, 401)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(f"/ws/messages?token={active_tok}"):
                pass

        # Re-activate Staff 1 and verify login resumes
        react = self.client.put(
            f"/hospital/staff/{self.staff1_id}",
            headers=self._owner_headers(),
            json={"is_active": True},
        )
        self.assertEqual(react.status_code, 200, react.text)
        self.assertEqual(
            self.client.post("/hospital-staff/login", json={"email": self.staff1_email, "password": self.staff1_new_pwd}).status_code,
            200,
        )

    def test_08_patient_booking_workflow_remains_intact(self):
        pat_jwt = create_access_token(self.patient.id, "patient")
        # Set fee 0 temporarily for /tokens/free test or verify hospital fee > 0 enforcement
        orig_fee = self.hosp_a.token_fee
        self.hosp_a.token_fee = 0
        self.doc_a.token_fee = 0
        self.db.commit()
        try:
            bk = self.client.post(
                "/tokens/free",
                headers={"Authorization": f"Bearer {pat_jwt}"},
                json={
                    "hospital": self.hosp_a.name,
                    "hospital_id": self.hosp_a.id,
                    "patient_name": self.patient.full_name,
                    "patient_phone": self.patient.phone,
                    "department": "General Medicine",
                    "doctor": self.doc_a.name,
                },
            )
            self.assertEqual(bk.status_code, 200, bk.text)
        finally:
            self.hosp_a.token_fee = orig_fee
            self.doc_a.token_fee = orig_fee
            self.db.commit()


if __name__ == "__main__":
    unittest.main(verbosity=2)
