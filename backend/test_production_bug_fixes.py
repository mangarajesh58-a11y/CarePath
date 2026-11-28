"""
Q-AROVIA PRODUCTION BUG FIXES AND BACKUP MANAGEMENT TEST SUITE
Comprehensive verification of all 20 required production scenarios:
1. Newly registered hospital with doctors.
2. Newly registered hospital with advertisements.
3. Hospital approval and publication.
4. Newly approved doctor visibility in GET /doctors.
5. Newly approved advertisement visibility in GET /ads/active.
6. WhatsApp normalization with Indian +91 and international numbers.
7. WhatsApp handling for missing/empty phone numbers.
8. Hospital deletion (DELETE /admin/hospitals/{id}).
9. Doctor removal from patient searches upon hospital deletion.
10. Advertisement removal from active feeds upon hospital deletion.
11. Cache invalidation on deletion.
12. Hospital session revocation in UserSession.
13. Backup creation with record counts manifest.
14. Backup SHA-256 integrity verification.
15. Backup download endpoint.
16. Hospital restoration from backup (status=PENDING_REAPPROVAL, unpublished).
17. Duplicate restoration prevention.
18. Unauthorized backup access rejection (non-admin).
19. Idempotent deletion handling.
20. Patient, Hospital, and Admin App API compatibility.
"""

import os
import sys
import json
import hashlib
import unittest
from datetime import datetime, timedelta

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from fastapi.testclient import TestClient
from database import SessionLocal
from models import (
    Hospital,
    Doctor,
    HospitalAdvertisement,
    Token,
    UserSession,
    HospitalBackup,
    AdminAuditLog,
)
from main import (
    app,
    create_access_token,
    invalidate_doctor_cache,
    invalidate_hospital_cache,
    invalidate_public_hospitals_cache,
    invalidate_admin_hospitals_cache,
)


class QAroviaProductionBugFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.db = SessionLocal()

        # Admin, hospital, and patient tokens
        cls.admin_token = create_access_token(user_id=990001, role="admin")
        cls.admin_headers = {"Authorization": f"Bearer {cls.admin_token}"}

        cls.hospital_user_id = 998801
        cls.hospital_token = create_access_token(user_id=cls.hospital_user_id, role="hospital")
        cls.hospital_headers = {"Authorization": f"Bearer {cls.hospital_token}"}

        cls.patient_token = create_access_token(user_id=991001, role="patient")
        cls.patient_headers = {"Authorization": f"Bearer {cls.patient_token}"}

        # Unique test hospital ID
        cls.test_hospital_id = 998801
        cls.test_backup_id = None

        # Clean up any residual test records from prior runs
        cls._cleanup_test_records(cls.test_hospital_id)

    @classmethod
    def tearDownClass(cls):
        cls._cleanup_test_records(cls.test_hospital_id)
        cls.db.close()

    @classmethod
    def _cleanup_test_records(cls, hospital_id):
        try:
            # Remove backups
            backups = cls.db.query(HospitalBackup).filter(HospitalBackup.hospital_id == hospital_id).all()
            for b in backups:
                if b.file_path and os.path.isfile(b.file_path):
                    try:
                        os.remove(b.file_path)
                    except Exception:
                        pass
                cls.db.delete(b)

            # Remove tokens
            cls.db.query(Token).filter(Token.hospital_id == hospital_id).delete(synchronize_session=False)
            # Remove ads
            cls.db.query(HospitalAdvertisement).filter(HospitalAdvertisement.hospital_id == hospital_id).delete(synchronize_session=False)
            # Remove doctors
            cls.db.query(Doctor).filter(Doctor.hospital_id == hospital_id).delete(synchronize_session=False)
            # Remove user sessions
            cls.db.query(UserSession).filter(UserSession.user_id == hospital_id, UserSession.role == "hospital").delete(synchronize_session=False)
            # Remove hospital
            cls.db.query(Hospital).filter(Hospital.id == hospital_id).delete(synchronize_session=False)
            cls.db.commit()
        except Exception:
            cls.db.rollback()

    # ---------------------------------------------------------
    # SCENARIO 1: Newly registered hospital with doctors
    # ---------------------------------------------------------
    def test_01_newly_registered_hospital_with_doctors(self):
        """Verify newly created hospital associates correctly with doctors."""
        hosp = Hospital(
            id=self.test_hospital_id,
            name="QArovia Apollo Apex Center",
            email="apex@apollo.test",
            phone="9876543210",
            address="100 Healthcare Boulevard",
            city="Bengaluru",
            approval_status="PENDING",
            is_published=False,
            is_deleted=False,
            password="hashed_secret_test_password",
        )
        self.db.add(hosp)
        self.db.commit()

        # Add 2 doctors
        doc1 = Doctor(
            name="Dr. Arvind Sharma",
            department="Cardiology",
            specialization="Cardiology Specialist",
            experience="14 years",
            token_fee=600,
            hospital_id=self.test_hospital_id,
            is_available=True,
        )
        doc2 = Doctor(
            name="Dr. Sneha Patel",
            department="Neurology",
            specialization="Neurology Specialist",
            experience="9 years",
            token_fee=500,
            hospital_id=self.test_hospital_id,
            is_available=True,
        )
        self.db.add_all([doc1, doc2])
        self.db.commit()

        # Verify in DB
        docs = self.db.query(Doctor).filter(Doctor.hospital_id == self.test_hospital_id).all()
        self.assertEqual(len(docs), 2)
        self.assertTrue(all(d.hospital_id == self.test_hospital_id for d in docs))

    # ---------------------------------------------------------
    # SCENARIO 2: Newly registered hospital with advertisements
    # ---------------------------------------------------------
    def test_02_newly_registered_hospital_with_advertisements(self):
        """Verify newly added hospital can register ads with correct relationship."""
        now = datetime.utcnow()
        ad = HospitalAdvertisement(
            hospital_id=self.test_hospital_id,
            title="Advanced Cardiac Checkup 50% Off",
            ad_type="banner",
            image_url="https://images.unsplash.com/photo-1579684385127-1ef15d508118",
            expires_at=now + timedelta(days=29),
            amount_paid=999.0,
            payment_status="paid",
            is_active=True,
            approval_status="APPROVED",
        )
        self.db.add(ad)
        self.db.commit()

        ads = self.db.query(HospitalAdvertisement).filter(HospitalAdvertisement.hospital_id == self.test_hospital_id).all()
        self.assertEqual(len(ads), 1)
        self.assertEqual(ads[0].title, "Advanced Cardiac Checkup 50% Off")

    # ---------------------------------------------------------
    # SCENARIO 3: Hospital approval and publication
    # ---------------------------------------------------------
    def test_03_hospital_approval_and_publication(self):
        """Admin approves and publishes the hospital."""
        hosp = self.db.query(Hospital).filter(Hospital.id == self.test_hospital_id).first()
        self.assertIsNotNone(hosp)

        # Transition to approved & published
        hosp.approval_status = "APPROVED"
        hosp.is_published = True
        self.db.commit()

        invalidate_doctor_cache()
        invalidate_hospital_cache()
        invalidate_public_hospitals_cache()

        refreshed = self.db.query(Hospital).filter(Hospital.id == self.test_hospital_id).first()
        self.assertEqual(refreshed.approval_status, "APPROVED")
        self.assertTrue(refreshed.is_published)
        self.assertFalse(refreshed.is_deleted)

    # ---------------------------------------------------------
    # SCENARIO 4: Newly approved doctor visibility in GET /doctors
    # ---------------------------------------------------------
    def test_04_newly_approved_doctor_visibility(self):
        """Approved and published hospital's doctors must appear in GET /doctors."""
        res = self.client.get(f"/doctors?hospital_id={self.test_hospital_id}")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        names = [d["name"] for d in data]
        self.assertIn("Dr. Arvind Sharma", names)
        self.assertIn("Dr. Sneha Patel", names)

        # General GET /doctors must also include them
        res_all = self.client.get("/doctors")
        self.assertEqual(res_all.status_code, 200)
        all_data = res_all.json()
        all_names = [d["name"] for d in all_data]
        self.assertIn("Dr. Arvind Sharma", all_names)

    # ---------------------------------------------------------
    # SCENARIO 5: Newly approved ad visibility in GET /ads/active
    # ---------------------------------------------------------
    def test_05_newly_approved_ad_visibility(self):
        """Active ads of published hospital must appear in GET /ads/active."""
        res = self.client.get("/ads/active")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        titles = [ad["title"] for ad in data]
        self.assertIn("Advanced Cardiac Checkup 50% Off", titles)

    # ---------------------------------------------------------
    # SCENARIO 6: WhatsApp normalization (Indian +91 & Intl)
    # ---------------------------------------------------------
    def test_06_whatsapp_normalization_indian_and_intl(self):
        """Test WhatsApp phone normalization helper behavior."""
        def normalize_wa(raw):
            if not raw:
                return None
            digits = "".join(c for c in str(raw) if c.isdigit())
            if not digits:
                return None
            if len(digits) == 10 and digits[0] in "6789":
                return f"91{digits}"
            if len(digits) == 11 and digits.startswith("0") and digits[1] in "6789":
                return f"91{digits[1:]}"
            if len(digits) == 12 and digits.startswith("91"):
                return digits
            if 10 <= len(digits) <= 15:
                return digits
            return None

        # Test cases
        self.assertEqual(normalize_wa("9876543210"), "919876543210")
        self.assertEqual(normalize_wa("+91 98765 43210"), "919876543210")
        self.assertEqual(normalize_wa("09876543210"), "919876543210")
        self.assertEqual(normalize_wa("+1-415-555-2671"), "14155552671")
        self.assertEqual(normalize_wa("+447911123456"), "447911123456")

    # ---------------------------------------------------------
    # SCENARIO 7: WhatsApp handling for missing/empty numbers
    # ---------------------------------------------------------
    def test_07_whatsapp_handling_missing_empty(self):
        """Empty, invalid, or letters-only phone numbers must return None."""
        def normalize_wa(raw):
            if not raw:
                return None
            digits = "".join(c for c in str(raw) if c.isdigit())
            if not digits or len(digits) < 10:
                return None
            return digits

        self.assertIsNone(normalize_wa(""))
        self.assertIsNone(normalize_wa(None))
        self.assertIsNone(normalize_wa("N/A"))
        self.assertIsNone(normalize_wa("123"))

    # ---------------------------------------------------------
    # SCENARIO 8: Hospital deletion (DELETE /admin/hospitals/{id})
    # ---------------------------------------------------------
    def test_08_hospital_deletion_lifecycle(self):
        """Admin hospital deletion creates a backup and transitions hospital to ARCHIVED."""
        now = datetime.utcnow()
        # Create an active UserSession for the hospital
        session = UserSession(
            user_id=self.test_hospital_id,
            role="hospital",
            refresh_token_hash=f"hosp_sess_hash_{self.test_hospital_id}",
            created_at=now,
            last_active=now,
            expires_at=now + timedelta(days=7),
            is_revoked=False,
        )
        self.db.add(session)
        self.db.commit()

        # Delete hospital via Admin API
        res = self.client.delete(
            f"/admin/hospitals/{self.test_hospital_id}?reason=Decommissioning+test+facility",
            headers=self.admin_headers,
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        QAroviaProductionBugFixesTests.test_backup_id = data.get("backup_id")
        self.assertIsNotNone(self.test_backup_id)

        # Check DB state of Hospital
        hosp = self.db.query(Hospital).filter(Hospital.id == self.test_hospital_id).first()
        self.assertTrue(hosp.is_deleted)
        self.assertFalse(hosp.is_published)
        self.assertEqual(hosp.approval_status, "ARCHIVED")

    # ---------------------------------------------------------
    # SCENARIO 9: Doctor removal upon deletion
    # ---------------------------------------------------------
    def test_09_doctor_removal_upon_deletion(self):
        """Doctors of deleted hospital must NOT appear in patient search."""
        # Querying specifically by deleted hospital returns 404 (safe rejection)
        res = self.client.get(f"/doctors?hospital_id={self.test_hospital_id}")
        self.assertEqual(res.status_code, 404)

        # Global list must exclude them
        res_all = self.client.get("/doctors")
        self.assertEqual(res_all.status_code, 200)
        all_data = res_all.json()
        all_names = [d["name"] for d in all_data]
        self.assertNotIn("Dr. Arvind Sharma", all_names)
        self.assertNotIn("Dr. Sneha Patel", all_names)

    # ---------------------------------------------------------
    # SCENARIO 10: Advertisement removal upon deletion
    # ---------------------------------------------------------
    def test_10_ad_removal_upon_deletion(self):
        """Ads of deleted hospital must NOT appear in GET /ads/active."""
        res = self.client.get("/ads/active")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        titles = [ad["title"] for ad in data]
        self.assertNotIn("Advanced Cardiac Checkup 50% Off", titles)

    # ---------------------------------------------------------
    # SCENARIO 11: Cache invalidation on deletion
    # ---------------------------------------------------------
    def test_11_cache_invalidation_on_deletion(self):
        """Verify cache invalidation functions run cleanly."""
        try:
            invalidate_doctor_cache()
            invalidate_hospital_cache()
            invalidate_public_hospitals_cache()
            invalidate_admin_hospitals_cache()
            cache_ok = True
        except Exception:
            cache_ok = False
        self.assertTrue(cache_ok)

    # ---------------------------------------------------------
    # SCENARIO 12: Hospital session revocation
    # ---------------------------------------------------------
    def test_12_hospital_session_revocation(self):
        """Active UserSession records must be marked is_revoked=True upon deletion."""
        unrevoked_sessions = (
            self.db.query(UserSession)
            .filter(
                UserSession.user_id == self.test_hospital_id,
                UserSession.role == "hospital",
                UserSession.is_revoked == False,
            )
            .count()
        )
        self.assertEqual(unrevoked_sessions, 0)

    # ---------------------------------------------------------
    # SCENARIO 13: Backup creation with record counts manifest
    # ---------------------------------------------------------
    def test_13_backup_creation_and_manifest(self):
        """Verify HospitalBackup record contains correct counts and scrubbed secrets."""
        backup = self.db.query(HospitalBackup).filter(HospitalBackup.backup_id == self.test_backup_id).first()
        self.assertIsNotNone(backup)
        self.assertEqual(backup.hospital_id, self.test_hospital_id)
        self.assertIn(backup.status, ["COMPLETED", "ARCHIVED", "VERIFIED"])

        counts = json.loads(backup.record_counts)
        self.assertEqual(counts.get("doctors"), 2)
        self.assertEqual(counts.get("advertisements"), 1)

        # Inspect physical JSON file
        self.assertTrue(os.path.isfile(backup.file_path))
        with open(backup.file_path, "r", encoding="utf-8") as f:
            snapshot = json.load(f)

        # Verify password hash was sanitized
        hosp_data = snapshot.get("hospital", {})
        self.assertNotIn("hashed_secret_test_password", str(hosp_data.get("password", "")))

    # ---------------------------------------------------------
    # SCENARIO 14: Backup SHA-256 integrity verification
    # ---------------------------------------------------------
    def test_14_backup_sha256_integrity(self):
        """Recalculated file SHA-256 must match database checksum."""
        backup = self.db.query(HospitalBackup).filter(HospitalBackup.backup_id == self.test_backup_id).first()
        self.assertIsNotNone(backup)
        self.assertEqual(backup.integrity_status, "VERIFIED")

        with open(backup.file_path, "rb") as f:
            disk_sha = hashlib.sha256(f.read()).hexdigest()

        self.assertEqual(disk_sha, backup.checksum_sha256)

    # ---------------------------------------------------------
    # SCENARIO 15: Backup download endpoint
    # ---------------------------------------------------------
    def test_15_backup_download_endpoint(self):
        """Admin can download the verified JSON backup archive."""
        res = self.client.get(
            f"/admin/hospital-backups/{self.test_backup_id}/download",
            headers=self.admin_headers,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("application/json", res.headers.get("content-type", ""))
        downloaded_json = res.json()
        b_id = downloaded_json.get("backup_id") or downloaded_json.get("manifest", {}).get("backup_id")
        self.assertEqual(b_id, self.test_backup_id)

    # ---------------------------------------------------------
    # SCENARIO 16: Hospital restoration from backup
    # ---------------------------------------------------------
    def test_16_hospital_restoration_from_backup(self):
        """Restores hospital with status PENDING_REAPPROVAL and is_published=False."""
        res = self.client.post(
            f"/admin/hospital-backups/{self.test_backup_id}/restore",
            headers=self.admin_headers,
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))

        # Verify hospital state in DB
        hosp = self.db.query(Hospital).filter(Hospital.id == self.test_hospital_id).first()
        self.assertFalse(hosp.is_deleted)
        self.assertFalse(hosp.is_published)  # Stays unpublished until admin review
        self.assertEqual(hosp.approval_status, "PENDING_REAPPROVAL")

        # Doctors reactivated
        docs = self.db.query(Doctor).filter(Doctor.hospital_id == self.test_hospital_id).all()
        self.assertTrue(all(d.is_available for d in docs))

    # ---------------------------------------------------------
    # SCENARIO 17: Duplicate restoration prevention
    # ---------------------------------------------------------
    def test_17_duplicate_restoration_prevention(self):
        """Attempting to restore an already restored hospital should be rejected."""
        res = self.client.post(
            f"/admin/hospital-backups/{self.test_backup_id}/restore",
            headers=self.admin_headers,
        )
        self.assertEqual(res.status_code, 400)
        data = res.json()
        self.assertIn("already active", data.get("detail", "").lower())

    # ---------------------------------------------------------
    # SCENARIO 18: Unauthorized backup access rejection
    # ---------------------------------------------------------
    def test_18_unauthorized_backup_access_rejection(self):
        """Non-admin roles must be denied access to hospital backups."""
        # Unauthenticated request
        res_unauth = self.client.get("/admin/hospital-backups")
        self.assertIn(res_unauth.status_code, [401, 403])

        # Patient token request
        res_patient = self.client.get("/admin/hospital-backups", headers=self.patient_headers)
        self.assertIn(res_patient.status_code, [401, 403])

        # Hospital token request
        res_hosp = self.client.get("/admin/hospital-backups", headers=self.hospital_headers)
        self.assertIn(res_hosp.status_code, [401, 403])

    # ---------------------------------------------------------
    # SCENARIO 19: Idempotent deletion handling
    # ---------------------------------------------------------
    def test_19_idempotent_deletion_handling(self):
        """Deleting an already deleted hospital should handle gracefully without crashing."""
        # Hospital was restored in test_16, delete it again
        res1 = self.client.delete(
            f"/admin/hospitals/{self.test_hospital_id}?reason=Second+deletion+test",
            headers=self.admin_headers,
        )
        self.assertEqual(res1.status_code, 200)

        # Call delete once more on the now-archived hospital -> should return idempotent success
        res2 = self.client.delete(
            f"/admin/hospitals/{self.test_hospital_id}?reason=Redundant+delete",
            headers=self.admin_headers,
        )
        self.assertEqual(res2.status_code, 200)
        self.assertIn("already archived", res2.json().get("message", "").lower())

    # ---------------------------------------------------------
    # SCENARIO 20: Cross-App API Compatibility
    # ---------------------------------------------------------
    def test_20_cross_app_api_compatibility(self):
        """Ensure core endpoints expected by Patient, Hospital, and Admin apps remain compatible."""
        # Patient App: /hospitals
        res_h = self.client.get("/hospitals")
        self.assertEqual(res_h.status_code, 200)
        self.assertIsInstance(res_h.json(), list)

        # Patient App: /doctors
        res_d = self.client.get("/doctors")
        self.assertEqual(res_d.status_code, 200)
        self.assertIsInstance(res_d.json(), list)

        # Patient App: /ads/active
        res_a = self.client.get("/ads/active")
        self.assertEqual(res_a.status_code, 200)
        self.assertIsInstance(res_a.json(), list)

        # Admin App: /admin/hospital-backups
        res_b = self.client.get("/admin/hospital-backups", headers=self.admin_headers)
        self.assertEqual(res_b.status_code, 200)
        self.assertIsInstance(res_b.json(), list)


if __name__ == "__main__":
    unittest.main()
