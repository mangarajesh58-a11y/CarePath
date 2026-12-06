"""
Q-Arovia Unified Hospital Management Center & Admin Control Center Router.
Covers:
- Hospital Staff Login & Role-Based Access Control (owner vs staff permissions)
- Hospital Branches, OPD Rooms & Facilities, Staff & Permissions, Working Settings, Announcements
- Hospital Scoped Finance Center (Overview, Transactions, Settlements, Refunds, Statements)
- Hospital Support Tickets, Notifications & Auditable Closure Lifecycle Requests
- Admin Control Center Overview, Admin User RBAC, Hospital Suspension/Restore, Patient Privacy-Safe Assistance
- Admin Support Ticket Queue Management, Finance Reconciliation, API Activity Logs & Preferences
"""

import csv
import io
import json
import re
import secrets
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, and_
from sqlalchemy.orm import Session, defer

from models import (
    Admin,
    Patient,
    Hospital,
    Doctor,
    Token,
    HospitalSettlement,
    AdminAuditLog,
    UserSession,
    Offer,
    OfferRedemption,
    OfferNotification,
    HospitalDirectMessage,
    HospitalAccountClosureRequest,
    SupportTicket,
    SupportMessage,
    HospitalBranch,
    HospitalStaff,
    HospitalSetting,
    HospitalAnnouncement,
    ApiActivityLog,
    AdminSystemPreference,
    HospitalAdvertisement,
)

ZERO = Decimal("0.00")
TWOPLACES = Decimal("0.01")
HOSPITAL_STAFF_ROLE_DEFAULTS = {
    "hospital_staff": ["queue", "patients", "support"],
    "manager": ["queue", "patients", "support"],
    "receptionist": ["queue", "patients", "support"],
    "doctor_coordinator": ["queue", "patients", "support"],
    "finance_viewer": ["queue", "patients", "support"],
    "support_staff": ["patients", "support", "queue"],
}
HOSPITAL_STAFF_ALLOWED_PERMS = {"queue", "patients", "support"}
ADMIN_ROLE_DEFAULTS = {
    "superadmin": ["*"],
    "ops_admin": ["hospitals", "patients", "operations", "offers", "support"],
    "finance_admin": ["finance", "offers", "settlements", "refunds"],
    "support_admin": ["support", "patients", "hospitals_read"],
}


def _dec(v) -> Decimal:
    if v is None:
        return ZERO
    return Decimal(str(v)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def _clean(val: Optional[str], limit: int = 500) -> str:
    if not val:
        return ""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(val)).strip()[:limit]


def has_hospital_perm(current_user: dict, perm: str) -> bool:
    if current_user.get("role") != "hospital":
        return False
    if not current_user.get("staff_id"):
        return True
    # Strict Hospital Staff restriction: staff never gain owner-only permissions
    if perm not in HOSPITAL_STAFF_ALLOWED_PERMS:
        return False
    perms = [p for p in (current_user.get("permissions") or []) if p in HOSPITAL_STAFF_ALLOWED_PERMS]
    return perm in perms


def check_hospital_owner(
    current_user: dict,
    detail: str = "Hospital Owner permission required. Staff accounts cannot perform this action.",
):
    """Strictly requires an authenticated Hospital Owner (not Hospital Staff)."""
    if current_user.get("role") != "hospital":
        raise HTTPException(status_code=403, detail="Hospital authorization required.")
    if current_user.get("staff_id") is not None:
        raise HTTPException(status_code=403, detail=detail)


def check_hospital_perm(current_user: dict, perm: str):
    """Owners (staff_id is None) have full access. Staff must explicitly possess the requested module permission."""
    if not has_hospital_perm(current_user, perm):
        if current_user.get("role") != "hospital":
            raise HTTPException(status_code=403, detail="Hospital authorization required.")
        raise HTTPException(status_code=403, detail=f"Staff role lacks '{perm}' permission.")


def check_admin_perm(current_user: dict, perm: str):
    """Checks granular Admin RBAC permissions cleanly."""
    if current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Administrator authorization required.")
    perms = current_user.get("permissions")
    if not perms:
        return
    if "*" in perms or perm in perms:
        return
    raise HTTPException(status_code=403, detail=f"Admin role lacks '{perm}' permission.")


def get_or_create_hospital_settings(db: Session, hospital_id: int) -> HospitalSetting:
    st = db.query(HospitalSetting).filter(HospitalSetting.hospital_id == hospital_id).first()
    if not st:
        st = HospitalSetting(
            hospital_id=hospital_id,
            opd_rooms_json=json.dumps(["Room 101 - General OPD", "Room 102 - Consultation"]),
            facilities_json=json.dumps(["OPD Consultation", "Pharmacy", "Emergency"]),
        )
        db.add(st)
        db.commit()
        db.refresh(st)
    return st


# ============================================================
# REQUEST SCHEMAS
# ============================================================


class StaffLoginRequest(BaseModel):
    email: str
    password: str


class HospitalBranchRequest(BaseModel):
    branch_name: str = Field(..., min_length=2, max_length=200)
    city: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    opening_time: Optional[str] = "09:00"
    closing_time: Optional[str] = "21:00"
    latitude: Optional[str] = None
    longitude: Optional[str] = None
    opd_rooms: Optional[List[str]] = None
    facilities: Optional[List[str]] = None
    is_primary: bool = False


class HospitalStaffCreateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=150)
    email: str = Field(..., min_length=5, max_length=200)
    phone: Optional[str] = None
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: Optional[str] = Field(None, min_length=8, max_length=128)
    role: str = "hospital_staff"
    permissions: Optional[List[str]] = None
    branch_id: Optional[int] = None


class HospitalStaffUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    role: Optional[str] = None
    permissions: Optional[List[str]] = None
    branch_id: Optional[int] = None
    is_active: Optional[bool] = None


class HospitalStaffResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: Optional[str] = Field(None, min_length=8, max_length=128)


class HospitalSettingsUpdateRequest(BaseModel):
    opd_rooms: Optional[List[str]] = None
    facilities: Optional[List[str]] = None
    token_prefix: Optional[str] = None
    allow_walkin_tokens: Optional[bool] = None
    allow_online_reschedule: Optional[bool] = None
    auto_announce_voice: Optional[bool] = None
    preferred_language: Optional[str] = None
    theme_preference: Optional[str] = None
    notify_new_booking: Optional[bool] = None
    notify_cancellations: Optional[bool] = None
    notify_settlements: Optional[bool] = None
    notify_campaign_approvals: Optional[bool] = None


class HospitalAnnouncementCreateRequest(BaseModel):
    title: str = Field(..., min_length=3, max_length=200)
    message: str = Field(..., min_length=5, max_length=2000)
    audience: str = "patients"


class HospitalSupportTicketCreateRequest(BaseModel):
    category: str = "technical"
    subject: str = Field(..., min_length=3, max_length=200)
    description: str = Field(..., min_length=5, max_length=2000)


class TicketReplyBody(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


class HospitalPasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8, max_length=128)


class HospitalClosureCreateRequest(BaseModel):
    password: str
    reason: str = Field(..., min_length=5, max_length=1000)


class AdminUserCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    email: str = Field(..., min_length=5, max_length=200)
    password: str = Field(..., min_length=8, max_length=128)
    role: str = "ops_admin"
    permissions: Optional[List[str]] = None


