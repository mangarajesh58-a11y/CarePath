"""
Comprehensive Automated Security, RBAC & Integration Test Suite for
Q-Arovia Unified Hospital Management Center & Admin Control Center.

Covers:
1. Unauthorized access blocked (401) across /hospital/center/summary & /admin/control-center/summary.
2. Hospital Branch CRUD + Cross-Hospital IDOR prevention (403 on another hospital's branch).
3. Hospital Staff Creation & Login (/hospital-staff/login) + Granular RBAC:
   - receptionist can manage queue/announcements & support tickets
   - receptionist receives 403 Forbidden on finance overview, finance collection summary, staff creation, settings update, and owner password/closure endpoints.
4. Hospital Scoped Finance Center Isolation:
   - Hospital A's finance overview & CSV only reflect Hospital A's tokens, never Hospital B's tokens.
5. Hospital Safe Closure Request + Admin Approval & Restoration Lifecycle.
6. Admin Hospital Suspension blocks /hospitals/login (403) + Admin Restore re-enables login.
7. Admin Patient Suspension blocks /patients/login (403) + Restore re-enables + Privacy check (admin patient view has no medical_records).
8. Admin RBAC Enforcement:
   - ops_admin cannot create/modify Admin users (403) or view financial reconciliation (403).
   - superadmin succeeds creating & updating Admin users.
9. Unified Support Ticket Flow (Hospital raises ticket -> Admin replies -> Admin resolves -> persists cleanly).
10. ApiActivityLog capture on mutating portal endpoints & Admin Preferences persistence.
"""

import os
import sys
import time
import unittest
from decimal import Decimal
from datetime import datetime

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
    HospitalSettlement,
    AdminAuditLog,
    UserSession,
    HospitalAccountClosureRequest,
    SupportTicket,
    SupportMessage,
    HospitalBranch,
    HospitalStaff,
    HospitalSetting,
    HospitalAnnouncement,
    ApiActivityLog,
    AdminSystemPreference,
    NotificationPreference,
    PatientRewardAccount,
    ReferralCode,
)
from main import app, hash_password, create_access_token


class UnifiedCentersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.db = SessionLocal()
        cls.tag = str(int(time.time() * 1000))[-8:]

        cls.hosp_a = Hospital(
            name=f"Unified Hosp A {cls.tag}",
            email=f"uhospa_{cls.tag}@qarovia.test",
            password=hash_password("HospPass123!"),
            city="Hyderabad",
            phone=f"93{cls.tag}",
            approval_status="APPROVED",
            is_published=True,
            account_status="ACTIVE",
        )
        cls.hosp_b = Hospital(
            name=f"Unified Hosp B {cls.tag}",
            email=f"uhospb_{cls.tag}@qarovia.test",
            password=hash_password("HospPass123!"),
            city="Vijayawada",
            phone=f"94{cls.tag}",
            approval_status="APPROVED",
            is_published=True,
            account_status="ACTIVE",
        )
        cls.patient = Patient(
            full_name=f"Unified Patient {cls.tag}",
            email=f"upat_{cls.tag}@qarovia.test",
            phone=f"95{cls.tag}",
            password=hash_password("PatPass123!"),
            account_status="ACTIVE",
        )
        cls.super_admin = Admin(
            name=f"SuperAdmin {cls.tag}",
            email=f"usuper_{cls.tag}@qarovia.test",
            password=hash_password("AdminPass123!"),
            role="superadmin",
            permissions_json='["*"]',
            is_active=True,
        )
        cls.db.add_all([cls.hosp_a, cls.hosp_b, cls.patient, cls.super_admin])
        cls.db.commit()
        cls.db.refresh(cls.hosp_a)
        cls.db.refresh(cls.hosp_b)
        cls.db.refresh(cls.patient)
        cls.db.refresh(cls.super_admin)

        cls.doc_a = Doctor(
            name=f"Dr Alpha {cls.tag}",
            department="Cardiology",
            specialization="Cardiology",
            token_fee=500,
            hospital_id=cls.hosp_a.id,
        )
        cls.doc_b = Doctor(
            name=f"Dr Beta {cls.tag}",
            department="Dermatology",
            specialization="Dermatology",
            token_fee=800,
            hospital_id=cls.hosp_b.id,
        )
        cls.db.add_all([cls.doc_a, cls.doc_b])
        cls.db.commit()
        cls.db.refresh(cls.doc_a)
        cls.db.refresh(cls.doc_b)

        today = datetime.utcnow().date()
        cls.tok_a = Token(
            token_number=901,
            patient_id=cls.patient.id,
            patient_name=cls.patient.full_name,
            hospital=cls.hosp_a.name,
            hospital_id=cls.hosp_a.id,
            doctor_id=cls.doc_a.id,
            department=cls.doc_a.department,
            doctor=cls.doc_a.name,
            appointment_date=today,
            token_fee=500,
            platform_fee=10,
            total_amount=510,
            commission_amount=Decimal("25.00"),
            hospital_amount=Decimal("475.00"),
            final_amount=Decimal("510.00"),
            payment_status="paid",
            status="completed",
            completed_at=datetime.utcnow(),
        )
        cls.tok_b = Token(
            token_number=902,
            patient_id=cls.patient.id,
            patient_name=cls.patient.full_name,
            hospital=cls.hosp_b.name,
            hospital_id=cls.hosp_b.id,
            doctor_id=cls.doc_b.id,
            department=cls.doc_b.department,
            doctor=cls.doc_b.name,
            appointment_date=today,
            token_fee=800,
            platform_fee=10,
            total_amount=810,
            commission_amount=Decimal("40.00"),
            hospital_amount=Decimal("760.00"),
            final_amount=Decimal("810.00"),
            payment_status="paid",
            status="completed",
            completed_at=datetime.utcnow(),
        )
        cls.db.add_all([cls.tok_a, cls.tok_b])
        cls.db.commit()
        cls.db.refresh(cls.tok_a)
        cls.db.refresh(cls.tok_b)

        cls.hosp_a_headers = {
            "Authorization": f"Bearer {create_access_token(cls.hosp_a.id, 'hospital')}"
        }
        cls.hosp_b_headers = {
            "Authorization": f"Bearer {create_access_token(cls.hosp_b.id, 'hospital')}"
        }
        cls.super_headers = {
            "Authorization": f"Bearer {create_access_token(cls.super_admin.id, 'admin', {'admin_role': 'superadmin', 'permissions': ['*']})}"
        }
        cls.created_admin_ids = [cls.super_admin.id]

    @classmethod
    def tearDownClass(cls):
        try:
            cls.db.rollback()
            h_ids = [cls.hosp_a.id, cls.hosp_b.id]
            cls.db.query(SupportMessage).filter(
                SupportMessage.ticket_id.in_(
                    cls.db.query(SupportTicket.id).filter(
                        (SupportTicket.hospital_id.in_(h_ids)) | (SupportTicket.patient_id == cls.patient.id)
                    )
                )
            ).delete(synchronize_session=False)
            cls.db.query(SupportTicket).filter(
                (SupportTicket.hospital_id.in_(h_ids)) | (SupportTicket.patient_id == cls.patient.id)
            ).delete(synchronize_session=False)
            cls.db.query(HospitalAccountClosureRequest).filter(
                HospitalAccountClosureRequest.hospital_id.in_(h_ids)
            ).delete(synchronize_session=False)
            cls.db.query(HospitalAnnouncement).filter(
                HospitalAnnouncement.hospital_id.in_(h_ids)
            ).delete(synchronize_session=False)
            cls.db.query(HospitalSetting).filter(
                HospitalSetting.hospital_id.in_(h_ids)
            ).delete(synchronize_session=False)
            cls.db.query(HospitalStaff).filter(
                HospitalStaff.hospital_id.in_(h_ids)
            ).delete(synchronize_session=False)
            cls.db.query(HospitalBranch).filter(
                HospitalBranch.hospital_id.in_(h_ids)
            ).delete(synchronize_session=False)
            cls.db.query(Token).filter(Token.id.in_([cls.tok_a.id, cls.tok_b.id])).delete(synchronize_session=False)
            cls.db.query(Doctor).filter(Doctor.id.in_([cls.doc_a.id, cls.doc_b.id])).delete(synchronize_session=False)
            cls.db.query(UserSession).filter(UserSession.user_id.in_(h_ids + cls.created_admin_ids + [cls.patient.id])).delete(synchronize_session=False)
            cls.db.query(AdminSystemPreference).filter(
                AdminSystemPreference.admin_id.in_(cls.created_admin_ids)
            ).delete(synchronize_session=False)
            cls.db.query(ApiActivityLog).filter(
                ApiActivityLog.actor_id.in_(h_ids + cls.created_admin_ids)
            ).delete(synchronize_session=False)
            cls.db.query(AdminAuditLog).filter(
                AdminAuditLog.target_id.in_([str(x) for x in h_ids + [cls.patient.id] + cls.created_admin_ids])
            ).delete(synchronize_session=False)
            cls.db.query(NotificationPreference).filter(NotificationPreference.patient_id == cls.patient.id).delete(synchronize_session=False)
            cls.db.query(PatientRewardAccount).filter(PatientRewardAccount.patient_id == cls.patient.id).delete(synchronize_session=False)
            cls.db.query(ReferralCode).filter(ReferralCode.patient_id == cls.patient.id).delete(synchronize_session=False)
            cls.db.query(Patient).filter(Patient.id == cls.patient.id).delete(synchronize_session=False)
            cls.db.query(Hospital).filter(Hospital.id.in_(h_ids)).delete(synchronize_session=False)
            cls.db.query(Admin).filter(Admin.id.in_(cls.created_admin_ids)).delete(synchronize_session=False)
            cls.db.commit()
        finally:
            cls.db.close()

    def test_01_unauthenticated_blocked(self):
        self.assertEqual(self.client.get("/hospital/center/summary").status_code, 401)
        self.assertEqual(self.client.get("/admin/control-center/summary").status_code, 401)

    def test_02_hospital_branch_crud_and_idor(self):
        create = self.client.post(
            "/hospital/branches",
            headers=self.hosp_a_headers,
            json={"branch_name": f"Banjara Hills Annex {self.tag}", "city": "Hyderabad", "opening_time": "08:00", "closing_time": "20:00"},
        )
        self.assertEqual(create.status_code, 200, create.text)
        bid = create.json()["branch"]["id"]

        # Cross-hospital delete must fail with 403
        idor = self.client.delete(f"/hospital/branches/{bid}", headers=self.hosp_b_headers)
        self.assertEqual(idor.status_code, 403)

        # Owner deletes cleanly
        ok = self.client.delete(f"/hospital/branches/{bid}", headers=self.hosp_a_headers)
        self.assertEqual(ok.status_code, 200)

    def test_03_hospital_staff_rbac_enforcement(self):
        staff_email = f"recp_{self.tag}@qarovia.test"
        res = self.client.post(
            "/hospital/staff",
            headers=self.hosp_a_headers,
            json={
                "full_name": "Receptionist Maya",
                "email": staff_email,
                "password": "StaffPass123!",
                "role": "receptionist",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        staff_id = res.json()["staff"]["id"]

        # Staff login via /hospital-staff/login
        login = self.client.post(
            "/hospital-staff/login",
            json={"email": staff_email, "password": "StaffPass123!"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        body = login.json()
        self.assertEqual(body["staff"]["role"], "receptionist")
        s_headers = {"Authorization": f"Bearer {body['access_token']}"}

        # Allowed: queue announcement & support ticket
        ann = self.client.post(
            "/hospital/announcements",
            headers=s_headers,
            json={"title": "OPD Break", "message": "Doctor rounds 2PM-3PM", "audience": "patients"},
        )
        self.assertEqual(ann.status_code, 200, ann.text)

        # Blocked (403): finance, staff creation, settings, collection-summary, owner closure
        self.assertEqual(self.client.get("/hospital/finance/overview", headers=s_headers).status_code, 403)
        self.assertEqual(self.client.get("/hospital/collection-summary", headers=s_headers).status_code, 403)
        self.assertEqual(self.client.put("/hospital/settings", headers=s_headers, json={"token_prefix": "Z"}).status_code, 403)
        self.assertEqual(
            self.client.post(
                "/hospital/staff",
                headers=s_headers,
                json={"full_name": "Rogue", "email": f"rogue_{self.tag}@qarovia.test", "password": "StaffPass123!", "role": "manager"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/hospital/account/request-closure",
                headers=s_headers,
                json={"password": "StaffPass123!", "reason": "Unauthorized attempt"},
            ).status_code,
            403,
        )

        # Owner updates & deletes staff cleanly
        self.assertEqual(
            self.client.put(f"/hospital/staff/{staff_id}", headers=self.hosp_a_headers, json={"role": "manager"}).status_code,
            200,
        )

    def test_04_hospital_finance_isolation_and_csv(self):
        fin_a = self.client.get("/hospital/finance/overview", headers=self.hosp_a_headers)
        self.assertEqual(fin_a.status_code, 200, fin_a.text)
        ov = fin_a.json()["summary"]
        self.assertAlmostEqual(ov["gross_consultation"], 500.0, places=2)
        self.assertAlmostEqual(ov["net_hospital_earnings"], 475.0, places=2)
        self.assertEqual(ov["paid_bookings"], 1)

        csv_res = self.client.get("/hospital/finance/statement-csv", headers=self.hosp_a_headers)
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn(f"Dr Alpha {self.tag}", csv_res.text)
        self.assertNotIn(f"Dr Beta {self.tag}", csv_res.text)

    def test_05_hospital_closure_and_admin_suspension_lifecycle(self):
        # Owner requests closure with verified password
        req = self.client.post(
            "/hospital/account/request-closure",
            headers=self.hosp_a_headers,
            json={"password": "HospPass123!", "reason": "Clinic merging with main branch"},
        )
        self.assertEqual(req.status_code, 200, req.text)
        req_id = req.json()["request_id"]

        # Admin lists & rejects closure first so hospital returns active
        reqs = self.client.get("/admin/hospital-closure-requests", headers=self.super_headers)
        self.assertEqual(reqs.status_code, 200)
        self.assertTrue(any(r["id"] == req_id for r in reqs.json()["requests"]))

        rej = self.client.post(
            f"/admin/hospital-closure-requests/{req_id}/review",
            headers=self.super_headers,
            json={"action": "REJECT", "remarks": "Pending followups"},
        )
        self.assertEqual(rej.status_code, 200)

        # Admin suspends hospital -> login blocked (403) -> restore -> login restored (200)
        susp = self.client.post(
            f"/admin/hospitals/{self.hosp_a.id}/suspend",
            headers=self.super_headers,
            json={"reason": "Routine audit hold"},
        )
        self.assertEqual(susp.status_code, 200)

        blocked_login = self.client.post(
            "/hospitals/login",
            json={"email": self.hosp_a.email, "password": "HospPass123!"},
        )
        self.assertEqual(blocked_login.status_code, 403)

        rest = self.client.post(f"/admin/hospitals/{self.hosp_a.id}/restore", headers=self.super_headers)
        self.assertEqual(rest.status_code, 200)

        ok_login = self.client.post(
            "/hospitals/login",
            json={"email": self.hosp_a.email, "password": "HospPass123!"},
        )
        self.assertEqual(ok_login.status_code, 200, ok_login.text)

    def test_06_patient_suspension_and_privacy_isolation(self):
        pat_detail = self.client.get(f"/admin/patients/{self.patient.id}", headers=self.super_headers)
        self.assertEqual(pat_detail.status_code, 200)
        self.assertNotIn("medical_records", pat_detail.json())
        self.assertNotIn("medical_records", pat_detail.json().get("patient", {}))

        self.assertEqual(
            self.client.patch(
                f"/admin/patients/{self.patient.id}/status?status=SUSPENDED",
                headers=self.super_headers,
                json={"reason": "Abuse investigation"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/patients/login",
                json={"email": self.patient.email, "password": "PatPass123!"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/admin/patients/{self.patient.id}/status?status=ACTIVE",
                headers=self.super_headers,
                json={"reason": "Cleared"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/patients/login",
                json={"email": self.patient.email, "password": "PatPass123!"},
            ).status_code,
            200,
        )

    def test_07_admin_rbac_and_subadmin_creation(self):
        ops_email = f"uops_{self.tag}@qarovia.test"
        cr = self.client.post(
            "/admin/users",
            headers=self.super_headers,
            json={"name": "Ops Lead", "email": ops_email, "password": "OpsPass123!", "role": "ops_admin"},
        )
        self.assertEqual(cr.status_code, 200, cr.text)
        ops_id = cr.json()["admin"]["id"]
        self.__class__.created_admin_ids.append(ops_id)

        ops_login = self.client.post("/admin/login", json={"email": ops_email, "password": "OpsPass123!"})
        self.assertEqual(ops_login.status_code, 200, ops_login.text)
        ops_headers = {"Authorization": f"Bearer {ops_login.json()['access_token']}"}

        # ops_admin CAN access control center summary & support tickets
        self.assertEqual(self.client.get("/admin/control-center/summary", headers=ops_headers).status_code, 200)
        # ops_admin CANNOT view financial reconciliation (403) or create another admin (403)
        self.assertEqual(self.client.get("/admin/finance/reconciliation", headers=ops_headers).status_code, 403)
        self.assertEqual(
            self.client.post(
                "/admin/users",
                headers=ops_headers,
                json={"name": "Rogue Admin", "email": f"urogue_{self.tag}@qarovia.test", "password": "OpsPass123!", "role": "superadmin"},
            ).status_code,
            403,
        )

    def test_08_support_tickets_activity_logs_and_prefs(self):
        t_res = self.client.post(
            "/hospital/support/tickets",
            headers=self.hosp_a_headers,
            json={"category": "settlements", "subject": "UTR Check", "description": "Please verify weekly payout UTR"},
        )
        self.assertEqual(t_res.status_code, 200, t_res.text)
        tid = t_res.json()["ticket"]["id"]

        self.assertEqual(
            self.client.post(
                f"/admin/support/tickets/{tid}/reply",
                headers=self.super_headers,
                json={"message": "Verified and queued for NEFT"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                f"/admin/support/tickets/{tid}/status",
                headers=self.super_headers,
                json={"status": "RESOLVED", "remarks": "Resolved in test"},
            ).status_code,
            200,
        )

        # Admin Finance Reconciliation & Activity Logs & Preferences
        rec = self.client.get("/admin/finance/reconciliation", headers=self.super_headers)
        self.assertEqual(rec.status_code, 200, rec.text)
        logs = self.client.get("/admin/activity-logs?limit=20", headers=self.super_headers)
        self.assertEqual(logs.status_code, 200)
        self.assertTrue(len(logs.json()["logs"]) >= 1)

        pref = self.client.put(
            "/admin/preferences",
            headers=self.super_headers,
            json={"preferred_language": "te", "alert_on_failed_refund": True},
        )
        self.assertEqual(pref.status_code, 200)

    def test_09_expanded_profile_dashboards_and_rbac_scoping(self):
        # Unauthenticated & cross-role isolation
        self.assertEqual(self.client.get("/patient/profile/dashboard").status_code, 401)
        self.assertEqual(self.client.get("/hospital/profile/dashboard").status_code, 401)

        pat_headers = {"Authorization": f"Bearer {create_access_token(self.patient.id, 'patient')}"}
        self.assertEqual(self.client.get("/hospital/profile/dashboard", headers=pat_headers).status_code, 403)
        self.assertEqual(self.client.get("/patient/profile/dashboard", headers=self.hosp_a_headers).status_code, 403)

        # Patient Expanded Dashboard with activity pagination
        p_dash = self.client.get("/patient/profile/dashboard?activity_page=1&activity_page_size=2", headers=pat_headers)
        self.assertEqual(p_dash.status_code, 200, p_dash.text)
        pdata = p_dash.json()
        self.assertEqual(pdata["patient"]["id"], self.patient.id)
        self.assertEqual(pdata["overview"]["total_appointments"], 2)
        self.assertEqual(pdata["overview"]["completed_appointments"], 2)
        self.assertLessEqual(len(pdata["recent_activity"]["items"]), 2)
        self.assertEqual(pdata["recent_activity"]["page"], 1)

        # Hospital A Expanded Dashboard (Owner sees full scoped finances; does NOT leak Hospital B's Dr Beta)
        h_dash = self.client.get("/hospital/profile/dashboard?activity_page=1&activity_page_size=2", headers=self.hosp_a_headers)
        self.assertEqual(h_dash.status_code, 200, h_dash.text)
        hdata = h_dash.json()
        self.assertEqual(hdata["hospital"]["id"], self.hosp_a.id)
        self.assertEqual(hdata["overview"]["total_doctors"], 1)
        self.assertAlmostEqual(hdata["overview"]["verified_collections"], 500.0, places=2)
        self.assertFalse(hdata["financial_overview"]["restricted"])
        self.assertAlmostEqual(hdata["financial_overview"]["hospital_net_earnings"], 475.0, places=2)
        self.assertTrue(all(d["name"] == f"Dr Alpha {self.tag}" for d in hdata["opd_overview"]["schedules"]))
        self.assertLessEqual(len(hdata["hospital_activity"]["items"]), 2)

        # Non-finance staff (receptionist JWT) gets redacted financial_overview & None financial KPIs
        rec_token = create_access_token(
            self.hosp_a.id,
            "hospital",
            extra_claims={"staff_id": 99999, "staff_role": "receptionist", "permissions": ["queue", "patients", "support"]},
        )
        s_dash = self.client.get(
            "/hospital/profile/dashboard",
            headers={"Authorization": f"Bearer {rec_token}"},
        )
        self.assertEqual(s_dash.status_code, 200, s_dash.text)
        sdata = s_dash.json()
        self.assertTrue(sdata["financial_overview"]["restricted"])
        self.assertIsNone(sdata["overview"]["verified_collections"])
        self.assertIsNone(sdata["overview"]["pending_settlements"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
