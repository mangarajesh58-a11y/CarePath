#!/usr/bin/env python3
"""
Q-Arovia Healthcare — Standalone Personalized Email Broadcast CLI
Usage:
    python send_registered_broadcast.py --target all --subject "Important Update for {{name}}" --body "Hello {{name}}, ..." --dry-run
    python send_registered_broadcast.py --target patients --subject "Health Checkup" --body "..." --test-email admin@qarovia.com
    python send_registered_broadcast.py --target hospitals --subject "New Accreditation Guidelines" --body "..." --execute
"""

import os
import sys
import argparse
import logging
import time

# Ensure backend root is on sys.path
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from database import SessionLocal
from models import Patient, Hospital, AdminAuditLog
from main import (
    extract_recipient_context,
    render_personalized_text,
    render_personalized_email_html,
    render_personalized_email_text,
    send_qarovia_email,
    is_deliverable_email,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


def parse_args():
    parser = argparse.ArgumentParser(description="Broadcast personalized email notifications to registered Q-Arovia users.")
    parser.add_argument("--target", choices=["all", "patients", "hospitals"], default="all", help="Target user group (default: all)")
    parser.add_argument("--subject", required=True, help="Subject line (supports {{name}}, {{role}}, etc.)")
    parser.add_argument("--headline", default="Q-Arovia Platform Announcement", help="Email headline banner")
    parser.add_argument("--body", required=True, help="Message body (supports {{name}}, {{account_id}}, {{email}}, etc.)")
    parser.add_argument("--btn-label", default=None, help="Call to action button label (optional)")
    parser.add_argument("--btn-url", default=None, help="Call to action button URL (optional)")
    parser.add_argument("--test-email", default=None, help="Send a single preview to this email without broadcasting")
    parser.add_argument("--dry-run", action="store_true", help="Preview recipient count and personalized content without sending")
    parser.add_argument("--execute", action="store_true", help="Explicit confirmation to broadcast to all matching users")
    return parser.parse_args()


def main():
    args = parse_args()
    db = SessionLocal()

    try:
        # Handle test email mode
        if args.test_email:
            logging.info("Sending test preview email to %s...", args.test_email)
            sample_ctx = {
                "name": "Dr. Admin (Test Preview)",
                "first_name": "Admin",
                "email": args.test_email,
                "phone": "+91 98765 00000",
                "role": "Administrator",
                "account_id": "PREVIEW-001",
                "id": "1",
                "city": "Bhubaneswar",
                "registration_number": "TEST-REG-2026",
                "approval_status": "APPROVED",
                "portal_url": "https://carepath-patient-mx5v.vercel.app",
            }
            subj = render_personalized_text(f"[TEST PREVIEW] {args.subject}", sample_ctx)
            html = render_personalized_email_html(args.headline, args.body, sample_ctx, args.btn_label, args.btn_url)
            text = render_personalized_email_text(args.headline, args.body, sample_ctx, args.btn_label, args.btn_url)

            ok = send_qarovia_email(
                to_email=args.test_email,
                subject=subj,
                text=text,
                html=html,
                from_name="Q-Arovia",
            )
            if ok:
                logging.info("SUCCESS: Test preview email delivered to %s", args.test_email)
            else:
                logging.error("FAILED: Could not deliver test preview email.")
            return

        # Fetch registered recipients
        recipients = []
        seen_emails = set()

        if args.target in ("all", "patients"):
            patients = db.query(Patient).filter(Patient.email.isnot(None), Patient.email != "").all()
            for p in patients:
                clean_e = p.email.strip().lower()
                if clean_e and clean_e not in seen_emails and "@" in clean_e and is_deliverable_email(clean_e):
                    seen_emails.add(clean_e)
                    recipients.append({"role": "patient", "context": extract_recipient_context(p, "patient")})

        if args.target in ("all", "hospitals"):
            hospitals = db.query(Hospital).filter(
                Hospital.email.isnot(None),
                Hospital.email != "",
                Hospital.is_deleted == False,
            ).all()
            for h in hospitals:
                clean_e = h.email.strip().lower()
                if clean_e and clean_e not in seen_emails and "@" in clean_e and is_deliverable_email(clean_e):
                    seen_emails.add(clean_e)
                    recipients.append({"role": "hospital", "context": extract_recipient_context(h, "hospital")})

        logging.info("Found %d registered recipients for target '%s'", len(recipients), args.target)

        if not recipients:
            logging.warning("No registered users found matching target criteria.")
            return

        # Sample preview
        logging.info("--- SAMPLE PREVIEW FOR FIRST RECIPIENT ---")
        sample_ctx = recipients[0]["context"]
        print(f"To: {sample_ctx['name']} <{sample_ctx['email']}>")
        print(f"Subject: {render_personalized_text(args.subject, sample_ctx)}")
        print(f"Account ID: {sample_ctx['account_id']} | Role: {sample_ctx['role']}")
        print(f"Details: Phone={sample_ctx.get('phone')}, City={sample_ctx.get('city')}")
        print("------------------------------------------")

        if args.dry_run or not args.execute:
            print("\nDRY RUN COMPLETE. No emails were dispatched.")
            print(f"To broadcast to all {len(recipients)} users, run again with the --execute flag.\n")
            return

        # Execute broadcast
        logging.info("Broadcasting to %d recipients with 0.35s throttling...", len(recipients))
        success_count = 0
        fail_count = 0

        for idx, item in enumerate(recipients, 1):
            ctx = item["context"]
            to_email = ctx["email"]
            subj = render_personalized_text(args.subject, ctx)
            html = render_personalized_email_html(args.headline, args.body, ctx, args.btn_label, args.btn_url)
            text = render_personalized_email_text(args.headline, args.body, ctx, args.btn_label, args.btn_url)

            try:
                ok = send_qarovia_email(
                    to_email=to_email,
                    subject=subj,
                    text=text,
                    html=html,
                    from_name="Q-Arovia",
                )
                if ok:
                    success_count += 1
                    logging.info("[%d/%d] Delivered to %s (%s)", idx, len(recipients), to_email, ctx['name'])
                else:
                    fail_count += 1
                    logging.warning("[%d/%d] Failed for %s", idx, len(recipients), to_email)
            except Exception as e:
                fail_count += 1
                logging.error("[%d/%d] Error sending to %s: %s", idx, len(recipients), to_email, e)

            time.sleep(0.35)

        logging.info("COMPLETED: %d succeeded, %d failed out of %d total.", success_count, fail_count, len(recipients))

    finally:
        db.close()


if __name__ == "__main__":
    main()
