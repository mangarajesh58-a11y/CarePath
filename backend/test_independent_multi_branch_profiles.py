"""
Q-Arovia Comprehensive Verification Suite:
Multi-Branch Hospitals with Independent Branch Profiles, Logos/Photos,
Organization Doctor Profiles, Branch Offers, Closures, Queues, and RBAC Isolation.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
import socket
import sys
import threading
import time
import uuid
import unittest
from datetime import datetime, timedelta

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

import uvicorn
import websockets
import httpx
from fastapi.testclient import TestClient
from sqlalchemy import text
from database import SessionLocal
from models import (
    Admin,
    AdminAuditLog,
    DurableStorageObject,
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
    MedicalDocument,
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
    MEDICAL_DOCUMENTS_DIR,
    allocate_token_number,
    create_access_token,
    get_ist_today,
    hash_password,
    ws_manager,
    _LOGIN_ATTEMPTS,
)


class _LiveUvicornServer:
    """Ephemeral single-event-loop Uvicorn server for authentic concurrent WebSocket verification."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app
        self.port = None
        self.server = None
        self.thread = None

    def __enter__(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        sock.close()

        config = uvicorn.Config(
            self.asgi_app,
            host="127.0.0.1",
            port=self.port,
            log_level="error",
            access_log=False,
        )
        self.server = uvicorn.Server(config)
        self.server.install_signal_handlers = lambda: None
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()

        deadline = time.time() + 15.0
        while time.time() < deadline:
            if self.server.started:
                try:
                    with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                        return self
                except OSError:
                    pass
            time.sleep(0.05)
        raise RuntimeError("Timed out starting temporary Uvicorn server for WebSocket tests")

    @property
    def ws_base(self) -> str:
        return f"ws://127.0.0.1:{self.port}"

    @property
    def http_base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.server:
            self.server.should_exit = True
        if self.thread:
            self.thread.join(timeout=5.0)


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
        cls.created_patient_ids = []
        cls.created_doc_files = []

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
                else:
                    for hid_del in hids:
                        cls.db.execute(text("DELETE FROM token_sequences WHERE hospital_id = :hid"), {"hid": hid_del})
                doc_rows = cls.db.query(MedicalDocument).filter(MedicalDocument.hospital_id.in_(hids)).all()
                for mdoc in doc_rows:
                    if mdoc.stored_filename:
                        cls.created_doc_files.append(os.path.basename(mdoc.stored_filename))
                    if mdoc.storage_object_key:
                        cls.db.query(DurableStorageObject).filter(
                            DurableStorageObject.object_key == mdoc.storage_object_key
                        ).delete(synchronize_session=False)
                cls.db.query(MedicalDocument).filter(MedicalDocument.hospital_id.in_(hids)).delete(synchronize_session=False)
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
            if cls.created_patient_ids:
                cls.db.query(UserSession).filter(
                    UserSession.user_id.in_(cls.created_patient_ids),
                    UserSession.role == "patient",
                ).delete(synchronize_session=False)
                cls.db.query(Patient).filter(Patient.id.in_(cls.created_patient_ids)).delete(synchronize_session=False)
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
        for fname in set(cls.created_doc_files):
            try:
                fpath = os.path.join(MEDICAL_DOCUMENTS_DIR, fname)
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

    def test_06_websocket_and_cross_tenant_branch_tampering(self):
        # 1. Branch 2 Manager tampering on /ws/ticket?branch_id=branch1 -> 403
        t_hack = self.client.post(
            f"/ws/ticket?branch_id={self.branch1_id}",
            headers=self._hdr(self.mgr2_token),
        )
        self.assertEqual(t_hack.status_code, 403, t_hack.text)

        # Own branch ticket carries branch2_id
        t_ok = self.client.post("/ws/ticket", headers=self._hdr(self.mgr2_token))
        self.assertEqual(t_ok.status_code, 200, t_ok.text)
        self.assertEqual(t_ok.json()["branch_id"], self.branch2_id)
        mgr2_ticket = t_ok.json()["ticket"]

        # Owner Branch 1 ticket & Branch 2 ticket checks
        t_own_b1 = self.client.post(f"/ws/ticket?branch_id={self.branch1_id}", headers=self._hdr(self.owner_token))
        self.assertEqual(t_own_b1.status_code, 200, t_own_b1.text)
        own_b1_ticket = t_own_b1.json()["ticket"]

        # Second isolated patient for cross-patient WS isolation assertion
        other_pat = Patient(
            full_name=f"Other Pat {self.tag}",
            email=f"other_pat_{self.tag}@example.com",
            phone=f"97{int(time.time()) % 100000000:08d}"[:10],
            password=hash_password("PatPass123!"),
        )
        self.db.add(other_pat)
        self.db.commit()
        self.db.refresh(other_pat)
        self.created_patient_ids.append(other_pat.id)
        other_pat_token = create_access_token(other_pat.id, "patient")

        t_pat1 = self.client.post("/ws/ticket", headers=self._hdr(self.patient_token))
        self.assertEqual(t_pat1.status_code, 200, t_pat1.text)
        pat1_ticket = t_pat1.json()["ticket"]

        t_pat2 = self.client.post("/ws/ticket", headers=self._hdr(other_pat_token))
        self.assertEqual(t_pat2.status_code, 200, t_pat2.text)
        pat2_ticket = t_pat2.json()["ticket"]

        t_hack_ok = self.client.post("/ws/ticket", headers=self._hdr(self.mgr2_token)).json()["ticket"]

        async def _recv_json(ws, timeout=5.0):
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            return json.loads(raw)

        async def _expect_rejected(ws_url):
            try:
                async with websockets.connect(ws_url, open_timeout=5, close_timeout=2, proxy=None) as ws:
                    await asyncio.wait_for(ws.recv(), timeout=5.0)
                    self.fail(f"Expected WebSocket rejection for: {ws_url}")
            except (websockets.exceptions.InvalidStatus, websockets.exceptions.ConnectionClosedError, websockets.exceptions.InvalidHandshake):
                pass

        async def _run_ws_suite(ws_base):
            # Reject manager cross-branch JWT URL tampering, ticket tampering, spoofed patient phone, and invalid branch_id
            await _expect_rejected(f"{ws_base}/ws/messages?token={self.mgr2_token}&branch_id={self.branch1_id}")
            await _expect_rejected(f"{ws_base}/ws/messages?ticket={t_hack_ok}&branch_id={self.branch1_id}")
            await _expect_rejected(f"{ws_base}/ws/messages?role=public_display&hospital_id={self.hosp_id}&branch_id=9999999")
            await _expect_rejected(f"{ws_base}/ws/messages?token={other_pat_token}&role=patient&phone={self.patient.phone}")

            async with websockets.connect(f"{ws_base}/ws/messages?ticket={own_b1_ticket}", open_timeout=5, close_timeout=2, proxy=None) as ws_b1, \
                       websockets.connect(f"{ws_base}/ws/messages?ticket={mgr2_ticket}", open_timeout=5, close_timeout=2, proxy=None) as ws_b2, \
                       websockets.connect(f"{ws_base}/ws/messages?ticket={pat1_ticket}", open_timeout=5, close_timeout=2, proxy=None) as ws_pat1, \
                       websockets.connect(f"{ws_base}/ws/messages?ticket={pat2_ticket}", open_timeout=5, close_timeout=2, proxy=None) as ws_pat2:

                ack1 = await _recv_json(ws_b1)
                ack2 = await _recv_json(ws_b2)
                p1_ack = await _recv_json(ws_pat1)
                p2_ack = await _recv_json(ws_pat2)
                self.assertEqual(ack1["type"], "connection_ack")
                self.assertEqual(ack1["client"]["branch_id"], self.branch1_id)
                self.assertEqual(ack2["type"], "connection_ack")
                self.assertEqual(ack2["client"]["branch_id"], self.branch2_id)
                self.assertEqual(p1_ack["type"], "connection_ack")
                self.assertEqual(p2_ack["type"], "connection_ack")

                # A. Patient sends inquiry specifically to Branch 2 -> ws_b2 & ws_pat1 receive it, ws_b1 & ws_pat2 MUST NOT
                await ws_pat1.send(json.dumps({
                    "type": "patient_inquiry",
                    "hospital_id": self.hosp_id,
                    "branch_id": self.branch2_id,
                    "patient_name": f"WS Pat {self.tag}",
                    "patient_phone": self.patient.phone,
                    "subject": f"WS Branch 2 Only {self.tag}",
                    "message": "Testing WS Branch 2 isolation",
                }))
                msg_b2 = await _recv_json(ws_b2)
                self.assertEqual(msg_b2["type"], "new_patient_inquiry")
                self.assertEqual(msg_b2["inquiry"]["branch_id"], self.branch2_id)
                pat1_conf = await _recv_json(ws_pat1)
                self.assertEqual(pat1_conf["type"], "new_patient_inquiry")
                inq_b2_id = msg_b2["inquiry"]["id"]

                await ws_b1.send(json.dumps({"type": "ping"}))
                b1_next = await _recv_json(ws_b1)
                self.assertEqual(b1_next["type"], "pong", f"Branch 1 socket leaked Branch 2 inquiry: {b1_next}")

                await ws_pat2.send(json.dumps({"type": "ping"}))
                p2_next = await _recv_json(ws_pat2)
                self.assertEqual(p2_next["type"], "pong", f"Other patient leaked Pat1 inquiry: {p2_next}")

                # B. Patient sends inquiry specifically to Branch 1 -> ws_b1 receives it, ws_b2 MUST NOT
                await ws_pat1.send(json.dumps({
                    "type": "patient_inquiry",
                    "hospital_id": self.hosp_id,
                    "branch_id": self.branch1_id,
                    "patient_name": f"WS Pat {self.tag}",
                    "patient_phone": self.patient.phone,
                    "subject": f"WS Branch 1 Only {self.tag}",
                    "message": "Testing WS Branch 1 isolation",
                }))
                msg_b1 = await _recv_json(ws_b1)
                self.assertEqual(msg_b1["type"], "new_patient_inquiry")
                self.assertEqual(msg_b1["inquiry"]["branch_id"], self.branch1_id)
                _ = await _recv_json(ws_pat1)

                await ws_b2.send(json.dumps({"type": "ping"}))
                b2_next = await _recv_json(ws_b2)
                self.assertEqual(b2_next["type"], "pong", f"Branch 2 socket leaked Branch 1 inquiry: {b2_next}")

                # C. Branch 2 Manager replies to Branch 2 inquiry -> Patient 1 receives it, ws_b1 & ws_pat2 MUST NOT
                await ws_b2.send(json.dumps({
                    "type": "hospital_reply",
                    "inquiry_id": inq_b2_id,
                    "message": "Branch 2 desk confirmed slot",
                }))
                pat1_rep = await _recv_json(ws_pat1)
                self.assertEqual(pat1_rep["type"], "hospital_inquiry_reply")
                self.assertEqual(pat1_rep["reply"]["branch_id"], self.branch2_id)
                _ = await _recv_json(ws_b2)

                await ws_b1.send(json.dumps({"type": "ping"}))
                b1_after_reply = await _recv_json(ws_b1)
                self.assertEqual(b1_after_reply["type"], "pong", f"Branch 1 leaked Branch 2 reply: {b1_after_reply}")

                await ws_pat2.send(json.dumps({"type": "ping"}))
                p2_after_reply = await _recv_json(ws_pat2)
                self.assertEqual(p2_after_reply["type"], "pong", f"Patient 2 leaked Patient 1 reply: {p2_after_reply}")

        with _LiveUvicornServer(app) as srv:
            asyncio.run(_run_ws_suite(srv.ws_base))

        # Cross-branch parameter tampering & delete protection for Branch Manager
        self.assertEqual(
            self.client.get(f"/hospital/offers/redemptions?branch_id={self.branch1_id}", headers=self._hdr(self.mgr2_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/hospital/finance/overview", headers=self._hdr(self.mgr2_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f"/hospital/branches/{self.branch2_id}", headers=self._hdr(self.mgr2_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.put(f"/doctors/{self.doc_b1_id}", headers=self._hdr(self.mgr2_token), json={"room_number": "HACK"}).status_code,
            403,
        )

    def test_07_document_websocket_branch_isolation(self):
        # Create isolated tokens for Branch 1 (on patient) so we can upload/delete medical docs
        appt_date = get_ist_today().isoformat()
        res_tok = self.client.post(
            "/walk-in-tokens",
            headers=self._hdr(self.owner_token),
            json={
                "patient_name": f"Doc Pat {self.tag}",
                "patient_phone": self.patient.phone,
                "doctor_id": self.doc_b1_id,
                "doctor": f"Dr. Arjun Mehta {self.tag}",
                "department": "Cardiology",
                "branch_id": self.branch1_id,
                "appointment_date": appt_date,
            },
        )
        self.assertEqual(res_tok.status_code, 200, res_tok.text)
        b1_tok_id = res_tok.json()["token"]["id"]

        # Also verify missing/invalid tenant context rejects broadcast_document_event explicitly
        with self.assertRaises(ValueError):
            asyncio.run(ws_manager.broadcast_document_event(
                event_type="document_uploaded",
                token_id=b1_tok_id,
                hospital_id=self.hosp_id,
                organization_id=self.org_id + 9999,
                branch_id=self.branch1_id,
            ))
        with self.assertRaises(ValueError):
            asyncio.run(ws_manager.broadcast_document_event(
                event_type="document_uploaded",
                token_id=b1_tok_id,
                hospital_id=self.hosp_id,
                organization_id=self.org_id,
                branch_id=self.branch2_id,
            ))
        # Missing branch context when token has no branch_id must raise ValueError and never broadcast
        unscoped_tok = Token(
            patient_id=self.patient.id,
            patient_name=self.patient.full_name,
            patient_phone=self.patient.phone,
            hospital=f"Unscoped {self.tag}",
            hospital_id=self.hosp_id,
            organization_id=self.org_id,
            branch_id=None,
            department="General",
            doctor="Doc",
            token_number=9991,
            appointment_date=get_ist_today(),
            status="waiting",
            booking_type="walk_in",
        )
        self.db.add(unscoped_tok)
        self.db.commit()
        self.db.refresh(unscoped_tok)
        with self.assertRaises(ValueError):
            asyncio.run(ws_manager.broadcast_document_event(
                event_type="document_uploaded",
                token_id=unscoped_tok.id,
                hospital_id=self.hosp_id,
            ))

        t_b1 = self.client.post(f"/ws/ticket?branch_id={self.branch1_id}", headers=self._hdr(self.owner_token)).json()["ticket"]
        t_b2 = self.client.post("/ws/ticket", headers=self._hdr(self.mgr2_token)).json()["ticket"]
        t_pat = self.client.post("/ws/ticket", headers=self._hdr(self.patient_token)).json()["ticket"]
        t_adm = self.client.post("/ws/ticket", headers=self._hdr(self.admin_token)).json()["ticket"]

        async def _recv(ws, timeout=5.0):
            return json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))

        async def _run_doc_ws(ws_base, http_base):
            async with websockets.connect(f"{ws_base}/ws/messages?ticket={t_b1}", open_timeout=5, close_timeout=2, proxy=None) as ws_b1, \
                       websockets.connect(f"{ws_base}/ws/messages?ticket={t_b2}", open_timeout=5, close_timeout=2, proxy=None) as ws_b2, \
                       websockets.connect(f"{ws_base}/ws/messages?ticket={t_pat}", open_timeout=5, close_timeout=2, proxy=None) as ws_pat, \
                       websockets.connect(f"{ws_base}/ws/messages?ticket={t_adm}", open_timeout=5, close_timeout=2, proxy=None) as ws_adm:

                for w in (ws_b1, ws_b2, ws_pat, ws_adm):
                    ack = await _recv(w)
                    self.assertEqual(ack["type"], "connection_ack")

                # Reject unscoped hospital document_update direct call cleanly
                await ws_manager.broadcast_to_hospital(
                    self.hosp_id,
                    {"type": "document_update", "event": "MEDICAL_DOCUMENT_UPLOADED", "token_id": b1_tok_id},
                )

                # Upload PDF on Branch 1 token via HTTP against the live Uvicorn server -> single event loop WS broadcast
                async with httpx.AsyncClient(base_url=http_base, timeout=10.0, trust_env=False) as aclient:
                    res_up = await aclient.post(
                        f"/tokens/{b1_tok_id}/documents",
                        headers=self._hdr(self.patient_token),
                        files=[("files", ("branch1_rx.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF", "application/pdf"))],
                    )
                self.assertEqual(res_up.status_code, 200, res_up.text)
                doc_id = res_up.json()["documents"][0]["id"]

                # Branch 1, authorized Patient, and Admin all receive document_update with org & branch context
                ev_b1 = await _recv(ws_b1)
                self.assertEqual(ev_b1["type"], "document_update")
                self.assertEqual(ev_b1["organization_id"], self.org_id)
                self.assertEqual(ev_b1["branch_id"], self.branch1_id)

                ev_pat = await _recv(ws_pat)
                self.assertEqual(ev_pat["type"], "document_update")
                self.assertEqual(ev_pat["branch_id"], self.branch1_id)

                ev_adm = await _recv(ws_adm)
                self.assertEqual(ev_adm["type"], "document_update")
                self.assertEqual(ev_adm["organization_id"], self.org_id)
                self.assertEqual(ev_adm["branch_id"], self.branch1_id)

                # Branch 2 MUST NOT receive Branch 1's private document notification
                await ws_b2.send(json.dumps({"type": "ping"}))
                b2_msg = await _recv(ws_b2)
                self.assertEqual(b2_msg["type"], "pong", f"Branch 2 leaked Branch 1 document event: {b2_msg}")

                return doc_id

        with _LiveUvicornServer(app) as srv:
            doc_id = asyncio.run(_run_doc_ws(srv.ws_base, srv.http_base))

        # REST cross-branch medical document protection: Branch 2 manager cannot list/download/delete Branch 1 doc
        self.assertEqual(
            self.client.get(f"/tokens/{b1_tok_id}/documents", headers=self._hdr(self.mgr2_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(f"/patient/documents/{doc_id}", headers=self._hdr(self.mgr2_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f"/patient/documents/{doc_id}", headers=self._hdr(self.mgr2_token)).status_code,
            403,
        )

    def test_08_token_sequence_branch_isolation_and_concurrency(self):
        # Verify unlinked (doctor_id=None) sequences & branch-specific doctor sequences stay isolated
        seq_date = get_ist_today() + timedelta(days=3)
        unlinked_doc_name = f"Dr. Seq Isolation {self.tag}"

        for i in range(1, 13):
            n_b1 = allocate_token_number(
                self.db,
                hospital_id=self.hosp_id,
                department="General",
                doctor=unlinked_doc_name,
                appointment_date=seq_date,
                doctor_id=None,
                branch_id=self.branch1_id,
            )
            self.assertEqual(n_b1, i)
        self.db.commit()

        # Walk-in token #12 complete -> online token #13 for Branch A
        next_b1_online = allocate_token_number(
            self.db,
            hospital_id=self.hosp_id,
            department="General",
            doctor=f"Seq Isolation {self.tag}",  # normalized doctor name without Dr. prefix
            appointment_date=seq_date,
            doctor_id=None,
            branch_id=self.branch1_id,
        )
        self.assertEqual(next_b1_online, 13)

        # Branch B must maintain a completely independent sequence starting at 1
        b2_first = allocate_token_number(
            self.db,
            hospital_id=self.hosp_id,
            department="General",
            doctor=unlinked_doc_name,
            appointment_date=seq_date,
            doctor_id=None,
            branch_id=self.branch2_id,
        )
        self.assertEqual(b2_first, 1)
        b2_second = allocate_token_number(
            self.db,
            hospital_id=self.hosp_id,
            department="General",
            doctor=f"Seq Isolation {self.tag}",
            appointment_date=seq_date,
            doctor_id=None,
            branch_id=self.branch2_id,
        )
        self.assertEqual(b2_second, 2)
        self.db.commit()

        # Simultaneous walk-in bookings across Branch 1 and Branch 2 -> zero duplicates
        conc_date = get_ist_today().isoformat()
        b1_before = (
            self.client.get(
                "/tokens/next-available",
                params={"hospital_id": self.hosp_id, "branch_id": self.branch1_id, "doctor_id": self.doc_b1_id, "appointment_date": conc_date},
            ).json()["next_token_number"]
            - 1
        )
        b2_before = (
            self.client.get(
                "/tokens/next-available",
                params={"hospital_id": self.hosp_id, "branch_id": self.branch2_id, "doctor_id": self.doc_b2_id, "appointment_date": conc_date},
            ).json()["next_token_number"]
            - 1
        )

        def _book_walkin(idx_and_branch):
            idx, bid, did = idx_and_branch
            r = self.client.post(
                "/walk-in-tokens",
                headers=self._hdr(self.owner_token),
                json={
                    "patient_name": f"ConcPat {idx} {self.tag}",
                    "patient_phone": f"91{idx:08d}"[:10],
                    "doctor_id": did,
                    "doctor": f"Dr. Arjun Mehta {self.tag}",
                    "department": "Cardiology",
                    "branch_id": bid,
                },
            )
            return r.status_code, r.json()

        jobs = [
            (i, self.branch1_id if i % 2 == 0 else self.branch2_id, self.doc_b1_id if i % 2 == 0 else self.doc_b2_id)
            for i in range(10)
        ]
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(_book_walkin, jobs))

        b1_nums = []
        b2_nums = []
        for idx, (sc, body) in enumerate(results):
            self.assertEqual(sc, 200, f"Concurrent booking failed: {body}")
            tok = body["token"]
            if jobs[idx][1] == self.branch1_id:
                b1_nums.append(tok["token_number"])
            else:
                b2_nums.append(tok["token_number"])

        self.assertEqual(len(set(b1_nums)), 5)
        self.assertEqual(len(set(b2_nums)), 5)
        self.assertEqual(sorted(b1_nums), list(range(b1_before + 1, b1_before + 6)))
        self.assertEqual(sorted(b2_nums), list(range(b2_before + 1, b2_before + 6)))

    def test_09_hospital_display_websocket_branch_isolation(self):
        # Verify display.html includes branchId in QAroviaRealtime.connect and rejects cross-branch frames
        display_path = os.path.join(os.path.dirname(__file__), "hospital", "display.html")
        with open(display_path, "r", encoding="utf-8") as df:
            display_src = df.read()
        self.assertIn("branchId:", display_src)
        self.assertIn("public_display", display_src)

        async def _recv(ws, timeout=5.0):
            return json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))

        async def _run_display_ws(ws_base, http_base):
            async with websockets.connect(
                f"{ws_base}/ws/messages?role=public_display&hospital_id={self.hosp_id}&branch_id={self.branch1_id}",
                open_timeout=5,
                close_timeout=2,
                proxy=None,
            ) as disp_b1, websockets.connect(
                f"{ws_base}/ws/messages?role=public_display&hospital_id={self.hosp_id}&branch_id={self.branch2_id}",
                open_timeout=5,
                close_timeout=2,
                proxy=None,
            ) as disp_b2:

                ack1 = await _recv(disp_b1)
                ack2 = await _recv(disp_b2)
                self.assertEqual(ack1["client"]["role"], "visitor")
                self.assertEqual(ack1["client"]["branch_id"], self.branch1_id)
                self.assertEqual(ack2["client"]["branch_id"], self.branch2_id)

                # Trigger real Branch 2 live queue event through live Uvicorn HTTP endpoint
                async with httpx.AsyncClient(base_url=http_base, timeout=10.0, trust_env=False) as aclient:
                    r_w = await aclient.post(
                        "/walk-in-tokens",
                        headers=self._hdr(self.mgr2_token),
                        json={
                            "patient_name": f"Display Pat {self.tag}",
                            "patient_phone": "9999988888",
                            "doctor_id": self.doc_b2_id,
                            "doctor": f"Dr. Arjun Mehta {self.tag}",
                            "department": "Cardiology",
                            "branch_id": self.branch2_id,
                            "appointment_date": get_ist_today().isoformat(),
                        },
                    )
                    self.assertEqual(r_w.status_code, 200, r_w.text)
                    b2_tok_id = r_w.json()["token"]["id"]

                ev2 = await _recv(disp_b2)
                self.assertEqual(ev2["type"], "token_update")
                self.assertEqual(ev2["branch_id"], self.branch2_id)
                self.assertNotIn("patient_phone", ev2.get("token", {}))

                # Call the Branch 2 token -> Branch 2 display receives serving update, Branch 1 display never does
                async with httpx.AsyncClient(base_url=http_base, timeout=10.0, trust_env=False) as aclient:
                    r_call = await aclient.put(
                        f"/tokens/{b2_tok_id}/call",
                        headers=self._hdr(self.mgr2_token),
                    )
                    self.assertEqual(r_call.status_code, 200, r_call.text)

                ev2_call = await _recv(disp_b2)
                self.assertEqual(ev2_call["type"], "token_update")
                self.assertEqual(ev2_call["branch_id"], self.branch2_id)
                self.assertEqual(ev2_call["token"]["status"], "serving")

                await disp_b1.send(json.dumps({"type": "ping"}))
                b1_msg = await _recv(disp_b1)
                self.assertEqual(b1_msg["type"], "pong", f"Branch 1 TV display leaked Branch 2 update: {b1_msg}")

        with _LiveUvicornServer(app) as srv:
            asyncio.run(_run_display_ws(srv.ws_base, srv.http_base))


if __name__ == "__main__":
    unittest.main(verbosity=2)
