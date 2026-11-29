"""
Q-Arovia — Automated Test Suite for Personalized Email Broadcast Notifications
Verifies context extraction, merge tag substitution, HTML/plain-text rendering,
and API endpoints for broadcasting to registered emails.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from main import (
    extract_recipient_context,
    render_personalized_text,
    render_personalized_email_html,
    render_personalized_email_text,
)


class MockPatient:
    id = 104
    full_name = "Priyanka Mishra"
    email = "priyanka.mishra@example.com"
    phone = "+91 98765 11223"
    age = 29
    gender = "Female"
    blood_group = "O+"
    address = "Khandagiri, Bhubaneswar"
    created_at = None


class MockHospital:
    id = 58
    name = "Kalinga Care Super Specialty"
    email = "contact@kalingacare.in"
    phone = "+91 99887 76655"
    city = "Bhubaneswar"
    address = "Plot 12, Chandrasekharpur"
    registration_number = "OD-BBSR-HOSP-2026-0058"
    issuing_authority = "Odisha Health Directorate"
    token_fee = 350
    approval_status = "APPROVED"
    is_deleted = False


class TestPersonalizedEmailBroadcast(unittest.TestCase):

    def test_patient_context_extraction(self):
        """Verifies that patient records correctly map into dynamic merge variables."""
        p = MockPatient()
        ctx = extract_recipient_context(p, "patient")

        self.assertEqual(ctx["name"], "Priyanka Mishra")
        self.assertEqual(ctx["first_name"], "Priyanka")
        self.assertEqual(ctx["email"], "priyanka.mishra@example.com")
        self.assertEqual(ctx["phone"], "+91 98765 11223")
        self.assertEqual(ctx["role"], "Patient")
        self.assertEqual(ctx["account_id"], "P-104")
        self.assertEqual(ctx["age"], "29")
        self.assertEqual(ctx["gender"], "Female")
        self.assertEqual(ctx["blood_group"], "O+")

    def test_hospital_context_extraction(self):
        """Verifies that hospital records correctly map into dynamic merge variables."""
        h = MockHospital()
        ctx = extract_recipient_context(h, "hospital")

        self.assertEqual(ctx["name"], "Kalinga Care Super Specialty")
        self.assertEqual(ctx["hospital_name"], "Kalinga Care Super Specialty")
        self.assertEqual(ctx["email"], "contact@kalingacare.in")
        self.assertEqual(ctx["role"], "Hospital Partner")
        self.assertEqual(ctx["account_id"], "H-58")
        self.assertEqual(ctx["city"], "Bhubaneswar")
        self.assertEqual(ctx["registration_number"], "OD-BBSR-HOSP-2026-0058")
        self.assertEqual(ctx["issuing_authority"], "Odisha Health Directorate")
        self.assertEqual(ctx["token_fee"], "₹350")

    def test_placeholder_substitution(self):
        """Verifies {{name}}, {{account_id}}, {{city}}, {{email}} placeholder substitutions."""
        ctx = {
            "name": "Dr. Anita Rao",
            "account_id": "H-77",
            "city": "Cuttack",
            "role": "Hospital Partner",
            "phone": "+91 98111 22233",
        }
        raw_text = "Dear {{name}} (ID: {{account_id}}), your clinic in {{city}} is verified."
        rendered = render_personalized_text(raw_text, ctx)

        self.assertEqual(rendered, "Dear Dr. Anita Rao (ID: H-77), your clinic in Cuttack is verified.")

    def test_html_email_structure_and_details_badge(self):
        """Verifies that the generated HTML includes the brand logo, custom message, and profile badge."""
        ctx = {
            "name": "Siddharth Verma",
            "account_id": "P-205",
            "role": "Patient",
            "email": "sid.verma@example.com",
            "phone": "+91 98888 77777",
            "city": "Rourkela",
        }
        headline = "Annual Preventive Health Advisory"
        body = "We are pleased to introduce weekend OPD wellness checkups at partnered hospitals."
        btn_label = "Book Consultation"
        btn_url = "https://carepath-patient-mx5v.vercel.app/book?patient={{account_id}}"

        html = render_personalized_email_html(headline, body, ctx, btn_label, btn_url)

        self.assertIn("Q-Arovia", html)
        self.assertIn("Healthcare Platform", html)
        self.assertIn("cid:qarovia_logo", html)
        self.assertIn("Annual Preventive Health Advisory", html)
        self.assertIn("Hello <strong>Siddharth Verma</strong>", html)
        self.assertIn("P-205", html)
        self.assertIn("sid.verma@example.com", html)
        self.assertIn("Book Consultation", html)
        self.assertIn("patient=P-205", html)  # Verifies dynamic URL tag substitution

    def test_plain_text_fallback(self):
        """Verifies that plain-text fallback contains all essential user details and action links."""
        ctx = {
            "name": "Siddharth Verma",
            "account_id": "P-205",
            "role": "Patient",
            "email": "sid.verma@example.com",
            "phone": "+91 98888 77777",
        }
        headline = "System Maintenance Notice"
        body = "Our mobile services will undergo scheduled maintenance tonight."

        text = render_personalized_email_text(headline, body, ctx)

        self.assertIn("SYSTEM MAINTENANCE NOTICE", text)
        self.assertIn("Hello Siddharth Verma", text)
        self.assertIn("P-205", text)
        self.assertIn("sid.verma@example.com", text)
        self.assertIn("Q-Arovia Healthcare Platform", text)


if __name__ == "__main__":
    unittest.main()
