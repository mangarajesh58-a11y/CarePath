"""
Q-AROVIA REALTIME WEBSOCKET & MESSAGING PRODUCTION TEST SUITE
Comprehensive verification of WebSocket authentication, single-use tickets,
ownership validation, rejection of spoofed identities, and bidirectional messaging.
"""

import os
import sys
import json
import time
import unittest
from datetime import datetime

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from database import SessionLocal
from models import Hospital, Patient, Admin, HospitalDirectMessage, DistributedWSEvent
from main import app, create_access_token, ws_manager

client = TestClient(app)


class TestRealtimeWebSocketSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = SessionLocal()
        cls.ts = int(time.time())

        # 1. Setup Test Hospital
        cls.hospital = Hospital(
            name=f"Test RT Hospital {cls.ts}",
            email=f"ws_hosp_{cls.ts}@qarovia.test",
            phone=f"91888{str(cls.ts)[-5:]}",
            city="Bengaluru",
            address="100 Realtime Way, Bengaluru",
            approval_status="APPROVED",
            is_published=True,
            is_deleted=False,
        )
        cls.db.add(cls.hospital)

        # 2. Setup Second Test Hospital (for ownership mismatch test)
        cls.hospital_other = Hospital(
            name=f"Other RT Hospital {cls.ts}",
            email=f"ws_other_{cls.ts}@qarovia.test",
            phone=f"91777{str(cls.ts)[-5:]}",
            city="Bengaluru",
            address="200 Other Way, Bengaluru",
            approval_status="APPROVED",
            is_published=True,
            is_deleted=False,
        )
        cls.db.add(cls.hospital_other)

        # 3. Setup Test Patient
        cls.patient_phone = f"98765{str(cls.ts)[-5:]}"
        cls.patient = Patient(
            full_name=f"RT Patient {cls.ts}",
            email=f"ws_patient_{cls.ts}@qarovia.test",
            phone=cls.patient_phone,
            password="mockpassword",
        )
        cls.db.add(cls.patient)

        # 4. Setup Test Admin
        existing_admin = cls.db.query(Admin).first()
        if existing_admin:
            cls.admin = existing_admin
            cls.created_admin = False
        else:
            cls.admin = Admin(
                name="Test Admin",
                email=f"ws_admin_{cls.ts}@qarovia.test",
                password="mockpassword",
            )
            cls.db.add(cls.admin)
            cls.created_admin = True
        cls.db.commit()

        cls.db.refresh(cls.hospital)
        cls.db.refresh(cls.hospital_other)
        cls.db.refresh(cls.patient)
        if cls.created_admin:
            cls.db.refresh(cls.admin)

        # Generate tokens
        cls.hospital_token = create_access_token(cls.hospital.id, "hospital")
        cls.other_hospital_token = create_access_token(cls.hospital_other.id, "hospital")
        cls.patient_token = create_access_token(cls.patient.id, "patient")
        cls.admin_token = create_access_token(cls.admin.id, "admin")

    @classmethod
    def tearDownClass(cls):
        try:
            cls.db.query(HospitalDirectMessage).filter(
                HospitalDirectMessage.hospital_id.in_([cls.hospital.id, cls.hospital_other.id])
            ).delete(synchronize_session=False)
            cls.db.query(Hospital).filter(
                Hospital.id.in_([cls.hospital.id, cls.hospital_other.id])
            ).delete(synchronize_session=False)
            cls.db.query(Patient).filter(Patient.id == cls.patient.id).delete(synchronize_session=False)
            if getattr(cls, 'created_admin', False):
                cls.db.query(Admin).filter(Admin.id == cls.admin.id).delete(synchronize_session=False)
            cls.db.commit()
        except Exception:
            cls.db.rollback()
        finally:
            cls.db.close()

    # -------------------------------------------------------------
    # 1. TICKET NEGOTIATION TESTS (POST /ws/ticket)
    # -------------------------------------------------------------
    def test_01_patient_ticket_generation(self):
        """Authenticated patient generates a single-use ticket."""
        res = client.post(
            "/ws/ticket",
            headers={"Authorization": f"Bearer {self.patient_token}"}
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        self.assertTrue(data.get("ticket").startswith("wst_"))
        self.assertEqual(data.get("role"), "patient")
        self.assertEqual(data.get("user_id"), self.patient.id)

    def test_02_hospital_ticket_generation(self):
        """Authenticated hospital generates a single-use ticket."""
        res = client.post(
            "/ws/ticket",
            headers={"Authorization": f"Bearer {self.hospital_token}"}
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("role"), "hospital")
        self.assertEqual(data.get("hospital_id"), self.hospital.id)

    def test_03_admin_ticket_generation(self):
        """Authenticated admin generates a single-use ticket."""
        res = client.post(
            "/ws/ticket",
            headers={"Authorization": f"Bearer {self.admin_token}"}
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("role"), "admin")

    def test_04_unauthenticated_ticket_rejection(self):
        """Unauthenticated request to /ws/ticket is rejected with 401."""
        res = client.post("/ws/ticket")
        self.assertEqual(res.status_code, 401)

    # -------------------------------------------------------------
    # 2. WEBSOCKET CONNECTION & SINGLE-USE TICKET CONSUMPTION
    # -------------------------------------------------------------
    def test_05_websocket_connect_with_ticket(self):
        """Patient connects via single-use ticket, receives connection_ack."""
        ticket_res = client.post("/ws/ticket", headers={"Authorization": f"Bearer {self.patient_token}"})
        ticket = ticket_res.json()["ticket"]

        with client.websocket_connect(f"/ws/messages?ticket={ticket}") as ws:
            ack = ws.receive_json()
            self.assertEqual(ack.get("type"), "connection_ack")
            self.assertEqual(ack.get("status"), "connected")
            self.assertEqual(ack.get("client", {}).get("role"), "patient")
            self.assertEqual(ack.get("client", {}).get("user_id"), self.patient.id)

    def test_06_ticket_single_use_enforcement(self):
        """The same ticket cannot be reused for a second WebSocket handshake."""
        ticket_res = client.post("/ws/ticket", headers={"Authorization": f"Bearer {self.patient_token}"})
        ticket = ticket_res.json()["ticket"]

        # First connection consumes ticket
        with client.websocket_connect(f"/ws/messages?ticket={ticket}") as ws:
            ack = ws.receive_json()
            self.assertEqual(ack.get("type"), "connection_ack")

        # Second connection with same ticket must be rejected (4403)
        with self.assertRaises(WebSocketDisconnect) as cm:
            with client.websocket_connect(f"/ws/messages?ticket={ticket}") as ws:
                ws.receive_json()
        self.assertEqual(cm.exception.code, 4403)

    # -------------------------------------------------------------
    # 3. DIRECT TOKEN CONNECTION & REJECTIONS
    # -------------------------------------------------------------
    def test_07_websocket_connect_with_hospital_jwt(self):
        """Hospital connects directly with JWT token."""
        with client.websocket_connect(f"/ws/messages?token={self.hospital_token}&role=hospital&hospital_id={self.hospital.id}") as ws:
            ack = ws.receive_json()
            self.assertEqual(ack.get("type"), "connection_ack")
            self.assertEqual(ack.get("client", {}).get("role"), "hospital")
            self.assertEqual(ack.get("client", {}).get("hospital_id"), self.hospital.id)

    def test_08_unauthenticated_websocket_rejected(self):
        """Unauthenticated patient connection without token or ticket rejected with 4403."""
        with self.assertRaises(WebSocketDisconnect) as cm:
            with client.websocket_connect(f"/ws/messages?role=patient&phone={self.patient_phone}") as ws:
                ws.receive_json()
        self.assertEqual(cm.exception.code, 4403)

    def test_09_hospital_ownership_mismatch_rejected(self):
        """Hospital A connecting with Hospital B's hospital_id is rejected with 4403."""
        with self.assertRaises(WebSocketDisconnect) as cm:
            # Token is hospital A, but requested hospital_id is hospital B
            with client.websocket_connect(
                f"/ws/messages?token={self.hospital_token}&role=hospital&hospital_id={self.hospital_other.id}"
            ) as ws:
                ws.receive_json()
        self.assertEqual(cm.exception.code, 4403)

    def test_10_patient_phone_spoofing_rejected(self):
        """Patient attempting to listen to another phone number is rejected with 4403."""
        spoofed_phone = "9111111111"
        with self.assertRaises(WebSocketDisconnect) as cm:
            with client.websocket_connect(
                f"/ws/messages?token={self.patient_token}&role=patient&phone={spoofed_phone}"
            ) as ws:
                ws.receive_json()
        self.assertEqual(cm.exception.code, 4403)

    def test_11_public_display_visitor_allowed(self):
        """Public display TV connects without token and is accepted as visitor for approved hospital."""
        with client.websocket_connect(f"/ws/messages?role=display&hospital_id={self.hospital.id}") as ws:
            ack = ws.receive_json()
            self.assertEqual(ack.get("type"), "connection_ack")
            self.assertEqual(ack.get("client", {}).get("role"), "visitor")
            self.assertEqual(ack.get("client", {}).get("hospital_id"), self.hospital.id)

    # -------------------------------------------------------------
    # 4. MESSAGING & DATABASE PERSISTENCE TESTS
    # -------------------------------------------------------------
    def test_12_websocket_ping_pong(self):
        """WebSocket responds to ping with pong heartbeat."""
        ticket_res = client.post("/ws/ticket", headers={"Authorization": f"Bearer {self.patient_token}"})
        ticket = ticket_res.json()["ticket"]

        with client.websocket_connect(f"/ws/messages?ticket={ticket}") as ws:
            ack = ws.receive_json()
            ws.send_json({"type": "ping"})
            pong = ws.receive_json()
            self.assertEqual(pong.get("type"), "pong")

    def test_13_patient_inquiry_persistence_and_relay(self):
        """Patient sends inquiry over WebSocket; saved to HospitalDirectMessage."""
        ticket_res = client.post("/ws/ticket", headers={"Authorization": f"Bearer {self.patient_token}"})
        ticket = ticket_res.json()["ticket"]

        test_msg = f"Inquiry from patient at {time.time()}"
        with client.websocket_connect(f"/ws/messages?ticket={ticket}") as ws:
            ack = ws.receive_json()
            ws.send_json({
                "type": "patient_inquiry",
                "hospital_id": self.hospital.id,
                "patient_name": "Test Patient",
                "patient_phone": self.patient_phone,
                "subject": "OPD Appointment Inquiry",
                "message": test_msg,
            })
            confirmation = ws.receive_json()
            self.assertEqual(confirmation.get("type"), "new_patient_inquiry")
            inquiry_id = confirmation.get("inquiry", {}).get("id")
            self.assertIsNotNone(inquiry_id)

        # Verify DB persistence
        with SessionLocal() as db_verify:
            record = db_verify.query(HospitalDirectMessage).filter(HospitalDirectMessage.id == inquiry_id).first()
            self.assertIsNotNone(record)
            self.assertEqual(record.message, test_msg)
            self.assertEqual(record.hospital_id, self.hospital.id)

    def test_14_catchup_event_sync(self):
        """Disconnected client retrieves missed events via /ws/events/sync."""
        res = client.get(
            f"/ws/events/sync?since_id=0&limit=10&channel_type=patient&target_id={self.patient_phone}",
            headers={"Authorization": f"Bearer {self.patient_token}"}
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("events", data)
        self.assertIn("latest_id", data)


if __name__ == "__main__":
    unittest.main()
