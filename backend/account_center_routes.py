"""
Q-Arovia Patient Profile & Account Center FastAPI Router.
Covers all 21 Patient Account Center features with strict JWT ownership checks,
family consent enforcement, Decimal financial safety, multi-device sync,
pure-Python PDF receipt generation, and rate-limited sensitive actions.
"""

import io
import json
import mimetypes
import os
import re
import secrets
import time
from datetime import datetime, date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, and_
from sqlalchemy.orm import Session

from models import (
    Patient,
    Hospital,
    Doctor,
    Token,
    MedicalDocument,
    UserSession,
    PlatformContact,
    HospitalClosure,
    DoctorScheduleException,
    SystemBroadcast,
    OfferNotification,
    RegistrationOTP,
    FamilyMember,
    PatientRewardAccount,
    RewardTransaction,
    ReferralCode,
    ReferralTransaction,
    MembershipPlan,
    PatientMembership,
    WalletTransaction,
    SupportTicket,
    SupportMessage,
    NotificationPreference,
    PatientNotification,
    Offer,
)

ZERO = Decimal("0.00")
TWOPLACES = Decimal("0.01")
SUPPORTED_LANGUAGES = {"en", "te", "hi", "ta", "kn", "ml"}
SUPPORTED_DOC_CATEGORIES = {"medical_report", "prescription", "lab_report", "scan", "consultation"}

# Cross-worker PostgreSQL rate limiters for sensitive patient actions
from distributed_state import SharedRateLimitDict, record_and_check_rate_limit
_PATIENT_SENSITIVE_HITS = SharedRateLimitDict("patient_sensitive")


def check_patient_rate_limit(request: Request, action: str, user_id: int, max_per_min: int = 12):
    ip = request.client.host if (request and request.client) else "unknown"
    key = f"{action}:{user_id}:{ip}"
    record_and_check_rate_limit(
        bucket_name="patient_sensitive",
        client_key=key,
        window_seconds=60,
        max_requests=max_per_min,
        error_detail="Too many requests. Please wait a minute before retrying.",
    )


def _dec(v) -> Decimal:
    if v is None:
        return ZERO
    return Decimal(str(v)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def _ist_now() -> datetime:
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _ist_today() -> date:
    return _ist_now().date()


def _sanitize_text(val: Optional[str], max_len: int = 1000) -> str:
    if not val:
        return ""
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(val)).strip()
    return clean[:max_len]


