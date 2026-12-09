"""
Q-Arovia Single & Multiple Branch Hospital Account Management System
End-to-End Verification Suite covering all 12 Scenarios:
1. Single-branch hospital registration -> auto Org + Primary Branch + Owner login
2. Single-branch hospital -> owner manages doctors & tokens without creating a branch
3. Single-branch hospital -> owner creates staff -> staff manages tokens only (403 on doctors/profile/finance)
4. Multi-branch hospital -> owner creates Branch 2 (with unique branch_id / branch_code)
5. Multi-branch hospital -> owner creates Branch 2 Manager & Branch 1 Manager (with username & email)
6. Branch 1 Manager login -> restricted to Branch 1 only (cannot access/edit Branch 2 doctors/tokens -> 403)
7. Branch 2 Manager login -> manages Branch 2 doctors, schedule & tokens; blocked on Branch 1, org settings, finance, branch create/delete (403)
8. Branch Manager creates Branch Staff (when can_manage_staff=True), blocked when False (403); cannot create another branch_manager
9. Owner manages & switches across all branches cleanly
10. Same-named doctors & token queues remain 100% isolated per branch
11. Patient branch selection & booking flow isolates doctors & token queues per branch
12. Existing single-branch hospitals remain intact & migrated + Admin overview displays org, branches, managers & staff
"""

import os
import sys
import time
import uuid
import unittest
from datetime import datetime, timedelta

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from fastapi.testclient import TestClient
from database import SessionLocal
from models import (
    Admin,
    AdminAuditLog,
    Doctor,
    DoctorWeeklySchedule,
    Hospital,
    HospitalBranch,
    HospitalOrganization,
    HospitalSetting,
    HospitalStaff,
    Patient,
    RegistrationOTP,
    Token,
    UserSession,
)
from sqlalchemy import text
from main import (
    app,
    create_access_token,
    get_ist_today,
    hash_password,
    _LOGIN_ATTEMPTS,
)


class MultiBranchArchitectureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.db = SessionLocal()
        cls.tag = f"mb_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        _LOGIN_ATTEMPTS.clear()

        cls.patient = Patient(
            full_name=f"Patient {cls.tag}",
            email=f"pat_{cls.tag}@example.com",
            phone=f"99{int(time.time()) % 100000000:08d}"[:10],
            password=hash_password("PatPass123!"),
        )
        cls.admin = Admin(
            name=f"Admin {cls.tag}",
            email=f"adm_{cls.tag}@example.com",
            password=hash_password("AdmPass123!"),
            role="superadmin",
            is_active=True,
        )
        cls.db.add_all([cls.patient, cls.admin])
        cls.db.commit()
        cls.db.refresh(cls.patient)
        cls.db.refresh(cls.admin)

        cls.patient_token = create_access_token(cls.patient.id, "patient")
        cls.admin_token = create_access_token(cls.admin.id, "admin")

        cls.created_hospital_ids = []
        cls.created_org_ids = []
        cls.single_email = f"single_{cls.tag}@example.com"
        cls.single_pwd = "OwnerPass123!"
        cls.single_hosp_id = None
        cls.single_branch1_id = None
        cls.owner_token = None
        cls.branch1_doc_id = None
        cls.branch2_id = None
        cls.branch2_doc_id = None
        cls.mgr1_email = f"mgr1_{cls.tag}@example.com"
        cls.mgr1_user = f"mgr1_{cls.tag}"
        cls.mgr2_email = f"mgr2_{cls.tag}@example.com"
        cls.mgr2_user = f"mgr2_{cls.tag}"
        cls.staff1_email = f"staff1_{cls.tag}@example.com"
        cls.staff1_user = f"staff1_{cls.tag}"
        cls.staff2_email = f"staff2_{cls.tag}@example.com"
        cls.staff2_user = f"staff2_{cls.tag}"
        cls.mgr1_token = None
        cls.mgr2_token = None
        cls.staff1_token = None
        cls.staff2_token = None
        cls.tok_b1_id = None
        cls.tok_b2_id = None

    @classmethod
    def tearDownClass(cls):
        try:
            cls.db.rollback()
            hids = list(cls.created_hospital_ids)
            if hids:
                sids = [r[0] for r in cls.db.query(HospitalStaff.id).filter(HospitalStaff.hospital_id.in_(hids)).all()]
                dids = [r[0] for r in cls.db.query(Doctor.id).filter(Doctor.hospital_id.in_(hids)).all()]
                cls.db.execute(text("DELETE FROM token_sequences WHERE hospital_id = ANY(:hids)"), {"hids": hids}) if "postgresql" in str(cls.db.bind.url) else None
                cls.db.query(Token).filter(Token.hospital_id.in_(hids)).delete(synchronize_session=False)
                if dids:
                    cls.db.query(DoctorWeeklySchedule).filter(DoctorWeeklySchedule.doctor_id.in_(dids)).delete(synchronize_session=False)
                cls.db.query(Doctor).filter(Doctor.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(HospitalStaff).filter(HospitalStaff.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(HospitalSetting).filter(HospitalSetting.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(HospitalBranch).filter(HospitalBranch.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(UserSession).filter(UserSession.user_id.in_(hids), UserSession.role == "hospital").delete(synchronize_session=False)
                if sids:
                    cls.db.query(AdminAuditLog).filter(
                        AdminAuditLog.target_type == "hospital_staff",
                        AdminAuditLog.target_id.in_([str(x) for x in sids]),
                    ).delete(synchronize_session=False)
                cls.db.query(Hospital).filter(Hospital.id.in_(hids)).delete(synchronize_session=False)
            if cls.created_org_ids:
                cls.db.query(HospitalOrganization).filter(HospitalOrganization.id.in_(cls.created_org_ids)).delete(synchronize_session=False)
            cls.db.query(UserSession).filter(UserSession.user_id == cls.patient.id, UserSession.role == "patient").delete(synchronize_session=False)
            cls.db.query(RegistrationOTP).filter(RegistrationOTP.contact_value == cls.single_email).delete(synchronize_session=False)
            cls.db.query(Patient).filter(Patient.id == cls.patient.id).delete(synchronize_session=False)
            cls.db.query(Admin).filter(Admin.id == cls.admin.id).delete(synchronize_session=False)
            cls.db.commit()
        finally:
            cls.db.close()

    def setUp(self):
        _LOGIN_ATTEMPTS.clear()

    def test_01_single_branch_registration_creates_org_and_primary_branch(self):
        otp = RegistrationOTP(
            role="hospital",
            contact_method="email",
            contact_value=self.single_email,
            otp_hash="verified_test_hash",
            expires_at=datetime.utcnow() + timedelta(minutes=15),
            verified=True,
        )
        self.db.add(otp)
        self.db.commit()

        res = self.client.post(
            "/hospitals",
            data={
                "name": f"Apollo Multi Care {self.tag}",
                "email": self.single_email,
                "phone": "9848011223",
                "city": "Hyderabad",
                "address": "Road No 12, Banjara Hills",
                "description": "Multi-speciality OPD & Emergency Care",
                "registration_number": f"REG-{self.tag}",
                "issuing_authority": "Telangana Medical Council",
                "license_expiry_date": "2030-12-31",
                "account_name": f"Apollo Multi Care {self.tag}",
                "account_number": "123456789012",
                "ifsc": "SBIN0001234",
                "upi": "hospitalpay@upi",
                "password": self.single_pwd,
            },
            files={
                "license_certificate": ("license.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF", "application/pdf"),
                "hospital_photo": ("facility.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82", "image/png"),
            },
        )
        self.assertIn(res.status_code, (200, 201), res.text)
        body = res.json()
        hosp = body.get("hospital") or body
        hid = hosp["id"]
        self.__class__.single_hosp_id = hid
        self.__class__.created_hospital_ids.append(hid)

        org_id = body.get("organization_id") or hosp.get("organization_id")
        self.assertIsNotNone(org_id)
        self.__class__.created_org_ids.append(org_id)

        branch = body.get("branch")
        self.assertIsNotNone(branch)
        self.assertTrue(branch["is_primary"])
        self.__class__.single_branch1_id = branch["id"]

        # Approve & publish hospital for patient discovery tests
        h_db = self.db.query(Hospital).filter(Hospital.id == hid).first()
        h_db.approval_status = "APPROVED"
        h_db.is_published = True
        self.db.commit()

        # Owner logs in
        login_res = self.client.post(
            "/hospital-accounts/login",
            json={"email": self.single_email, "password": self.single_pwd},
        )
        self.assertEqual(login_res.status_code, 200, login_res.text)
        lbody = login_res.json()
        self.assertEqual(lbody["account_role"], "hospital_owner")
        self.assertEqual(lbody["organization_id"], org_id)
        self.assertEqual(len(lbody["branches"]), 1)
        self.__class__.owner_token = lbody["access_token"]

    def test_02_single_branch_owner_manages_doctors_without_manual_branch(self):
        hdrs = {"Authorization": f"Bearer {self.owner_token}"}
        res = self.client.post(
            "/doctors",
            headers=hdrs,
            json={
                "hospital_id": self.single_hosp_id,
                "name": "Dr. Priya Nair",
                "department": "Cardiology",
                "specialization": "Cardiologist",
                "room_number": "B1-101",
                "token_fee": 200,
                "start_time": "09:00",
                "end_time": "17:00",
                "available_days": "Mon,Tue,Wed,Thu,Fri",
            },
        )
        self.assertIn(res.status_code, (200, 201), res.text)
        doc = res.json()["doctor"]
        self.assertEqual(doc["branch_id"], self.single_branch1_id)
        self.__class__.branch1_doc_id = doc["id"]

        # Owner edits doctor schedule without specifying branch manually
        sch = self.client.put(
            f"/doctors/{doc['id']}/schedule",
            headers=hdrs,
            json={
                "schedules": [
                    {
                        "weekday": 0,
                        "is_working": True,
                        "start_time": "09:30",
                        "end_time": "17:30",
                        "consultation_minutes": 15,
                    }
                ]
            },
        )
        self.assertEqual(sch.status_code, 200, sch.text)

    def test_03_single_branch_owner_creates_staff_and_enforces_staff_rbac(self):
        hdrs = {"Authorization": f"Bearer {self.owner_token}"}
        res = self.client.post(
            "/hospital/staff",
            headers=hdrs,
            json={
                "full_name": "Desk Staff One",
                "email": self.staff1_email,
                "username": self.staff1_user,
                "password": "StaffPass123!",
                "confirm_password": "StaffPass123!",
                "role": "hospital_staff",
            },
        )
        self.assertIn(res.status_code, (200, 201), res.text)
        st = res.json()["staff"]
        self.assertEqual(st["branch_id"], self.single_branch1_id)
        self.assertEqual(st["username"], self.staff1_user.lower())

        # Login with username instead of email!
        s_login = self.client.post(
            "/hospital-staff/login",
            json={"email": self.staff1_user, "password": "StaffPass123!"},
        )
        self.assertEqual(s_login.status_code, 200, s_login.text)
        self.assertEqual(s_login.json()["account_role"], "hospital_staff")
        self.__class__.staff1_token = s_login.json()["access_token"]

        sh = {"Authorization": f"Bearer {self.staff1_token}"}
        # Staff CANNOT create/edit doctors, profiles, branches, staff, or finance
        for method, path, payload in [
            ("post", "/doctors", {"hospital_id": self.single_hosp_id, "name": "Dr Bad", "department": "ENT"}),
            ("put", f"/doctors/{self.branch1_doc_id}", {"name": "Dr Hacked"}),
            ("put", f"/hospitals/{self.single_hosp_id}", {"city": "Delhi"}),
            ("post", "/hospital/branches", {"branch_name": "Rogue Branch"}),
            ("post", "/hospital/staff", {"full_name": "Rogue", "email": f"r_{self.tag}@e.com", "password": "Password1!", "confirm_password": "Password1!"}),
            ("get", "/hospital/collection-summary", None),
            ("get", "/hospital/branch/reports", None),
        ]:
            resp = getattr(self.client, method)(path, headers=sh, json=payload) if payload else getattr(self.client, method)(path, headers=sh)
            self.assertEqual(resp.status_code, 403, f"Expected 403 for staff on {method} {path}, got {resp.status_code}")

    def test_04_owner_adds_second_branch(self):
        hdrs = {"Authorization": f"Bearer {self.owner_token}"}
        res = self.client.post(
            "/hospital/branches",
            headers=hdrs,
            json={
                "branch_name": "Apollo Jubilee Hills Wing",
                "city": "Hyderabad",
                "address": "Plot 44, Jubilee Hills",
                "phone": "9848099887",
                "opening_time": "08:30",
                "closing_time": "20:30",
                "daily_token_limit": 120,
            },
        )
        self.assertIn(res.status_code, (200, 201), res.text)
        br2 = res.json()["branch"]
        self.assertFalse(br2["is_primary"])
        self.assertIsNotNone(br2["branch_code"])
        self.__class__.branch2_id = br2["id"]

        all_br = self.client.get("/hospital/branches", headers=hdrs).json()["branches"]
        self.assertEqual(len(all_br), 2)

    def test_05_owner_creates_branch_managers_with_unique_credentials(self):
        hdrs = {"Authorization": f"Bearer {self.owner_token}"}
        # Branch 1 Manager (with can_manage_staff=True)
        m1 = self.client.post(
            "/hospital/staff",
            headers=hdrs,
            json={
                "full_name": "Manager Branch One",
                "email": self.mgr1_email,
                "username": self.mgr1_user,
                "password": "MgrPass123!",
                "confirm_password": "MgrPass123!",
                "role": "branch_manager",
                "branch_id": self.single_branch1_id,
                "can_manage_staff": True,
                "can_view_branch_reports": True,
            },
        )
        self.assertIn(m1.status_code, (200, 201), m1.text)
        self.assertEqual(m1.json()["staff"]["role"], "branch_manager")
        self.assertEqual(m1.json()["staff"]["branch_id"], self.single_branch1_id)

        # Branch 2 Manager (with can_manage_staff=True)
        m2 = self.client.post(
            "/hospital/staff",
            headers=hdrs,
            json={
                "full_name": "Manager Branch Two",
                "email": self.mgr2_email,
                "username": self.mgr2_user,
                "password": "MgrPass123!",
                "confirm_password": "MgrPass123!",
                "role": "branch_manager",
                "branch_id": self.branch2_id,
                "can_manage_staff": True,
                "can_view_branch_reports": True,
            },
        )
        self.assertIn(m2.status_code, (200, 201), m2.text)
        self.assertEqual(m2.json()["staff"]["branch_id"], self.branch2_id)

        l1 = self.client.post("/hospital-accounts/login", json={"email": self.mgr1_user, "password": "MgrPass123!"})
        self.assertEqual(l1.status_code, 200, l1.text)
        self.assertEqual(l1.json()["account_role"], "branch_manager")
        self.assertEqual(l1.json()["branch_id"], self.single_branch1_id)
        self.__class__.mgr1_token = l1.json()["access_token"]

        l2 = self.client.post("/hospital-accounts/login", json={"email": self.mgr2_email, "password": "MgrPass123!"})
        self.assertEqual(l2.status_code, 200, l2.text)
        self.assertEqual(l2.json()["account_role"], "branch_manager")
        self.assertEqual(l2.json()["branch_id"], self.branch2_id)
        self.__class__.mgr2_token = l2.json()["access_token"]

    def test_06_branch2_manager_manages_branch2_doctors_schedules_and_reports(self):
        mh2 = {"Authorization": f"Bearer {self.mgr2_token}"}
        # Same-named doctor ("Dr. Priya Nair") added in Branch 2 cleanly without colliding with Branch 1!
        d2 = self.client.post(
            f"/hospitals/{self.single_hosp_id}/doctors",
            headers=mh2,
            json={
                "name": "Dr. Priya Nair",
                "department": "Cardiology",
                "specialization": "Cardiologist",
                "room_number": "B2-204",
                "token_fee": 250,
                "start_time": "10:00",
                "end_time": "18:00",
                "available_days": "Monday,Wednesday,Friday",
            },
        )
        self.assertIn(d2.status_code, (200, 201), d2.text)
        doc2 = d2.json()["doctor"]
        self.assertEqual(doc2["branch_id"], self.branch2_id)
        self.assertNotEqual(doc2["id"], self.branch1_doc_id)
        self.__class__.branch2_doc_id = doc2["id"]

        # Branch 2 manager edits Branch 2 doctor & schedule
        upd = self.client.put(
            f"/doctors/{doc2['id']}",
            headers=mh2,
            json={"room_number": "B2-205", "token_fee": 300},
        )
        self.assertEqual(upd.status_code, 200, upd.text)
        self.assertEqual(upd.json()["doctor"]["token_fee"], 300)

        # Branch 2 manager updates Branch 2 details & views Branch 2 reports
        ubr = self.client.put(
            f"/hospital/branches/{self.branch2_id}",
            headers=mh2,
            json={"phone": "9848077665"},
        )
        self.assertEqual(ubr.status_code, 200, ubr.text)

        rep = self.client.get("/hospital/branch/reports", headers=mh2)
        self.assertEqual(rep.status_code, 200, rep.text)
        self.assertEqual(rep.json()["branch_id"], self.branch2_id)

    def test_07_cross_branch_manager_and_org_restrictions_enforced(self):
        mh2 = {"Authorization": f"Bearer {self.mgr2_token}"}
        # Cannot view or edit Branch 1 doctors or pass branch_id=1
        self.assertEqual(
            self.client.get(f"/hospitals/{self.single_hosp_id}/doctors?branch_id={self.single_branch1_id}", headers=mh2).status_code,
            403,
        )
        self.assertEqual(
            self.client.put(f"/doctors/{self.branch1_doc_id}", headers=mh2, json={"token_fee": 999}).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f"/doctors/{self.branch1_doc_id}", headers=mh2).status_code,
            403,
        )
        self.assertEqual(
            self.client.put(f"/hospital/branches/{self.single_branch1_id}", headers=mh2, json={"city": "Mumbai"}).status_code,
            403,
        )
        # Cannot add or delete branches
        self.assertEqual(
            self.client.post("/hospital/branches", headers=mh2, json={"branch_name": "Extra"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f"/hospital/branches/{self.branch2_id}", headers=mh2).status_code,
            403,
        )
        # Cannot edit organization profile or view org-wide collection summary
        self.assertEqual(
            self.client.put(f"/hospitals/{self.single_hosp_id}", headers=mh2, json={"city": "Mumbai"}).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/hospital/collection-summary", headers=mh2).status_code,
            403,
        )

    def test_08_branch_manager_creates_and_manages_own_branch_staff(self):
        mh2 = {"Authorization": f"Bearer {self.mgr2_token}"}
        # Branch 2 manager creates Branch 2 staff
        s2 = self.client.post(
            "/hospital/staff",
            headers=mh2,
            json={
                "full_name": "Desk Staff Two",
                "email": self.staff2_email,
                "username": self.staff2_user,
                "password": "Staff2Pass123!",
                "confirm_password": "Staff2Pass123!",
                "role": "hospital_staff",
                "branch_id": self.branch2_id,
            },
        )
        self.assertIn(s2.status_code, (200, 201), s2.text)
        self.assertEqual(s2.json()["staff"]["branch_id"], self.branch2_id)

        # Cannot create a branch_manager or staff for Branch 1!
        bad_role = self.client.post(
            "/hospital/staff",
            headers=mh2,
            json={
                "full_name": "Rogue Mgr",
                "email": f"rm_{self.tag}@e.com",
                "password": "Password123!",
                "confirm_password": "Password123!",
                "role": "branch_manager",
                "branch_id": self.branch2_id,
            },
        )
        self.assertEqual(bad_role.status_code, 403)
        bad_br = self.client.post(
            "/hospital/staff",
            headers=mh2,
            json={
                "full_name": "Cross Staff",
                "email": f"cs_{self.tag}@e.com",
                "password": "Password123!",
                "confirm_password": "Password123!",
                "role": "hospital_staff",
                "branch_id": self.single_branch1_id,
            },
        )
        self.assertEqual(bad_br.status_code, 403)

        l2 = self.client.post("/hospital-staff/login", json={"email": self.staff2_user, "password": "Staff2Pass123!"})
        self.assertEqual(l2.status_code, 200, l2.text)
        self.__class__.staff2_token = l2.json()["access_token"]

    def test_09_isolated_token_queues_and_walk_ins_across_branches(self):
        sh1 = {"Authorization": f"Bearer {self.staff1_token}"}
        sh2 = {"Authorization": f"Bearer {self.staff2_token}"}

        # Walk-in in Branch 1 -> Token #1
        w1 = self.client.post(
            "/hospital/walk-in-tokens",
            headers=sh1,
            json={"patient_name": "B1 Patient Alpha", "department": "Cardiology", "doctor": "Dr. Priya Nair"},
        )
        self.assertEqual(w1.status_code, 200, w1.text)
        t1 = w1.json()["token"]
        self.assertEqual(t1["branch_id"], self.single_branch1_id)
        self.assertEqual(t1["token_number"], 1)
        self.__class__.tok_b1_id = t1["id"]

        # Walk-in in Branch 2 for same-named Dr. Priya Nair -> ALSO starts cleanly at Token #1!
        w2 = self.client.post(
            "/hospital/walk-in-tokens",
            headers=sh2,
            json={"patient_name": "B2 Patient Beta", "department": "Cardiology", "doctor": "Dr. Priya Nair"},
        )
        self.assertEqual(w2.status_code, 200, w2.text)
        t2 = w2.json()["token"]
        self.assertEqual(t2["branch_id"], self.branch2_id)
        self.assertEqual(t2["token_number"], 1)
        self.__class__.tok_b2_id = t2["id"]

        # Branch 1 Staff cannot see or call Branch 2's token!
        b1_list = self.client.get("/hospital/tokens", headers=sh1).json()
        self.assertTrue(any(x["id"] == self.tok_b1_id for x in b1_list))
        self.assertFalse(any(x["id"] == self.tok_b2_id for x in b1_list))
        self.assertEqual(self.client.put(f"/tokens/{self.tok_b2_id}/call", headers=sh1).status_code, 403)
        self.assertEqual(self.client.put(f"/tokens/{self.tok_b2_id}/complete", headers=sh1).status_code, 403)

        # Calling Branch 1's token works & does not affect Branch 2
        c1 = self.client.put(f"/tokens/{self.tok_b1_id}/call", headers=sh1)
        self.assertEqual(c1.status_code, 200, c1.text)
        self.assertEqual(c1.json()["token"]["status"], "serving")

    def test_10_owner_switches_and_views_all_branches_and_patient_branch_flow(self):
        oh = {"Authorization": f"Bearer {self.owner_token}"}
        # Owner sees both branches' tokens when omitting branch_id, and strict subset when filtering
        all_toks = self.client.get("/hospital/tokens", headers=oh).json()
        self.assertTrue(any(x["id"] == self.tok_b1_id for x in all_toks))
        self.assertTrue(any(x["id"] == self.tok_b2_id for x in all_toks))

        b2_toks = self.client.get(f"/hospital/tokens?branch_id={self.branch2_id}", headers=oh).json()
        self.assertEqual(len(b2_toks), 1)
        self.assertEqual(b2_toks[0]["id"], self.tok_b2_id)

        # Patient discovers branches -> selects Branch 2 -> sees ONLY Branch 2 doctor
        br_res = self.client.get(f"/hospitals/{self.single_hosp_id}/branches")
        self.assertEqual(br_res.status_code, 200, br_res.text)
        self.assertEqual(len(br_res.json()["branches"]), 2)

        b2_docs = self.client.get(f"/hospitals/{self.single_hosp_id}/doctors?branch_id={self.branch2_id}").json()
        self.assertEqual(len(b2_docs), 1)
        self.assertEqual(b2_docs[0]["id"], self.branch2_doc_id)

        # Patient books online appointment (zero fee test doctor on Branch 2)
        d_zero = self.client.post(
            f"/hospitals/{self.single_hosp_id}/doctors",
            headers=oh,
            json={
                "branch_id": self.branch2_id,
                "name": "Dr. Free Branch2",
                "department": "General OPD",
                "token_fee": 0,
                "start_time": "09:00",
                "end_time": "17:00",
            },
        ).json()["doctor"]

        ph = {"Authorization": f"Bearer {self.patient_token}"}
        booked = self.client.post(
            "/tokens/free",
            headers=ph,
            json={
                "hospital": f"Apollo Multi Care {self.tag}",
                "hospital_id": self.single_hosp_id,
                "branch_id": self.branch2_id,
                "doctor_id": d_zero["id"],
                "department": "General OPD",
                "doctor": "Dr. Free Branch2",
                "appointment_date": str(get_ist_today()),
            },
        )
        self.assertEqual(booked.status_code, 200, booked.text)
        self.assertEqual(booked.json()["token"]["branch_id"], self.branch2_id)
        self.assertEqual(booked.json()["token"]["branch_name"], "Apollo Jubilee Hills Wing")

    def test_11_admin_overview_shows_org_branches_managers_and_staff(self):
        ah = {"Authorization": f"Bearer {self.admin_token}"}
        res = self.client.get(f"/admin/hospitals/{self.single_hosp_id}/overview", headers=ah)
        self.assertEqual(res.status_code, 200, res.text)
        ov = res.json()
        self.assertIsNotNone(ov.get("organization"))
        self.assertEqual(len(ov["branches"]), 2)
        roles = {s["role"] for s in ov["staff"]}
        self.assertIn("branch_manager", roles)
        self.assertIn("hospital_staff", roles)

        # Also verify cross-branch schedule edit by Branch 1 manager on Branch 2 doctor is blocked (403)
        m1h = {"Authorization": f"Bearer {self.mgr1_token}"}
        bad_sch = self.client.put(
            f"/doctors/{self.branch2_doc_id}/schedule",
            headers=m1h,
            json={"schedules": [{"weekday": 1, "is_working": True, "start_time": "10:00", "end_time": "14:00", "consultation_minutes": 10}]},
        )
        self.assertEqual(bad_sch.status_code, 403, bad_sch.text)

        # Verify all active DB hospitals have primary branch & org intact
        active_hosp_cnt = self.db.query(Hospital).filter(Hospital.is_deleted == False).count()
        org_cnt = self.db.query(HospitalOrganization).count()
        pri_cnt = self.db.query(HospitalBranch).filter(HospitalBranch.is_primary == True).count()
        self.assertGreaterEqual(org_cnt, active_hosp_cnt)
        self.assertGreaterEqual(pri_cnt, active_hosp_cnt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
