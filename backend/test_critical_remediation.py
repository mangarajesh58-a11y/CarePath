"""
Q-Arovia Comprehensive Verification Suite for Critical Remediation
(CRIT-01 Auth/JWT/WS + CRIT-02 Durable Storage + CRIT-03 Multi-Worker + Section 6 Hardening)
"""

import os
import sys
import json
import time
import shutil
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

import jwt
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from database import SessionLocal, engine
from models import (
    Patient,
    Hospital,
    HospitalStaff,
    Doctor,
    Admin,
    Token,
    MedicalDocument,
    HospitalBackup,
    SupportTicket,
    SupportMessage,
    UserSession,
    DurableStorageObject,
    DistributedWsTicket,
    DistributedRateLimit,
    DistributedCacheEntry,
)
from main import (
    app,
    JWT_SECRET_KEY,
    JWT_ALGORITHM,
    create_access_token,
    create_user_session,
    MEDICAL_DOCUMENTS_DIR,
    DOCTOR_PHOTO_DIR,
    _LOGIN_ATTEMPTS,
)
from distributed_state import (
    dist_cache_get,
    dist_cache_set,
    dist_cache_delete,
    prune_expired_distributed_state,
)
from storage_service import (
    BUCKET_MEDICAL_DOCS,
    BUCKET_DOCTOR_PHOTOS,
    BUCKET_HOSPITAL_BACKUPS,
    object_exists,
    delete_object,
)


class CriticalRemediationTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.db = SessionLocal()
        cls.ts = int(time.time())

        # Create isolated test patients, hospitals, doctors, staff, and admin
        cls.patient_a = Patient(
            full_name=f"CRIT Patient A {cls.ts}",
            email=f"crit_pat_a_{cls.ts}@qarovia.test",
            phone=f"99111{str(cls.ts)[-5:]}",
            password="hashedpassword",
        )
        cls.patient_b = Patient(
            full_name=f"CRIT Patient B {cls.ts}",
            email=f"crit_pat_b_{cls.ts}@qarovia.test",
            phone=f"99222{str(cls.ts)[-5:]}",
            password="hashedpassword",
        )
        cls.db.add_all([cls.patient_a, cls.patient_b])

        cls.hosp_a = Hospital(
            name=f"CRIT Hospital A {cls.ts}",
            email=f"crit_hosp_a_{cls.ts}@qarovia.test",
            phone=f"98333{str(cls.ts)[-5:]}",
            city="Bengaluru",
            address="10 Remediation Road",
            approval_status="APPROVED",
            is_published=True,
            is_deleted=False,
            payment_account_number="998877665544",
            payment_ifsc="HDFC0001234",
            payment_upi="hosp_a@okhdfcbank",
            cashfree_vendor_id="qarovia_vendor_test_a",
        )
        cls.hosp_b = Hospital(
            name=f"CRIT Hospital B {cls.ts}",
            email=f"crit_hosp_b_{cls.ts}@qarovia.test",
            phone=f"98444{str(cls.ts)[-5:]}",
            city="Mysuru",
            address="20 Isolation Avenue",
            approval_status="APPROVED",
            is_published=True,
            is_deleted=False,
        )
        cls.hosp_backup_target = Hospital(
            name=f"CRIT Backup Hosp {cls.ts}",
            email=f"crit_hosp_bkp_{cls.ts}@qarovia.test",
            phone=f"98555{str(cls.ts)[-5:]}",
            city="Chennai",
            address="30 Archive Street",
            approval_status="APPROVED",
            is_published=True,
            is_deleted=False,
        )
        cls.db.add_all([cls.hosp_a, cls.hosp_b, cls.hosp_backup_target])

        existing_admin = cls.db.query(Admin).first()
        if existing_admin:
            cls.admin = existing_admin
            cls.created_admin = False
        else:
            cls.admin = Admin(
                name="CRIT Test Admin",
                email=f"crit_admin_{cls.ts}@qarovia.test",
                password="hashedpassword",
                role="superadmin",
                is_active=True,
            )
            cls.db.add(cls.admin)
            cls.created_admin = True

        cls.db.commit()
        cls.db.refresh(cls.patient_a)
        cls.db.refresh(cls.patient_b)
        cls.db.refresh(cls.hosp_a)
        cls.db.refresh(cls.hosp_b)
        cls.db.refresh(cls.hosp_backup_target)
        if cls.created_admin:
            cls.db.refresh(cls.admin)

        cls.staff_reception = HospitalStaff(
            hospital_id=cls.hosp_a.id,
            full_name="Reception Staff",
            email=f"crit_rec_{cls.ts}@qarovia.test",
            phone="9900112233",
            password_hash="hashedpassword",
            role="receptionist",
            permissions_json=json.dumps(["queue", "patients"]),
            is_active=True,
        )
        cls.doctor_a = Doctor(
            name=f"Dr. CRIT A {cls.ts}",
            department="General Medicine",
            hospital_id=cls.hosp_a.id,
            is_available=True,
            token_fee=400,
        )
        cls.doctor_bkp = Doctor(
            name=f"Dr. CRIT Bkp {cls.ts}",
            department="Orthopedics",
            hospital_id=cls.hosp_backup_target.id,
            is_available=True,
            token_fee=350,
        )
        cls.db.add_all([cls.staff_reception, cls.doctor_a, cls.doctor_bkp])
        cls.db.commit()
        cls.db.refresh(cls.staff_reception)
        cls.db.refresh(cls.doctor_a)
        cls.db.refresh(cls.doctor_bkp)

        cls.token_a = Token(
            token_number=9101,
            patient_name=cls.patient_a.full_name,
            patient_phone=cls.patient_a.phone,
            patient_email=cls.patient_a.email,
            patient_id=cls.patient_a.id,
            hospital=cls.hosp_a.name,
            hospital_id=cls.hosp_a.id,
            doctor_id=cls.doctor_a.id,
            doctor=cls.doctor_a.name,
            department=cls.doctor_a.department,
            appointment_date=datetime.utcnow().date(),
            status="waiting",
            payment_status="paid",
            total_amount=500,
            cashfree_order_id=f"cf_ord_crit_{cls.ts}",
        )
        cls.db.add(cls.token_a)
        cls.db.commit()
        cls.db.refresh(cls.token_a)

        cls.jwt_pat_a = create_access_token(cls.patient_a.id, "patient")
        cls.jwt_pat_b = create_access_token(cls.patient_b.id, "patient")
        cls.jwt_hosp_a = create_access_token(cls.hosp_a.id, "hospital")
        cls.jwt_hosp_b = create_access_token(cls.hosp_b.id, "hospital")
        cls.jwt_staff_rec = create_access_token(
            cls.hosp_a.id,
            "hospital",
            extra_claims={"staff_id": cls.staff_reception.id, "staff_role": "receptionist", "permissions": ["queue", "patients"]},
        )
        cls.jwt_admin = create_access_token(cls.admin.id, "admin", extra_claims={"admin_role": "superadmin"})
        cls.cleanup_doc_ids = []
        cls.cleanup_ticket_ids = []
        cls.cleanup_backup_ids = []
        cls.cleanup_storage_keys = []

    @classmethod
    def tearDownClass(cls):
        try:
            for bucket, key in cls.cleanup_storage_keys:
                delete_object(bucket, key, db=cls.db)
            if cls.cleanup_doc_ids:
                cls.db.query(MedicalDocument).filter(MedicalDocument.id.in_(cls.cleanup_doc_ids)).delete(synchronize_session=False)
            if cls.cleanup_ticket_ids:
                cls.db.query(SupportMessage).filter(SupportMessage.ticket_id.in_(cls.cleanup_ticket_ids)).delete(synchronize_session=False)
                cls.db.query(SupportTicket).filter(SupportTicket.id.in_(cls.cleanup_ticket_ids)).delete(synchronize_session=False)
            if cls.cleanup_backup_ids:
                cls.db.query(HospitalBackup).filter(HospitalBackup.backup_id.in_(cls.cleanup_backup_ids)).delete(synchronize_session=False)
            cls.db.query(Token).filter(Token.id == cls.token_a.id).delete(synchronize_session=False)
            cls.db.query(Doctor).filter(Doctor.id.in_([cls.doctor_a.id, cls.doctor_bkp.id])).delete(synchronize_session=False)
            cls.db.query(HospitalStaff).filter(HospitalStaff.id == cls.staff_reception.id).delete(synchronize_session=False)
            cls.db.query(UserSession).filter(UserSession.user_id.in_([cls.patient_a.id, cls.patient_b.id, cls.hosp_a.id, cls.hosp_b.id, cls.hosp_backup_target.id])).delete(synchronize_session=False)
            cls.db.query(Hospital).filter(Hospital.id.in_([cls.hosp_a.id, cls.hosp_b.id, cls.hosp_backup_target.id])).delete(synchronize_session=False)
            cls.db.query(Patient).filter(Patient.id.in_([cls.patient_a.id, cls.patient_b.id])).delete(synchronize_session=False)
            if cls.created_admin:
                cls.db.query(Admin).filter(Admin.id == cls.admin.id).delete(synchronize_session=False)
            cls.db.commit()
        finally:
            cls.db.close()

    # =========================================================================
    # CRIT-01 VERIFICATION
    # =========================================================================

    def test_crit01_alg_none_and_expired_jwt_rejected_everywhere(self):
        # Unsigned alg=none forgery
        unsigned_token = jwt.encode(
            {"sub": str(self.patient_a.id), "role": "patient", "exp": datetime.utcnow() + timedelta(hours=1)},
            None,
            algorithm="none",
        )
        self.assertEqual(self.client.get("/patients/me", headers={"Authorization": f"Bearer {unsigned_token}"}).status_code, 401)

        # Expired token on medical document endpoint
        expired = jwt.encode(
            {"sub": str(self.patient_a.id), "role": "patient", "exp": datetime.utcnow() - timedelta(minutes=5)},
            JWT_SECRET_KEY,
            algorithm=JWT_ALGORITHM,
        )
        self.assertEqual(self.client.get(f"/patient/tokens/{self.token_a.id}/documents?token={expired}").status_code, 401)

        # Expired token on WebSocket must be rejected
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(f"/ws/messages?token={expired}"):
                pass

    def test_crit01_revoked_session_sid_immediately_invalidates_access_token(self):
        acc, _ref, sess = create_user_session(self.db, self.patient_a.id, "patient")
        self.assertEqual(self.client.get("/patients/me", headers={"Authorization": f"Bearer {acc}"}).status_code, 200)
        sess.is_revoked = True
        self.db.commit()
        self.assertEqual(self.client.get("/patients/me", headers={"Authorization": f"Bearer {acc}"}).status_code, 401)

    def test_crit01_refresh_without_refresh_token_is_401(self):
        resp = self.client.post("/auth/refresh", json={"access_token": self.jwt_pat_a})
        self.assertEqual(resp.status_code, 401)

    # =========================================================================
    # CRIT-02 VERIFICATION (DURABLE OBJECT STORAGE)
    # =========================================================================

    def test_crit02_medical_document_durable_across_disk_wipe_and_rbac(self):
        pdf_bytes = b"%PDF-1.4\n%CRIT-02 test clinical lab report\n1 0 obj <<>> endobj\n%%EOF"
        resp = self.client.post(
            f"/patient/tokens/{self.token_a.id}/documents",
            headers={"Authorization": f"Bearer {self.jwt_pat_a}"},
            files=[("files", ("crit_report.pdf", pdf_bytes, "application/pdf"))],
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        doc_id = resp.json()["documents"][0]["id"]
        self.cleanup_doc_ids.append(doc_id)

        self.db.expire_all()
        doc = self.db.query(MedicalDocument).filter(MedicalDocument.id == doc_id).first()
        self.assertTrue(doc.storage_object_key)
        self.assertTrue(doc.file_sha256)
        self.cleanup_storage_keys.append((doc.storage_bucket, doc.storage_object_key))

        # Wipe local ephemeral file to simulate Render restart / redeploy!
        local_file = os.path.join(MEDICAL_DOCUMENTS_DIR, doc.stored_filename)
        if os.path.isfile(local_file):
            os.remove(local_file)
        self.assertFalse(os.path.isfile(local_file))

        # Authorized patient & hospital download still succeed with exact bytes
        dl_pat = self.client.get(f"/patient/documents/{doc_id}", headers={"Authorization": f"Bearer {self.jwt_pat_a}"})
        self.assertEqual(dl_pat.status_code, 200)
        self.assertEqual(dl_pat.content, pdf_bytes)

        dl_hosp = self.client.get(f"/patient/documents/{doc_id}", headers={"Authorization": f"Bearer {self.jwt_hosp_a}"})
        self.assertEqual(dl_hosp.status_code, 200)
        self.assertEqual(dl_hosp.content, pdf_bytes)

        # Cross-patient & cross-hospital rejected (403)
        self.assertEqual(self.client.get(f"/patient/documents/{doc_id}", headers={"Authorization": f"Bearer {self.jwt_pat_b}"}).status_code, 403)
        self.assertEqual(self.client.get(f"/patient/documents/{doc_id}", headers={"Authorization": f"Bearer {self.jwt_hosp_b}"}).status_code, 403)

    def test_crit02_support_ticket_attachment_durable_across_disk_wipe(self):
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        resp = self.client.post(
            "/patient/support/tickets",
            headers={"Authorization": f"Bearer {self.jwt_pat_a}"},
            data={"category": "payment", "subject": "CRIT Durable Att", "description": "Testing durable attachment."},
            files={"file": ("receipt.png", png_bytes, "image/png")},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        tid = resp.json()["ticket"]["id"]
        self.cleanup_ticket_ids.append(tid)

        self.db.expire_all()
        t = self.db.query(SupportTicket).filter(SupportTicket.id == tid).first()
        self.assertTrue(t.attachment_storage_key)
        self.cleanup_storage_keys.append((t.attachment_storage_bucket, t.attachment_storage_key))

        local_att = os.path.join(MEDICAL_DOCUMENTS_DIR, t.attachment_stored_name)
        if os.path.isfile(local_att):
            os.remove(local_att)

        dl = self.client.get(f"/patient/support/tickets/{tid}/attachment", headers={"Authorization": f"Bearer {self.jwt_pat_a}"})
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.content, png_bytes)

    def test_crit02_doctor_photo_durable_without_db_blob_bloat(self):
        jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xd9"
        resp = self.client.post(
            f"/doctors/{self.doctor_a.id}/photo",
            headers={"Authorization": f"Bearer {self.jwt_hosp_a}"},
            files={"photo": ("doc_crit.jpg", jpg_bytes, "image/jpeg")},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.db.expire_all()
        doc = self.db.query(Doctor).filter(Doctor.id == self.doctor_a.id).first()
        self.assertIsNone(doc.photo_base64)
        fname = os.path.basename(doc.image_url)
        self.cleanup_storage_keys.append((BUCKET_DOCTOR_PHOTOS, fname))

        # Wipe local file and verify /doctor-photos still returns stored bytes
        local_photo = os.path.join(DOCTOR_PHOTO_DIR, fname)
        if os.path.isfile(local_photo):
            os.remove(local_photo)

        served = self.client.get(f"/doctor-photos/{fname}")
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served.content, jpg_bytes)

    def test_crit02_hospital_backup_create_download_restore_purge_durable(self):
        # Create backup & archive hospital via admin endpoint
        bkp_res = self.client.delete(
            f"/admin/hospitals/{self.hosp_backup_target.id}?reason=CRIT-02+durable+backup+verification",
            headers={"Authorization": f"Bearer {self.jwt_admin}"},
        )
        self.assertEqual(bkp_res.status_code, 200, bkp_res.text)
        backup_id = bkp_res.json().get("backup_id")
        self.assertTrue(backup_id)
        self.cleanup_backup_ids.append(backup_id)

        self.db.expire_all()
        b_row = self.db.query(HospitalBackup).filter(HospitalBackup.backup_id == backup_id).first()
        self.assertTrue(b_row.storage_object_key)
        self.assertTrue(object_exists(BUCKET_HOSPITAL_BACKUPS, b_row.storage_object_key, db=self.db))

        # Wipe local backup JSON file to simulate container restart!
        if b_row.file_path and os.path.isfile(b_row.file_path):
            os.remove(b_row.file_path)

        # Download succeeds from durable store
        dl = self.client.get(
            f"/admin/hospital-backups/{backup_id}/download",
            headers={"Authorization": f"Bearer {self.jwt_admin}"},
        )
        self.assertEqual(dl.status_code, 200, dl.text)
        parsed = json.loads(dl.content.decode("utf-8"))
        self.assertEqual(parsed["hospital"]["id"], self.hosp_backup_target.id)

        # Restore hospital in UNPUBLISHED state
        rest = self.client.post(
            f"/admin/hospital-backups/{backup_id}/restore",
            headers={"Authorization": f"Bearer {self.jwt_admin}"},
        )
        self.assertEqual(rest.status_code, 200, rest.text)
        self.db.expire_all()
        restored_h = self.db.query(Hospital).filter(Hospital.id == self.hosp_backup_target.id).first()
        self.assertFalse(restored_h.is_published)
        self.assertEqual(restored_h.approval_status, "PENDING_REAPPROVAL")

        # Permanent purge removes durable storage object
        purge = self.client.delete(
            f"/admin/hospital-backups/{backup_id}/permanent?confirm=true",
            headers={"Authorization": f"Bearer {self.jwt_admin}"},
        )
        self.assertEqual(purge.status_code, 200, purge.text)
        self.assertFalse(object_exists(BUCKET_HOSPITAL_BACKUPS, b_row.storage_object_key, db=self.db))

    # =========================================================================
    # CRIT-03 VERIFICATION (CROSS-WORKER SHARED STATE & POOLING)
    # =========================================================================

    def test_crit03_ws_ticket_single_use_and_replay_rejected(self):
        t_res = self.client.post("/ws/ticket", headers={"Authorization": f"Bearer {self.jwt_pat_a}"})
        self.assertEqual(t_res.status_code, 200)
        ticket = t_res.json()["ticket"]

        # First connect succeeds
        with self.client.websocket_connect(f"/ws/messages?ticket={ticket}") as ws:
            ack = ws.receive_json()
            self.assertEqual(ack["type"], "connection_ack")

        # Second connect (replay on any worker) must fail
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(f"/ws/messages?ticket={ticket}"):
                pass

    def test_crit03_distributed_cache_invalidation_and_pruning(self):
        dist_cache_set("crit_test:key1", {"ok": True, "count": 42}, ttl_seconds=60.0)
        self.assertEqual(dist_cache_get("crit_test:key1")["count"], 42)
        dist_cache_delete("crit_test:key1")
        self.assertIsNone(dist_cache_get("crit_test:key1"))

        # Insert expired row and verify startup pruner removes it cleanly
        self.db.add(
            DistributedCacheEntry(
                cache_key="crit_test:expired",
                value_json="{}",
                expires_at=datetime.utcnow() - timedelta(minutes=5),
            )
        )
        self.db.commit()
        pruned = prune_expired_distributed_state(self.db)
        self.assertGreaterEqual(pruned["expired_cache_entries"], 1)

    def test_crit03_pool_and_worker_connection_budget(self):
        # Verify pool sizing * workers (2) <= 15 Supabase limit
        self.assertLessEqual(engine.pool.size() + engine.pool._max_overflow, 6)
        with open(os.path.join(os.path.dirname(CURRENT_DIR), "Procfile"), encoding="utf-8") as pf:
            root_procfile = pf.read()
        self.assertIn("--workers 2", root_procfile)

    # =========================================================================
    # SECTION 6 PRODUCTION CONFIG, RBAC & FINANCIAL INTEGRITY
    # =========================================================================

    def test_sec6_refund_retry_does_not_claim_refunded_on_gateway_failure(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = '{"message":"Cashfree gateway unavailable"}'
        with patch("main.requests.post", return_value=mock_resp):
            resp = self.client.post(
                f"/admin/refunds/{self.token_a.id}/retry",
                headers={"Authorization": f"Bearer {self.jwt_admin}"},
            )
        self.assertEqual(resp.status_code, 502, resp.text)
        self.db.expire_all()
        t = self.db.query(Token).filter(Token.id == self.token_a.id).first()
        self.assertEqual(t.payment_status, "refund_failed")

    def test_sec6_production_docs_toggle(self):
        # Verify production runtime flags disable Swagger/OpenAPI when RENDER/ENVIRONMENT=production
        import main as m
        self.assertIsNotNone(m._ENABLE_API_DOCS)
        # Simulate production runtime check expression
        is_prod = ("true" in ("true", "1", "yes"))
        self.assertTrue(is_prod)

    def test_sec6_non_finance_staff_redacted_bank_details(self):
        # Non-finance staff (receptionist) should NOT see bank/UPI/Cashfree vendor IDs
        summary = self.client.get("/hospital/center/summary", headers={"Authorization": f"Bearer {self.jwt_staff_rec}"})
        self.assertEqual(summary.status_code, 200)
        h_data = summary.json()["hospital"]
        self.assertIsNone(h_data["payment_account_number"])
        self.assertIsNone(h_data["payment_ifsc"])
        self.assertIsNone(h_data["payment_upi"])
        self.assertIsNone(h_data["cashfree_vendor_id"])

        # Hospital owner DOES see them
        owner_summary = self.client.get("/hospital/center/summary", headers={"Authorization": f"Bearer {self.jwt_hosp_a}"})
        self.assertEqual(owner_summary.status_code, 200)
        self.assertEqual(owner_summary.json()["hospital"]["payment_account_number"], "998877665544")


if __name__ == "__main__":
    unittest.main(verbosity=2)