def _escape_pdf_text(text_val: str) -> str:
    ascii_safe = text_val.encode("latin-1", "replace").decode("latin-1")
    return ascii_safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_receipt_pdf_bytes(lines: List[str]) -> bytes:
    """Builds a lightweight valid single-page PDF 1.4 document with clean Helvetica typography."""
    stream_lines = ["BT", "/F1 16 Tf", "50 770 Td"]
    if lines:
        stream_lines.append(f"({_escape_pdf_text(lines[0])}) Tj")
    stream_lines.append("/F1 10 Tf")
    y_step = -20
    for idx, line in enumerate(lines[1:], start=1):
        step = -24 if idx == 1 else y_step
        stream_lines.append(f"0 {step} Td ({_escape_pdf_text(line)}) Tj")
    stream_lines.append("ET")
    content_bytes = "\n".join(stream_lines).encode("latin-1")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(content_bytes)} >>\nstream\n".encode("latin-1") + content_bytes + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = []
    for obj in objs:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.write(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return buf.getvalue()


def ensure_default_membership_plans(db: Session):
    if db.query(MembershipPlan).count() > 0:
        return
    plans = [
        MembershipPlan(
            code="QAR_PLUS_MONTHLY",
            name="Q-Arovia Plus Monthly",
            billing_cycle="monthly",
            price=Decimal("99.00"),
            benefits_json=json.dumps([
                "₹0 Platform Convenience Fee on all online OPD bookings",
                "Priority support ticket handling",
                "Earn Q-Arovia Loyalty Reward points on every completed consultation",
            ]),
            free_platform_fee=True,
            discount_pct=Decimal("0.00"),
            duration_days=30,
            cancellation_policy="Cancel anytime before renewal date. Active cycle benefits continue until expiry; non-refundable mid-cycle.",
            is_active=True,
        ),
        MembershipPlan(
            code="QAR_PLUS_ANNUAL",
            name="Q-Arovia Plus Annual",
            billing_cycle="annual",
            price=Decimal("899.00"),
            benefits_json=json.dumps([
                "₹0 Platform Convenience Fee for 365 days across partner hospitals",
                "Save 24% compared to monthly billing",
                "Priority support ticket handling & family appointment management",
            ]),
            free_platform_fee=True,
            discount_pct=Decimal("0.00"),
            duration_days=365,
            cancellation_policy="Cancel auto-renewal anytime. Active annual pass remains valid until expiry date.",
            is_active=True,
        ),
    ]
    db.add_all(plans)
    db.commit()


def get_or_create_prefs(db: Session, patient_id: int) -> NotificationPreference:
    pref = db.query(NotificationPreference).filter(NotificationPreference.patient_id == patient_id).first()
    if not pref:
        pref = NotificationPreference(patient_id=patient_id)
        db.add(pref)
        db.commit()
        db.refresh(pref)
    return pref


def get_or_create_rewards(db: Session, patient_id: int) -> PatientRewardAccount:
    acc = db.query(PatientRewardAccount).filter(PatientRewardAccount.patient_id == patient_id).first()
    if not acc:
        acc = PatientRewardAccount(patient_id=patient_id, points_balance=0, lifetime_earned=0, lifetime_redeemed=0)
        db.add(acc)
        db.commit()
        db.refresh(acc)
    return acc


def get_or_create_referral_code(db: Session, patient_id: int) -> ReferralCode:
    rc = db.query(ReferralCode).filter(ReferralCode.patient_id == patient_id).first()
    if not rc:
        code = f"QAR{patient_id}{secrets.token_hex(2).upper()}"
        rc = ReferralCode(patient_id=patient_id, code=code)
        db.add(rc)
        db.commit()
        db.refresh(rc)
    return rc


def award_consultation_rewards_and_referral(db: Session, token: Token):
    """
    Called cleanly after a paid Token booking commits.
    Awards loyalty points only when booking has paid status, and completes any pending
    referral bonus once per referred patient.
    """
    if not token or not token.patient_id:
        return
    if str(token.payment_status or "").lower() not in ("paid",):
        return

    patient_id = int(token.patient_id)
    # Prevent duplicate award for same token
    ref_str = f"token:{token.id}"
    existing_tx = db.query(RewardTransaction).filter(
        RewardTransaction.patient_id == patient_id,
        RewardTransaction.reference_id == ref_str,
    ).first()
    if not existing_tx:
        fee_basis = float(token.original_consultation_fee or token.token_fee or 0)
        pts = max(5, int(fee_basis // 20)) if fee_basis > 0 else 5
        acc = db.query(PatientRewardAccount).filter(PatientRewardAccount.patient_id == patient_id).with_for_update().first()
        if not acc:
            acc = PatientRewardAccount(patient_id=patient_id, points_balance=0, lifetime_earned=0, lifetime_redeemed=0)
            db.add(acc)
            db.flush()
        acc.points_balance += pts
        acc.lifetime_earned += pts
        db.add(
            RewardTransaction(
                patient_id=patient_id,
                tx_type="EARN",
                points=pts,
                rupee_value=(Decimal(pts) / Decimal("10")).quantize(TWOPLACES),
                source_type="booking_completed",
                reference_id=ref_str,
                description=f"Earned {pts} reward points for Token #{token.token_number} at {token.hospital}",
                expires_at=datetime.utcnow() + timedelta(days=365),
            )
        )
        db.add(
            PatientNotification(
                patient_id=patient_id,
                category="token",
                title=f"Token #{token.token_number} Booked • +{pts} Points",
                message=f"Your appointment at {token.hospital} with Dr. {token.doctor} is confirmed for {token.appointment_date}.",
                action_url="my-tokens.html",
            )
        )

    # Complete pending referral bonus ONLY on referred user's first paid consultation
    pending_ref = (
        db.query(ReferralTransaction)
        .filter(ReferralTransaction.referred_patient_id == patient_id, ReferralTransaction.status == "PENDING")
        .with_for_update()
        .first()
    )
    if pending_ref:
        pending_ref.status = "COMPLETED"
        pending_ref.completed_token_id = token.id
        pending_ref.completed_at = datetime.utcnow()

        referrer = db.query(Patient).filter(Patient.id == pending_ref.referrer_patient_id).with_for_update().first()
        if referrer:
            bonus_amt = _dec(pending_ref.reward_amount or 25)
            bonus_pts = int(pending_ref.reward_points or 50)
            referrer.promo_credit_balance = _dec(referrer.promo_credit_balance) + bonus_amt
            total_avail = _dec(referrer.wallet_balance) + _dec(referrer.promo_credit_balance)
            db.add(
                WalletTransaction(
                    patient_id=referrer.id,
                    tx_type="CREDIT_PROMO",
                    funding_kind="promotional_credit",
                    is_withdrawable=False,
                    amount=bonus_amt,
                    balance_after=total_avail,
                    reference_type="referral",
                    reference_id=str(pending_ref.id),
                    description=f"Referral reward earned for inviting a patient (Code {pending_ref.referral_code})",
                    expires_at=datetime.utcnow() + timedelta(days=180),
                )
            )
            r_acc = db.query(PatientRewardAccount).filter(PatientRewardAccount.patient_id == referrer.id).with_for_update().first()
            if not r_acc:
                r_acc = PatientRewardAccount(patient_id=referrer.id)
                db.add(r_acc)
                db.flush()
            r_acc.points_balance += bonus_pts
            r_acc.lifetime_earned += bonus_pts
            db.add(
                RewardTransaction(
                    patient_id=referrer.id,
                    tx_type="EARN",
                    points=bonus_pts,
                    rupee_value=bonus_amt,
                    source_type="referral",
                    reference_id=f"referral:{pending_ref.id}",
                    description=f"Referral reward +{bonus_pts} pts for successful patient referral",
                )
            )
            rc = db.query(ReferralCode).filter(ReferralCode.patient_id == referrer.id).first()
            if rc:
                rc.successful_referrals += 1
                rc.total_rewards_earned = _dec(rc.total_rewards_earned) + bonus_amt
            db.add(
                PatientNotification(
                    patient_id=referrer.id,
                    category="offer",
                    title=f"Referral Reward Credited (+₹{bonus_amt})!",
                    message=f"Your referred friend completed their booking! ₹{bonus_amt} promo credit & {bonus_pts} points added.",
                    action_url="profile.html#referrals",
                )
            )


# ============================================================
# REQUEST SCHEMAS
# ============================================================


class FamilyMemberRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    relationship: str = Field(..., min_length=2, max_length=40)
    date_of_birth: Optional[date] = None
    age: Optional[int] = Field(default=None, ge=0, le=120)
    gender: Optional[str] = None
    blood_group: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    consent_granted: bool = True
    medical_notes: Optional[str] = None


class AppointmentRescheduleRequest(BaseModel):
    new_date: date


class RewardRedeemRequest(BaseModel):
    points: int = Field(..., ge=50, le=100000)


class ReferralApplyRequest(BaseModel):
    referral_code: str = Field(..., min_length=4, max_length=40)


class MembershipSubscribeRequest(BaseModel):
    plan_code: str
    auto_renew: bool = True


class MembershipCancelRequest(BaseModel):
    reason: Optional[str] = "Cancelled by patient"
    cancel_immediately: bool = False


class SupportTicketReplyRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


class PreferencesUpdateRequest(BaseModel):
    appointment_alerts: Optional[bool] = None
    token_queue_updates: Optional[bool] = None
    payment_alerts: Optional[bool] = None
    offer_alerts: Optional[bool] = None
    hospital_announcements: Optional[bool] = None
    support_ticket_updates: Optional[bool] = None
    preferred_language: Optional[str] = None
    theme_preference: Optional[str] = None
    high_contrast: Optional[bool] = None
    large_text: Optional[bool] = None
    consent_analytics: Optional[bool] = None
    consent_marketing: Optional[bool] = None


class PasswordChangeRequest(BaseModel):
    current_password: Optional[str] = None
    new_password: str = Field(..., min_length=8, max_length=128)


class ContactOtpSendRequest(BaseModel):
    method: str = "email"  # email | phone
    value: Optional[str] = None


class ContactOtpVerifyRequest(BaseModel):
    method: str = "email"
    otp: str = Field(..., min_length=4, max_length=10)


class ProfilePhotoBase64Request(BaseModel):
    photo_data_url: str = Field(..., min_length=10)


class NotificationMarkReadRequest(BaseModel):
    notification_ids: Optional[List[int]] = None
    mark_all: bool = False


def build_account_center_router(
    get_db,
    require_role,
    hash_password,
    verify_password,
    validate_file_magic_bytes,
    MEDICAL_DOCUMENTS_DIR: str,
    ALLOWED_DOCUMENT_EXTENSIONS: set,
    MAX_DOCUMENT_SIZE: int,
    allocate_token_number,
    token_to_dict,
    send_qarovia_email,
) -> APIRouter:
    router = APIRouter()

    # --------------------------------------------------------
    # 1. ACCOUNT CENTER SUMMARY, PHOTO, PASSWORD & VERIFICATION
    # --------------------------------------------------------

    @router.get("/patient/account-center/summary", tags=["Patient Account Center"])
    def patient_account_center_summary(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient account not found.")

        ensure_default_membership_plans(db)
        pref = get_or_create_prefs(db, pid)
        rewards = get_or_create_rewards(db, pid)
        referral = get_or_create_referral_code(db, pid)

        active_membership = (
            db.query(PatientMembership, MembershipPlan)
            .join(MembershipPlan, MembershipPlan.id == PatientMembership.plan_id)
            .filter(
                PatientMembership.patient_id == pid,
                PatientMembership.status == "ACTIVE",
                or_(PatientMembership.expires_at == None, PatientMembership.expires_at > datetime.utcnow()),
            )
            .order_by(PatientMembership.id.desc())
            .first()
        )

        family_count = db.query(func.count(FamilyMember.id)).filter(
            FamilyMember.patient_id == pid, FamilyMember.is_active == True
        ).scalar() or 0
        docs_count = db.query(func.count(MedicalDocument.id)).filter(
            MedicalDocument.patient_id == pid
        ).scalar() or 0
        tokens_count = db.query(func.count(Token.id)).filter(Token.patient_id == pid).scalar() or 0
        open_tickets = db.query(func.count(SupportTicket.id)).filter(
            SupportTicket.patient_id == pid,
            SupportTicket.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"]),
        ).scalar() or 0
        unread_notifs = db.query(func.count(PatientNotification.id)).filter(
            PatientNotification.patient_id == pid, PatientNotification.is_read == False
        ).scalar() or 0

        is_verified = bool(getattr(patient, "is_verified", False) or getattr(patient, "google_id", None))

        return {
            "success": True,
            "patient": {
                "id": patient.id,
                "full_name": patient.full_name,
                "email": patient.email,
                "phone": patient.phone or "",
                "age": patient.age,
                "date_of_birth": patient.date_of_birth.isoformat() if getattr(patient, "date_of_birth", None) else None,
                "gender": patient.gender,
                "blood_group": patient.blood_group,
                "address": patient.address,
                "emergency_contact": patient.emergency_contact,
                "profile_photo_url": getattr(patient, "profile_photo_url", None),
                "is_verified": is_verified,
                "verification_method": getattr(patient, "verification_method", None) or ("google" if getattr(patient, "google_id", None) else None),
                "created_at": patient.created_at.isoformat() if patient.created_at else None,
            },
            "stats": {
                "family_members": int(family_count),
                "medical_records": int(docs_count),
                "tokens_total": int(tokens_count),
                "reward_points": int(rewards.points_balance or 0),
                "wallet_balance": float(_dec(getattr(patient, "wallet_balance", 0))),
                "promo_credit_balance": float(_dec(getattr(patient, "promo_credit_balance", 0))),
                "total_wallet_usable": float(_dec(getattr(patient, "wallet_balance", 0)) + _dec(getattr(patient, "promo_credit_balance", 0))),
                "open_tickets": int(open_tickets),
                "unread_notifications": int(unread_notifs),
                "referral_code": referral.code,
                "active_membership": {
                    "plan_name": active_membership[1].name,
                    "billing_cycle": active_membership[1].billing_cycle,
                    "expires_at": active_membership[0].expires_at.isoformat() if active_membership[0].expires_at else None,
                } if active_membership else None,
            },
            "preferences": {
                "preferred_language": pref.preferred_language,
                "theme_preference": pref.theme_preference,
                "high_contrast": pref.high_contrast,
                "large_text": pref.large_text,
            },
        }

    @router.post("/patient/account/photo", tags=["Patient Account Center"])
    async def upload_patient_profile_photo(
        file: Optional[UploadFile] = File(None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient account not found.")
        if not file:
            raise HTTPException(status_code=400, detail="Photo file is required.")

        ext = os.path.splitext(file.filename or "avatar.jpg")[1].lower()
        if ext not in {".jpg", ".jpeg", ".png"}:
            raise HTTPException(status_code=400, detail="Profile photo must be JPG or PNG.")
        content = await file.read()
        if not content or len(content) > 2 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Photo must be between 1 byte and 2MB.")
        validate_file_magic_bytes(content, {ext.lstrip(".")})

        import base64
        mime = "image/png" if ext == ".png" else "image/jpeg"
        data_url = f"data:{mime};base64,{base64.b64encode(content).decode('ascii')}"
        patient.profile_photo_url = data_url
        db.commit()
        return {"success": True, "profile_photo_url": data_url}

    @router.post("/patient/account/photo-data", tags=["Patient Account Center"])
    def update_patient_photo_data(
        data: ProfilePhotoBase64Request,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient account not found.")
        raw = data.photo_data_url.strip()
        if not raw.startswith(("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")):
            raise HTTPException(status_code=400, detail="Invalid image format.")
        if len(raw) > 2_800_000:
            raise HTTPException(status_code=400, detail="Image too large (max ~2MB).")
        patient.profile_photo_url = raw
        db.commit()
        return {"success": True, "profile_photo_url": raw}

    @router.post("/patient/account/change-password", tags=["Patient Account Center"])
    def change_patient_password(
        data: PasswordChangeRequest,
        request: Request,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        check_patient_rate_limit(request, "change_pw", pid, max_per_min=5)
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient account not found.")

        if patient.password and not getattr(patient, "google_id", None):
            if not data.current_password or not verify_password(data.current_password, patient.password):
                raise HTTPException(status_code=400, detail="Current password is incorrect.")
        elif data.current_password and patient.password:
            if not verify_password(data.current_password, patient.password):
                raise HTTPException(status_code=400, detail="Current password is incorrect.")

        patient.password = hash_password(data.new_password)
        db.commit()
        return {"success": True, "message": "Password updated successfully."}

    @router.post("/patient/account/send-verification-otp", tags=["Patient Account Center"])
    def send_patient_contact_otp(
        data: ContactOtpSendRequest,
        request: Request,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        check_patient_rate_limit(request, "send_otp", pid, max_per_min=4)
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient not found.")

        otp_code = f"{secrets.randbelow(900000) + 100000}"
        target_val = (data.value or patient.email).strip().lower()
        row = RegistrationOTP(
            role="patient",
            contact_method="email",
            contact_value=target_val,
            otp_hash=hash_password(otp_code),
            expires_at=datetime.utcnow() + timedelta(minutes=10),
            attempts=0,
            verified=False,
        )
        db.add(row)
        db.commit()

        sent = send_qarovia_email(
            to_email=target_val,
            subject="Q-Arovia Account Verification Code",
            text=f"Your Q-Arovia verification code is {otp_code}. It expires in 10 minutes.",
            html=f"<h2>Q-Arovia Verification</h2><p>Your 6-digit verification code is <b style='font-size:20px'>{otp_code}</b>. Valid for 10 minutes.</p>",
        )
        return {
            "success": True,
            "message": f"Verification code dispatched to {target_val}.",
            "email_dispatched": bool(sent),
        }

    @router.post("/patient/account/verify-contact", tags=["Patient Account Center"])
    def verify_patient_contact_otp(
        data: ContactOtpVerifyRequest,
        request: Request,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        check_patient_rate_limit(request, "verify_otp", pid, max_per_min=8)
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient not found.")

        rec = (
            db.query(RegistrationOTP)
            .filter(
                RegistrationOTP.role == "patient",
                RegistrationOTP.contact_value == patient.email.strip().lower(),
                RegistrationOTP.verified == False,
            )
            .order_by(RegistrationOTP.id.desc())
            .first()
        )
        if not rec or rec.expires_at < datetime.utcnow():
            raise HTTPException(status_code=400, detail="Verification OTP expired or not requested.")
        if rec.attempts >= 5:
            raise HTTPException(status_code=429, detail="Maximum OTP attempts exceeded.")
        rec.attempts += 1
        if not verify_password(data.otp.strip(), rec.otp_hash):
            db.commit()
            raise HTTPException(status_code=400, detail="Invalid verification OTP.")
        rec.verified = True
        patient.is_verified = True
        patient.verification_method = "otp_email"
        db.commit()
        return {"success": True, "is_verified": True, "message": "Account verified successfully!"}

    @router.get("/patient/account/export-data", tags=["Patient Account Center"])
    def export_patient_personal_data(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient not found.")

        family = db.query(FamilyMember).filter(FamilyMember.patient_id == pid).all()
        tokens = db.query(Token).filter(Token.patient_id == pid).order_by(Token.id.desc()).all()
        docs = db.query(MedicalDocument).filter(MedicalDocument.patient_id == pid).all()
        wallet = db.query(WalletTransaction).filter(WalletTransaction.patient_id == pid).all()
        tickets = db.query(SupportTicket).filter(SupportTicket.patient_id == pid).all()

        payload = {
            "exported_at": datetime.utcnow().isoformat(),
            "patient": {
                "id": patient.id,
                "full_name": patient.full_name,
                "email": patient.email,
                "phone": patient.phone,
                "date_of_birth": patient.date_of_birth.isoformat() if patient.date_of_birth else None,
                "gender": patient.gender,
                "blood_group": patient.blood_group,
                "address": patient.address,
                "is_verified": bool(patient.is_verified),
            },
            "family_members": [
                {"id": f.id, "full_name": f.full_name, "relationship": f.relationship, "age": f.age, "gender": f.gender}
                for f in family
            ],
            "appointments": [token_to_dict(t) for t in tokens],
            "medical_documents": [
                {"id": d.id, "title": d.title or d.original_filename, "category": d.document_category, "created_at": d.created_at.isoformat()}
                for d in docs
            ],
            "wallet_transactions": [
                {"id": w.id, "tx_type": w.tx_type, "amount": float(w.amount), "description": w.description, "created_at": w.created_at.isoformat()}
                for w in wallet
            ],
            "support_tickets": [
                {"ticket_number": s.ticket_number, "category": s.category, "subject": s.subject, "status": s.status}
                for s in tickets
            ],
        }
        return Response(
            content=json.dumps(payload, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f"attachment; filename=qarovia_patient_data_{pid}.json"},
        )

    # --------------------------------------------------------
    # 2. FAMILY MEMBERS CRUD
    # --------------------------------------------------------

    @router.get("/patient/family", tags=["Patient Account Center"])
    def list_family_members(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        rows = (
            db.query(FamilyMember)
            .filter(FamilyMember.patient_id == pid, FamilyMember.is_active == True)
            .order_by(FamilyMember.id.asc())
            .all()
        )
        return {
            "success": True,
            "family_members": [
                {
                    "id": r.id,
                    "full_name": r.full_name,
                    "relationship": r.relationship,
                    "date_of_birth": r.date_of_birth.isoformat() if r.date_of_birth else None,
                    "age": r.age,
                    "gender": r.gender,
                    "blood_group": r.blood_group,
                    "phone": r.phone,
                    "email": r.email,
                    "consent_granted": bool(r.consent_granted),
                    "medical_notes": r.medical_notes,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
        }

    @router.post("/patient/family", tags=["Patient Account Center"])
    def add_family_member(
        data: FamilyMemberRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        computed_age = data.age
        if computed_age is None and data.date_of_birth:
            today = _ist_today()
            computed_age = max(0, today.year - data.date_of_birth.year - ((today.month, today.day) < (data.date_of_birth.month, data.date_of_birth.day)))

        row = FamilyMember(
            patient_id=pid,
            full_name=_sanitize_text(data.full_name, 120),
            relationship=_sanitize_text(data.relationship, 40),
            date_of_birth=data.date_of_birth,
            age=computed_age,
            gender=_sanitize_text(data.gender, 30) or None,
            blood_group=_sanitize_text(data.blood_group, 15) or None,
            phone=_sanitize_text(data.phone, 20) or None,
            email=_sanitize_text(data.email, 120) or None,
            consent_granted=bool(data.consent_granted),
            medical_notes=_sanitize_text(data.medical_notes, 500) or None,
            is_active=True,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return {
            "success": True,
            "message": f"{row.full_name} added to your family profiles.",
            "member": {
                "id": row.id,
                "full_name": row.full_name,
                "relationship": row.relationship,
                "age": row.age,
                "gender": row.gender,
                "blood_group": row.blood_group,
                "consent_granted": row.consent_granted,
            },
        }

    @router.put("/patient/family/{member_id}", tags=["Patient Account Center"])
    def update_family_member(
        member_id: int,
        data: FamilyMemberRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        row = db.query(FamilyMember).filter(FamilyMember.id == member_id, FamilyMember.is_active == True).first()
        if not row:
            raise HTTPException(status_code=404, detail="Family member not found.")
        if int(row.patient_id) != pid:
            raise HTTPException(status_code=403, detail="Unauthorized to edit another patient's family member.")

        row.full_name = _sanitize_text(data.full_name, 120)
        row.relationship = _sanitize_text(data.relationship, 40)
        row.date_of_birth = data.date_of_birth
        row.age = data.age
        row.gender = _sanitize_text(data.gender, 30) or None
        row.blood_group = _sanitize_text(data.blood_group, 15) or None
        row.phone = _sanitize_text(data.phone, 20) or None
        row.email = _sanitize_text(data.email, 120) or None
        row.consent_granted = bool(data.consent_granted)
        row.medical_notes = _sanitize_text(data.medical_notes, 500) or None
        db.commit()
        return {"success": True, "message": "Family member updated cleanly."}

    @router.delete("/patient/family/{member_id}", tags=["Patient Account Center"])
    def remove_family_member(
        member_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        row = db.query(FamilyMember).filter(FamilyMember.id == member_id, FamilyMember.is_active == True).first()
        if not row:
            raise HTTPException(status_code=404, detail="Family member not found.")
        if int(row.patient_id) != pid:
            raise HTTPException(status_code=403, detail="Unauthorized to remove another patient's family member.")
        row.is_active = False
        db.commit()
        return {"success": True, "message": "Family member removed."}

    # --------------------------------------------------------
    # 3. MEDICAL RECORDS VAULT (ALL PATIENT & CONSENTED FAMILY DOCS)
    # --------------------------------------------------------

    @router.get("/patient/medical-records", tags=["Patient Account Center"])
    def list_patient_medical_records(
        category: Optional[str] = None,
        family_member_id: Optional[int] = None,
        search: Optional[str] = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=30, ge=1, le=100),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        # Verify family member consent if filtering specifically for a family member
        if family_member_id is not None:
            fm = db.query(FamilyMember).filter(FamilyMember.id == family_member_id, FamilyMember.is_active == True).first()
            if not fm or int(fm.patient_id) != pid:
                raise HTTPException(status_code=403, detail="Unauthorized family member access.")
            if not fm.consent_granted:
                raise HTTPException(status_code=403, detail="Consent is required to access this family member's medical records.")

        patient_token_ids = [r[0] for r in db.query(Token.id).filter(Token.patient_id == pid).all()]
        q = db.query(MedicalDocument).filter(
            or_(
                MedicalDocument.patient_id == pid,
                MedicalDocument.token_id.in_(patient_token_ids or [-1]),
            )
        )
        if category and category != "all":
            q = q.filter(MedicalDocument.document_category == category.strip().lower())
        if family_member_id is not None:
            q = q.filter(MedicalDocument.family_member_id == family_member_id)
        if search and search.strip():
            term = f"%{search.strip()}%"
            q = q.filter(or_(MedicalDocument.original_filename.ilike(term), MedicalDocument.title.ilike(term)))

        total = q.count()
        docs = q.order_by(MedicalDocument.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

        t_map = {t.id: t for t in db.query(Token).filter(Token.id.in_({d.token_id for d in docs if d.token_id})).all()} if docs else {}
        fm_map = {f.id: f.full_name for f in db.query(FamilyMember).filter(FamilyMember.patient_id == pid).all()}

        return {
            "success": True,
            "total": total,
            "page": page,
            "page_size": page_size,
            "records": [
                {
                    "id": d.id,
                    "token_id": d.token_id,
                    "family_member_id": d.family_member_id,
                    "family_member_name": fm_map.get(d.family_member_id) if d.family_member_id else "Self",
                    "category": d.document_category or "consultation",
                    "title": d.title or d.original_filename,
                    "original_filename": d.original_filename,
                    "file_type": d.file_type,
                    "file_size": d.file_size,
                    "record_date": d.record_date.isoformat() if d.record_date else (d.created_at.date().isoformat() if d.created_at else None),
                    "hospital_name": t_map[d.token_id].hospital if d.token_id in t_map else None,
                    "doctor_name": t_map[d.token_id].doctor if d.token_id in t_map else None,
                    "created_at": d.created_at.isoformat() if d.created_at else None,
                }
                for d in docs
            ],
        }

    @router.post("/patient/medical-records/upload", tags=["Patient Account Center"])
    async def upload_vault_medical_record(
        file: UploadFile = File(...),
        category: str = Form("medical_report"),
        title: str = Form(""),
        record_date: Optional[str] = Form(None),
        family_member_id: Optional[int] = Form(None),
        token_id: Optional[int] = Form(None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        cat_clean = category.strip().lower()
        if cat_clean not in SUPPORTED_DOC_CATEGORIES:
            cat_clean = "medical_report"

        if family_member_id is not None:
            fm = db.query(FamilyMember).filter(FamilyMember.id == family_member_id, FamilyMember.is_active == True).first()
            if not fm or int(fm.patient_id) != pid:
                raise HTTPException(status_code=403, detail="Unauthorized family member.")
            if not fm.consent_granted:
                raise HTTPException(status_code=403, detail="Consent must be enabled for this family member.")

        hosp_id = None
        if token_id is not None:
            tok = db.query(Token).filter(Token.id == token_id).first()
            if not tok or (tok.patient_id and int(tok.patient_id) != pid):
                raise HTTPException(status_code=403, detail="Unauthorized appointment reference.")
            hosp_id = tok.hospital_id

        orig_name = file.filename or "document"
        ext = os.path.splitext(orig_name)[1].lower()
        if ext not in ALLOWED_DOCUMENT_EXTENSIONS:
            raise HTTPException(status_code=400, detail="Unsupported format. Allowed: PDF, JPG, JPEG, PNG.")

        content = await file.read()
        if not content or len(content) > MAX_DOCUMENT_SIZE:
            raise HTTPException(status_code=400, detail="File missing or exceeds maximum allowed size.")
        clean_ext = ext.lstrip(".")
        validate_file_magic_bytes(content, {clean_ext})

        unique_name = f"vault_doc_{pid}_{secrets.token_hex(12)}{ext}"
        detected_ct = file.content_type or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
        from storage_service import BUCKET_MEDICAL_DOCS, compute_sha256_bytes, store_object
        sha = compute_sha256_bytes(content)
        store_object(BUCKET_MEDICAL_DOCS, unique_name, content, detected_ct, db=db)

        file_path = os.path.join(MEDICAL_DOCUMENTS_DIR, unique_name)
        try:
            with open(file_path, "wb") as out_f:
                out_f.write(content)
        except Exception:
            pass

        parsed_date = None
        if record_date:
            try:
                parsed_date = datetime.strptime(record_date.strip(), "%Y-%m-%d").date()
            except Exception:
                pass

        doc = MedicalDocument(
            token_id=token_id,
            patient_id=pid,
            family_member_id=family_member_id,
            hospital_id=hosp_id,
            document_category=cat_clean,
            title=_sanitize_text(title, 200) or orig_name,
            record_date=parsed_date or _ist_today(),
            original_filename=orig_name,
            stored_filename=unique_name,
            file_type=detected_ct,
            file_size=len(content),
            storage_bucket=BUCKET_MEDICAL_DOCS,
            storage_object_key=unique_name,
            file_sha256=sha,
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)
        return {
            "success": True,
            "message": "Medical record uploaded securely.",
            "record": {"id": doc.id, "title": doc.title, "category": doc.document_category, "created_at": doc.created_at.isoformat()},
        }

    # --------------------------------------------------------
    # 4 & 5. APPOINTMENTS, RESCHEDULE & HEALTH TIMELINE
    # --------------------------------------------------------

    @router.get("/patient/appointments", tags=["Patient Account Center"])
    def list_patient_appointments(
        bucket: str = "all",  # upcoming | completed | cancelled | all
        family_member_id: Optional[int] = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=30, ge=1, le=100),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        q = db.query(Token).filter(Token.patient_id == pid)
        if family_member_id is not None:
            q = q.filter(Token.family_member_id == family_member_id)

        b = bucket.strip().lower()
        if b == "upcoming":
            q = q.filter(Token.status.in_(["waiting", "serving"]))
        elif b == "completed":
            q = q.filter(Token.status == "completed")
        elif b == "cancelled":
            q = q.filter(Token.status.in_(["cancelled", "skipped"]))

        total = q.count()
        rows = q.order_by(Token.appointment_date.desc(), Token.id.desc()).offset((page - 1) * page_size).limit(page_size).all()

        hosp_ids = {t.hospital_id for t in rows if t.hospital_id}
        doc_ids = {t.doctor_id for t in rows if t.doctor_id}
        hosps = {h.id: h for h in db.query(Hospital).filter(Hospital.id.in_(hosp_ids)).all()} if hosp_ids else {}
        docs = {d.id: d for d in db.query(Doctor).filter(Doctor.id.in_(doc_ids)).all()} if doc_ids else {}

        items = []
        for t in rows:
            d_dict = token_to_dict(t)
            h = hosps.get(t.hospital_id)
            doc = docs.get(t.doctor_id)
            d_dict["hospital_info"] = {
                "name": h.name if h else t.hospital,
                "city": h.city if h else None,
                "address": h.address if h else None,
                "phone": h.phone if h else None,
            }
            d_dict["doctor_info"] = {
                "name": doc.name if doc else t.doctor,
                "specialization": doc.specialization if doc else t.department,
                "experience": doc.experience if doc else None,
                "room_number": (doc.room_number if doc else None) or t.room_number,
            }
            d_dict["can_reschedule"] = (str(t.status or "").lower() == "waiting")
            items.append(d_dict)

        return {"success": True, "total": total, "page": page, "page_size": page_size, "appointments": items}

    @router.post("/patient/appointments/{token_id}/reschedule", tags=["Patient Account Center"])
    def reschedule_patient_appointment(
        token_id: int,
        data: AppointmentRescheduleRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        tok = db.query(Token).filter(Token.id == token_id).with_for_update().first()
        if not tok:
            raise HTTPException(status_code=404, detail="Appointment token not found.")
        if int(tok.patient_id or 0) != pid:
            raise HTTPException(status_code=403, detail="Unauthorized to reschedule another patient's appointment.")
        if str(tok.status or "").lower() != "waiting":
            raise HTTPException(status_code=400, detail=f"Only waiting appointments can be rescheduled (current status: {tok.status}).")

        today = _ist_today()
        max_date = today + timedelta(days=3)
        if data.new_date < today or data.new_date > max_date:
            raise HTTPException(status_code=400, detail=f"Reschedule date must be between today and {max_date.strftime('%d %b %Y')}.")
        if data.new_date == tok.appointment_date:
            raise HTTPException(status_code=400, detail="New date matches current appointment date.")

        if tok.hospital_id:
            closure = db.query(HospitalClosure).filter(
                HospitalClosure.hospital_id == tok.hospital_id,
                HospitalClosure.closure_date == data.new_date,
            ).first()
            if closure:
                raise HTTPException(status_code=400, detail="Hospital is closed on the chosen reschedule date.")
        if tok.doctor_id:
            leave = db.query(DoctorScheduleException).filter(
                DoctorScheduleException.doctor_id == tok.doctor_id,
                DoctorScheduleException.exception_date == data.new_date,
                DoctorScheduleException.is_closed == True,
            ).first()
            if leave:
                raise HTTPException(status_code=400, detail="Doctor is unavailable on the chosen reschedule date.")

        old_date = tok.appointment_date
        new_num = allocate_token_number(db, tok.hospital_id, tok.department, tok.doctor, data.new_date, tok.doctor_id)
        tok.appointment_date = data.new_date
        tok.token_number = new_num
        tok.notes = (tok.notes or "") + f" [Rescheduled from {old_date} to {data.new_date} as #{new_num}]"

        db.add(
            PatientNotification(
                patient_id=pid,
                category="appointment",
                title=f"Appointment Rescheduled to {data.new_date}",
                message=f"Your visit with Dr. {tok.doctor} is now Token #{new_num} on {data.new_date}.",
                action_url="my-tokens.html",
            )
        )
        db.commit()
        return {"success": True, "message": f"Rescheduled to {data.new_date} (New Token #{new_num}).", "token": token_to_dict(tok)}

    @router.get("/patient/health-timeline", tags=["Patient Account Center"])
    def get_patient_health_timeline(
        family_member_id: Optional[int] = None,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        if family_member_id is not None:
            fm = db.query(FamilyMember).filter(FamilyMember.id == family_member_id, FamilyMember.is_active == True).first()
            if not fm or int(fm.patient_id) != pid or not fm.consent_granted:
                raise HTTPException(status_code=403, detail="Unauthorized or missing consent for family health timeline.")

        events = []
        tq = db.query(Token).filter(Token.patient_id == pid)
        if family_member_id is not None:
            tq = tq.filter(Token.family_member_id == family_member_id)
        tokens = tq.order_by(Token.created_at.desc()).limit(60).all()

        for t in tokens:
            ts = (t.completed_at or t.created_at or datetime.utcnow()).isoformat()
            events.append({
                "type": "visit_completed" if t.status == "completed" else "appointment",
                "timestamp": ts,
                "date": t.appointment_date.isoformat() if t.appointment_date else ts[:10],
                "title": f"OPD Token #{t.token_number} — Dr. {t.doctor}",
                "subtitle": f"{t.hospital} ({t.department}) • Status: {t.status}",
                "details": t.diagnosis or t.prescription or None,
                "prescription": t.prescription,
                "token_id": t.id,
            })

        dq = db.query(MedicalDocument).filter(MedicalDocument.patient_id == pid)
        if family_member_id is not None:
            dq = dq.filter(MedicalDocument.family_member_id == family_member_id)
        docs = dq.order_by(MedicalDocument.created_at.desc()).limit(60).all()
        for d in docs:
            ts = (d.created_at or datetime.utcnow()).isoformat()
            events.append({
                "type": "document_upload",
                "timestamp": ts,
                "date": d.record_date.isoformat() if d.record_date else ts[:10],
                "title": f"Uploaded {(d.document_category or 'document').replace('_', ' ').title()}: {d.title or d.original_filename}",
                "subtitle": f"File: {d.original_filename}",
                "document_id": d.id,
            })

        events.sort(key=lambda e: e["timestamp"], reverse=True)
        return {"success": True, "timeline": events[:100]}

    # --------------------------------------------------------
    # 6. REWARDS, REFER & EARN, MEMBERSHIP PLANS
    # --------------------------------------------------------

    @router.get("/patient/rewards", tags=["Patient Account Center"])
    def get_patient_rewards(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=50),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        acc = get_or_create_rewards(db, pid)
        q = db.query(RewardTransaction).filter(RewardTransaction.patient_id == pid)
        total = q.count()
        rows = q.order_by(RewardTransaction.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        return {
            "success": True,
            "points_balance": acc.points_balance,
            "rupee_value": float((Decimal(acc.points_balance) / Decimal("10")).quantize(TWOPLACES)),
            "lifetime_earned": acc.lifetime_earned,
            "lifetime_redeemed": acc.lifetime_redeemed,
            "rules": {
                "earn_rate": "5 base points + 1 point per ₹20 paid on completed online consultations",
                "conversion_rate": "10 points = ₹1.00 non-withdrawable Q-Arovia wallet credit",
                "minimum_redemption_points": 50,
                "expiry_days": 365,
            },
            "total": total,
            "transactions": [
                {
                    "id": r.id,
                    "tx_type": r.tx_type,
                    "points": r.points,
                    "rupee_value": float(r.rupee_value or 0),
                    "source_type": r.source_type,
                    "description": r.description,
                    "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
        }

    @router.post("/patient/rewards/redeem", tags=["Patient Account Center"])
    def redeem_patient_rewards(
        data: RewardRedeemRequest,
        request: Request,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        check_patient_rate_limit(request, "reward_redeem", pid, max_per_min=5)
        acc = db.query(PatientRewardAccount).filter(PatientRewardAccount.patient_id == pid).with_for_update().first()
        patient = db.query(Patient).filter(Patient.id == pid).with_for_update().first()
        if not acc or not patient:
            raise HTTPException(status_code=404, detail="Reward account not found.")
        if acc.points_balance < data.points:
            raise HTTPException(status_code=400, detail=f"Insufficient points balance ({acc.points_balance} available).")

        credit_inr = (Decimal(data.points) / Decimal("10")).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        acc.points_balance -= data.points
        acc.lifetime_redeemed += data.points
        patient.promo_credit_balance = _dec(patient.promo_credit_balance) + credit_inr
        total_bal = _dec(patient.wallet_balance) + _dec(patient.promo_credit_balance)

        db.add(
            RewardTransaction(
                patient_id=pid,
                tx_type="REDEEM",
                points=-data.points,
                rupee_value=credit_inr,
                source_type="wallet_redemption",
                description=f"Converted {data.points} reward points into ₹{credit_inr} wallet promotional credit",
            )
        )
        db.add(
            WalletTransaction(
                patient_id=pid,
                tx_type="CREDIT_REWARD",
                funding_kind="reward_conversion",
                is_withdrawable=False,
                amount=credit_inr,
                balance_after=total_bal,
                reference_type="rewards",
                reference_id=str(data.points),
                description=f"Redeemed {data.points} Q-Arovia Reward points",
            )
        )
        db.commit()
        return {
            "success": True,
            "message": f"Converted {data.points} points into ₹{credit_inr} wallet credit!",
            "points_balance": acc.points_balance,
            "promo_credit_balance": float(patient.promo_credit_balance),
        }

    @router.get("/patient/referrals", tags=["Patient Account Center"])
    def get_patient_referrals(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        patient = db.query(Patient).filter(Patient.id == pid).first()
        rc = get_or_create_referral_code(db, pid)
        txs = (
            db.query(ReferralTransaction)
            .filter(ReferralTransaction.referrer_patient_id == pid)
            .order_by(ReferralTransaction.id.desc())
            .all()
        )
        return {
            "success": True,
            "referral_code": rc.code,
            "share_url": f"https://carepath-patient-mx5v.vercel.app/register.html?ref={rc.code}",
            "total_invites": rc.total_invites,
            "successful_referrals": rc.successful_referrals,
            "total_rewards_earned": float(_dec(rc.total_rewards_earned)),
            "referred_by_code": getattr(patient, "referred_by_code", None),
            "rules": "Share your code. When a new friend registers & completes their first paid OPD booking, you receive ₹25 promo credit + 50 reward points. Self-referrals & duplicate accounts are strictly blocked.",
            "history": [
                {
                    "id": t.id,
                    "status": t.status,
                    "reward_points": t.reward_points,
                    "reward_amount": float(t.reward_amount or 0),
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                    "completed_at": t.completed_at.isoformat() if t.completed_at else None,
                }
                for t in txs
            ],
        }

    @router.post("/patient/referrals/apply", tags=["Patient Account Center"])
    def apply_referral_code(
        data: ReferralApplyRequest,
        request: Request,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        check_patient_rate_limit(request, "ref_apply", pid, max_per_min=8)
        patient = db.query(Patient).filter(Patient.id == pid).with_for_update().first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient not found.")
        if getattr(patient, "referred_by_code", None):
            raise HTTPException(status_code=400, detail="A referral code has already been linked to your account.")

        code_clean = data.referral_code.strip().upper()
        rc = db.query(ReferralCode).filter(func.upper(ReferralCode.code) == code_clean, ReferralCode.is_active == True).first()
        if not rc:
            raise HTTPException(status_code=404, detail=f"Referral code '{code_clean}' is invalid.")
        if int(rc.patient_id) == pid:
            raise HTTPException(status_code=400, detail="Self-referral is not allowed.")

        # Block duplicate referral if patient already has completed paid bookings
        prior_paid = db.query(func.count(Token.id)).filter(Token.patient_id == pid, Token.payment_status == "paid").scalar() or 0
        if prior_paid > 0:
            raise HTTPException(status_code=400, detail="Referral codes apply only before your first completed booking.")

        existing_ref = db.query(ReferralTransaction).filter(ReferralTransaction.referred_patient_id == pid).first()
        if existing_ref:
            raise HTTPException(status_code=400, detail="Referral already recorded for this account.")

        patient.referred_by_code = rc.code
        rc.total_invites += 1
        db.add(
            ReferralTransaction(
                referrer_patient_id=rc.patient_id,
                referred_patient_id=pid,
                referral_code=rc.code,
                status="PENDING",
                reward_points=50,
                reward_amount=Decimal("25.00"),
            )
        )
        db.commit()
        return {"success": True, "message": f"Referral code {rc.code} linked! Reward unlocks after your first paid booking."}

    @router.get("/patient/membership/plans", tags=["Patient Account Center"])
    def list_membership_plans_and_history(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        ensure_default_membership_plans(db)
        plans = db.query(MembershipPlan).filter(MembershipPlan.is_active == True).order_by(MembershipPlan.price.asc()).all()
        history = (
            db.query(PatientMembership, MembershipPlan)
            .join(MembershipPlan, MembershipPlan.id == PatientMembership.plan_id)
            .filter(PatientMembership.patient_id == pid)
            .order_by(PatientMembership.id.desc())
            .all()
        )
        now = datetime.utcnow()
        active = next((h for h in history if h[0].status == "ACTIVE" and (h[0].expires_at is None or h[0].expires_at > now)), None)

        return {
            "success": True,
            "plans": [
                {
                    "id": p.id,
                    "code": p.code,
                    "name": p.name,
                    "billing_cycle": p.billing_cycle,
                    "price": float(p.price),
                    "benefits": json.loads(p.benefits_json or "[]"),
                    "free_platform_fee": bool(p.free_platform_fee),
                    "duration_days": p.duration_days,
                    "cancellation_policy": p.cancellation_policy,
                }
                for p in plans
            ],
            "active_membership": {
                "id": active[0].id,
                "plan_code": active[1].code,
                "plan_name": active[1].name,
                "billing_cycle": active[1].billing_cycle,
                "status": active[0].status,
                "auto_renew": bool(active[0].auto_renew),
                "starts_at": active[0].starts_at.isoformat() if active[0].starts_at else None,
                "expires_at": active[0].expires_at.isoformat() if active[0].expires_at else None,
                "amount_paid": float(active[0].amount_paid or 0),
                "cancellation_policy": active[1].cancellation_policy,
            } if active else None,
            "history": [
                {
                    "id": m.id,
                    "plan_name": p.name,
                    "billing_cycle": p.billing_cycle,
                    "status": m.status,
                    "amount_paid": float(m.amount_paid or 0),
                    "starts_at": m.starts_at.isoformat() if m.starts_at else None,
                    "expires_at": m.expires_at.isoformat() if m.expires_at else None,
                    "cancelled_at": m.cancelled_at.isoformat() if m.cancelled_at else None,
                }
                for m, p in history
            ],
        }

    @router.post("/patient/membership/subscribe", tags=["Patient Account Center"])
    def subscribe_membership_plan(
        data: MembershipSubscribeRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        ensure_default_membership_plans(db)
        plan = db.query(MembershipPlan).filter(MembershipPlan.code == data.plan_code.strip(), MembershipPlan.is_active == True).first()
        if not plan:
            raise HTTPException(status_code=404, detail="Membership plan not found.")

        now = datetime.utcnow()
        existing_active = db.query(PatientMembership).filter(
            PatientMembership.patient_id == pid,
            PatientMembership.status == "ACTIVE",
            PatientMembership.expires_at > now,
        ).first()
        if existing_active:
            raise HTTPException(status_code=400, detail="You already have an active membership plan.")

        # Support wallet payment cleanly when wallet balance >= plan.price
        patient = db.query(Patient).filter(Patient.id == pid).with_for_update().first()
        usable = _dec(patient.wallet_balance) + _dec(patient.promo_credit_balance)
        if usable < _dec(plan.price):
            raise HTTPException(
                status_code=402,
                detail=f"Wallet balance ₹{usable} is below plan price ₹{plan.price}. Cashfree direct membership checkout requires gateway order verification or sufficient wallet balance.",
            )

        # Deduct promo credits first (if any), then refund wallet balance cleanly
        remaining = _dec(plan.price)
        promo_used = min(_dec(patient.promo_credit_balance), remaining)
        patient.promo_credit_balance = _dec(patient.promo_credit_balance) - promo_used
        remaining -= promo_used
        if remaining > ZERO:
            patient.wallet_balance = _dec(patient.wallet_balance) - remaining

        total_after = _dec(patient.wallet_balance) + _dec(patient.promo_credit_balance)
        exp_dt = now + timedelta(days=plan.duration_days)
        mem = PatientMembership(
            patient_id=pid,
            plan_id=plan.id,
            status="ACTIVE",
            amount_paid=_dec(plan.price),
            auto_renew=bool(data.auto_renew),
            starts_at=now,
            expires_at=exp_dt,
        )
        db.add(mem)
        db.flush()
        db.add(
            WalletTransaction(
                patient_id=pid,
                tx_type="DEBIT_BOOKING",
                funding_kind="refund_credit",
                is_withdrawable=False,
                amount=-_dec(plan.price),
                balance_after=total_after,
                reference_type="membership",
                reference_id=str(mem.id),
                description=f"Subscribed to {plan.name}",
            )
        )
        db.add(
            PatientNotification(
                patient_id=pid,
                category="payment",
                title=f"Membership Activated: {plan.name}",
                message=f"Your Q-Arovia {plan.name} is active until {exp_dt.strftime('%d %b %Y')}. ₹0 platform fees unlocked!",
                action_url="profile.html#membership",
            )
        )
        db.commit()
        return {"success": True, "message": f"{plan.name} activated cleanly!", "expires_at": exp_dt.isoformat()}

    @router.post("/patient/membership/cancel", tags=["Patient Account Center"])
    def cancel_membership(
        data: MembershipCancelRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        mem = db.query(PatientMembership).filter(
            PatientMembership.patient_id == pid,
            PatientMembership.status == "ACTIVE",
        ).order_by(PatientMembership.id.desc()).first()
        if not mem:
            raise HTTPException(status_code=404, detail="No active membership found.")

        mem.auto_renew = False
        if data.cancel_immediately:
            mem.status = "CANCELLED"
            mem.cancelled_at = datetime.utcnow()
        mem.cancellation_reason = _sanitize_text(data.reason, 400)
        db.commit()
        msg = "Membership cancelled immediately." if data.cancel_immediately else "Auto-renewal disabled. Benefits continue until expiry."
        return {"success": True, "message": msg}

    # --------------------------------------------------------
    # 7. WALLET, PAYMENT HISTORY, INVOICES & PDF RECEIPTS, SAVED METHODS
    # --------------------------------------------------------

    @router.get("/patient/wallet", tags=["Patient Account Center"])
    def get_patient_wallet(
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=100),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient not found.")

        q = db.query(WalletTransaction).filter(WalletTransaction.patient_id == pid)
        total = q.count()
        rows = q.order_by(WalletTransaction.id.desc()).offset((page - 1) * page_size).limit(page_size).all()

        refund_bal = float(_dec(getattr(patient, "wallet_balance", 0)))
        promo_bal = float(_dec(getattr(patient, "promo_credit_balance", 0)))
        return {
            "success": True,
            "wallet_balance": refund_bal,
            "promo_credit_balance": promo_bal,
            "total_usable_balance": round(refund_bal + promo_bal, 2),
            "rules": {
                "promotional_credits_withdrawable": False,
                "usage": "Refund credits & promotional credits apply automatically toward eligible Q-Arovia services; promotional credits cannot be withdrawn to bank accounts.",
            },
            "total": total,
            "transactions": [
                {
                    "id": r.id,
                    "tx_type": r.tx_type,
                    "funding_kind": r.funding_kind,
                    "is_withdrawable": bool(r.is_withdrawable),
                    "amount": float(r.amount or 0),
                    "balance_after": float(r.balance_after or 0),
                    "description": r.description,
                    "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
        }

    @router.get("/patient/payments/history", tags=["Patient Account Center"])
    def get_patient_payment_history(
        status: str = "all",
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=100),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        q = db.query(Token).filter(Token.patient_id == pid)
        st = status.strip().lower()
        if st != "all":
            if st == "refunded":
                q = q.filter(Token.payment_status.in_(["refunded", "refund_pending", "refund_failed", "refund_processed"]))
            else:
                q = q.filter(func.lower(func.coalesce(Token.payment_status, "")) == st)
        total = q.count()
        rows = q.order_by(Token.created_at.desc(), Token.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        return {
            "success": True,
            "total": total,
            "payments": [
                {
                    "token_id": t.id,
                    "token_number": t.token_number,
                    "hospital": t.hospital,
                    "doctor": t.doctor,
                    "appointment_date": t.appointment_date.isoformat() if t.appointment_date else None,
                    "payment_status": t.payment_status or "pending",
                    "original_consultation": float(t.original_consultation_fee if getattr(t, "original_consultation_fee", None) is not None else (t.token_fee or 0)),
                    "total_discount": float(getattr(t, "total_discount", 0) or 0),
                    "platform_fee": float(t.platform_fee or 0),
                    "gst_amount": float(getattr(t, "gst_amount", 0) or 0),
                    "final_amount": float(t.final_amount if getattr(t, "final_amount", None) is not None else (t.total_amount or 0)),
                    "coupon_code": getattr(t, "coupon_code", None),
                    "order_id": t.cashfree_order_id or t.razorpay_order_id,
                    "payment_reference": t.cashfree_payment_id or t.razorpay_payment_id or t.cashfree_order_id,
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                }
                for t in rows
            ],
        }

    @router.get("/patient/invoices", tags=["Patient Account Center"])
    def list_patient_invoices(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        rows = (
            db.query(Token)
            .filter(Token.patient_id == pid, Token.payment_status.in_(["paid", "refunded", "refund_pending", "not_required"]))
            .order_by(Token.created_at.desc())
            .limit(50)
            .all()
        )
        return {
            "success": True,
            "invoices": [
                {
                    "token_id": t.id,
                    "invoice_number": f"QAR-INV-{t.id:06d}",
                    "token_number": t.token_number,
                    "hospital": t.hospital,
                    "doctor": t.doctor,
                    "department": t.department,
                    "appointment_date": t.appointment_date.isoformat() if t.appointment_date else None,
                    "payment_status": t.payment_status,
                    "original_consultation": float(t.original_consultation_fee if getattr(t, "original_consultation_fee", None) is not None else (t.token_fee or 0)),
                    "total_discount": float(getattr(t, "total_discount", 0) or 0),
                    "coupon_code": getattr(t, "coupon_code", None),
                    "platform_fee": float(t.platform_fee or 0),
                    "gst_amount": float(getattr(t, "gst_amount", 0) or 0),
                    "final_paid": float(t.final_amount if getattr(t, "final_amount", None) is not None else (t.total_amount or 0)),
                    "payment_reference": t.cashfree_payment_id or t.cashfree_order_id or "COUNTER",
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                }
                for t in rows
            ],
        }

    @router.get("/patient/invoices/{token_id}/pdf", tags=["Patient Account Center"])
    def download_invoice_pdf(
        token_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        t = db.query(Token).filter(Token.id == token_id).first()
        if not t:
            raise HTTPException(status_code=404, detail="Invoice/Token not found.")
        if int(t.patient_id or 0) != pid:
            raise HTTPException(status_code=403, detail="Unauthorized to access another patient's invoice.")

        orig_c = float(t.original_consultation_fee if getattr(t, "original_consultation_fee", None) is not None else (t.token_fee or 0))
        disc = float(getattr(t, "total_discount", 0) or 0)
        plat = float(t.platform_fee or 0)
        gst = float(getattr(t, "gst_amount", 0) or 0)
        final_paid = float(t.final_amount if getattr(t, "final_amount", None) is not None else (t.total_amount or 0))

        lines = [
            "Q-AROVIA HEALTHCARE - PAYMENT RECEIPT",
            f"Invoice Number: QAR-INV-{t.id:06d}",
            f"Token Number: #{t.token_number} | Status: {(t.payment_status or 'paid').upper()}",
            f"Patient Name: {t.patient_name}",
            f"Hospital: {t.hospital}",
            f"Doctor: Dr. {t.doctor} ({t.department})",
            f"Appointment Date: {t.appointment_date}",
            f"Order Ref: {t.cashfree_order_id or 'N/A'}",
            f"Payment Ref: {t.cashfree_payment_id or 'N/A'}",
            "---------------------------------------------",
            f"Original Consultation Fee: Rs. {orig_c:.2f}",
            f"Coupon Discount ({t.coupon_code or 'None'}): -Rs. {disc:.2f}",
            f"Q-Arovia Platform Charge: Rs. {plat:.2f}",
            f"Applicable Tax / GST: Rs. {gst:.2f}",
            f"Final Amount Paid: Rs. {final_paid:.2f}",
            "---------------------------------------------",
            "Generated electronically by Q-Arovia Healthcare Technologies.",
        ]
        pdf_bytes = build_receipt_pdf_bytes(lines)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=Q-Arovia-Invoice-{t.id}.pdf"},
        )

    @router.get("/patient/payment-methods", tags=["Patient Account Center"])
    def get_saved_payment_methods(
        current_user: dict = Depends(require_role("patient")),
    ):
        return {
            "success": True,
            "gateway": "Cashfree Payment Gateway (PCI-DSS Vault)",
            "stores_raw_cards": False,
            "supported_checkout_methods": ["UPI (GPay / PhonePe / Paytm)", "Credit / Debit Cards (Cashfree Tokenized Vault)", "NetBanking", "Q-Arovia Wallet"],
            "saved_methods": [],
            "security_note": "Q-Arovia never stores raw card numbers, CVVs, or UPI PINs. Card & UPI instruments are tokenized directly by Cashfree PG during checkout.",
        }

    # --------------------------------------------------------
    # 8. SUPPORT, TICKETS & NOTIFICATIONS
    # --------------------------------------------------------

    @router.get("/patient/support/faqs", tags=["Patient Account Center"])
    def get_patient_support_faqs(db: Session = Depends(get_db)):
        contact = db.query(PlatformContact).first()
        return {
            "success": True,
            "contact": {
                "support_email": contact.support_email if contact else "qaroviahealthcare@gmail.com",
                "support_phone": contact.support_phone if contact else "+91 98765 43210",
                "working_hours": contact.working_hours if contact else "Mon - Sat: 9:00 AM - 7:00 PM IST",
                "grievance_officer": contact.grievance_officer if contact else "Rajesh Mangaraj",
            },
            "faqs": [
                {"category": "Appointment Assistance", "q": "Can I reschedule my booked OPD token?", "a": "Yes! Waiting tokens can be rescheduled up to 3 days ahead from My Appointments whenever the hospital & doctor are open."},
                {"category": "Payment & Refunds", "q": "How long do cancelled appointment refunds take?", "a": "Cashfree refunds initiate automatically upon eligible cancellation and settle back to your source account in 3-5 business days."},
                {"category": "Offers & Coupons", "q": "Why did a coupon fail to apply?", "a": "Check minimum consultation fee, hospital/doctor scope, expiry date, or first-booking eligibility under Offers & Discounts."},
                {"category": "Hospitals & Medical Records", "q": "Are my uploaded reports visible across my Android app & web browser?", "a": "Yes, all records are encrypted in transit and stored in the central Q-Arovia database synced across all your devices."},
            ],
        }

    @router.get("/patient/support/tickets", tags=["Patient Account Center"])
    def list_support_tickets(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        tickets = db.query(SupportTicket).filter(SupportTicket.patient_id == pid).order_by(SupportTicket.id.desc()).all()
        msg_counts = dict(
            db.query(SupportMessage.ticket_id, func.count(SupportMessage.id))
            .filter(SupportMessage.ticket_id.in_([t.id for t in tickets] or [-1]))
            .group_by(SupportMessage.ticket_id)
            .all()
        )
        return {
            "success": True,
            "tickets": [
                {
                    "id": t.id,
                    "ticket_number": t.ticket_number,
                    "category": t.category,
                    "subject": t.subject,
                    "description": t.description,
                    "related_token_id": t.related_token_id,
                    "status": t.status,
                    "priority": t.priority,
                    "has_attachment": bool(t.attachment_stored_name),
                    "attachment_filename": t.attachment_filename,
                    "messages_count": int(msg_counts.get(t.id, 0)),
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                    "updated_at": t.updated_at.isoformat() if t.updated_at else None,
                }
                for t in tickets
            ],
        }

    @router.post("/patient/support/tickets", tags=["Patient Account Center"])
    async def create_support_ticket(
        category: str = Form("appointment"),
        subject: str = Form(...),
        description: str = Form(...),
        related_token_id: Optional[int] = Form(None),
        file: Optional[UploadFile] = File(None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        cat_clean = category.strip().lower()
        if cat_clean not in {"appointment", "payment", "refund", "hospital", "technical", "account"}:
            cat_clean = "appointment"

        att_orig = None
        att_stored = None
        att_bucket = None
        att_key = None
        att_sha = None
        if file and file.filename:
            ext = os.path.splitext(file.filename)[1].lower()
            if ext not in ALLOWED_DOCUMENT_EXTENSIONS:
                raise HTTPException(status_code=400, detail="Unsupported ticket attachment format (PDF/JPG/PNG only).")
            content = await file.read()
            if len(content) > MAX_DOCUMENT_SIZE:
                raise HTTPException(status_code=400, detail="Attachment exceeds maximum size limit.")
            validate_file_magic_bytes(content, {ext.lstrip(".")})
            att_orig = file.filename
            att_stored = f"ticket_{pid}_{secrets.token_hex(10)}{ext}"
            from storage_service import BUCKET_MEDICAL_DOCS, compute_sha256_bytes, store_object
            att_bucket = BUCKET_MEDICAL_DOCS
            att_key = f"support_tickets/{att_stored}"
            att_sha = compute_sha256_bytes(content)
            att_ct = file.content_type or mimetypes.guess_type(att_orig)[0] or "application/octet-stream"
            store_object(att_bucket, att_key, content, att_ct, db=db)
            try:
                with open(os.path.join(MEDICAL_DOCUMENTS_DIR, att_stored), "wb") as f:
                    f.write(content)
            except Exception:
                pass

        t_num = f"QAR-SUP-{secrets.token_hex(3).upper()}"
        ticket = SupportTicket(
            ticket_number=t_num,
            patient_id=pid,
            category=cat_clean,
            subject=_sanitize_text(subject, 200),
            description=_sanitize_text(description, 2000),
            related_token_id=related_token_id,
            attachment_filename=att_orig,
            attachment_stored_name=att_stored,
            attachment_storage_bucket=att_bucket,
            attachment_storage_key=att_key,
            attachment_sha256=att_sha,
            status="OPEN",
            priority="normal",
        )
        db.add(ticket)
        db.flush()
        db.add(
            SupportMessage(
                ticket_id=ticket.id,
                sender_role="patient",
                sender_id=pid,
                message=_sanitize_text(description, 2000),
            )
        )
        db.add(
            SupportMessage(
                ticket_id=ticket.id,
                sender_role="system",
                message=f"Ticket {t_num} logged under '{cat_clean}'. Q-Arovia Support desk has been notified.",
            )
        )
        db.add(
            PatientNotification(
                patient_id=pid,
                category="support",
                title=f"Support Ticket Created ({t_num})",
                message=f"We received your {cat_clean} inquiry: {ticket.subject}",
                action_url="profile.html#tickets",
            )
        )
        db.commit()
        db.refresh(ticket)
        return {"success": True, "message": f"Ticket {t_num} created.", "ticket": {"id": ticket.id, "ticket_number": t_num, "status": ticket.status}}

    @router.get("/patient/support/tickets/{ticket_id}", tags=["Patient Account Center"])
    def get_support_ticket_detail(
        ticket_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        t = db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
        if not t:
            raise HTTPException(status_code=404, detail="Support ticket not found.")
        if int(t.patient_id) != pid:
            raise HTTPException(status_code=403, detail="Unauthorized to view another patient's ticket.")
        msgs = db.query(SupportMessage).filter(SupportMessage.ticket_id == t.id).order_by(SupportMessage.id.asc()).all()
        return {
            "success": True,
            "ticket": {
                "id": t.id, "ticket_number": t.ticket_number, "category": t.category,
                "subject": t.subject, "description": t.description, "status": t.status,
                "has_attachment": bool(t.attachment_storage_key or t.attachment_stored_name),
                "attachment_filename": t.attachment_filename,
                "created_at": t.created_at.isoformat(),
            },
            "messages": [
                {"id": m.id, "sender_role": m.sender_role, "message": m.message, "created_at": m.created_at.isoformat()}
                for m in msgs
            ],
        }

    @router.get("/patient/support/tickets/{ticket_id}/attachment", tags=["Patient Account Center"])
    def download_support_ticket_attachment(
        ticket_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        from fastapi.responses import Response
        from storage_service import BUCKET_MEDICAL_DOCS, fetch_object
        pid = int(current_user["user_id"])
        t = db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
        if not t:
            raise HTTPException(status_code=404, detail="Support ticket not found.")
        if int(t.patient_id) != pid:
            raise HTTPException(status_code=403, detail="Unauthorized to access another patient's ticket attachment.")
        if not t.attachment_storage_key and not t.attachment_stored_name:
            raise HTTPException(status_code=404, detail="No attachment found on this ticket.")

        bucket = t.attachment_storage_bucket or BUCKET_MEDICAL_DOCS
        key = t.attachment_storage_key or (f"support_tickets/{t.attachment_stored_name}" if t.attachment_stored_name else "")
        fetched = fetch_object(bucket, key, db=db, expected_sha256=t.attachment_sha256) if key else None
        raw_bytes = fetched[0] if fetched else None
        content_type = (fetched[1] if fetched else None) or mimetypes.guess_type(t.attachment_filename or "")[0] or "application/octet-stream"

        if raw_bytes is None and t.attachment_stored_name:
            local_path = os.path.abspath(os.path.join(MEDICAL_DOCUMENTS_DIR, os.path.basename(t.attachment_stored_name)))
            if local_path.startswith(os.path.abspath(MEDICAL_DOCUMENTS_DIR)) and os.path.isfile(local_path):
                with open(local_path, "rb") as f:
                    raw_bytes = f.read()

        if raw_bytes is None:
            raise HTTPException(status_code=404, detail="Attachment file is missing from durable storage.")

        safe_disp_name = (t.attachment_filename or t.attachment_stored_name or "attachment").replace('"', "_")
        return Response(
            content=raw_bytes,
            media_type=content_type,
            headers={"Content-Disposition": f'attachment; filename="{safe_disp_name}"'},
        )

    @router.post("/patient/support/tickets/{ticket_id}/reply", tags=["Patient Account Center"])
    def reply_support_ticket(
        ticket_id: int,
        data: SupportTicketReplyRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        t = db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
        if not t:
            raise HTTPException(status_code=404, detail="Support ticket not found.")
        if int(t.patient_id) != pid:
            raise HTTPException(status_code=403, detail="Unauthorized.")
        db.add(SupportMessage(ticket_id=t.id, sender_role="patient", sender_id=pid, message=_sanitize_text(data.message, 2000)))
        t.updated_at = datetime.utcnow()
        db.commit()
        return {"success": True, "message": "Reply added to ticket."}

    @router.post("/patient/support/tickets/{ticket_id}/reopen", tags=["Patient Account Center"])
    def reopen_support_ticket(
        ticket_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        t = db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
        if not t:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        if int(t.patient_id) != pid:
            raise HTTPException(status_code=403, detail="Unauthorized.")
        if t.status not in ("RESOLVED", "CLOSED"):
            raise HTTPException(status_code=400, detail="Only resolved or closed tickets can be reopened.")
        t.status = "REOPENED"
        db.add(SupportMessage(ticket_id=t.id, sender_role="system", message="Ticket reopened by patient."))
        db.commit()
        return {"success": True, "status": t.status, "message": "Ticket reopened."}

    @router.get("/patient/notifications", tags=["Patient Account Center"])
    def get_patient_notifications(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        pref = get_or_create_prefs(db, pid)
        notifs = db.query(PatientNotification).filter(PatientNotification.patient_id == pid).order_by(PatientNotification.id.desc()).limit(40).all()
        offer_notifs = (
            db.query(OfferNotification)
            .filter(OfferNotification.recipient_role == "patient", or_(OfferNotification.recipient_id == None, OfferNotification.recipient_id == pid))
            .order_by(OfferNotification.id.desc())
            .limit(15)
            .all()
        )
        broadcasts = (
            db.query(SystemBroadcast)
            .filter(SystemBroadcast.is_active == True, SystemBroadcast.target_audience.in_(["all", "patients"]))
            .order_by(SystemBroadcast.id.desc())
            .limit(5)
            .all()
        )
        return {
            "success": True,
            "notifications": [
                {
                    "id": n.id,
                    "source": "patient",
                    "category": n.category,
                    "title": n.title,
                    "message": n.message,
                    "action_url": n.action_url,
                    "is_read": bool(n.is_read),
                    "created_at": n.created_at.isoformat(),
                }
                for n in notifs
            ] + [
                {
                    "id": o.id,
                    "source": "offer",
                    "category": "offer",
                    "title": o.title,
                    "message": o.message,
                    "action_url": "offers.html",
                    "is_read": bool(o.is_read),
                    "created_at": o.created_at.isoformat(),
                }
                for o in offer_notifs
            ],
            "announcements": [
                {"id": b.id, "title": b.title, "message": b.message, "created_at": b.created_at.isoformat() if b.created_at else None}
                for b in broadcasts
            ],
            "preferences": {
                "appointment_alerts": pref.appointment_alerts,
                "token_queue_updates": pref.token_queue_updates,
                "payment_alerts": pref.payment_alerts,
                "offer_alerts": pref.offer_alerts,
                "hospital_announcements": pref.hospital_announcements,
                "support_ticket_updates": pref.support_ticket_updates,
            },
        }

    @router.post("/patient/notifications/mark-read", tags=["Patient Account Center"])
    def mark_patient_notifications_read(
        data: NotificationMarkReadRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        q = db.query(PatientNotification).filter(PatientNotification.patient_id == pid)
        if not data.mark_all and data.notification_ids:
            q = q.filter(PatientNotification.id.in_(data.notification_ids))
        q.update({"is_read": True}, synchronize_session=False)
        db.commit()
        return {"success": True}

    # --------------------------------------------------------
    # 9. PRIVACY, SECURITY, SESSIONS, LANGUAGE & APP SETTINGS
    # --------------------------------------------------------

    @router.get("/patient/preferences", tags=["Patient Account Center"])
    @router.get("/patient/privacy-security", tags=["Patient Account Center"])
    def get_patient_preferences_and_security(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        patient = db.query(Patient).filter(Patient.id == pid).first()
        pref = get_or_create_prefs(db, pid)
        sessions = (
            db.query(UserSession)
            .filter(UserSession.user_id == pid, UserSession.role == "patient", UserSession.is_revoked == False)
            .order_by(UserSession.last_active.desc())
            .all()
        )
        return {
            "success": True,
            "security": {
                "has_password": bool(patient and patient.password and not patient.google_id),
                "google_linked": bool(patient and patient.google_id),
                "is_verified": bool(patient and (patient.is_verified or patient.google_id)),
                "active_sessions": [
                    {
                        "id": s.id,
                        "device_info": s.device_info or "Q-Arovia Client",
                        "ip_address": s.ip_address,
                        "last_active": s.last_active.isoformat() if s.last_active else None,
                        "created_at": s.created_at.isoformat() if s.created_at else None,
                    }
                    for s in sessions
                ],
            },
            "preferences": {
                "appointment_alerts": pref.appointment_alerts,
                "token_queue_updates": pref.token_queue_updates,
                "payment_alerts": pref.payment_alerts,
                "offer_alerts": pref.offer_alerts,
                "hospital_announcements": pref.hospital_announcements,
                "support_ticket_updates": pref.support_ticket_updates,
                "preferred_language": pref.preferred_language,
                "theme_preference": pref.theme_preference,
                "high_contrast": pref.high_contrast,
                "large_text": pref.large_text,
                "consent_analytics": pref.consent_analytics,
                "consent_marketing": pref.consent_marketing,
            },
        }

    @router.put("/patient/preferences", tags=["Patient Account Center"])
    def update_patient_preferences(
        data: PreferencesUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        pid = int(current_user["user_id"])
        pref = get_or_create_prefs(db, pid)

        for field in (
            "appointment_alerts", "token_queue_updates", "payment_alerts", "offer_alerts",
            "hospital_announcements", "support_ticket_updates", "high_contrast", "large_text",
            "consent_analytics", "consent_marketing",
        ):
            val = getattr(data, field)
            if val is not None:
                setattr(pref, field, bool(val))

        if data.preferred_language is not None:
            lang = data.preferred_language.strip().lower()[:2]
            if lang not in SUPPORTED_LANGUAGES:
                raise HTTPException(status_code=400, detail=f"Unsupported language '{lang}'. Supported: {', '.join(sorted(SUPPORTED_LANGUAGES))}.")
            pref.preferred_language = lang

        if data.theme_preference is not None:
            th = data.theme_preference.strip().lower()
            if th in ("system", "light", "dark"):
                pref.theme_preference = th

        db.commit()
        return {"success": True, "message": "Preferences saved across devices.", "preferred_language": pref.preferred_language, "theme_preference": pref.theme_preference}

    @router.get("/patient/profile/dashboard", tags=["Patient Account Center"])
    def patient_expanded_profile_dashboard(
        activity_page: int = Query(default=1, ge=1),
        activity_page_size: int = Query(default=8, ge=1, le=25),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        """
        Single-round-trip Expanded Profile Dashboard payload strictly scoped to the authenticated patient.
        Computes all statistics directly from PostgreSQL records (no fabricated data).
        """
        pid = int(current_user["user_id"])
        patient = db.query(Patient).filter(Patient.id == pid).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient account not found.")

        ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
        ist_today = ist_now.date()
        utc_now = datetime.utcnow()

        pref = get_or_create_prefs(db, pid)
        rewards = get_or_create_rewards(db, pid)
        referral = get_or_create_referral_code(db, pid)

        active_membership = (
            db.query(PatientMembership, MembershipPlan)
            .join(MembershipPlan, MembershipPlan.id == PatientMembership.plan_id)
            .filter(
                PatientMembership.patient_id == pid,
                PatientMembership.status == "ACTIVE",
                or_(PatientMembership.expires_at == None, PatientMembership.expires_at > utc_now),
            )
            .order_by(PatientMembership.id.desc())
            .first()
        )

        # All patient tokens (single query for accurate counts + lists)
        all_tokens = (
            db.query(Token)
            .filter(Token.patient_id == pid)
            .order_by(Token.appointment_date.desc(), Token.id.desc())
            .all()
        )

        total_tokens_booked = len(all_tokens)
        completed_tokens = [t for t in all_tokens if (t.status or "").lower() == "completed"]
        upcoming_tokens = [
            t for t in all_tokens
            if (t.status or "").lower() in ("waiting", "serving")
            and (t.appointment_date is None or t.appointment_date >= ist_today)
        ]
        # Active token for today (waiting or serving today)
        today_live = [
            t for t in all_tokens
            if t.appointment_date == ist_today and (t.status or "").lower() in ("waiting", "serving")
        ]
        active_tok = today_live[0] if today_live else None

        current_live_queue = None
        if active_tok:
            ahead = (
                db.query(func.count(Token.id))
                .filter(
                    Token.hospital_id == active_tok.hospital_id,
                    Token.doctor_id == active_tok.doctor_id,
                    Token.appointment_date == active_tok.appointment_date,
                    Token.status.in_(["waiting", "serving"]),
                    Token.token_number < active_tok.token_number,
                )
                .scalar()
                or 0
            )
            current_live_queue = {
                "token_id": active_tok.id,
                "token_number": active_tok.token_number,
                "status": active_tok.status,
                "hospital_id": active_tok.hospital_id,
                "hospital": active_tok.hospital,
                "doctor": active_tok.doctor,
                "department": active_tok.department,
                "room_number": active_tok.room_number,
                "appointment_date": active_tok.appointment_date.isoformat() if active_tok.appointment_date else None,
                "people_ahead": int(ahead),
                "payment_status": active_tok.payment_status,
            }

        family_rows = (
            db.query(FamilyMember)
            .filter(FamilyMember.patient_id == pid, FamilyMember.is_active == True)
            .order_by(FamilyMember.id.asc())
            .all()
        )
        doc_rows = (
            db.query(MedicalDocument)
            .filter(MedicalDocument.patient_id == pid)
            .order_by(MedicalDocument.created_at.desc())
            .all()
        )
        active_offers_count = (
            db.query(func.count(Offer.id))
            .filter(
                Offer.is_active == True,
                Offer.approval_status == "APPROVED",
                Offer.status == "active",
                or_(Offer.starts_at == None, Offer.starts_at <= utc_now),
                or_(Offer.ends_at == None, Offer.ends_at >= utc_now),
            )
            .scalar()
            or 0
        )
        open_tickets = (
            db.query(func.count(SupportTicket.id))
            .filter(SupportTicket.patient_id == pid, SupportTicket.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"]))
            .scalar()
            or 0
        )
        unread_notifs = (
            db.query(func.count(PatientNotification.id))
            .filter(PatientNotification.patient_id == pid, PatientNotification.is_read == False)
            .scalar()
            or 0
        )
        active_sessions = (
            db.query(func.count(UserSession.id))
            .filter(UserSession.user_id == pid, UserSession.role == "patient", UserSession.is_revoked == False)
            .scalar()
            or 0
        )

        # Build paginated real recent activity stream
        activities = []
        for t in all_tokens[:25]:
            ts = t.completed_at or t.called_at or t.created_at
            activities.append({
                "type": "appointment",
                "icon": "🎟️",
                "title": f"Token #{t.token_number} • {t.hospital}",
                "subtitle": f"Dr. {t.doctor} ({t.department}) — Status: {t.status} • {t.payment_status}",
                "timestamp": ts.isoformat() if ts else None,
            })
        for d in doc_rows[:15]:
            activities.append({
                "type": "document",
                "icon": "🩺",
                "title": f"Uploaded {d.title or d.original_filename or 'Medical Record'}",
                "subtitle": f"Category: {getattr(d, 'document_category', None) or 'medical_report'}",
                "timestamp": d.created_at.isoformat() if d.created_at else None,
            })
        reward_txs = (
            db.query(RewardTransaction)
            .filter(RewardTransaction.patient_id == pid)
            .order_by(RewardTransaction.id.desc())
            .limit(10)
            .all()
        )
        for rx in reward_txs:
            activities.append({
                "type": "reward",
                "icon": "🏆",
                "title": f"{rx.tx_type} {rx.points} Reward Points",
                "subtitle": rx.description or rx.source_type,
                "timestamp": rx.created_at.isoformat() if rx.created_at else None,
            })
        wallet_txs = (
            db.query(WalletTransaction)
            .filter(WalletTransaction.patient_id == pid)
            .order_by(WalletTransaction.id.desc())
            .limit(10)
            .all()
        )
        for wx in wallet_txs:
            activities.append({
                "type": "wallet",
                "icon": "👛",
                "title": f"{wx.tx_type} ₹{float(_dec(wx.amount)):.2f}",
                "subtitle": wx.description or wx.funding_kind,
                "timestamp": wx.created_at.isoformat() if wx.created_at else None,
            })
        tkt_rows = (
            db.query(SupportTicket)
            .filter(SupportTicket.patient_id == pid)
            .order_by(SupportTicket.id.desc())
            .limit(10)
            .all()
        )
        for st in tkt_rows:
            activities.append({
                "type": "support",
                "icon": "📩",
                "title": f"Ticket {st.ticket_number} ({st.status})",
                "subtitle": st.subject,
                "timestamp": st.created_at.isoformat() if st.created_at else None,
            })

        activities.sort(key=lambda x: x.get("timestamp") or "", reverse=True)
        act_total = len(activities)
        act_pages = max(1, (act_total + activity_page_size - 1) // activity_page_size)
        safe_page = min(activity_page, act_pages)
        start_i = (safe_page - 1) * activity_page_size
        act_items = activities[start_i : start_i + activity_page_size]

        is_verified = bool(getattr(patient, "is_verified", False) or getattr(patient, "google_id", None))
        paid_tokens = [t for t in all_tokens if (t.payment_status or "").lower() in ("paid", "refunded", "refund_pending")]
        reward_pts = int(rewards.points_balance or 0)

        return {
            "success": True,
            "patient": {
                "id": patient.id,
                "full_name": patient.full_name,
                "email": patient.email,
                "phone": patient.phone or "",
                "age": patient.age,
                "date_of_birth": patient.date_of_birth.isoformat() if getattr(patient, "date_of_birth", None) else None,
                "gender": patient.gender,
                "blood_group": patient.blood_group,
                "address": patient.address,
                "emergency_contact": patient.emergency_contact,
                "profile_photo_url": getattr(patient, "profile_photo_url", None),
                "is_verified": is_verified,
                "verification_method": getattr(patient, "verification_method", None) or ("google" if getattr(patient, "google_id", None) else None),
                "account_status": getattr(patient, "account_status", "ACTIVE") or "ACTIVE",
                "created_at": patient.created_at.isoformat() if patient.created_at else None,
            },
            "overview": {
                "total_appointments": total_tokens_booked,
                "upcoming_appointments": len(upcoming_tokens),
                "completed_appointments": len(completed_tokens),
                "todays_active_token": current_live_queue,
                "total_tokens_booked": total_tokens_booked,
                "medical_documents": len(doc_rows),
                "active_offers": int(active_offers_count),
                "available_rewards_points": reward_pts,
                "available_rewards_rupees": round(reward_pts / 10.0, 2),
                "family_members": len(family_rows),
                "wallet_balance": float(_dec(getattr(patient, "wallet_balance", 0))),
                "promo_credit_balance": float(_dec(getattr(patient, "promo_credit_balance", 0))),
                "total_wallet_usable": float(_dec(getattr(patient, "wallet_balance", 0)) + _dec(getattr(patient, "promo_credit_balance", 0))),
                "open_tickets": int(open_tickets),
                "unread_notifications": int(unread_notifs),
            },
            "family_members": [
                {
                    "id": fm.id,
                    "full_name": fm.full_name,
                    "relationship": fm.relationship,
                    "age": fm.age,
                    "gender": fm.gender,
                    "blood_group": fm.blood_group,
                    "consent_granted": bool(getattr(fm, "consent_granted", False)),
                    "consent_given": bool(getattr(fm, "consent_granted", False)),
                }
                for fm in family_rows[:8]
            ],
            "medical_records": {
                "count": len(doc_rows),
                "recent": [
                    {
                        "id": d.id,
                        "title": d.title or d.original_filename or f"Record #{d.id}",
                        "category": getattr(d, "document_category", None) or "medical_report",
                        "file_name": d.original_filename,
                        "uploaded_at": d.created_at.isoformat() if d.created_at else None,
                    }
                    for d in doc_rows[:5]
                ],
            },
            "recent_consultations": [
                {
                    "id": t.id,
                    "token_number": t.token_number,
                    "hospital": t.hospital,
                    "doctor": t.doctor,
                    "department": t.department,
                    "appointment_date": t.appointment_date.isoformat() if t.appointment_date else None,
                    "diagnosis": t.diagnosis,
                    "prescription": t.prescription,
                }
                for t in completed_tokens[:5]
            ],
            "upcoming_appointments": [
                {
                    "id": t.id,
                    "token_number": t.token_number,
                    "hospital": t.hospital,
                    "hospital_id": t.hospital_id,
                    "doctor": t.doctor,
                    "department": t.department,
                    "room_number": t.room_number,
                    "status": t.status,
                    "appointment_date": t.appointment_date.isoformat() if t.appointment_date else None,
                }
                for t in upcoming_tokens[:5]
            ],
            "current_live_queue": current_live_queue,
            "recent_payments": [
                {
                    "id": t.id,
                    "token_number": t.token_number,
                    "hospital": t.hospital,
                    "doctor": t.doctor,
                    "amount": float(_dec(t.final_amount if t.final_amount is not None else t.total_amount)),
                    "coupon_code": t.coupon_code,
                    "payment_status": t.payment_status,
                    "appointment_date": t.appointment_date.isoformat() if t.appointment_date else None,
                }
                for t in paid_tokens[:5]
            ],
            "recent_activity": {
                "page": safe_page,
                "page_size": activity_page_size,
                "total": act_total,
                "total_pages": act_pages,
                "items": act_items,
            },
            "account_status_info": {
                "account_status": getattr(patient, "account_status", "ACTIVE") or "ACTIVE",
                "is_verified": is_verified,
                "verification_method": getattr(patient, "verification_method", None) or ("google" if getattr(patient, "google_id", None) else "email"),
                "active_sessions": int(active_sessions),
                "referral_code": referral.code,
                "active_membership": {
                    "plan_name": active_membership[1].name,
                    "billing_cycle": active_membership[1].billing_cycle,
                    "expires_at": active_membership[0].expires_at.isoformat() if active_membership[0].expires_at else None,
                } if active_membership else None,
            },
            "preferences": {
                "preferred_language": pref.preferred_language,
                "theme_preference": pref.theme_preference,
                "high_contrast": pref.high_contrast,
                "large_text": pref.large_text,
            },
        }

    return router
