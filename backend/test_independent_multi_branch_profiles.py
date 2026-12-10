"""
Q-Arovia Comprehensive Verification Suite:
Multi-Branch Hospitals with Independent Branch Profiles, Logos/Photos,
Organization Doctor Profiles, Branch Offers, Closures, Queues, and RBAC Isolation.
"""

import io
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
from sqlalchemy import text
from database import SessionLocal
from models import (
    Admin,
    AdminAuditLog,
    HospitalAnnouncement,
    DiscountLedger,
    Doctor,
    DoctorWeeklySchedule,
    Hospital,
    HospitalBranch,
    HospitalBranchPhoto,
    HospitalClosure,
    HospitalDirectMessage,
    HospitalOrganization,
    HospitalSetting,
    HospitalStaff,
    Offer,
    OfferApprovalHistory,
    OfferCampaign,
    OfferFunding,
    OfferNotification,
    OfferRedemption,
    OfferUsageLimit,
    OrganizationDoctorProfile,
    Patient,
    RegistrationOTP,
    Token,
    UserSession,
)
from migrate_multi_branch import upgrade as run_migration
from main import (
    app,
    HOSPITAL_PHOTO_DIR as BRANCH_PHOTO_UPLOAD_DIR,
    create_access_token,
    get_ist_today,
    hash_password,
    _LOGIN_ATTEMPTS,
)


# Valid 1x1 PNG byte payloads (distinct byte sequences for verification)
TINY_PNG_1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
    b"\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)
TINY_PNG_2 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02"
    b"\x08\x02\x00\x00\x00\xfd\xd4\x9as\x00\x00\x00\x0fIDATx\x9cc\xf8\x0f\x04\x0c\x0c\x0c\x00\x00"
    b"\x0f\x00\x01\xa9\x9d\x96\x1d\x00\x00\x00\x00IEND\xaeB`\x82"
)


class IndependentMultiBranchProfilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run_migration()
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.db = SessionLocal()
        cls.tag = f"imb_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        _LOGIN_ATTEMPTS.clear()

        cls.patient = Patient(
            full_name=f"Patient {cls.tag}",
            email=f"pat_{cls.tag}@example.com",
            phone=f"98{int(time.time()) % 100000000:08d}"[:10],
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
        cls.created_photo_files = []

        # Shared state across ordered tests
        cls.owner_email = f"own_{cls.tag}@example.com"
        cls.owner_pwd = "OwnerStrong123!"
        cls.hosp_id = None
        cls.org_id = None
        cls.owner_token = None
        cls.branch1_id = None
        cls.branch2_id = None
        cls.mgr2_token = None
        cls.staff2_token = None
        cls.org_doc_profile_id = None
        cls.doc_b1_id = None
        cls.doc_b2_id = None
        cls.b1_cover_url = None
        cls.b2_cover_url = None
        cls.b2_photo_id = None
        cls.b2_offer_code = f"BR2_{cls.tag[-6:].upper()}"

    @classmethod
    def tearDownClass(cls):
        try:
            cls.db.rollback()
            hids = list(cls.created_hospital_ids)
            if hids:
                sids = [r[0] for r in cls.db.query(HospitalStaff.id).filter(HospitalStaff.hospital_id.in_(hids)).all()]
                dids = [r[0] for r in cls.db.query(Doctor.id).filter(Doctor.hospital_id.in_(hids)).all()]
                oids = [r[0] for r in cls.db.query(Offer.id).filter(Offer.target_hospital_id.in_(hids)).all()]
                cids = [r[0] for r in cls.db.query(OfferCampaign.id).filter(OfferCampaign.owner_hospital_id.in_(hids)).all()]
                photos = cls.db.query(HospitalBranchPhoto).filter(HospitalBranchPhoto.hospital_id.in_(hids)).all()
                for ph in photos:
                    u = getattr(ph, "image_url", None) or getattr(ph, "photo_url", None)
                    if u:
                        cls.created_photo_files.append(os.path.basename(u))
                if oids:
                    cls.db.query(DiscountLedger).filter(DiscountLedger.offer_id.in_(oids)).delete(synchronize_session=False)
                    cls.db.query(OfferNotification).filter(OfferNotification.offer_id.in_(oids)).delete(synchronize_session=False)
                    cls.db.query(OfferApprovalHistory).filter(OfferApprovalHistory.offer_id.in_(oids)).delete(synchronize_session=False)
                    cls.db.query(OfferRedemption).filter(OfferRedemption.offer_id.in_(oids)).delete(synchronize_session=False)
                    cls.db.query(OfferUsageLimit).filter(OfferUsageLimit.offer_id.in_(oids)).delete(synchronize_session=False)
                    cls.db.query(OfferFunding).filter(OfferFunding.offer_id.in_(oids)).delete(synchronize_session=False)
                    cls.db.query(Offer).filter(Offer.id.in_(oids)).delete(synchronize_session=False)
                if cids:
                    cls.db.query(OfferCampaign).filter(OfferCampaign.id.in_(cids)).delete(synchronize_session=False)
                if "postgresql" in str(cls.db.bind.url):
                    cls.db.execute(text("DELETE FROM token_sequences WHERE hospital_id = ANY(:hids)"), {"hids": hids})
                cls.db.query(HospitalBranchPhoto).filter(HospitalBranchPhoto.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(HospitalDirectMessage).filter(HospitalDirectMessage.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(HospitalAnnouncement).filter(HospitalAnnouncement.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(HospitalClosure).filter(HospitalClosure.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(Token).filter(Token.hospital_id.in_(hids)).delete(synchronize_session=False)
                if dids:
                    cls.db.query(DoctorWeeklySchedule).filter(DoctorWeeklySchedule.doctor_id.in_(dids)).delete(synchronize_session=False)
                cls.db.query(Doctor).filter(Doctor.hospital_id.in_(hids)).delete(synchronize_session=False)
                if cls.created_org_ids:
                    cls.db.query(OrganizationDoctorProfile).filter(OrganizationDoctorProfile.organization_id.in_(cls.created_org_ids)).delete(synchronize_session=False)
                cls.db.query(HospitalStaff).filter(HospitalStaff.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(HospitalSetting).filter(HospitalSetting.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(HospitalBranch).filter(HospitalBranch.hospital_id.in_(hids)).delete(synchronize_session=False)
                cls.db.query(UserSession).filter(UserSession.user_id.in_(hids), UserSession.role == "hospital").delete(synchronize_session=False)
                if sids:
                    cls.db.query(AdminAuditLog).filter(
                        AdminAuditLog.target_type == "hospital_staff",
                        AdminAuditLog.target_id.in_([str(x) for x in sids]),
                    ).delete(synchronize_session=False)
                    cls.db.query(UserSession).filter(
                        UserSession.user_id.in_(sids),
                        UserSession.role == "hospital_staff",
                    ).delete(synchronize_session=False)
                cls.db.query(Hospital).filter(Hospital.id.in_(hids)).delete(synchronize_session=False)
            if cls.created_org_ids:
                cls.db.query(HospitalOrganization).filter(HospitalOrganization.id.in_(cls.created_org_ids)).delete(synchronize_session=False)
            cls.db.query(RegistrationOTP).filter(RegistrationOTP.contact_value == cls.owner_email).delete(synchronize_session=False)
            cls.db.query(UserSession).filter(
                ((UserSession.user_id == cls.patient.id) & (UserSession.role == "patient"))
                | ((UserSession.user_id == cls.admin.id) & (UserSession.role == "admin"))
            ).delete(synchronize_session=False)
            cls.db.query(Patient).filter(Patient.id == cls.patient.id).delete(synchronize_session=False)
            cls.db.query(Admin).filter(Admin.id == cls.admin.id).delete(synchronize_session=False)
            cls.db.commit()
        except Exception as e:
            print("Warning in tearDownClass cleanup:", e)
            cls.db.rollback()
        finally:
            cls.db.close()

        for fname in set(cls.created_photo_files):
            try:
                fpath = os.path.join(BRANCH_PHOTO_UPLOAD_DIR, fname)
                if os.path.isfile(fpath):
                    os.remove(fpath)
            except Exception:
                pass

    def _hdr(self, token):
        return {"Authorization": f"Bearer {token}"}

    def test_01_register_and_verify_single_branch_migration(self):
        # Verify existing single-branch hospital backfill & schema tables exist
        insp_tables = self.db.execute(
            text("SELECT COUNT(*) FROM organization_doctor_profiles")
        ).scalar()
        self.assertIsNotNone(insp_tables)
        photo_count_tbl = self.db.execute(
            text("SELECT COUNT(*) FROM hospital_branch_photos")
        ).scalar()
        self.assertIsNotNone(photo_count_tbl)

        # Register & verify Hospital Organization via OTP + multipart POST /hospitals flow
        otp = RegistrationOTP(
            role="hospital",
            contact_method="email",
            contact_value=self.owner_email,
            otp_hash="verified_test_hash",
            expires_at=datetime.utcnow() + timedelta(minutes=15),
            verified=True,
        )
        self.db.add(otp)
        self.db.commit()

        res_reg = self.client.post(
            "/hospitals",
            data={
                "name": f"Apollo Multi Care {self.tag}",
                "city": "Hyderabad",
                "address": "Banjara Hills Road 1",
                "email": self.owner_email,
                "password": self.owner_pwd,
                "phone": "9000011223",
                "registration_number": f"REG-{self.tag}",
                "issuing_authority": "Telangana Medical Council",
                "license_expiry_date": "2030-12-31",
                "description": "Main Banjara Hills Super Specialty Campus",
                "account_name": f"Apollo Multi Care {self.tag}",
                "account_number": "123456789012",
                "ifsc": "SBIN0001234",
                "upi": "apollohosp@upi",
                "token_fee": "350",
                "latitude": "17.4156",
                "longitude": "78.4347",
            },
            files={
                "license_certificate": ("license.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF", "application/pdf"),
                "hospital_photo": ("facility.png", TINY_PNG_1, "image/png"),
            },
        )
        self.assertIn(res_reg.status_code, (200, 201), res_reg.text)
        reg_data = res_reg.json()
        hosp = reg_data.get("hospital") or reg_data
        self.__class__.hosp_id = hosp["id"]
        self.__class__.org_id = reg_data.get("organization_id") or hosp.get("organization_id")
        self.__class__.branch1_id = reg_data["branch"]["id"]
        self.created_hospital_ids.append(self.hosp_id)
        if self.org_id:
            self.created_org_ids.append(self.org_id)

        # Approve & publish hospital so patient discovery & coupons work cleanly
        h_db = self.db.query(Hospital).filter(Hospital.id == self.hosp_id).first()
        h_db.approval_status = "APPROVED"
        h_db.is_published = True
        self.db.commit()

        res_login = self.client.post("/hospital-accounts/login", json={
            "email": self.owner_email,
            "password": self.owner_pwd,
        })
        self.assertEqual(res_login.status_code, 200, res_login.text)
        self.__class__.owner_token = res_login.json()["access_token"]
        self.assertEqual(res_login.json()["account_role"], "hospital_owner")

    def test_02_create_second_branch_and_independent_profiles_photos(self):
        res_b2 = self.client.post("/hospital/branches", headers=self._hdr(self.owner_token), json={
            "branch_name": f"Apollo Gachibowli Wing {self.tag}",
            "city": "Hyderabad",
            "address": "Financial District Tower B",
            "phone": "9000099887",
            "ambulance_phone": "108",
            "description": "Independent super-specialty cardiac and neuro tower",
            "latitude": 17.4401,
            "longitude": 78.3489,
            "opening_time": "08:00",
            "closing_time": "22:00",
            "break_start_time": "13:30",
            "break_end_time": "14:30",
            "available_days": "Mon,Tue,Wed,Thu,Fri,Sat,Sun",
            "token_fee": 500,
            "departments": ["Cardiology", "Neurology"],
            "specialties": ["Interventional Cardiology", "Stroke Unit"],
            "facilities": ["Cath Lab", "24x7 Trauma", "MRI"],
            "opd_rooms": ["G-101", "G-102"],
        })
        self.assertEqual(res_b2.status_code, 200, res_b2.text)
        b2 = res_b2.json()["branch"]
        self.__class__.branch2_id = b2["id"]
        self.assertNotEqual(self.branch1_id, self.branch2_id)
        self.assertEqual(b2["departments"], ["Cardiology", "Neurology"])
        self.assertEqual(b2["specialties"], ["Interventional Cardiology", "Stroke Unit"])
        self.assertEqual(b2["token_fee"], 500.0)

        # Upload logo & photo strictly for Branch 1
        r1_photo = self.client.post(
            f"/hospital/branches/{self.branch1_id}/photos",
            headers=self._hdr(self.owner_token),
            data={"caption": "Banjara Reception", "is_cover": "true", "is_logo": "false"},
            files={"photo": ("b1_front.png", io.BytesIO(TINY_PNG_1), "image/png")},
        )
        self.assertEqual(r1_photo.status_code, 200, r1_photo.text)
        self.__class__.b1_cover_url = r1_photo.json()["photo"]["photo_url"]

        # Create Branch 2 Manager and Staff
        res_mgr2 = self.client.post("/hospital/staff", headers=self._hdr(self.owner_token), json={
            "full_name": f"Manager Gachibowli {self.tag}",
            "email": f"mgr2_{self.tag}@example.com",
            "username": f"mgr2_{self.tag}",
            "password": "MgrPass123!",
            "confirm_password": "MgrPass123!",
            "role": "branch_manager",
            "branch_id": self.branch2_id,
            "can_manage_doctors": True,
            "can_manage_tokens": True,
            "can_manage_staff": True,
        })
        self.assertIn(res_mgr2.status_code, (200, 201), res_mgr2.text)

        res_staff2 = self.client.post("/hospital/staff", headers=self._hdr(self.owner_token), json={
            "full_name": f"Staff Gachibowli {self.tag}",
            "email": f"staff2_{self.tag}@example.com",
            "username": f"staff2_{self.tag}",
            "password": "StaffPass123!",
            "confirm_password": "StaffPass123!",
            "role": "hospital_staff",
            "branch_id": self.branch2_id,
            "can_manage_tokens": True,
        })
        self.assertIn(res_staff2.status_code, (200, 201), res_staff2.text)

        m_login = self.client.post("/hospital-accounts/login", json={
            "email": f"mgr2_{self.tag}",
            "password": "MgrPass123!",
        })
        self.assertEqual(m_login.status_code, 200, m_login.text)
        self.__class__.mgr2_token = m_login.json()["access_token"]

        s_login = self.client.post("/hospital-accounts/login", json={
            "email": f"staff2_{self.tag}",
            "password": "StaffPass123!",
        })
        self.assertEqual(s_login.status_code, 200, s_login.text)
        self.__class__.staff2_token = s_login.json()["access_token"]

        # Branch 2 Manager edits Branch 2 profile & uploads Branch 2 Logo + Photo
        r_m2_edit = self.client.put(
            f"/hospital/branches/{self.branch2_id}",
            headers=self._hdr(self.mgr2_token),
            json={"phone": "9111122222", "specialties": ["Cardiology", "Stroke", "Robotic Surgery"]},
        )
        self.assertEqual(r_m2_edit.status_code, 200, r_m2_edit.text)

        r2_logo = self.client.post(
            f"/hospital/branches/{self.branch2_id}/photos",
            headers=self._hdr(self.mgr2_token),
            data={"caption": "Gachibowli Emblem", "is_cover": "false", "is_logo": "true"},
            files={"photo": ("b2_logo.png", io.BytesIO(TINY_PNG_2), "image/png")},
        )
        self.assertEqual(r2_logo.status_code, 200, r2_logo.text)

        r2_cov = self.client.post(
            f"/hospital/branches/{self.branch2_id}/photos",
            headers=self._hdr(self.mgr2_token),
            data={"caption": "Gachibowli Cath Lab", "is_cover": "true", "is_logo": "false"},
            files={"photo": ("b2_cover.png", io.BytesIO(TINY_PNG_2), "image/png")},
        )
        self.assertEqual(r2_cov.status_code, 200, r2_cov.text)
        self.__class__.b2_cover_url = r2_cov.json()["photo"]["photo_url"]
        self.__class__.b2_photo_id = r2_cov.json()["photo"]["id"]

        # Branch 2 Manager MUST get 403 on Branch 1 profile, Branch 1 photos, or Branch creation
        self.assertEqual(
            self.client.put(
                f"/hospital/branches/{self.branch1_id}",
                headers=self._hdr(self.mgr2_token),
                json={"phone": "00000"},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/hospital/branches/{self.branch1_id}/photos",
                headers=self._hdr(self.mgr2_token),
                files={"photo": ("hack.png", io.BytesIO(TINY_PNG_1), "image/png")},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/hospital/branches",
                headers=self._hdr(self.mgr2_token),
                json={"branch_name": "Rogue Branch"},
            ).status_code,
            403,
        )
        # Staff gets 403 uploading branch photo
        self.assertEqual(
            self.client.post(
                f"/hospital/branches/{self.branch2_id}/photos",
                headers=self._hdr(self.staff2_token),
                files={"photo": ("hack.png", io.BytesIO(TINY_PNG_1), "image/png")},
            ).status_code,
            403,
        )

        # Verify Branch 1 vs Branch 2 photo separation
        p1_urls = [p["photo_url"] for p in self.client.get(f"/hospital/branches/{self.branch1_id}/photos", headers=self._hdr(self.owner_token)).json()["photos"]]
        p2_urls = [p["photo_url"] for p in self.client.get(f"/hospital/branches/{self.branch2_id}/photos", headers=self._hdr(self.mgr2_token)).json()["photos"]]
        self.assertNotIn(self.b2_cover_url, p1_urls)
        self.assertNotIn(self.b1_cover_url, p2_urls)

    def test_03_org_doctor_profile_multi_branch_assignment_and_isolation(self):
        # Owner creates ONE org-level Doctor Profile
        r_prof = self.client.post("/hospital/doctor-profiles", headers=self._hdr(self.owner_token), json={
            "name": f"Dr. Arjun Mehta {self.tag}",
            "department": "Cardiology",
            "specialization": "Interventional Cardiologist",
            "experience": "14 years",
            "default_token_fee": 400,
        })
        self.assertEqual(r_prof.status_code, 200, r_prof.text)
        prof_id = r_prof.json()["profile"]["id"]
        self.__class__.org_doc_profile_id = prof_id

        # Assign SAME canonical profile to Branch 1 first (Room B1-101, ₹400, 09:00-13:00)
        r_a1 = self.client.post(
            f"/hospital/doctor-profiles/{prof_id}/assign-branches",
            headers=self._hdr(self.owner_token),
            json={
                "branch_ids": [self.branch1_id],
                "room_number": "B1-101",
                "token_fee": 400,
                "start_time": "09:00",
                "end_time": "13:00",
                "available_days": "Mon,Wed,Fri",
            },
        )
        self.assertEqual(r_a1.status_code, 200, r_a1.text)
        self.__class__.doc_b1_id = r_a1.json()["assignments"][0]["doctor_id"]

        # Assign SAME canonical profile to Branch 2 (Room B2-205, ₹650, 16:00-20:00)
        r_a2 = self.client.post(
            f"/hospital/doctor-profiles/{prof_id}/assign-branches",
            headers=self._hdr(self.owner_token),
            json={
                "branch_ids": [self.branch2_id],
                "room_number": "B2-205",
                "token_fee": 650,
                "start_time": "16:00",
                "end_time": "20:00",
                "available_days": "Tue,Thu,Sat",
            },
        )
        self.assertEqual(r_a2.status_code, 200, r_a2.text)
        self.__class__.doc_b2_id = r_a2.json()["assignments"][0]["doctor_id"]
        self.assertNotEqual(self.doc_b1_id, self.doc_b2_id)

        # Verify ONLY ONE OrganizationDoctorProfile exists for this org!
        profs = self.client.get("/hospital/doctor-profiles", headers=self._hdr(self.owner_token)).json()["profiles"]
        matching = [p for p in profs if p["id"] == prof_id]
        self.assertEqual(len(matching), 1)
        self.assertEqual(len(matching[0]["assignments"]), 2)

        # Branch Manager gets 403 creating org-level doctor profile or assigning across branches
        self.assertEqual(
            self.client.post(
                "/hospital/doctor-profiles",
                headers=self._hdr(self.mgr2_token),
                json={"name": "Rogue", "department": "ENT"},
            ).status_code,
            403,
        )

        # Verify patient doctor filtering returns ONLY the selected branch's timings & fee!
        d_b1 = self.client.get(f"/hospitals/{self.hosp_id}/doctors?branch_id={self.branch1_id}").json()
        d_b2 = self.client.get(f"/hospitals/{self.hosp_id}/doctors?branch_id={self.branch2_id}").json()
        self.assertEqual(len(d_b1), 1)
        self.assertEqual(d_b1[0]["room_number"], "B1-101")
        self.assertEqual(float(d_b1[0]["token_fee"]), 400.0)
        self.assertEqual(d_b1[0]["doctor_profile_id"], prof_id)

        self.assertEqual(len(d_b2), 1)
        self.assertEqual(d_b2[0]["room_number"], "B2-205")
        self.assertEqual(float(d_b2[0]["token_fee"]), 650.0)
        self.assertEqual(d_b2[0]["doctor_profile_id"], prof_id)

    def test_04_queues_closures_and_branch_offers_isolation(self):
        today = get_ist_today().isoformat()
        # Walk-in in Branch 1 starts at #1; walk-in in Branch 2 ALSO starts at #1!
        doc_name = f"Dr. Arjun Mehta {self.tag}"
        w1 = self.client.post("/hospital/walk-in-tokens", headers=self._hdr(self.owner_token), json={
            "patient_name": f"Walk Pat B1 {self.tag}",
            "department": "Cardiology",
            "doctor": doc_name,
            "doctor_id": self.doc_b1_id,
            "branch_id": self.branch1_id,
        })
        self.assertIn(w1.status_code, (200, 201), w1.text)
        w1_tok = w1.json().get("token") or w1.json()
        self.assertEqual(w1_tok["token_number"], 1)
        self.assertEqual(w1_tok["branch_id"], self.branch1_id)

        w2 = self.client.post("/hospital/walk-in-tokens", headers=self._hdr(self.mgr2_token), json={
            "patient_name": f"Walk Pat B2 {self.tag}",
            "department": "Cardiology",
            "doctor": doc_name,
            "doctor_id": self.doc_b2_id,
            "branch_id": self.branch2_id,
        })
        self.assertIn(w2.status_code, (200, 201), w2.text)
        w2_tok = w2.json().get("token") or w2.json()
        self.assertEqual(w2_tok["token_number"], 1)
        self.assertEqual(w2_tok["branch_id"], self.branch2_id)

        # Live queue isolation check (fixed bug in live-queue + separate branch metadata)
        lq1 = self.client.get(f"/hospitals/{self.hosp_id}/live-queue?branch_id={self.branch1_id}")
        lq2 = self.client.get(f"/hospitals/{self.hosp_id}/live-queue?branch_id={self.branch2_id}")
        self.assertEqual(lq1.status_code, 200, lq1.text)
        self.assertEqual(lq2.status_code, 200, lq2.text)
        self.assertEqual(lq1.json()["stats"]["waiting"], 1)
        self.assertEqual(lq2.json()["stats"]["waiting"], 1)
        self.assertEqual(lq1.json()["branch_id"], self.branch1_id)
        self.assertEqual(lq2.json()["branch_id"], self.branch2_id)
        self.assertEqual(len(lq1.json()["upcoming_waiting"]), 1)
        self.assertEqual(len(lq2.json()["upcoming_waiting"]), 1)
        # Verify unmasked branch-scoped tokens endpoint separates patients cleanly
        ht1 = self.client.get(f"/hospital/tokens?branch_id={self.branch1_id}", headers=self._hdr(self.owner_token)).json()
        ht2 = self.client.get(f"/hospital/tokens?branch_id={self.branch2_id}", headers=self._hdr(self.mgr2_token)).json()
        t1_list = ht1 if isinstance(ht1, list) else (ht1.get("tokens") or [])
        t2_list = ht2 if isinstance(ht2, list) else (ht2.get("tokens") or [])
        self.assertTrue(any(t["patient_name"] == f"Walk Pat B1 {self.tag}" for t in t1_list))
        self.assertFalse(any(t["patient_name"] == f"Walk Pat B2 {self.tag}" for t in t1_list))
        self.assertTrue(any(t["patient_name"] == f"Walk Pat B2 {self.tag}" for t in t2_list))
        self.assertFalse(any(t["patient_name"] == f"Walk Pat B1 {self.tag}" for t in t2_list))

        # Closure in Branch 2 only
        future_date = (get_ist_today() + timedelta(days=5)).isoformat()
        cl_res = self.client.post(f"/hospitals/{self.hosp_id}/closures", headers=self._hdr(self.mgr2_token), json={
            "closure_date": future_date,
            "reason": "Gachibowli Maintenance",
            "branch_id": self.branch2_id,
        })
        self.assertEqual(cl_res.status_code, 200, cl_res.text)
        cl1_body = self.client.get(f"/hospitals/{self.hosp_id}/closures?branch_id={self.branch1_id}").json()
        cl2_body = self.client.get(f"/hospitals/{self.hosp_id}/closures?branch_id={self.branch2_id}").json()
        cl1 = cl1_body if isinstance(cl1_body, list) else cl1_body.get("closures", [])
        cl2 = cl2_body if isinstance(cl2_body, list) else cl2_body.get("closures", [])
        self.assertEqual(len(cl1), 0)
        self.assertEqual(len(cl2), 1)

        # Branch 2 Manager creates Branch 2 Offer (allowed) and is blocked on Branch 1 or Org-wide (403)
        # Branch 2 Manager omitting target_branch_id gets auto-pinned to Branch 2 (never org-wide),
        # and explicit cross-branch target_branch_id=Branch 1 returns 403!
        pinned_res = self.client.post("/hospital/offers", headers=self._hdr(self.mgr2_token), json={
            "code": f"ORGWIDE_{self.tag[-4:].upper()}",
            "title": "Org Offer Attempt",
            "funding_model": "hospital",
            "discount_type": "fixed",
            "discount_value": 50,
            "hospital_share_pct": 100,
            "platform_share_pct": 0,
        })
        self.assertEqual(pinned_res.status_code, 200, pinned_res.text)
        self.assertEqual(pinned_res.json()["offer"]["target_branch_id"], self.branch2_id)
        self.assertEqual(
            self.client.post("/hospital/offers", headers=self._hdr(self.mgr2_token), json={
                "code": f"BR1HACK_{self.tag[-4:].upper()}",
                "title": "Cross Branch Offer",
                "funding_model": "hospital",
                "target_branch_id": self.branch1_id,
                "discount_type": "fixed",
                "discount_value": 50,
            }).status_code,
            403,
        )

        off_res = self.client.post("/hospital/offers", headers=self._hdr(self.mgr2_token), json={
            "code": self.b2_offer_code,
            "title": "Gachibowli Heart Care ₹100 Off",
            "funding_model": "hospital",
            "target_branch_id": self.branch2_id,
            "discount_type": "fixed",
            "discount_value": 100,
            "hospital_share_pct": 100,
            "platform_share_pct": 0,
            "budget_limit": 5000,
        })
        self.assertEqual(off_res.status_code, 200, off_res.text)
        off_id = off_res.json()["offer"]["id"]

        # Approve offer as Admin
        app_off = self.client.post(f"/admin/offers/{off_id}/approve", headers=self._hdr(self.admin_token), json={})
        self.assertEqual(app_off.status_code, 200, app_off.text)

        # Patient /offers/available filters cleanly by branch_id!
        avail_b1 = self.client.get(
            f"/offers/available?hospital_id={self.hosp_id}&branch_id={self.branch1_id}&consultation_amount=400",
            headers=self._hdr(self.patient_token),
        ).json()["offers"]
        avail_b2 = self.client.get(
            f"/offers/available?hospital_id={self.hosp_id}&branch_id={self.branch2_id}&consultation_amount=650",
            headers=self._hdr(self.patient_token),
        ).json()["offers"]
        self.assertFalse(any(o["code"] == self.b2_offer_code for o in avail_b1))
        self.assertTrue(any(o["code"] == self.b2_offer_code for o in avail_b2))

        # Apply coupon: succeeds on Branch 2, rejected (400) on Branch 1!
        apply_b1 = self.client.post("/patient/offers/apply", headers=self._hdr(self.patient_token), json={
            "coupon_code": self.b2_offer_code,
            "hospital_id": self.hosp_id,
            "branch_id": self.branch1_id,
            "consultation_amount": 400,
        })
        self.assertEqual(apply_b1.status_code, 400, apply_b1.text)
        apply_b2 = self.client.post("/patient/offers/apply", headers=self._hdr(self.patient_token), json={
            "coupon_code": self.b2_offer_code,
            "hospital_id": self.hosp_id,
            "branch_id": self.branch2_id,
            "consultation_amount": 650,
        })
        self.assertEqual(apply_b2.status_code, 200, apply_b2.text)

    def test_05_reports_and_patient_independent_branch_discovery(self):
        # Owner gets consolidated organization report; Manager & Staff get 403
        rep_own = self.client.get("/hospital/organization/reports", headers=self._hdr(self.owner_token))
        self.assertEqual(rep_own.status_code, 200, rep_own.text)
        rep_json = rep_own.json()
        self.assertEqual(rep_json["totals"]["branches_count"], 2)
        self.assertEqual(rep_json["totals"]["total_tokens"], 2)

        self.assertEqual(
            self.client.get("/hospital/organization/reports", headers=self._hdr(self.mgr2_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/hospital/organization/reports", headers=self._hdr(self.staff2_token)).status_code,
            403,
        )

        # Patient independent branches directory & /hospitals branch serialization
        p_branches = self.client.get("/patient/branches").json()["branches"]
        mine = [b for b in p_branches if int(b["hospital_id"]) == int(self.hosp_id)]
        self.assertEqual(len(mine), 2)
        b1_p = next(b for b in mine if int(b["id"]) == int(self.branch1_id))
        b2_p = next(b for b in mine if int(b["id"]) == int(self.branch2_id))
        self.assertEqual(b1_p["cover_image_url"], self.b1_cover_url)
        self.assertEqual(b2_p["cover_image_url"], self.b2_cover_url)
        self.assertNotEqual(b1_p["cover_image_url"], b2_p["cover_image_url"])

        # Direct patient inquiry scoped to Branch 2
        inq = self.client.post(f"/hospitals/{self.hosp_id}/patient-inquiry", json={
            "patient_name": f"Inquiry Pat {self.tag}",
            "patient_phone": "9988776655",
            "subject": "Cath Lab Timing",
            "message": "Is emergency cath lab open at night?",
            "branch_id": self.branch2_id,
        })
        self.assertEqual(inq.status_code, 200, inq.text)
        m_b1 = self.client.get(
            f"/hospitals/{self.hosp_id}/messages?branch_id={self.branch1_id}",
            headers=self._hdr(self.owner_token),
        ).json()["messages"]
        m_b2 = self.client.get(
            f"/hospitals/{self.hosp_id}/messages?branch_id={self.branch2_id}",
            headers=self._hdr(self.mgr2_token),
        ).json()["messages"]
        self.assertFalse(any(m["subject"] == "Cath Lab Timing" for m in m_b1))
        self.assertTrue(any(m["subject"] == "Cath Lab Timing" for m in m_b2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