class AdminUserUpdateRequest(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    permissions: Optional[List[str]] = None
    is_active: Optional[bool] = None


class AccountStatusActionRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class AdminTicketStatusRequest(BaseModel):
    status: str  # OPEN, IN_PROGRESS, RESOLVED, CLOSED, REOPENED
    remarks: Optional[str] = None


class AdminClosureReviewRequest(BaseModel):
    action: str  # APPROVE | REJECT
    remarks: Optional[str] = ""


class AdminPrefsUpdateRequest(BaseModel):
    preferred_language: Optional[str] = None
    alert_on_high_value_offer: Optional[bool] = None
    alert_on_failed_refund: Optional[bool] = None
    alert_on_suspension: Optional[bool] = None


def build_unified_centers_router(
    get_db,
    require_role,
    hash_password,
    verify_password,
    create_user_session,
    check_login_rate_limit,
    log_admin_action,
    hospital_to_dict,
    token_to_dict,
) -> APIRouter:
    router = APIRouter()

    # ========================================================
    # 1. HOSPITAL STAFF LOGIN & MANAGEMENT CENTER
    # ========================================================

    @router.post("/hospital-staff/login", tags=["Hospital Management Center"])
    def hospital_staff_login(
        data: StaffLoginRequest,
        request: Request,
        db: Session = Depends(get_db),
    ):
        check_login_rate_limit(request)
        email_clean = data.email.strip().lower()
        staff = db.query(HospitalStaff).filter(func.lower(HospitalStaff.email) == email_clean).first()
        if not staff or not verify_password(data.password, staff.password_hash or ""):
            raise HTTPException(status_code=401, detail="Invalid hospital staff email or password.")
        if not staff.is_active:
            raise HTTPException(status_code=403, detail="Staff account is deactivated. Contact hospital administrator.")

        hosp = db.query(Hospital).filter(Hospital.id == staff.hospital_id).first()
        if not hosp or getattr(hosp, "is_deleted", False) or getattr(hosp, "account_status", "ACTIVE") in ("SUSPENDED", "DEACTIVATED"):
            raise HTTPException(status_code=403, detail="Parent hospital account is inactive or suspended.")

        raw_perms = json.loads(staff.permissions_json or "[]")
        perms = [p for p in raw_perms if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])
        extra = {
            "staff_id": staff.id,
            "staff_role": staff.role or "hospital_staff",
            "staff_name": staff.full_name,
            "permissions": perms,
            "account_role": "hospital_staff",
        }
        access_token, refresh_token, _ = create_user_session(
            db=db, user_id=hosp.id, role="hospital", request=request, extra_claims=extra
        )
        staff.last_login_at = datetime.utcnow()
        db.commit()

        return {
            "success": True,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "account_role": "hospital_staff",
            "staff": {
                "id": staff.id,
                "full_name": staff.full_name,
                "email": staff.email,
                "role": staff.role or "hospital_staff",
                "account_role": "hospital_staff",
                "permissions": perms,
                "branch_id": staff.branch_id,
            },
            "hospital": hospital_to_dict(hosp, include_finance=False),
        }

    @router.get("/hospital/center/summary", tags=["Hospital Management Center"])
    def hospital_center_summary(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        hosp = (
        db.query(Hospital)
        .options(defer(Hospital.certificate_base64), defer(Hospital.photo_base64))
        .filter(Hospital.id == hid)
        .first()
    )
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")
        settings = get_or_create_hospital_settings(db, hid)

        branches_cnt = db.query(func.count(HospitalBranch.id)).filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True).scalar() or 0
        staff_cnt = db.query(func.count(HospitalStaff.id)).filter(HospitalStaff.hospital_id == hid, HospitalStaff.is_active == True).scalar() or 0
        doctors_cnt = db.query(func.count(Doctor.id)).filter(Doctor.hospital_id == hid).scalar() or 0
        tokens_cnt = db.query(func.count(Token.id)).filter(Token.hospital_id == hid).scalar() or 0
        open_tickets = db.query(func.count(SupportTicket.id)).filter(
            SupportTicket.requester_role == "hospital",
            SupportTicket.hospital_id == hid,
            SupportTicket.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"]),
        ).scalar() or 0

        can_finance = has_hospital_perm(current_user, "finance")
        is_staff = bool(current_user.get("staff_id"))
        staff_perms = [p for p in (current_user.get("permissions") or []) if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])
        return {
            "success": True,
            "account_role": "hospital_staff" if is_staff else "hospital_owner",
            "hospital": hospital_to_dict(hosp, include_finance=can_finance),
            "actor": {
                "is_staff": is_staff,
                "account_role": "hospital_staff" if is_staff else "hospital_owner",
                "staff_id": current_user.get("staff_id"),
                "staff_role": current_user.get("staff_role") or "owner",
                "permissions": staff_perms if is_staff else ["*"],
            },
            "settings": {
                "opd_rooms": json.loads(settings.opd_rooms_json or "[]"),
                "facilities": json.loads(settings.facilities_json or "[]"),
                "token_prefix": settings.token_prefix,
                "allow_walkin_tokens": settings.allow_walkin_tokens,
                "allow_online_reschedule": settings.allow_online_reschedule,
                "auto_announce_voice": settings.auto_announce_voice,
                "preferred_language": settings.preferred_language,
                "theme_preference": settings.theme_preference,
                "notify_new_booking": settings.notify_new_booking,
                "notify_cancellations": settings.notify_cancellations,
                "notify_settlements": settings.notify_settlements,
                "notify_campaign_approvals": settings.notify_campaign_approvals,
            },
            "counts": {
                "branches": int(branches_cnt),
                "staff": int(staff_cnt),
                "doctors": int(doctors_cnt),
                "tokens": int(tokens_cnt),
                "open_tickets": int(open_tickets),
            },
        }

    @router.get("/hospital/profile/dashboard", tags=["Hospital Management Center"])
    def hospital_expanded_profile_dashboard(
        activity_page: int = Query(default=1, ge=1),
        activity_page_size: int = Query(default=8, ge=1, le=25),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        """
        Single-round-trip Expanded Profile Dashboard payload strictly scoped to authenticated hospital_id.
        Enforces Staff RBAC (finance stats redacted unless actor is Owner or holds 'finance' permission).
        """
        hid = int(current_user["user_id"])
        hosp = (
        db.query(Hospital)
        .options(defer(Hospital.certificate_base64), defer(Hospital.photo_base64))
        .filter(Hospital.id == hid)
        .first()
    )
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")

        ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
        ist_today = ist_now.date()
        utc_now = datetime.utcnow()
        month_ago = utc_now - timedelta(days=30)

        settings = get_or_create_hospital_settings(db, hid)
        can_finance = has_hospital_perm(current_user, "finance")

        opd_rooms_cfg = json.loads(settings.opd_rooms_json or "[]")
        facilities_cfg = json.loads(settings.facilities_json or "[]")

        doctors = db.query(Doctor).filter(Doctor.hospital_id == hid).order_by(Doctor.id.asc()).all()
        depts = sorted({(d.department or "").strip() for d in doctors if (d.department or "").strip()})
        doc_rooms = {(d.room_number or "").strip() for d in doctors if (d.room_number or "").strip()}
        total_opd_rooms = max(len(opd_rooms_cfg), len(doc_rooms))
        doctors_on_duty = [d for d in doctors if bool(d.is_available)]

        branches = (
            db.query(HospitalBranch)
            .filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True)
            .order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc())
            .all()
        )
        staff_rows = db.query(HospitalStaff).filter(HospitalStaff.hospital_id == hid).order_by(HospitalStaff.id.asc()).all()

        # Hospital tokens scoped strictly to hospital_id == hid
        hosp_tokens = (
            db.query(Token)
            .filter(Token.hospital_id == hid)
            .order_by(Token.appointment_date.desc(), Token.id.desc())
            .limit(400)
            .all()
        )
        today_tokens = [t for t in hosp_tokens if t.appointment_date == ist_today]
        today_non_cancelled = [t for t in today_tokens if (t.status or "").lower() != "cancelled"]
        active_queue_tokens = [t for t in today_tokens if (t.status or "").lower() in ("waiting", "serving")]
        active_queue_tokens_sorted = sorted(active_queue_tokens, key=lambda t: (int(t.token_number or 0), t.id))
        waiting_only = [t for t in active_queue_tokens_sorted if (t.status or "").lower() == "waiting"]
        next_up = waiting_only[0] if waiting_only else (active_queue_tokens_sorted[0] if active_queue_tokens_sorted else None)
        upcoming_tokens = [
            t for t in hosp_tokens
            if t.appointment_date and t.appointment_date > ist_today and (t.status or "").lower() in ("waiting", "serving")
        ]

        # Inquiries & announcements
        inquiries = (
            db.query(HospitalDirectMessage)
            .filter(HospitalDirectMessage.hospital_id == hid, HospitalDirectMessage.sender_role == "patient")
            .order_by(HospitalDirectMessage.id.desc())
            .limit(25)
            .all()
        )
        pending_inquiries_cnt = sum(1 for m in inquiries if not bool(m.is_read))
        announcements = (
            db.query(HospitalAnnouncement)
            .filter(HospitalAnnouncement.hospital_id == hid)
            .order_by(HospitalAnnouncement.id.desc())
            .limit(15)
            .all()
        )
        open_tickets = (
            db.query(func.count(SupportTicket.id))
            .filter(
                SupportTicket.requester_role == "hospital",
                SupportTicket.hospital_id == hid,
                SupportTicket.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"]),
            )
            .scalar()
            or 0
        )

        # Finance strictly scoped & RBAC-gated
        verified_collections_val = None
        pending_settlements_val = None
        financial_overview = {"restricted": True}
        settlements_recent = []
        if can_finance:
            paid_agg = db.query(
                func.coalesce(func.sum(func.coalesce(Token.original_consultation_fee, Token.token_fee)), 0),
                func.coalesce(func.sum(Token.commission_amount), 0),
                func.coalesce(func.sum(Token.hospital_discount), 0),
                func.coalesce(func.sum(Token.platform_discount), 0),
                func.coalesce(func.sum(Token.hospital_amount), 0),
            ).filter(Token.hospital_id == hid, Token.payment_status == "paid").one()

            refund_agg = db.query(
                func.count(Token.id),
                func.coalesce(func.sum(func.coalesce(Token.final_amount, Token.total_amount)), 0),
            ).filter(Token.hospital_id == hid, Token.payment_status.in_(["refunded", "refund_pending", "refund_failed"])).one()

            settled_total = db.query(func.coalesce(func.sum(HospitalSettlement.amount), 0)).filter(HospitalSettlement.hospital_id == hid).scalar() or 0
            settled_dec = _dec(settled_total)
            net_earned = _dec(paid_agg[4])
            pending_dec = max(ZERO, net_earned - settled_dec)

            verified_collections_val = float(_dec(paid_agg[0]))
            pending_settlements_val = float(pending_dec)
            settlements_recent = (
                db.query(HospitalSettlement)
                .filter(HospitalSettlement.hospital_id == hid)
                .order_by(HospitalSettlement.id.desc())
                .limit(10)
                .all()
            )
            financial_overview = {
                "restricted": False,
                "verified_payment_collections": verified_collections_val,
                "platform_commission": float(_dec(paid_agg[1])),
                "hospital_funded_discounts": float(_dec(paid_agg[2])),
                "qarovia_funded_discounts": float(_dec(paid_agg[3])),
                "refunds_count": int(refund_agg[0] or 0),
                "refunds_amount": float(_dec(refund_agg[1])),
                "hospital_net_earnings": float(net_earned),
                "completed_settlements": float(settled_dec),
                "pending_settlements": pending_settlements_val,
                "settlement_records": [
                    {
                        "id": s.id,
                        "amount": float(_dec(s.amount)),
                        "utr_reference": s.utr_reference,
                        "bank_name": s.bank_name,
                        "settlement_date": s.settlement_date.isoformat() if s.settlement_date else None,
                    }
                    for s in settlements_recent[:5]
                ],
            }

        # Growth metrics strictly scoped to hid
        active_offers = (
            db.query(Offer)
            .filter(
                Offer.is_active == True,
                Offer.approval_status == "APPROVED",
                Offer.status == "active",
                or_(Offer.target_hospital_id == hid, Offer.target_hospital_id == None),
            )
            .order_by(Offer.id.desc())
            .all()
        )
        hosp_specific_offers = [o for o in active_offers if o.target_hospital_id == hid]
        active_ads = (
            db.query(HospitalAdvertisement)
            .filter(HospitalAdvertisement.hospital_id == hid, HospitalAdvertisement.is_active == True)
            .order_by(HospitalAdvertisement.id.desc())
            .all()
        )
        red_agg = db.query(
            func.count(OfferRedemption.id),
            func.coalesce(func.sum(OfferRedemption.total_discount), 0),
            func.coalesce(func.sum(OfferRedemption.final_payable_amount), 0),
        ).filter(OfferRedemption.hospital_id == hid, OfferRedemption.status == "CONFIRMED").one()

        patient_token_counts = (
            db.query(Token.patient_id, func.count(Token.id), func.min(Token.created_at))
            .filter(Token.hospital_id == hid, Token.patient_id != None)
            .group_by(Token.patient_id)
            .all()
        )
        unique_patients = len(patient_token_counts)
        repeat_patients = sum(1 for row in patient_token_counts if (row[1] or 0) > 1)
        new_patients_30d = sum(1 for row in patient_token_counts if row[2] and row[2] >= month_ago)

        # Build paginated real Hospital Activity timeline
        activities = []
        for t in hosp_tokens[:25]:
            ts = t.completed_at or t.called_at or t.created_at
            activities.append({
                "type": "appointment",
                "icon": "🎟️",
                "title": f"Token #{t.token_number} • {t.patient_name}",
                "subtitle": f"Dr. {t.doctor} ({t.department}) • Status: {t.status} • Payment: {t.payment_status}",
                "timestamp": ts.isoformat() if ts else None,
            })
        for m in inquiries[:15]:
            activities.append({
                "type": "inquiry",
                "icon": "💬",
                "title": f"Patient Inquiry: {m.subject}",
                "subtitle": f"{m.sender_name or m.patient_phone or 'Patient'} — {m.message[:90]}",
                "timestamp": m.created_at.isoformat() if m.created_at else None,
            })
        for a in announcements[:10]:
            activities.append({
                "type": "announcement",
                "icon": "📢",
                "title": f"Announcement: {a.title}",
                "subtitle": f"Audience: {a.audience} • By {a.created_by or 'owner'}",
                "timestamp": a.created_at.isoformat() if a.created_at else None,
            })
        for st in staff_rows[:15]:
            if st.last_login_at:
                activities.append({
                    "type": "staff",
                    "icon": "👥",
                    "title": f"Staff Sign-in: {st.full_name} ({st.role})",
                    "subtitle": f"Email: {st.email}",
                    "timestamp": st.last_login_at.isoformat(),
                })
        if can_finance:
            for s in settlements_recent[:10]:
                activities.append({
                    "type": "payment",
                    "icon": "💰",
                    "title": f"Settlement ₹{float(_dec(s.amount)):.2f}",
                    "subtitle": f"UTR: {s.utr_reference or '—'} • {s.bank_name or 'Bank'}",
                    "timestamp": s.created_at.isoformat() if s.created_at else None,
                })

        activities.sort(key=lambda x: x.get("timestamp") or "", reverse=True)
        act_total = len(activities)
        act_pages = max(1, (act_total + activity_page_size - 1) // activity_page_size)
        safe_page = min(activity_page, act_pages)
        start_i = (safe_page - 1) * activity_page_size
        act_items = activities[start_i : start_i + activity_page_size]

        can_finance = has_hospital_perm(current_user, "finance")
        is_staff = bool(current_user.get("staff_id"))
        staff_perms = [p for p in (current_user.get("permissions") or []) if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])
        return {
            "success": True,
            "account_role": "hospital_staff" if is_staff else "hospital_owner",
            "hospital": hospital_to_dict(hosp, include_finance=can_finance),
            "actor": {
                "is_staff": is_staff,
                "account_role": "hospital_staff" if is_staff else "hospital_owner",
                "staff_id": current_user.get("staff_id"),
                "staff_role": current_user.get("staff_role") or "owner",
                "permissions": staff_perms if is_staff else ["*"],
            },
            "overview": {
                "total_doctors": len(doctors),
                "total_departments": len(depts),
                "total_opd_rooms": int(total_opd_rooms),
                "todays_appointments": len(today_tokens),
                "todays_tokens": len(today_non_cancelled),
                "active_queue": len(active_queue_tokens),
                "doctors_on_duty": len(doctors_on_duty),
                "pending_patient_inquiries": int(pending_inquiries_cnt),
                "verified_collections": verified_collections_val,
                "pending_settlements": pending_settlements_val,
                "branches": len(branches),
                "staff": sum(1 for s in staff_rows if s.is_active),
                "tokens": len(hosp_tokens),
                "open_tickets": int(open_tickets),
            },
            "hospital_info": {
                "registration": {
                    "registration_number": hosp.registration_number,
                    "issuing_authority": hosp.issuing_authority,
                    "license_id": hosp.license_id,
                    "license_expiry_date": hosp.license_expiry_date.isoformat() if hosp.license_expiry_date else None,
                    "certificate_verification_status": hosp.certificate_verification_status,
                    "approval_status": hosp.approval_status,
                },
                "branches": [
                    {
                        "id": b.id, "branch_name": b.branch_name, "city": b.city, "address": b.address,
                        "phone": b.phone, "opening_time": b.opening_time, "closing_time": b.closing_time,
                        "is_primary": bool(b.is_primary),
                    }
                    for b in branches
                ],
                "facilities": facilities_cfg,
                "opd_rooms": opd_rooms_cfg,
                "working_hours": {
                    "opening_time": hosp.opening_time or "09:00",
                    "closing_time": hosp.closing_time or "21:00",
                    "break_start_time": hosp.break_start_time or "13:00",
                    "break_end_time": hosp.break_end_time or "14:00",
                    "daily_token_limit": hosp.daily_token_limit or 100,
                },
                "contact": {
                    "phone": hosp.phone,
                    "ambulance_phone": hosp.ambulance_phone,
                    "email": hosp.email,
                    "address": hosp.address,
                    "city": hosp.city,
                },
                "verification": {
                    "approval_status": hosp.approval_status,
                    "certificate_verification_status": hosp.certificate_verification_status,
                    "is_published": bool(hosp.is_published),
                    "account_status": getattr(hosp, "account_status", "ACTIVE") or "ACTIVE",
                    "license_expiry_date": hosp.license_expiry_date.isoformat() if hosp.license_expiry_date else None,
                },
            },
            "opd_overview": {
                "schedules": [
                    {
                        "id": d.id, "name": d.name, "department": d.department,
                        "specialization": d.specialization, "room_number": d.room_number,
                        "available_days": d.available_days, "start_time": d.start_time, "end_time": d.end_time,
                        "token_fee": d.token_fee, "is_available": bool(d.is_available),
                    }
                    for d in doctors
                ],
                "doctors_on_duty": [
                    {"id": d.id, "name": d.name, "department": d.department, "room_number": d.room_number, "start_time": d.start_time, "end_time": d.end_time}
                    for d in doctors_on_duty
                ],
                "current_queue": [token_to_dict(t) for t in active_queue_tokens_sorted[:10]],
                "next_up_token": token_to_dict(next_up) if next_up else None,
                "upcoming_appointments": [token_to_dict(t) for t in upcoming_tokens[:8]],
                "recent_token_history": [token_to_dict(t) for t in hosp_tokens[:8]],
            },
            "hospital_activity": {
                "page": safe_page,
                "page_size": activity_page_size,
                "total": act_total,
                "total_pages": act_pages,
                "items": act_items,
                "recent_appointments": [token_to_dict(t) for t in hosp_tokens[:6]],
                "patient_inquiries": [
                    {
                        "id": m.id, "sender_name": m.sender_name, "patient_phone": m.patient_phone,
                        "subject": m.subject, "message": m.message, "is_read": bool(m.is_read),
                        "created_at": m.created_at.isoformat() if m.created_at else None,
                    }
                    for m in inquiries[:6]
                ],
                "staff_activity": [
                    {
                        "id": st.id, "full_name": st.full_name, "role": st.role,
                        "is_active": bool(st.is_active),
                        "last_login_at": st.last_login_at.isoformat() if st.last_login_at else None,
                    }
                    for st in staff_rows[:8]
                ],
                "announcements": [
                    {"id": a.id, "title": a.title, "message": a.message, "audience": a.audience, "created_at": a.created_at.isoformat()}
                    for a in announcements[:6]
                ],
                "recent_payment_updates": (
                    [token_to_dict(t) for t in hosp_tokens if (t.payment_status or "").lower() in ("paid", "refunded", "refund_pending")][:6]
                    if can_finance else []
                ),
            },
            "financial_overview": financial_overview,
            "growth_overview": {
                "active_offers_count": len(active_offers),
                "hospital_specific_offers_count": len(hosp_specific_offers),
                "active_offers": [
                    {"id": o.id, "code": o.code, "title": o.title, "funding_model": o.funding_model, "discount_type": o.discount_type, "discount_value": float(_dec(o.discount_value))}
                    for o in active_offers[:6]
                ],
                "active_promotions_count": len(active_ads),
                "active_promotions": [
                    {"id": ad.id, "title": ad.title, "ad_type": ad.ad_type, "payment_status": ad.payment_status, "expires_at": ad.expires_at.isoformat() if ad.expires_at else None}
                    for ad in active_ads[:6]
                ],
                "campaign_performance": {
                    "redemptions_count": int(red_agg[0] or 0),
                    "total_discount_given": float(_dec(red_agg[1])),
                    "total_revenue_with_offers": float(_dec(red_agg[2])) if can_finance else None,
                },
                "patient_acquisition": {
                    "unique_patients": int(unique_patients),
                    "repeat_patients": int(repeat_patients),
                    "new_patients_last_30_days": int(new_patients_30d),
                },
                "ratings_supported": False,
            },
            "settings": {
                "opd_rooms": opd_rooms_cfg,
                "facilities": facilities_cfg,
                "token_prefix": settings.token_prefix,
                "allow_walkin_tokens": settings.allow_walkin_tokens,
                "allow_online_reschedule": settings.allow_online_reschedule,
                "auto_announce_voice": settings.auto_announce_voice,
                "preferred_language": settings.preferred_language,
                "theme_preference": settings.theme_preference,
            },
        }

    # --- BRANCHES CRUD ---
    @router.get("/hospital/branches", tags=["Hospital Management Center"])
    def list_hospital_branches(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        rows = db.query(HospitalBranch).filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()
        return {
            "success": True,
            "branches": [
                {
                    "id": b.id, "branch_name": b.branch_name, "city": b.city, "address": b.address,
                    "phone": b.phone, "email": b.email, "opening_time": b.opening_time, "closing_time": b.closing_time,
                    "latitude": b.latitude, "longitude": b.longitude,
                    "opd_rooms": json.loads(b.opd_rooms_json or "[]"),
                    "facilities": json.loads(b.facilities_json or "[]"),
                    "is_primary": bool(b.is_primary),
                }
                for b in rows
            ],
        }

    @router.post("/hospital/branches", tags=["Hospital Management Center"])
    def create_hospital_branch(
        data: HospitalBranchRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can manage hospital branches.")
        hid = int(current_user["user_id"])
        if data.is_primary:
            db.query(HospitalBranch).filter(HospitalBranch.hospital_id == hid).update({"is_primary": False})
        b = HospitalBranch(
            hospital_id=hid,
            branch_name=_clean(data.branch_name, 200),
            city=_clean(data.city, 120) or None,
            address=_clean(data.address, 500) or None,
            phone=_clean(data.phone, 40) or None,
            email=_clean(data.email, 200) or None,
            opening_time=data.opening_time,
            closing_time=data.closing_time,
            latitude=data.latitude,
            longitude=data.longitude,
            opd_rooms_json=json.dumps(data.opd_rooms or []),
            facilities_json=json.dumps(data.facilities or []),
            is_primary=bool(data.is_primary),
        )
        db.add(b)
        db.commit()
        db.refresh(b)
        return {"success": True, "branch": {"id": b.id, "branch_name": b.branch_name, "city": b.city}}

    @router.delete("/hospital/branches/{branch_id}", tags=["Hospital Management Center"])
    def delete_hospital_branch(
        branch_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can delete hospital branches.")
        hid = int(current_user["user_id"])
        b = db.query(HospitalBranch).filter(HospitalBranch.id == branch_id, HospitalBranch.is_active == True).first()
        if not b:
            raise HTTPException(status_code=404, detail="Branch not found.")
        if int(b.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized to delete another hospital's branch.")
        b.is_active = False
        db.commit()
        return {"success": True, "message": "Branch removed."}

    def _revoke_staff_sessions(db: Session, hospital_id: int, staff_id: int):
        """Immediately revokes active refresh sessions belonging to a deactivated or reset staff account."""
        db.query(UserSession).filter(
            UserSession.user_id == int(hospital_id),
            UserSession.role == "hospital",
            UserSession.is_revoked == False,
            UserSession.device_info.like(f"%| staff:{int(staff_id)}"),
        ).update({"is_revoked": True}, synchronize_session=False)

    # --- STAFF & PERMISSIONS (OWNER-ONLY) ---
    @router.get("/hospital/staff", tags=["Hospital Management Center"])
    def list_hospital_staff(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can view staff accounts.")
        hid = int(current_user["user_id"])
        rows = db.query(HospitalStaff).filter(HospitalStaff.hospital_id == hid).order_by(HospitalStaff.id.desc()).all()
        return {
            "success": True,
            "available_roles": HOSPITAL_STAFF_ROLE_DEFAULTS,
            "staff": [
                {
                    "id": s.id, "full_name": s.full_name, "email": s.email, "phone": s.phone,
                    "role": s.role or "hospital_staff", "permissions": json.loads(s.permissions_json or "[]"),
                    "branch_id": s.branch_id, "is_active": bool(s.is_active),
                    "created_at": s.created_at.isoformat() if s.created_at else None,
                    "last_login_at": s.last_login_at.isoformat() if s.last_login_at else None,
                }
                for s in rows
            ],
        }

    @router.post("/hospital/staff", tags=["Hospital Management Center"])
    def create_hospital_staff(
        data: HospitalStaffCreateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can create staff accounts.")
        hid = int(current_user["user_id"])
        full_name_clean = _clean(data.full_name, 150)
        if len(full_name_clean) < 2:
            raise HTTPException(status_code=400, detail="Staff name must be at least 2 characters.")
        email_clean = (data.email or "").strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email_clean):
            raise HTTPException(status_code=400, detail="Please provide a valid staff email address.")
        if data.confirm_password is not None and data.confirm_password != data.password:
            raise HTTPException(status_code=400, detail="Password and confirm password do not match.")
        if db.query(HospitalStaff).filter(func.lower(HospitalStaff.email) == email_clean).first():
            raise HTTPException(status_code=409, detail="Staff email already registered.")
        if db.query(Hospital).filter(func.lower(Hospital.email) == email_clean).first():
            raise HTTPException(status_code=409, detail="Email is already registered as a hospital owner account.")
        role_clean = (data.role or "hospital_staff").strip().lower()
        if role_clean not in HOSPITAL_STAFF_ROLE_DEFAULTS:
            role_clean = "hospital_staff"
        requested_perms = data.permissions if data.permissions is not None else HOSPITAL_STAFF_ROLE_DEFAULTS[role_clean]
        perms = [p for p in requested_perms if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])

        if data.branch_id is not None:
            br = db.query(HospitalBranch).filter(HospitalBranch.id == data.branch_id, HospitalBranch.hospital_id == hid).first()
            if not br:
                raise HTTPException(status_code=403, detail="Branch does not belong to your hospital.")

        row = HospitalStaff(
            hospital_id=hid,
            branch_id=data.branch_id,
            full_name=full_name_clean,
            email=email_clean,
            phone=_clean(data.phone, 40) or None,
            password_hash=hash_password(data.password),
            role=role_clean,
            permissions_json=json.dumps(perms),
            is_active=True,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        log_admin_action(
            db,
            admin_email=current_user.get("email") or f"hospital:{hid}",
            action="HOSPITAL_STAFF_CREATED",
            target_type="hospital_staff",
            target_id=row.id,
            details=f"Hospital #{hid} owner created staff account {email_clean} ({role_clean})",
        )
        return {
            "success": True,
            "staff": {
                "id": row.id,
                "full_name": row.full_name,
                "email": row.email,
                "role": row.role,
                "permissions": perms,
                "is_active": bool(row.is_active),
                "created_at": row.created_at.isoformat() if row.created_at else None,
            },
        }

    @router.put("/hospital/staff/{staff_id}", tags=["Hospital Management Center"])
    def update_hospital_staff(
        staff_id: int,
        data: HospitalStaffUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can update staff accounts.")
        hid = int(current_user["user_id"])
        row = db.query(HospitalStaff).filter(HospitalStaff.id == staff_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Staff account not found.")
        if int(row.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized to modify another hospital's staff.")

        if data.full_name is not None:
            row.full_name = _clean(data.full_name, 150)
        if data.phone is not None:
            row.phone = _clean(data.phone, 40)
        if data.role is not None and data.role.strip().lower() in HOSPITAL_STAFF_ROLE_DEFAULTS:
            row.role = data.role.strip().lower()
            if data.permissions is None:
                row.permissions_json = json.dumps(HOSPITAL_STAFF_ROLE_DEFAULTS[row.role])
        if data.permissions is not None:
            safe_perms = [p for p in data.permissions if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])
            row.permissions_json = json.dumps(safe_perms)
        if data.is_active is not None:
            row.is_active = bool(data.is_active)
            if not row.is_active:
                _revoke_staff_sessions(db, hid, row.id)
        db.commit()
        if data.is_active is not None:
            log_admin_action(
                db,
                admin_email=current_user.get("email") or f"hospital:{hid}",
                action="HOSPITAL_STAFF_STATUS_UPDATED",
                target_type="hospital_staff",
                target_id=row.id,
                details=f"Hospital #{hid} owner set staff {row.email} is_active={row.is_active}",
            )
        return {"success": True, "message": "Staff account updated.", "is_active": bool(row.is_active)}

    @router.post("/hospital/staff/{staff_id}/reset-password", tags=["Hospital Management Center"])
    def reset_hospital_staff_password(
        staff_id: int,
        data: HospitalStaffResetPasswordRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can reset staff passwords.")
        hid = int(current_user["user_id"])
        row = db.query(HospitalStaff).filter(HospitalStaff.id == staff_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Staff account not found.")
        if int(row.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized to reset another hospital's staff password.")
        if data.confirm_password is not None and data.confirm_password != data.new_password:
            raise HTTPException(status_code=400, detail="New password and confirm password do not match.")

        row.password_hash = hash_password(data.new_password)
        _revoke_staff_sessions(db, hid, row.id)
        db.commit()
        log_admin_action(
            db,
            admin_email=current_user.get("email") or f"hospital:{hid}",
            action="HOSPITAL_STAFF_PASSWORD_RESET",
            target_type="hospital_staff",
            target_id=row.id,
            details=f"Hospital #{hid} owner reset password for staff {row.email}",
        )
        return {"success": True, "message": "Staff password reset successfully."}

    @router.delete("/hospital/staff/{staff_id}", tags=["Hospital Management Center"])
    def delete_hospital_staff(
        staff_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can delete staff accounts.")
        hid = int(current_user["user_id"])
        row = db.query(HospitalStaff).filter(HospitalStaff.id == staff_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Staff account not found.")
        if int(row.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized.")
        _revoke_staff_sessions(db, hid, row.id)
        staff_email = row.email
        db.delete(row)
        db.commit()
        log_admin_action(
            db,
            admin_email=current_user.get("email") or f"hospital:{hid}",
            action="HOSPITAL_STAFF_DELETED",
            target_type="hospital_staff",
            target_id=staff_id,
            details=f"Hospital #{hid} owner deleted staff {staff_email}",
        )
        return {"success": True, "message": "Staff account removed."}

    # --- SETTINGS & ANNOUNCEMENTS ---
    @router.put("/hospital/settings", tags=["Hospital Management Center"])
    def update_hospital_settings(
        data: HospitalSettingsUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can change hospital settings.")
        hid = int(current_user["user_id"])
        st = get_or_create_hospital_settings(db, hid)
        if data.opd_rooms is not None:
            st.opd_rooms_json = json.dumps([_clean(x, 80) for x in data.opd_rooms if _clean(x, 80)])
        if data.facilities is not None:
            st.facilities_json = json.dumps([_clean(x, 80) for x in data.facilities if _clean(x, 80)])
        if data.token_prefix is not None:
            st.token_prefix = _clean(data.token_prefix, 8) or "Q"
        for bfield in ("allow_walkin_tokens", "allow_online_reschedule", "auto_announce_voice",
                       "notify_new_booking", "notify_cancellations", "notify_settlements", "notify_campaign_approvals"):
            val = getattr(data, bfield)
            if val is not None:
                setattr(st, bfield, bool(val))
        if data.preferred_language and data.preferred_language.strip().lower()[:2] in {"en", "te", "hi", "ta", "kn", "ml"}:
            st.preferred_language = data.preferred_language.strip().lower()[:2]
        if data.theme_preference in ("light", "dark", "system"):
            st.theme_preference = data.theme_preference
        db.commit()
        return {"success": True, "message": "Hospital settings synced across devices."}

    @router.get("/hospital/announcements", tags=["Hospital Management Center"])
    def list_hospital_announcements(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        rows = db.query(HospitalAnnouncement).filter(HospitalAnnouncement.hospital_id == hid).order_by(HospitalAnnouncement.id.desc()).all()
        return {
            "success": True,
            "announcements": [
                {"id": a.id, "title": a.title, "message": a.message, "audience": a.audience, "is_active": a.is_active, "created_at": a.created_at.isoformat()}
                for a in rows
            ],
        }

    @router.post("/hospital/announcements", tags=["Hospital Management Center"])
    def create_hospital_announcement(
        data: HospitalAnnouncementCreateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_perm(current_user, "queue")
        hid = int(current_user["user_id"])
        a = HospitalAnnouncement(
            hospital_id=hid,
            title=_clean(data.title, 200),
            message=_clean(data.message, 2000),
            audience=data.audience if data.audience in ("patients", "staff", "all") else "patients",
            created_by=current_user.get("staff_role") or "owner",
        )
        db.add(a)
        db.commit()
        db.refresh(a)
        return {"success": True, "announcement": {"id": a.id, "title": a.title, "message": a.message}}

    # --- HOSPITAL FINANCE CENTER (STRICTLY SCOPED TO OWN HOSPITAL + 'finance' PERM) ---
    @router.get("/hospital/finance/overview", tags=["Hospital Management Center"])
    def hospital_finance_overview(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can access financial overview.")
        hid = int(current_user["user_id"])

        paid_agg = db.query(
            func.count(Token.id),
            func.coalesce(func.sum(func.coalesce(Token.original_consultation_fee, Token.token_fee)), 0),
            func.coalesce(func.sum(Token.hospital_discount), 0),
            func.coalesce(func.sum(Token.platform_discount), 0),
            func.coalesce(func.sum(Token.commission_amount), 0),
            func.coalesce(func.sum(Token.hospital_amount), 0),
        ).filter(Token.hospital_id == hid, Token.payment_status == "paid").one()

        settled_total = db.query(func.coalesce(func.sum(HospitalSettlement.amount), 0)).filter(HospitalSettlement.hospital_id == hid).scalar() or 0
        refund_cnt = db.query(func.count(Token.id)).filter(
            Token.hospital_id == hid,
            Token.payment_status.in_(["refunded", "refund_pending", "refund_failed"]),
        ).scalar() or 0

        net_earned = _dec(paid_agg[5])
        settled_dec = _dec(settled_total)
        return {
            "success": True,
            "summary": {
                "paid_bookings": int(paid_agg[0] or 0),
                "gross_consultation": float(_dec(paid_agg[1])),
                "hospital_discount_expense": float(_dec(paid_agg[2])),
                "platform_co_funded_discount": float(_dec(paid_agg[3])),
                "platform_commission": float(_dec(paid_agg[4])),
                "net_hospital_earnings": float(net_earned),
                "total_settled_payout": float(settled_dec),
                "pending_settlement_balance": float(max(ZERO, net_earned - settled_dec)),
                "refund_transactions_count": int(refund_cnt),
            },
        }

    @router.get("/hospital/finance/transactions", tags=["Hospital Management Center"])
    def hospital_finance_transactions(
        status: str = "all",
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=30, ge=1, le=100),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can access financial transactions.")
        hid = int(current_user["user_id"])
        q = db.query(Token).filter(Token.hospital_id == hid)
        if status == "paid":
            q = q.filter(Token.payment_status == "paid")
        elif status == "refunded":
            q = q.filter(Token.payment_status.in_(["refunded", "refund_pending", "refund_failed"]))
        total = q.count()
        rows = q.order_by(Token.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        return {"success": True, "total": total, "transactions": [token_to_dict(t) for t in rows]}

    @router.get("/hospital/finance/settlements", tags=["Hospital Management Center"])
    def hospital_finance_settlements(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can access financial settlements.")
        hid = int(current_user["user_id"])
        rows = db.query(HospitalSettlement).filter(HospitalSettlement.hospital_id == hid).order_by(HospitalSettlement.id.desc()).all()
        return {
            "success": True,
            "settlements": [
                {
                    "id": s.id, "amount": float(s.amount or 0), "utr_reference": s.utr_reference,
                    "bank_name": s.bank_name, "settlement_date": s.settlement_date.isoformat() if s.settlement_date else None,
                    "notes": s.notes, "created_at": s.created_at.isoformat() if s.created_at else None,
                }
                for s in rows
            ],
        }

    @router.get("/hospital/finance/statement-csv", tags=["Hospital Management Center"])
    def hospital_finance_statement_csv(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can export financial statements.")
        hid = int(current_user["user_id"])
        rows = db.query(Token).filter(Token.hospital_id == hid).order_by(Token.id.desc()).limit(500).all()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Token ID", "Date", "Token #", "Doctor", "Original Fee", "Hosp Discount", "Commission", "Net Settlement", "Payment Status", "Order ID"])
        for t in rows:
            w.writerow([
                t.id, t.appointment_date, t.token_number, t.doctor,
                t.original_consultation_fee if t.original_consultation_fee is not None else t.token_fee,
                t.hospital_discount or 0, t.commission_amount or 0, t.hospital_amount or 0,
                t.payment_status, t.cashfree_order_id or "",
            ])
        buf.seek(0)
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename=hospital_{hid}_statement.csv"})

    # --- HOSPITAL SUPPORT, SECURITY & SAFE DEACTIVATION LIFECYCLE ---
    @router.get("/hospital/support/tickets", tags=["Hospital Management Center"])
    def hospital_list_tickets(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        rows = db.query(SupportTicket).filter(SupportTicket.requester_role == "hospital", SupportTicket.hospital_id == hid).order_by(SupportTicket.id.desc()).all()
        return {
            "success": True,
            "tickets": [
                {"id": t.id, "ticket_number": t.ticket_number, "category": t.category, "subject": t.subject, "description": t.description, "status": t.status, "created_at": t.created_at.isoformat()}
                for t in rows
            ],
        }

    @router.post("/hospital/support/tickets", tags=["Hospital Management Center"])
    def hospital_create_ticket(
        data: HospitalSupportTicketCreateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        t_num = f"HOSP-SUP-{secrets.token_hex(3).upper()}"
        t = SupportTicket(
            ticket_number=t_num,
            requester_role="hospital",
            hospital_id=hid,
            category=_clean(data.category, 40) or "technical",
            subject=_clean(data.subject, 200),
            description=_clean(data.description, 2000),
            status="OPEN",
            priority="high",
        )
        db.add(t)
        db.flush()
        db.add(SupportMessage(ticket_id=t.id, sender_role="hospital", sender_id=hid, message=t.description))
        db.commit()
        return {"success": True, "ticket": {"id": t.id, "ticket_number": t_num, "status": t.status}}

    @router.get("/hospital/notifications", tags=["Hospital Management Center"])
    def hospital_notifications(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        o_notifs = db.query(OfferNotification).filter(OfferNotification.recipient_role == "hospital", OfferNotification.recipient_id == hid).order_by(OfferNotification.id.desc()).limit(25).all()
        msgs = db.query(HospitalDirectMessage).filter(HospitalDirectMessage.hospital_id == hid).order_by(HospitalDirectMessage.id.desc()).limit(20).all()
        return {
            "success": True,
            "notifications": [
                {"source": "campaign", "title": n.title, "message": n.message, "created_at": n.created_at.isoformat()}
                for n in o_notifs
            ] + [
                {"source": m.sender_role, "title": m.subject or "Desk Notice", "message": m.message, "created_at": m.created_at.isoformat() if m.created_at else None}
                for m in msgs
            ],
        }

    @router.post("/hospital/account/change-password", tags=["Hospital Management Center"])
    def hospital_change_password(
        data: HospitalPasswordChangeRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        if current_user.get("staff_id"):
            raise HTTPException(status_code=403, detail="Only Hospital Owner can change main hospital account password.")
        hid = int(current_user["user_id"])
        hosp = (
        db.query(Hospital)
        .options(defer(Hospital.certificate_base64), defer(Hospital.photo_base64))
        .filter(Hospital.id == hid)
        .first()
    )
        if not hosp or not verify_password(data.current_password, hosp.password or ""):
            raise HTTPException(status_code=400, detail="Current password is incorrect.")
        hosp.password = hash_password(data.new_password)
        db.commit()
        return {"success": True, "message": "Hospital owner password updated."}

    @router.post("/hospital/account/request-closure", tags=["Hospital Management Center"])
    def hospital_request_closure(
        data: HospitalClosureCreateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        if current_user.get("staff_id"):
            raise HTTPException(status_code=403, detail="Only Hospital Owner can request account deactivation/closure.")
        hid = int(current_user["user_id"])
        hosp = (
        db.query(Hospital)
        .options(defer(Hospital.certificate_base64), defer(Hospital.photo_base64))
        .filter(Hospital.id == hid)
        .first()
    )
        if not hosp or not verify_password(data.password, hosp.password or ""):
            raise HTTPException(status_code=400, detail="Owner password verification failed.")

        active_cnt = db.query(func.count(Token.id)).filter(Token.hospital_id == hid, Token.status.in_(["waiting", "serving"])).scalar() or 0
        req = HospitalAccountClosureRequest(
            hospital_id=hid,
            status="PENDING",
            reason=_clean(data.reason, 1000),
            password_verified=True,
            affected_active_tokens=int(active_cnt),
        )
        hosp.account_status = "DELETION_REQUESTED"
        db.add(req)
        db.commit()
        return {"success": True, "request_id": req.id, "message": "Account deactivation request logged cleanly for Admin review."}

    # ========================================================
    # 2. ADMIN CONTROL CENTER (RBAC, LIFECYCLE, TICKETS, LOGS)
    # ========================================================

    @router.get("/admin/control-center/summary", tags=["Admin Control Center"])
    def admin_control_center_summary(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        return {
            "success": True,
            "actor": {
                "admin_id": current_user["user_id"],
                "admin_role": current_user.get("admin_role") or "superadmin",
                "permissions": current_user.get("permissions") or ["*"],
            },
            "stats": {
                "patients": int(db.query(func.count(Patient.id)).scalar() or 0),
                "hospitals": int(db.query(func.count(Hospital.id)).filter(Hospital.is_deleted == False).scalar() or 0),
                "pending_hospitals": int(db.query(func.count(Hospital.id)).filter(Hospital.approval_status == "PENDING", Hospital.is_deleted == False).scalar() or 0),
                "suspended_hospitals": int(db.query(func.count(Hospital.id)).filter(Hospital.account_status == "SUSPENDED").scalar() or 0),
                "doctors": int(db.query(func.count(Doctor.id)).scalar() or 0),
                "tokens": int(db.query(func.count(Token.id)).scalar() or 0),
                "active_queue_tokens": int(db.query(func.count(Token.id)).filter(Token.status.in_(["waiting", "serving"])).scalar() or 0),
                "open_tickets": int(db.query(func.count(SupportTicket.id)).filter(SupportTicket.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"])).scalar() or 0),
                "pending_closure_requests": int(db.query(func.count(HospitalAccountClosureRequest.id)).filter(HospitalAccountClosureRequest.status == "PENDING").scalar() or 0),
                "pending_offers": int(db.query(func.count(Offer.id)).filter(Offer.approval_status == "PENDING").scalar() or 0),
                "api_activity_logs": int(db.query(func.count(ApiActivityLog.id)).scalar() or 0),
                "system_health": "OPERATIONAL",
            },
        }

    # --- ADMIN USER MANAGEMENT & RBAC (SUPERADMIN ONLY FOR WRITE) ---
    @router.get("/admin/users", tags=["Admin Control Center"])
    def list_admin_users(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        check_admin_perm(current_user, "admin_users")
        rows = db.query(Admin).order_by(Admin.id.asc()).all()
        return {
            "success": True,
            "available_roles": ADMIN_ROLE_DEFAULTS,
            "admins": [
                {
                    "id": a.id, "name": a.name, "email": a.email,
                    "role": getattr(a, "role", "superadmin") or "superadmin",
                    "permissions": json.loads(a.permissions_json) if getattr(a, "permissions_json", None) else ADMIN_ROLE_DEFAULTS.get(getattr(a, "role", "superadmin"), ["*"]),
                    "is_active": bool(getattr(a, "is_active", True)),
                    "last_login_at": a.last_login_at.isoformat() if getattr(a, "last_login_at", None) else None,
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                }
                for a in rows
            ],
        }

    @router.post("/admin/users", tags=["Admin Control Center"])
    def create_admin_user(
        data: AdminUserCreateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        if (current_user.get("admin_role") or "superadmin") != "superadmin":
            raise HTTPException(status_code=403, detail="Only SuperAdmin can create new Administrator accounts.")
        email_clean = data.email.strip().lower()
        if db.query(Admin).filter(func.lower(Admin.email) == email_clean).first():
            raise HTTPException(status_code=409, detail="Admin email already registered.")
        role_clean = data.role.strip().lower()
        if role_clean not in ADMIN_ROLE_DEFAULTS:
            role_clean = "ops_admin"
        perms = data.permissions if data.permissions is not None else ADMIN_ROLE_DEFAULTS[role_clean]
        row = Admin(
            name=_clean(data.name, 150),
            email=email_clean,
            password=hash_password(data.password),
            role=role_clean,
            permissions_json=json.dumps(list(perms)),
            is_active=True,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        log_admin_action(db, f"admin:{current_user['user_id']}", "CREATE_ADMIN_USER", "ADMIN", str(row.id), f"Role={role_clean}")
        return {"success": True, "admin": {"id": row.id, "email": row.email, "role": row.role, "permissions": perms}}

    @router.patch("/admin/users/{admin_id}", tags=["Admin Control Center"])
    def update_admin_user(
        admin_id: int,
        data: AdminUserUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        if (current_user.get("admin_role") or "superadmin") != "superadmin":
            raise HTTPException(status_code=403, detail="Only SuperAdmin can modify Admin roles or status.")
        target = db.query(Admin).filter(Admin.id == admin_id).first()
        if not target:
            raise HTTPException(status_code=404, detail="Admin account not found.")
        if data.is_active is False and int(current_user["user_id"]) == admin_id:
            raise HTTPException(status_code=400, detail="You cannot deactivate your own active SuperAdmin account.")
        if data.name is not None:
            target.name = _clean(data.name, 150)
        if data.role is not None and data.role.strip().lower() in ADMIN_ROLE_DEFAULTS:
            target.role = data.role.strip().lower()
            if data.permissions is None:
                target.permissions_json = json.dumps(ADMIN_ROLE_DEFAULTS[target.role])
        if data.permissions is not None:
            target.permissions_json = json.dumps(list(data.permissions))
        if data.is_active is not None:
            target.is_active = bool(data.is_active)
        db.commit()
        log_admin_action(db, f"admin:{current_user['user_id']}", "UPDATE_ADMIN_USER", "ADMIN", str(admin_id), f"role={target.role}, active={target.is_active}")
        return {"success": True, "message": "Administrator permissions updated."}

    # --- HOSPITAL SUSPENSION / RESTORE / BRANCHES / STAFF / PERFORMANCE ---
    @router.post("/admin/hospitals/{hospital_id}/suspend", tags=["Admin Control Center"])
    def admin_suspend_hospital(
        hospital_id: int,
        data: AccountStatusActionRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        check_admin_perm(current_user, "hospitals")
        hosp = db.query(Hospital).filter(Hospital.id == hospital_id).first()
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")
        hosp.account_status = "SUSPENDED"
        hosp.is_published = False
        hosp.closure_reason = _clean(data.reason, 500)
        hosp.deactivated_at = datetime.utcnow()
        db.commit()
        log_admin_action(db, f"admin:{current_user['user_id']}", "SUSPEND_HOSPITAL", "HOSPITAL", str(hospital_id), data.reason)
        return {"success": True, "message": f"Hospital '{hosp.name}' suspended cleanly."}

    @router.post("/admin/hospitals/{hospital_id}/restore", tags=["Admin Control Center"])
    def admin_restore_hospital(
        hospital_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        check_admin_perm(current_user, "hospitals")
        hosp = db.query(Hospital).filter(Hospital.id == hospital_id).first()
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")
        hosp.account_status = "ACTIVE"
        hosp.is_deleted = False
        if hosp.approval_status == "APPROVED":
            hosp.is_published = True
        db.commit()
        log_admin_action(db, f"admin:{current_user['user_id']}", "RESTORE_HOSPITAL", "HOSPITAL", str(hospital_id), "Restored active status")
        return {"success": True, "message": f"Hospital '{hosp.name}' restored cleanly."}

    @router.get("/admin/hospital-closure-requests", tags=["Admin Control Center"])
    def admin_list_closure_requests(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        rows = db.query(HospitalAccountClosureRequest).order_by(HospitalAccountClosureRequest.id.desc()).all()
        hmap = {h.id: h.name for h in db.query(Hospital).all()}
        return {
            "success": True,
            "requests": [
                {
                    "id": r.id, "hospital_id": r.hospital_id, "hospital_name": hmap.get(r.hospital_id, f"Hospital #{r.hospital_id}"),
                    "status": r.status, "reason": r.reason, "affected_active_tokens": r.affected_active_tokens,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ],
        }

    @router.post("/admin/hospital-closure-requests/{req_id}/review", tags=["Admin Control Center"])
    def admin_review_closure_request(
        req_id: int,
        data: AdminClosureReviewRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        req = db.query(HospitalAccountClosureRequest).filter(HospitalAccountClosureRequest.id == req_id).first()
        if not req:
            raise HTTPException(status_code=404, detail="Closure request not found.")
        hosp = db.query(Hospital).filter(Hospital.id == req.hospital_id).first()
        act = data.action.strip().upper()
        req.admin_id = int(current_user["user_id"])
        req.admin_remarks = _clean(data.remarks, 500)
        req.reviewed_at = datetime.utcnow()
        if act == "APPROVE":
            req.status = "APPROVED"
            req.completed_at = datetime.utcnow()
            if hosp:
                hosp.account_status = "DEACTIVATED"
                hosp.is_published = False
        else:
            req.status = "REJECTED"
            if hosp and hosp.account_status == "DELETION_REQUESTED":
                hosp.account_status = "ACTIVE"
        db.commit()
        log_admin_action(db, f"admin:{current_user['user_id']}", f"CLOSURE_{req.status}", "HOSPITAL", str(req.hospital_id), req.admin_remarks or "")
        return {"success": True, "status": req.status}

    @router.get("/admin/hospitals/{hospital_id}/overview", tags=["Admin Control Center"])
    def admin_hospital_detail_overview(
        hospital_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        hosp = db.query(Hospital).filter(Hospital.id == hospital_id).first()
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")
        branches = db.query(HospitalBranch).filter(HospitalBranch.hospital_id == hospital_id, HospitalBranch.is_active == True).all()
        staff = db.query(HospitalStaff).filter(HospitalStaff.hospital_id == hospital_id).all()
        docs_cnt = db.query(func.count(Doctor.id)).filter(Doctor.hospital_id == hospital_id).scalar() or 0
        agg = db.query(
            func.count(Token.id),
            func.coalesce(func.sum(Token.hospital_amount), 0),
        ).filter(Token.hospital_id == hospital_id, Token.payment_status == "paid").one()
        return {
            "success": True,
            "hospital": hospital_to_dict(hosp),
            "branches": [{"id": b.id, "branch_name": b.branch_name, "city": b.city} for b in branches],
            "staff": [{"id": s.id, "full_name": s.full_name, "role": s.role, "is_active": s.is_active} for s in staff],
            "performance": {
                "doctors_count": int(docs_cnt),
                "paid_tokens": int(agg[0] or 0),
                "net_settlement": float(_dec(agg[1])),
            },
        }

    # --- PATIENT ADMINISTRATION (PRIVACY-CONTROLLED) ---
    @router.patch("/admin/patients/{patient_id}/status", tags=["Admin Control Center"])
    def admin_update_patient_status(
        patient_id: int,
        data: AccountStatusActionRequest,
        status: str = Query("SUSPENDED"),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        check_admin_perm(current_user, "patients")
        p = db.query(Patient).filter(Patient.id == patient_id).first()
        if not p:
            raise HTTPException(status_code=404, detail="Patient not found.")
        st_clean = status.strip().upper()
        if st_clean not in ("ACTIVE", "SUSPENDED"):
            raise HTTPException(status_code=400, detail="Status must be ACTIVE or SUSPENDED.")
        p.account_status = st_clean
        db.commit()
        log_admin_action(db, f"admin:{current_user['user_id']}", f"PATIENT_{st_clean}", "PATIENT", str(patient_id), data.reason)
        return {"success": True, "account_status": p.account_status}

    # --- ADMIN SUPPORT TICKET QUEUE ---
    @router.get("/admin/support/tickets", tags=["Admin Control Center"])
    def admin_list_support_tickets(
        status: str = "all",
        requester_role: str = "all",
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=30, ge=1, le=100),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        check_admin_perm(current_user, "support")
        q = db.query(SupportTicket)
        if status != "all":
            q = q.filter(SupportTicket.status == status.strip().upper())
        if requester_role != "all":
            q = q.filter(SupportTicket.requester_role == requester_role.strip().lower())
        total = q.count()
        rows = q.order_by(SupportTicket.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        return {
            "success": True,
            "total": total,
            "tickets": [
                {
                    "id": t.id, "ticket_number": t.ticket_number, "requester_role": t.requester_role,
                    "patient_id": t.patient_id, "hospital_id": t.hospital_id,
                    "category": t.category, "subject": t.subject, "description": t.description,
                    "status": t.status, "priority": t.priority, "created_at": t.created_at.isoformat(),
                }
                for t in rows
            ],
        }

    @router.post("/admin/support/tickets/{ticket_id}/reply", tags=["Admin Control Center"])
    def admin_reply_support_ticket(
        ticket_id: int,
        data: TicketReplyBody,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        check_admin_perm(current_user, "support")
        t = db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
        if not t:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        t.assigned_admin_id = int(current_user["user_id"])
        if t.status == "OPEN":
            t.status = "IN_PROGRESS"
        db.add(SupportMessage(ticket_id=t.id, sender_role="admin", sender_id=int(current_user["user_id"]), message=_clean(data.message, 2000)))
        db.commit()
        return {"success": True, "message": "Reply dispatched."}

    @router.patch("/admin/support/tickets/{ticket_id}/status", tags=["Admin Control Center"])
    def admin_update_ticket_status(
        ticket_id: int,
        data: AdminTicketStatusRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        check_admin_perm(current_user, "support")
        t = db.query(SupportTicket).filter(SupportTicket.id == ticket_id).first()
        if not t:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        st = data.status.strip().upper()
        if st not in ("OPEN", "IN_PROGRESS", "RESOLVED", "CLOSED", "REOPENED"):
            raise HTTPException(status_code=400, detail="Invalid ticket status.")
        t.status = st
        if st in ("RESOLVED", "CLOSED"):
            t.resolved_at = datetime.utcnow()
        db.commit()
        log_admin_action(db, f"admin:{current_user['user_id']}", f"TICKET_{st}", "SUPPORT_TICKET", str(ticket_id), data.remarks or "")
        return {"success": True, "status": t.status}

    # --- FINANCIAL RECONCILIATION & API ACTIVITY LOGS ---
    @router.get("/admin/finance/reconciliation", tags=["Admin Control Center"])
    def admin_finance_reconciliation(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        check_admin_perm(current_user, "finance")
        paid_agg = db.query(
            func.count(Token.id),
            func.coalesce(func.sum(Token.final_amount), 0),
            func.coalesce(func.sum(Token.platform_fee), 0),
            func.coalesce(func.sum(Token.commission_amount), 0),
            func.coalesce(func.sum(Token.hospital_amount), 0),
            func.coalesce(func.sum(Token.platform_discount), 0),
            func.coalesce(func.sum(Token.hospital_discount), 0),
            func.coalesce(func.sum(Token.bank_discount), 0),
        ).filter(Token.payment_status == "paid").one()
        settled_sum = db.query(func.coalesce(func.sum(HospitalSettlement.amount), 0)).scalar() or 0
        failed_refunds = db.query(func.count(Token.id)).filter(Token.payment_status == "refund_failed").scalar() or 0

        hosp_due = _dec(paid_agg[4])
        settled_dec = _dec(settled_sum)
        return {
            "success": True,
            "reconciliation": {
                "paid_tokens": int(paid_agg[0] or 0),
                "total_collected": float(_dec(paid_agg[1])),
                "platform_fees_collected": float(_dec(paid_agg[2])),
                "commission_earned": float(_dec(paid_agg[3])),
                "hospital_share_accrued": float(hosp_due),
                "hospital_settled_payouts": float(settled_dec),
                "outstanding_hospital_liability": float(max(ZERO, hosp_due - settled_dec)),
                "platform_funded_discounts": float(_dec(paid_agg[5])),
                "hospital_funded_discounts": float(_dec(paid_agg[6])),
                "bank_funded_discounts": float(_dec(paid_agg[7])),
                "failed_refunds_pending": int(failed_refunds),
            },
        }

    @router.get("/admin/activity-logs", tags=["Admin Control Center"])
    def admin_api_activity_logs(
        limit: int = Query(default=60, ge=1, le=200),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        rows = db.query(ApiActivityLog).order_by(ApiActivityLog.id.desc()).limit(limit).all()
        return {
            "success": True,
            "logs": [
                {
                    "id": l.id, "actor_role": l.actor_role, "actor_id": l.actor_id,
                    "method": l.method, "path": l.path, "status_code": l.status_code,
                    "ip_address": l.ip_address, "duration_ms": l.duration_ms,
                    "created_at": l.created_at.isoformat(),
                }
                for l in rows
            ],
        }

    @router.get("/admin/preferences", tags=["Admin Control Center"])
    def admin_get_preferences(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        aid = int(current_user["user_id"])
        p = db.query(AdminSystemPreference).filter(AdminSystemPreference.admin_id == aid).first()
        if not p:
            p = AdminSystemPreference(admin_id=aid)
            db.add(p)
            db.commit()
            db.refresh(p)
        return {
            "success": True,
            "preferences": {
                "preferred_language": p.preferred_language,
                "alert_on_high_value_offer": p.alert_on_high_value_offer,
                "alert_on_failed_refund": p.alert_on_failed_refund,
                "alert_on_suspension": p.alert_on_suspension,
            },
        }

    @router.put("/admin/preferences", tags=["Admin Control Center"])
    def admin_update_preferences(
        data: AdminPrefsUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        aid = int(current_user["user_id"])
        p = db.query(AdminSystemPreference).filter(AdminSystemPreference.admin_id == aid).first()
        if not p:
            p = AdminSystemPreference(admin_id=aid)
            db.add(p)
        if data.preferred_language:
            p.preferred_language = data.preferred_language[:10]
        if data.alert_on_high_value_offer is not None:
            p.alert_on_high_value_offer = bool(data.alert_on_high_value_offer)
        if data.alert_on_failed_refund is not None:
            p.alert_on_failed_refund = bool(data.alert_on_failed_refund)
        if data.alert_on_suspension is not None:
            p.alert_on_suspension = bool(data.alert_on_suspension)
        db.commit()
        return {"success": True, "message": "Admin preferences saved."}

    return router
