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

import base64
import csv
import io
import json
import mimetypes
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, List, Dict, Any, Union

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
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
    HospitalBranchPhoto,
    HospitalOrganization,
    OrganizationDoctorProfile,
    HospitalStaff,
    HospitalSetting,
    HospitalAnnouncement,
    ApiActivityLog,
    AdminSystemPreference,
    HospitalAdvertisement,
)
from migrate_multi_branch import ensure_hospital_org_and_primary_branch
from distributed_state import dist_cache_delete

ZERO = Decimal("0.00")
TWOPLACES = Decimal("0.01")
HOSPITAL_STAFF_ROLE_DEFAULTS = {
    "branch_manager": ["queue", "patients", "support", "doctors", "schedules", "branch_ops", "reports"],
    "hospital_staff": ["queue", "patients", "support"],
    "manager": ["queue", "patients", "support"],
    "receptionist": ["queue", "patients", "support"],
    "doctor_coordinator": ["queue", "patients", "support"],
    "finance_viewer": ["queue", "patients", "support"],
    "support_staff": ["patients", "support", "queue"],
}
HOSPITAL_STAFF_ALLOWED_PERMS = {"queue", "patients", "support"}
BRANCH_MANAGER_ALLOWED_PERMS = {"queue", "patients", "support", "doctors", "schedules", "branch_ops", "reports"}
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


def get_hospital_account_role(current_user: dict) -> str:
    if not current_user or current_user.get("role") != "hospital":
        return current_user.get("role", "") if current_user else ""
    if current_user.get("staff_id") is None:
        return "hospital_owner"
    explicit = str(current_user.get("account_role") or "").strip().lower()
    if explicit in ("hospital_owner", "branch_manager", "hospital_staff"):
        return explicit
    if str(current_user.get("staff_role") or "").strip().lower() == "branch_manager":
        return "branch_manager"
    return "hospital_staff"


def has_hospital_perm(current_user: dict, perm: str) -> bool:
    if current_user.get("role") != "hospital":
        return False
    acc_role = get_hospital_account_role(current_user)
    if acc_role == "hospital_owner":
        return True
    if acc_role == "branch_manager":
        if perm == "finance":
            return bool(current_user.get("can_view_finance"))
        if perm == "staff":
            return bool(current_user.get("can_manage_staff"))
        if perm not in BRANCH_MANAGER_ALLOWED_PERMS:
            return False
        perms = [p for p in (current_user.get("permissions") or []) if p in BRANCH_MANAGER_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["branch_manager"])
        return perm in perms
    # Strict Hospital Staff restriction: staff never gain owner/manager-only permissions
    if perm not in HOSPITAL_STAFF_ALLOWED_PERMS:
        return False
    perms = [p for p in (current_user.get("permissions") or []) if p in HOSPITAL_STAFF_ALLOWED_PERMS]
    return perm in perms


def _resolve_branch_scope_uc(
    db: Session,
    current_user: dict,
    requested_branch_id: Optional[int] = None,
) -> Optional[int]:
    hid = int(current_user["user_id"])
    acc_role = get_hospital_account_role(current_user)
    if acc_role == "hospital_owner":
        if requested_branch_id is None:
            return None
        br = db.query(HospitalBranch).filter(
            HospitalBranch.id == int(requested_branch_id),
            HospitalBranch.is_active == True,
        ).first()
        if not br:
            raise HTTPException(status_code=404, detail="Hospital branch not found.")
        if int(br.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized to access another hospital's branch.")
        return int(br.id)

    assigned_bid = current_user.get("branch_id")
    if assigned_bid is None:
        prim = db.query(HospitalBranch).filter(
            HospitalBranch.hospital_id == hid,
            HospitalBranch.is_active == True,
        ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).first()
        if prim:
            assigned_bid = prim.id
    if requested_branch_id is not None and assigned_bid is not None and int(requested_branch_id) != int(assigned_bid):
        raise HTTPException(status_code=403, detail="You cannot access another branch's data.")
    return int(assigned_bid) if assigned_bid is not None else None


def _parse_json_list(val: Any) -> list:
    if not val:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    try:
        arr = json.loads(val)
        return [str(x).strip() for x in arr if str(x).strip()] if isinstance(arr, list) else []
    except Exception:
        return [x.strip() for x in str(val).split(",") if x.strip()]


def _uc_branch_to_dict(b: HospitalBranch, photos: Optional[list] = None) -> dict:
    photo_list = []
    cover_url = getattr(b, "cover_image_url", None)
    if photos is not None:
        gallery_photos = [p for p in photos if (getattr(p, "photo_type", "gallery") or "gallery") != "logo"]
        gallery_photos.sort(key=lambda p: (0 if getattr(p, "is_cover", False) else 1, int(getattr(p, "sort_order", 0) or 0), int(p.id)))
        for p in gallery_photos:
            photo_list.append({
                "id": p.id,
                "branch_id": p.branch_id,
                "photo_type": p.photo_type or "gallery",
                "is_logo": (getattr(p, "photo_type", "gallery") or "gallery") == "logo",
                "image_url": p.image_url,
                "photo_url": p.image_url,
                "caption": p.caption,
                "is_cover": bool(p.is_cover),
                "sort_order": int(p.sort_order or 0),
                "created_at": p.created_at.isoformat() if getattr(p, "created_at", None) else None,
            })
        if gallery_photos:
            cover_obj = next((p for p in gallery_photos if getattr(p, "is_cover", False)), gallery_photos[0])
            cover_url = cover_obj.image_url

    return {
        "id": b.id,
        "hospital_id": b.hospital_id,
        "organization_id": getattr(b, "organization_id", None),
        "branch_code": getattr(b, "branch_code", None) or f"BR-{b.hospital_id}-{b.id:02d}",
        "branch_name": b.branch_name,
        "description": getattr(b, "description", None),
        "city": b.city,
        "address": b.address,
        "phone": b.phone,
        "email": b.email,
        "logo_url": getattr(b, "logo_url", None),
        "cover_image_url": cover_url,
        "image_url": cover_url,
        "photos": photo_list,
        "opening_time": b.opening_time or "09:00",
        "closing_time": b.closing_time or "21:00",
        "break_start_time": getattr(b, "break_start_time", None) or "13:00",
        "break_end_time": getattr(b, "break_end_time", None) or "14:00",
        "available_days": getattr(b, "available_days", None) or "Mon-Sat",
        "daily_token_limit": getattr(b, "daily_token_limit", None) or 100,
        "token_fee": getattr(b, "token_fee", None),
        "ambulance_phone": getattr(b, "ambulance_phone", None),
        "latitude": b.latitude,
        "longitude": b.longitude,
        "opd_rooms": _parse_json_list(getattr(b, "opd_rooms_json", None)),
        "facilities": _parse_json_list(getattr(b, "facilities_json", None)),
        "departments": _parse_json_list(getattr(b, "departments_json", None)),
        "specialties": _parse_json_list(getattr(b, "specialties_json", None)),
        "is_primary": bool(b.is_primary),
        "is_active": bool(getattr(b, "is_active", True)),
    }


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
    admin_role = (current_user.get("admin_role") or "superadmin").strip().lower()
    perms = current_user.get("permissions")
    if not perms:
        perms = ADMIN_ROLE_DEFAULTS.get(admin_role, [])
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
    email: str  # accepts email or username
    password: str


class HospitalBranchRequest(BaseModel):
    branch_name: str = Field(..., min_length=2, max_length=200)
    description: Optional[str] = None
    city: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    opening_time: Optional[str] = "09:00"
    closing_time: Optional[str] = "21:00"
    break_start_time: Optional[str] = "13:00"
    break_end_time: Optional[str] = "14:00"
    available_days: Optional[str] = "Mon-Sat"
    daily_token_limit: Optional[int] = 100
    token_fee: Optional[Union[int, float]] = None
    ambulance_phone: Optional[str] = None
    latitude: Optional[Union[str, float, int]] = None
    longitude: Optional[Union[str, float, int]] = None
    opd_rooms: Optional[List[str]] = None
    facilities: Optional[List[str]] = None
    departments: Optional[List[str]] = None
    specialties: Optional[List[str]] = None
    is_primary: bool = False


class HospitalBranchUpdateRequest(BaseModel):
    branch_name: Optional[str] = None
    description: Optional[str] = None
    city: Optional[str] = None
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    opening_time: Optional[str] = None
    closing_time: Optional[str] = None
    break_start_time: Optional[str] = None
    break_end_time: Optional[str] = None
    available_days: Optional[str] = None
    daily_token_limit: Optional[int] = None
    token_fee: Optional[Union[int, float]] = None
    ambulance_phone: Optional[str] = None
    latitude: Optional[Union[str, float, int]] = None
    longitude: Optional[Union[str, float, int]] = None
    opd_rooms: Optional[List[str]] = None
    facilities: Optional[List[str]] = None
    departments: Optional[List[str]] = None
    specialties: Optional[List[str]] = None
    is_primary: Optional[bool] = None
    is_active: Optional[bool] = None


class BranchPhotoPatchRequest(BaseModel):
    is_cover: Optional[bool] = None
    caption: Optional[str] = None
    sort_order: Optional[int] = None


class HospitalStaffCreateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=150)
    email: str = Field(..., min_length=5, max_length=200)
    username: Optional[str] = Field(None, min_length=3, max_length=80)
    phone: Optional[str] = None
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: Optional[str] = Field(None, min_length=8, max_length=128)
    role: str = "hospital_staff"
    permissions: Optional[List[str]] = None
    branch_id: Optional[int] = None
    can_manage_staff: Optional[bool] = False
    can_view_branch_reports: Optional[bool] = True
    can_view_finance: Optional[bool] = False


class HospitalStaffUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    username: Optional[str] = None
    phone: Optional[str] = None
    role: Optional[str] = None
    permissions: Optional[List[str]] = None
    branch_id: Optional[int] = None
    can_manage_staff: Optional[bool] = None
    can_view_branch_reports: Optional[bool] = None
    can_view_finance: Optional[bool] = None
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
    store_object=None,
    delete_object=None,
    invalidate_hospital_cache=None,
    invalidate_doctor_cache=None,
    HOSPITAL_PHOTO_DIR: Optional[str] = None,
    BUCKET_HOSPITAL_MEDIA: str = "hospital-media",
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
        identifier = data.email.strip().lower()
        staff = (
            db.query(HospitalStaff)
            .filter(
                or_(
                    func.lower(HospitalStaff.email) == identifier,
                    func.lower(func.coalesce(HospitalStaff.username, "")) == identifier,
                )
            )
            .first()
        )
        if not staff or not verify_password(data.password, staff.password_hash or ""):
            raise HTTPException(status_code=401, detail="Invalid email/username or password.")
        if not staff.is_active:
            raise HTTPException(status_code=403, detail="Staff account is deactivated. Contact hospital administrator.")

        hosp = db.query(Hospital).filter(Hospital.id == staff.hospital_id).first()
        if not hosp or getattr(hosp, "is_deleted", False) or getattr(hosp, "account_status", "ACTIVE") in ("SUSPENDED", "DEACTIVATED"):
            raise HTTPException(status_code=403, detail="Parent hospital account is inactive or suspended.")

        org, primary_branch = ensure_hospital_org_and_primary_branch(db, hosp)
        assigned_branch = None
        if staff.branch_id is not None:
            assigned_branch = db.query(HospitalBranch).filter(
                HospitalBranch.id == staff.branch_id,
                HospitalBranch.hospital_id == hosp.id,
            ).first()
            if not assigned_branch or not getattr(assigned_branch, "is_active", True):
                raise HTTPException(status_code=403, detail="Assigned hospital branch is inactive or unavailable.")
        else:
            assigned_branch = primary_branch
            staff.branch_id = primary_branch.id

        if getattr(staff, "organization_id", None) is None:
            staff.organization_id = org.id
        if getattr(staff, "user_id", None) is None:
            staff.user_id = staff.id

        acc_role = "branch_manager" if str(staff.role or "").strip().lower() == "branch_manager" else "hospital_staff"
        raw_perms = json.loads(staff.permissions_json or "[]")
        if acc_role == "branch_manager":
            perms = [p for p in raw_perms if p in BRANCH_MANAGER_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["branch_manager"])
        else:
            perms = [p for p in raw_perms if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])

        can_fin = bool(getattr(staff, "can_view_finance", False)) and acc_role == "branch_manager"
        can_mgr_staff = bool(getattr(staff, "can_manage_staff", False)) and acc_role == "branch_manager"
        extra = {
            "staff_id": staff.id,
            "staff_role": staff.role or acc_role,
            "staff_name": staff.full_name,
            "permissions": perms,
            "account_role": acc_role,
            "organization_id": org.id,
            "branch_id": assigned_branch.id if assigned_branch else None,
            "can_manage_staff": can_mgr_staff,
            "can_view_finance": can_fin,
        }
        access_token, refresh_token, _ = create_user_session(
            db=db, user_id=hosp.id, role="hospital", request=request, extra_claims=extra
        )
        staff.last_login_at = datetime.utcnow()
        db.commit()

        br_dict = _uc_branch_to_dict(assigned_branch) if assigned_branch else None
        return {
            "success": True,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "account_role": acc_role,
            "user_id": getattr(staff, "user_id", None) or staff.id,
            "organization_id": org.id,
            "branch_id": assigned_branch.id if assigned_branch else None,
            "branch": br_dict,
            "branches": [br_dict] if br_dict else [],
            "staff": {
                "id": staff.id,
                "user_id": getattr(staff, "user_id", None) or staff.id,
                "full_name": staff.full_name,
                "username": getattr(staff, "username", None),
                "email": staff.email,
                "role": staff.role or acc_role,
                "account_role": acc_role,
                "permissions": perms,
                "organization_id": org.id,
                "branch_id": assigned_branch.id if assigned_branch else None,
                "branch_name": assigned_branch.branch_name if assigned_branch else None,
                "can_manage_staff": can_mgr_staff,
                "can_view_branch_reports": bool(getattr(staff, "can_view_branch_reports", True)) and acc_role == "branch_manager",
                "can_view_finance": can_fin,
            },
            "hospital": hospital_to_dict(hosp, include_finance=can_fin),
        }

    @router.get("/hospital/center/summary", tags=["Hospital Management Center"])
    def hospital_center_summary(
        branch_id: Optional[int] = Query(default=None),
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
        org, primary_branch = ensure_hospital_org_and_primary_branch(db, hosp)
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
        settings = get_or_create_hospital_settings(db, hid)

        branches_q = db.query(HospitalBranch).filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True)
        staff_q = db.query(HospitalStaff).filter(HospitalStaff.hospital_id == hid, HospitalStaff.is_active == True)
        docs_q = db.query(Doctor).filter(Doctor.hospital_id == hid)
        tokens_q = db.query(Token).filter(Token.hospital_id == hid)
        if scoped_bid is not None:
            branches_q = branches_q.filter(HospitalBranch.id == scoped_bid)
            staff_q = staff_q.filter(HospitalStaff.branch_id == scoped_bid)
            docs_q = docs_q.filter(Doctor.branch_id == scoped_bid)
            tokens_q = tokens_q.filter(Token.branch_id == scoped_bid)

        branches_cnt = branches_q.count()
        staff_cnt = staff_q.count()
        doctors_cnt = docs_q.count()
        tokens_cnt = tokens_q.count()
        open_tickets = db.query(func.count(SupportTicket.id)).filter(
            SupportTicket.requester_role == "hospital",
            SupportTicket.hospital_id == hid,
            SupportTicket.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"]),
        ).scalar() or 0

        acc_role = get_hospital_account_role(current_user)
        can_finance = has_hospital_perm(current_user, "finance")
        is_staff = bool(current_user.get("staff_id"))
        if acc_role == "branch_manager":
            actor_perms = [p for p in (current_user.get("permissions") or []) if p in BRANCH_MANAGER_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["branch_manager"])
        elif is_staff:
            actor_perms = [p for p in (current_user.get("permissions") or []) if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])
        else:
            actor_perms = ["*"]

        active_br = db.query(HospitalBranch).filter(HospitalBranch.id == (scoped_bid or primary_branch.id)).first()
        return {
            "success": True,
            "account_role": acc_role,
            "organization_id": org.id,
            "branch_id": scoped_bid,
            "active_branch": _uc_branch_to_dict(active_br) if active_br else None,
            "hospital": hospital_to_dict(hosp, include_finance=can_finance),
            "actor": {
                "is_staff": is_staff,
                "account_role": acc_role,
                "user_id": current_user.get("actor_user_id") or hid,
                "organization_id": org.id,
                "branch_id": scoped_bid,
                "staff_id": current_user.get("staff_id"),
                "staff_role": current_user.get("staff_role") or "owner",
                "can_manage_staff": bool(current_user.get("can_manage_staff", not is_staff)),
                "can_view_branch_reports": bool(current_user.get("can_view_branch_reports", not is_staff)),
                "can_view_finance": can_finance,
                "permissions": actor_perms,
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
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        """
        Single-round-trip Expanded Profile Dashboard payload strictly scoped to authenticated hospital_id
        and active branch scope (`branch_id` enforced on backend for branch_manager & hospital_staff).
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
        org, primary_branch = ensure_hospital_org_and_primary_branch(db, hosp)
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)

        ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
        ist_today = ist_now.date()
        utc_now = datetime.utcnow()
        month_ago = utc_now - timedelta(days=30)

        settings = get_or_create_hospital_settings(db, hid)
        can_finance = has_hospital_perm(current_user, "finance")

        opd_rooms_cfg = json.loads(settings.opd_rooms_json or "[]")
        facilities_cfg = json.loads(settings.facilities_json or "[]")

        docs_q = db.query(Doctor).filter(Doctor.hospital_id == hid)
        if scoped_bid is not None:
            docs_q = docs_q.filter(Doctor.branch_id == scoped_bid)
        doctors = docs_q.order_by(Doctor.id.asc()).all()
        depts = sorted({(d.department or "").strip() for d in doctors if (d.department or "").strip()})
        doc_rooms = {(d.room_number or "").strip() for d in doctors if (d.room_number or "").strip()}
        total_opd_rooms = max(len(opd_rooms_cfg), len(doc_rooms))
        doctors_on_duty = [d for d in doctors if bool(d.is_available)]

        branches_q = (
            db.query(HospitalBranch)
            .filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True)
        )
        if get_hospital_account_role(current_user) != "hospital_owner" and scoped_bid is not None:
            branches_q = branches_q.filter(HospitalBranch.id == scoped_bid)
        branches = branches_q.order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()

        staff_q = db.query(HospitalStaff).filter(HospitalStaff.hospital_id == hid)
        if scoped_bid is not None:
            staff_q = staff_q.filter(HospitalStaff.branch_id == scoped_bid)
        staff_rows = staff_q.order_by(HospitalStaff.id.asc()).all()

        # Hospital tokens scoped strictly to hospital_id == hid (+ branch_id when scoped)
        tokens_q = db.query(Token).filter(Token.hospital_id == hid)
        if scoped_bid is not None:
            tokens_q = tokens_q.filter(Token.branch_id == scoped_bid)
        hosp_tokens = tokens_q.order_by(Token.appointment_date.desc(), Token.id.desc()).limit(400).all()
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

        # Inquiries & announcements strictly scoped by branch_id when selected or locked
        inq_q = db.query(HospitalDirectMessage).filter(
            HospitalDirectMessage.hospital_id == hid,
            HospitalDirectMessage.sender_role == "patient",
        )
        if scoped_bid is not None:
            inq_q = inq_q.filter(HospitalDirectMessage.branch_id == scoped_bid)
        inquiries = inq_q.order_by(HospitalDirectMessage.id.desc()).limit(25).all()
        pending_inquiries_cnt = sum(1 for m in inquiries if not bool(m.is_read))

        ann_q = db.query(HospitalAnnouncement).filter(HospitalAnnouncement.hospital_id == hid)
        if scoped_bid is not None:
            ann_q = ann_q.filter(or_(HospitalAnnouncement.branch_id == scoped_bid, HospitalAnnouncement.branch_id.is_(None)))
        announcements = ann_q.order_by(HospitalAnnouncement.id.desc()).limit(15).all()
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
            paid_q = db.query(
                func.coalesce(func.sum(func.coalesce(Token.original_consultation_fee, Token.token_fee)), 0),
                func.coalesce(func.sum(Token.commission_amount), 0),
                func.coalesce(func.sum(Token.hospital_discount), 0),
                func.coalesce(func.sum(Token.platform_discount), 0),
                func.coalesce(func.sum(Token.hospital_amount), 0),
            ).filter(Token.hospital_id == hid, Token.payment_status == "paid")
            if scoped_bid is not None:
                paid_q = paid_q.filter(Token.branch_id == scoped_bid)
            paid_agg = paid_q.one()

            ref_q = db.query(
                func.count(Token.id),
                func.coalesce(func.sum(func.coalesce(Token.final_amount, Token.total_amount)), 0),
            ).filter(Token.hospital_id == hid, Token.payment_status.in_(["refunded", "refund_pending", "refund_failed"]))
            if scoped_bid is not None:
                ref_q = ref_q.filter(Token.branch_id == scoped_bid)
            refund_agg = ref_q.one()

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

        # Growth metrics strictly scoped to hid (+ scoped_bid)
        off_q = db.query(Offer).filter(
            Offer.is_active == True,
            Offer.approval_status == "APPROVED",
            Offer.status == "active",
            or_(Offer.target_hospital_id == hid, Offer.target_hospital_id == None),
        )
        if scoped_bid is not None:
            off_q = off_q.filter(or_(Offer.target_branch_id == scoped_bid, Offer.target_branch_id.is_(None)))
        active_offers = off_q.order_by(Offer.id.desc()).all()
        hosp_specific_offers = [o for o in active_offers if o.target_hospital_id == hid]
        ads_q = db.query(HospitalAdvertisement).filter(HospitalAdvertisement.hospital_id == hid, HospitalAdvertisement.is_active == True)
        if scoped_bid is not None:
            ads_q = ads_q.filter(or_(HospitalAdvertisement.branch_id == scoped_bid, HospitalAdvertisement.branch_id.is_(None)))
        active_ads = ads_q.order_by(HospitalAdvertisement.id.desc()).all()

        red_q = db.query(
            func.count(OfferRedemption.id),
            func.coalesce(func.sum(OfferRedemption.total_discount), 0),
            func.coalesce(func.sum(OfferRedemption.final_payable_amount), 0),
        ).filter(OfferRedemption.hospital_id == hid, OfferRedemption.status == "CONFIRMED")
        if scoped_bid is not None:
            red_q = red_q.filter(OfferRedemption.branch_id == scoped_bid)
        red_agg = red_q.one()

        pt_q = db.query(Token.patient_id, func.count(Token.id), func.min(Token.created_at)).filter(
            Token.hospital_id == hid, Token.patient_id != None
        )
        if scoped_bid is not None:
            pt_q = pt_q.filter(Token.branch_id == scoped_bid)
        patient_token_counts = pt_q.group_by(Token.patient_id).all()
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

        acc_role = get_hospital_account_role(current_user)
        can_finance = has_hospital_perm(current_user, "finance")
        is_staff = bool(current_user.get("staff_id"))
        if acc_role == "branch_manager":
            actor_perms = [p for p in (current_user.get("permissions") or []) if p in BRANCH_MANAGER_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["branch_manager"])
        elif is_staff:
            actor_perms = [p for p in (current_user.get("permissions") or []) if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])
        else:
            actor_perms = ["*"]
        return {
            "success": True,
            "account_role": acc_role,
            "organization_id": org.id,
            "branch_id": scoped_bid,
            "hospital": hospital_to_dict(hosp, include_finance=can_finance),
            "actor": {
                "is_staff": is_staff,
                "account_role": acc_role,
                "user_id": current_user.get("actor_user_id") or hid,
                "organization_id": org.id,
                "branch_id": scoped_bid,
                "staff_id": current_user.get("staff_id"),
                "staff_role": current_user.get("staff_role") or "owner",
                "can_manage_staff": bool(current_user.get("can_manage_staff", not is_staff)),
                "can_view_branch_reports": bool(current_user.get("can_view_branch_reports", not is_staff)),
                "can_view_finance": can_finance,
                "permissions": actor_perms,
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
                    _uc_branch_to_dict(b)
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
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        hosp = db.query(Hospital).filter(Hospital.id == hid).first()
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")
        org, _ = ensure_hospital_org_and_primary_branch(db, hosp)
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
        acc_role = get_hospital_account_role(current_user)

        q = db.query(HospitalBranch).filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True)
        if acc_role != "hospital_owner" and scoped_bid is not None:
            q = q.filter(HospitalBranch.id == scoped_bid)
        rows = q.order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()

        doc_counts = dict(
            db.query(Doctor.branch_id, func.count(Doctor.id))
            .filter(Doctor.hospital_id == hid, Doctor.branch_id != None)
            .group_by(Doctor.branch_id)
            .all()
        )
        staff_counts = dict(
            db.query(HospitalStaff.branch_id, func.count(HospitalStaff.id))
            .filter(HospitalStaff.hospital_id == hid, HospitalStaff.is_active == True, HospitalStaff.branch_id != None)
            .group_by(HospitalStaff.branch_id)
            .all()
        )
        mgr_names = {}
        for m in db.query(HospitalStaff).filter(
            HospitalStaff.hospital_id == hid,
            HospitalStaff.role == "branch_manager",
            HospitalStaff.is_active == True,
        ).all():
            if m.branch_id:
                mgr_names.setdefault(m.branch_id, []).append({"id": m.id, "full_name": m.full_name, "email": m.email})

        result_branches = []
        branch_ids_list = [b.id for b in rows]
        photos_by_branch = {}
        if branch_ids_list:
            for ph in (
                db.query(HospitalBranchPhoto)
                .options(defer(HospitalBranchPhoto.photo_base64))
                .filter(HospitalBranchPhoto.branch_id.in_(branch_ids_list))
                .all()
            ):
                photos_by_branch.setdefault(ph.branch_id, []).append(ph)
        for b in rows:
            bd = _uc_branch_to_dict(b, photos=photos_by_branch.get(b.id, []))
            bd["doctors_count"] = int(doc_counts.get(b.id, 0))
            bd["staff_count"] = int(staff_counts.get(b.id, 0))
            bd["managers"] = mgr_names.get(b.id, [])
            result_branches.append(bd)

        return {
            "success": True,
            "organization_id": org.id,
            "branches": result_branches,
        }

    @router.post("/hospital/branches", tags=["Hospital Management Center"])
    def create_hospital_branch(
        data: HospitalBranchRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can add or remove hospital branches.")
        hid = int(current_user["user_id"])
        hosp = db.query(Hospital).filter(Hospital.id == hid).first()
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")
        org, _ = ensure_hospital_org_and_primary_branch(db, hosp)
        if data.is_primary:
            db.query(HospitalBranch).filter(HospitalBranch.hospital_id == hid).update({"is_primary": False})
        existing_cnt = db.query(func.count(HospitalBranch.id)).filter(HospitalBranch.hospital_id == hid).scalar() or 0
        b = HospitalBranch(
            hospital_id=hid,
            organization_id=org.id,
            branch_code=f"BR-{hid}-{int(existing_cnt) + 1:02d}",
            branch_name=_clean(data.branch_name, 200),
            description=_clean(getattr(data, "description", None), 2000) or None,
            city=_clean(data.city, 120) or None,
            address=_clean(data.address, 500) or None,
            phone=_clean(data.phone, 40) or None,
            email=_clean(data.email, 200) or None,
            opening_time=data.opening_time or "09:00",
            closing_time=data.closing_time or "21:00",
            break_start_time=getattr(data, "break_start_time", None) or "13:00",
            break_end_time=getattr(data, "break_end_time", None) or "14:00",
            available_days=_clean(getattr(data, "available_days", None), 120) or "Mon-Sat",
            daily_token_limit=getattr(data, "daily_token_limit", None) or 100,
            token_fee=max(0, int(round(float(data.token_fee)))) if getattr(data, "token_fee", None) is not None else None,
            ambulance_phone=_clean(getattr(data, "ambulance_phone", None), 40) or None,
            latitude=_clean(str(data.latitude), 60) or None if data.latitude is not None else None,
            longitude=_clean(str(data.longitude), 60) or None if data.longitude is not None else None,
            opd_rooms_json=json.dumps([_clean(x, 120) for x in (data.opd_rooms or []) if _clean(x, 120)]),
            facilities_json=json.dumps([_clean(x, 120) for x in (data.facilities or []) if _clean(x, 120)]),
            departments_json=json.dumps([_clean(x, 120) for x in (getattr(data, "departments", None) or []) if _clean(x, 120)]),
            specialties_json=json.dumps([_clean(x, 120) for x in (getattr(data, "specialties", None) or []) if _clean(x, 120)]),
            is_primary=bool(data.is_primary),
        )
        db.add(b)
        db.commit()
        db.refresh(b)
        if invalidate_hospital_cache:
            invalidate_hospital_cache(hid, db=db)
        dist_cache_delete("admin_hospitals:all", db=db)
        return {"success": True, "branch": _uc_branch_to_dict(b, photos=[])}

    @router.put("/hospital/branches/{branch_id}", tags=["Hospital Management Center"])
    def update_hospital_branch(
        branch_id: int,
        data: HospitalBranchUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role = get_hospital_account_role(current_user)
        if acc_role not in ("hospital_owner", "branch_manager"):
            raise HTTPException(status_code=403, detail="Staff accounts cannot edit branch profiles.")
        hid = int(current_user["user_id"])
        b = db.query(HospitalBranch).filter(HospitalBranch.id == branch_id, HospitalBranch.is_active == True).first()
        if not b:
            raise HTTPException(status_code=404, detail="Branch not found.")
        if int(b.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized to edit another hospital's branch.")
        if acc_role == "branch_manager":
            own_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
            if int(b.id) != int(own_bid):
                raise HTTPException(status_code=403, detail="Branch managers can only edit their assigned branch.")
        if data.branch_name is not None and _clean(data.branch_name, 200):
            b.branch_name = _clean(data.branch_name, 200)
        if getattr(data, "description", None) is not None:
            b.description = _clean(data.description, 2000) or None
        if data.city is not None:
            b.city = _clean(data.city, 120) or None
        if data.address is not None:
            b.address = _clean(data.address, 500) or None
        if data.phone is not None:
            b.phone = _clean(data.phone, 40) or None
        if data.email is not None:
            b.email = _clean(data.email, 200) or None
        if data.opening_time is not None:
            b.opening_time = data.opening_time
        if data.closing_time is not None:
            b.closing_time = data.closing_time
        if data.break_start_time is not None:
            b.break_start_time = data.break_start_time
        if data.break_end_time is not None:
            b.break_end_time = data.break_end_time
        if getattr(data, "available_days", None) is not None:
            b.available_days = _clean(data.available_days, 120) or None
        if data.daily_token_limit is not None:
            b.daily_token_limit = max(1, int(data.daily_token_limit))
        if getattr(data, "token_fee", None) is not None:
            b.token_fee = max(0, int(round(float(data.token_fee))))
        if data.ambulance_phone is not None:
            b.ambulance_phone = _clean(data.ambulance_phone, 40) or None
        if data.latitude is not None:
            b.latitude = _clean(str(data.latitude), 60) or None
        if data.longitude is not None:
            b.longitude = _clean(str(data.longitude), 60) or None
        if getattr(data, "is_active", None) is not None and acc_role == "hospital_owner":
            if not b.is_primary:
                b.is_active = bool(data.is_active)
        if data.opd_rooms is not None:
            b.opd_rooms_json = json.dumps([_clean(x, 120) for x in data.opd_rooms if _clean(x, 120)])
        if data.facilities is not None:
            b.facilities_json = json.dumps([_clean(x, 120) for x in data.facilities if _clean(x, 120)])
        if getattr(data, "departments", None) is not None:
            b.departments_json = json.dumps([_clean(x, 120) for x in data.departments if _clean(x, 120)])
        if getattr(data, "specialties", None) is not None:
            b.specialties_json = json.dumps([_clean(x, 120) for x in data.specialties if _clean(x, 120)])
        if data.is_primary and acc_role == "hospital_owner":
            db.query(HospitalBranch).filter(HospitalBranch.hospital_id == hid).update({"is_primary": False})
            b.is_primary = True
        db.commit()
        db.refresh(b)
        if invalidate_hospital_cache:
            invalidate_hospital_cache(hid, db=db)
        if invalidate_doctor_cache:
            invalidate_doctor_cache(db=db)
        dist_cache_delete("admin_hospitals:all", db=db)
        photos = db.query(HospitalBranchPhoto).options(defer(HospitalBranchPhoto.photo_base64)).filter(HospitalBranchPhoto.branch_id == b.id).all()
        return {"success": True, "branch": _uc_branch_to_dict(b, photos=photos)}

    # --- INDEPENDENT BRANCH PHOTO & LOGO MANAGEMENT (STRICT branch_id ISOLATION) ---
    def _authorize_branch_media_actor(db: Session, current_user: dict, branch_id: int) -> HospitalBranch:
        acc_role = get_hospital_account_role(current_user)
        if acc_role not in ("hospital_owner", "branch_manager"):
            raise HTTPException(status_code=403, detail="Staff accounts cannot manage branch photographs.")
        hid = int(current_user["user_id"])
        br = db.query(HospitalBranch).filter(HospitalBranch.id == branch_id, HospitalBranch.is_active == True).first()
        if not br:
            raise HTTPException(status_code=404, detail="Hospital branch not found.")
        if int(br.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized to access another hospital's branch photos.")
        if acc_role == "branch_manager":
            own_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
            if int(br.id) != int(own_bid):
                raise HTTPException(status_code=403, detail="Branch Managers can only manage photos for their assigned branch.")
        return br

    @router.get("/hospital/branches/{branch_id}/photos", tags=["Hospital Management Center"])
    def list_branch_photos(
        branch_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        br = db.query(HospitalBranch).filter(HospitalBranch.id == branch_id, HospitalBranch.is_active == True).first()
        if not br or int(br.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized or branch not found.")
        _resolve_branch_scope_uc(db, current_user, branch_id)
        rows = (
            db.query(HospitalBranchPhoto)
            .options(defer(HospitalBranchPhoto.photo_base64))
            .filter(HospitalBranchPhoto.branch_id == br.id)
            .order_by(HospitalBranchPhoto.is_cover.desc(), HospitalBranchPhoto.sort_order.asc(), HospitalBranchPhoto.id.asc())
            .all()
        )
        return {
            "success": True,
            "branch_id": br.id,
            "branch_name": br.branch_name,
            "logo_url": getattr(br, "logo_url", None),
            "cover_image_url": getattr(br, "cover_image_url", None),
            "photos": [
                {
                    "id": p.id,
                    "branch_id": p.branch_id,
                    "photo_type": p.photo_type,
                    "is_logo": (getattr(p, "photo_type", "gallery") or "gallery") == "logo",
                    "image_url": p.image_url,
                    "photo_url": p.image_url,
                    "caption": p.caption,
                    "is_cover": bool(p.is_cover),
                    "sort_order": int(p.sort_order or 0),
                    "created_at": p.created_at.isoformat() if p.created_at else None,
                }
                for p in rows
            ],
        }

    @router.post("/hospital/branches/{branch_id}/photos", tags=["Hospital Management Center"])
    async def upload_branch_photo(
        branch_id: int,
        photo: UploadFile = File(...),
        photo_type: str = Form("gallery"),
        caption: Optional[str] = Form(None),
        is_cover: bool = Form(False),
        is_logo: bool = Form(False),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        br = _authorize_branch_media_actor(db, current_user, branch_id)
        ptype = "logo" if is_logo else (photo_type or "gallery").strip().lower()
        if ptype not in ("gallery", "cover", "logo"):
            ptype = "gallery"

        allowed_mimes = {
            "image/jpeg": ".jpg",
            "image/jpg": ".jpg",
            "image/pjpeg": ".jpg",
            "image/png": ".png",
            "image/webp": ".webp",
        }
        raw_ct = (photo.content_type or "").split(";")[0].strip().lower()
        name_ext = os.path.splitext(photo.filename or "")[1].lower()
        if raw_ct in {"", "application/octet-stream", "binary/octet-stream"}:
            raw_ct = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(name_ext, "")
        if raw_ct not in allowed_mimes:
            raise HTTPException(status_code=400, detail="Please upload a valid JPG, PNG, or WEBP image.")

        content = await photo.read(5 * 1024 * 1024 + 1)
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
        if len(content) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Branch photo must be 5 MB or smaller.")

        ext = allowed_mimes[raw_ct]
        filename = f"branch_{br.id}_{ptype}_{uuid.uuid4().hex}{ext}"
        obj_key = f"branch_photos/{filename}"
        if store_object:
            store_object(BUCKET_HOSPITAL_MEDIA, obj_key, content, raw_ct, db=db)
        if HOSPITAL_PHOTO_DIR:
            try:
                os.makedirs(HOSPITAL_PHOTO_DIR, exist_ok=True)
                with open(os.path.join(HOSPITAL_PHOTO_DIR, filename), "wb") as out_f:
                    out_f.write(content)
            except Exception:
                pass

        b64_str = base64.b64encode(content).decode("utf-8")
        served_url = f"/branch-photos/{filename}"

        if ptype == "logo":
            br.logo_url = served_url
            br.logo_base64 = b64_str
            # Keep at most one active logo photo record per branch
            db.query(HospitalBranchPhoto).filter(
                HospitalBranchPhoto.branch_id == br.id,
                HospitalBranchPhoto.photo_type == "logo",
            ).delete(synchronize_session=False)
            ph = HospitalBranchPhoto(
                organization_id=br.organization_id,
                hospital_id=br.hospital_id,
                branch_id=br.id,
                photo_type="logo",
                image_url=served_url,
                storage_object_key=obj_key,
                content_type=raw_ct,
                photo_base64=b64_str,
                caption=_clean(caption, 200) or "Branch Logo",
                is_cover=False,
                sort_order=-1,
                uploaded_by_user_id=current_user.get("actor_user_id") or current_user.get("user_id"),
            )
            db.add(ph)
        else:
            existing_gallery_cnt = db.query(func.count(HospitalBranchPhoto.id)).filter(
                HospitalBranchPhoto.branch_id == br.id,
                HospitalBranchPhoto.photo_type != "logo",
            ).scalar() or 0
            make_cover = bool(is_cover) or (ptype == "cover") or (int(existing_gallery_cnt) == 0)
            if make_cover:
                db.query(HospitalBranchPhoto).filter(
                    HospitalBranchPhoto.branch_id == br.id,
                    HospitalBranchPhoto.photo_type != "logo",
                ).update({"is_cover": False}, synchronize_session=False)
                br.cover_image_url = served_url
            ph = HospitalBranchPhoto(
                organization_id=br.organization_id,
                hospital_id=br.hospital_id,
                branch_id=br.id,
                photo_type="cover" if make_cover else "gallery",
                image_url=served_url,
                storage_object_key=obj_key,
                content_type=raw_ct,
                photo_base64=b64_str,
                caption=_clean(caption, 200) or None,
                is_cover=make_cover,
                sort_order=int(existing_gallery_cnt),
                uploaded_by_user_id=current_user.get("actor_user_id") or current_user.get("user_id"),
            )
            db.add(ph)

        db.commit()
        db.refresh(ph)
        if invalidate_hospital_cache:
            invalidate_hospital_cache(br.hospital_id, db=db)
        return {
            "success": True,
            "photo": {
                "id": ph.id,
                "branch_id": ph.branch_id,
                "photo_type": ph.photo_type,
                "is_logo": (ph.photo_type == "logo"),
                "image_url": ph.image_url,
                "photo_url": ph.image_url,
                "caption": ph.caption,
                "is_cover": bool(ph.is_cover),
                "sort_order": int(ph.sort_order or 0),
            },
            "logo_url": br.logo_url,
            "cover_image_url": br.cover_image_url,
        }

    @router.patch("/hospital/branches/{branch_id}/photos/{photo_id}", tags=["Hospital Management Center"])
    def update_branch_photo(
        branch_id: int,
        photo_id: int,
        data: BranchPhotoPatchRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        br = _authorize_branch_media_actor(db, current_user, branch_id)
        ph = db.query(HospitalBranchPhoto).filter(
            HospitalBranchPhoto.id == photo_id,
            HospitalBranchPhoto.branch_id == br.id,
        ).first()
        if not ph:
            raise HTTPException(status_code=404, detail="Branch photo not found.")
        if data.caption is not None:
            ph.caption = _clean(data.caption, 200) or None
        if data.sort_order is not None:
            ph.sort_order = max(0, int(data.sort_order))
        if data.is_cover is True and ph.photo_type != "logo":
            db.query(HospitalBranchPhoto).filter(
                HospitalBranchPhoto.branch_id == br.id,
                HospitalBranchPhoto.photo_type != "logo",
            ).update({"is_cover": False}, synchronize_session=False)
            ph.is_cover = True
            ph.photo_type = "cover"
            br.cover_image_url = ph.image_url
        db.commit()
        if invalidate_hospital_cache:
            invalidate_hospital_cache(br.hospital_id, db=db)
        return {"success": True, "cover_image_url": br.cover_image_url}

    @router.delete("/hospital/branches/{branch_id}/photos/{photo_id}", tags=["Hospital Management Center"])
    def delete_branch_photo(
        branch_id: int,
        photo_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        br = _authorize_branch_media_actor(db, current_user, branch_id)
        ph = db.query(HospitalBranchPhoto).filter(
            HospitalBranchPhoto.id == photo_id,
            HospitalBranchPhoto.branch_id == br.id,
        ).first()
        if not ph:
            raise HTTPException(status_code=404, detail="Branch photo not found.")

        was_logo = ph.photo_type == "logo"
        was_cover = bool(ph.is_cover)
        obj_key = ph.storage_object_key
        fname = os.path.basename(ph.image_url or "")

        db.delete(ph)
        db.flush()

        if obj_key and delete_object:
            try:
                delete_object(BUCKET_HOSPITAL_MEDIA, obj_key, db=db)
            except Exception:
                pass
        if HOSPITAL_PHOTO_DIR and fname:
            fpath = os.path.join(HOSPITAL_PHOTO_DIR, fname)
            if os.path.isfile(fpath):
                try:
                    os.remove(fpath)
                except OSError:
                    pass

        if was_logo:
            br.logo_url = None
            br.logo_base64 = None
        elif was_cover:
            next_ph = db.query(HospitalBranchPhoto).filter(
                HospitalBranchPhoto.branch_id == br.id,
                HospitalBranchPhoto.photo_type != "logo",
            ).order_by(HospitalBranchPhoto.sort_order.asc(), HospitalBranchPhoto.id.asc()).first()
            if next_ph:
                next_ph.is_cover = True
                br.cover_image_url = next_ph.image_url
            else:
                br.cover_image_url = None

        db.commit()
        if invalidate_hospital_cache:
            invalidate_hospital_cache(br.hospital_id, db=db)
        return {"success": True, "cover_image_url": br.cover_image_url, "logo_url": br.logo_url}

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
        active_cnt = db.query(func.count(HospitalBranch.id)).filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True).scalar() or 0
        if active_cnt <= 1:
            raise HTTPException(status_code=400, detail="Cannot remove the only active branch of a hospital organization.")
        b.is_active = False
        if b.is_primary:
            b.is_primary = False
            fallback = db.query(HospitalBranch).filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True, HospitalBranch.id != b.id).order_by(HospitalBranch.id.asc()).first()
            if fallback:
                fallback.is_primary = True
        db.commit()
        if invalidate_hospital_cache:
            invalidate_hospital_cache(hid, db=db)
        if invalidate_doctor_cache:
            invalidate_doctor_cache(db=db)
        dist_cache_delete("admin_hospitals:all", db=db)
        return {"success": True, "message": "Branch removed."}

    def _revoke_staff_sessions(db: Session, hospital_id: int, staff_id: int):
        """Immediately revokes active refresh sessions belonging to a deactivated or reset staff account."""
        db.query(UserSession).filter(
            UserSession.user_id == int(hospital_id),
            UserSession.role == "hospital",
            UserSession.is_revoked == False,
            UserSession.device_info.like(f"%| staff:{int(staff_id)}"),
        ).update({"is_revoked": True}, synchronize_session=False)

    # --- STAFF, BRANCH MANAGERS & PERMISSIONS (OWNER + AUTHORIZED BRANCH MANAGER) ---
    def _ensure_staff_manager_access(current_user: dict, detail: str):
        acc_role = get_hospital_account_role(current_user)
        if acc_role == "hospital_owner":
            return "hospital_owner"
        if acc_role == "branch_manager" and bool(current_user.get("can_manage_staff")):
            return "branch_manager"
        raise HTTPException(status_code=403, detail=detail)

    @router.get("/hospital/staff", tags=["Hospital Management Center"])
    def list_hospital_staff(
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role = _ensure_staff_manager_access(
            current_user,
            "Only Hospital Owner or an authorized Branch Manager can view staff accounts.",
        )
        hid = int(current_user["user_id"])
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
        q = db.query(HospitalStaff).filter(HospitalStaff.hospital_id == hid)
        if scoped_bid is not None:
            q = q.filter(HospitalStaff.branch_id == scoped_bid)
        if acc_role == "branch_manager":
            q = q.filter(HospitalStaff.role != "branch_manager")
        rows = q.order_by(HospitalStaff.id.desc()).all()
        br_map = {
            b.id: b.branch_name
            for b in db.query(HospitalBranch.id, HospitalBranch.branch_name).filter(HospitalBranch.hospital_id == hid).all()
        }
        return {
            "success": True,
            "available_roles": HOSPITAL_STAFF_ROLE_DEFAULTS,
            "staff": [
                {
                    "id": s.id,
                    "user_id": getattr(s, "user_id", None) or s.id,
                    "organization_id": getattr(s, "organization_id", None),
                    "full_name": s.full_name,
                    "username": getattr(s, "username", None),
                    "email": s.email,
                    "phone": s.phone,
                    "role": s.role or "hospital_staff",
                    "account_role": "branch_manager" if (s.role or "").strip().lower() == "branch_manager" else "hospital_staff",
                    "permissions": json.loads(s.permissions_json or "[]"),
                    "branch_id": s.branch_id,
                    "branch_name": br_map.get(s.branch_id),
                    "can_manage_staff": bool(getattr(s, "can_manage_staff", False)),
                    "can_view_branch_reports": bool(getattr(s, "can_view_branch_reports", True)),
                    "can_view_finance": bool(getattr(s, "can_view_finance", False)),
                    "is_active": bool(s.is_active),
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
        actor_role = _ensure_staff_manager_access(
            current_user,
            "Only Hospital Owner or an authorized Branch Manager can create staff accounts.",
        )
        hid = int(current_user["user_id"])
        hosp = db.query(Hospital).filter(Hospital.id == hid).first()
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")
        org, primary_branch = ensure_hospital_org_and_primary_branch(db, hosp)

        full_name_clean = _clean(data.full_name, 150)
        if len(full_name_clean) < 2:
            raise HTTPException(status_code=400, detail="Account full name must be at least 2 characters.")
        email_clean = (data.email or "").strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email_clean):
            raise HTTPException(status_code=400, detail="Please provide a valid email address.")
        username_clean = (getattr(data, "username", None) or "").strip().lower() or None
        if username_clean and not re.match(r"^[a-z0-9_.-]{3,60}$", username_clean):
            raise HTTPException(status_code=400, detail="Username must be 3-60 characters (letters, digits, ., _, -).")
        if data.confirm_password is not None and data.confirm_password != data.password:
            raise HTTPException(status_code=400, detail="Password and confirm password do not match.")
        if db.query(HospitalStaff).filter(func.lower(HospitalStaff.email) == email_clean).first():
            raise HTTPException(status_code=409, detail="Email is already registered for a staff or manager account.")
        if username_clean and db.query(HospitalStaff).filter(func.lower(func.coalesce(HospitalStaff.username, "")) == username_clean).first():
            raise HTTPException(status_code=409, detail="Username is already taken.")
        if db.query(Hospital).filter(func.lower(Hospital.email) == email_clean).first():
            raise HTTPException(status_code=409, detail="Email is already registered as a hospital owner account.")

        role_clean = (data.role or "hospital_staff").strip().lower()
        if actor_role == "branch_manager" and role_clean == "branch_manager":
            raise HTTPException(status_code=403, detail="Branch Managers cannot create other Branch Manager accounts.")
        if role_clean not in HOSPITAL_STAFF_ROLE_DEFAULTS:
            role_clean = "hospital_staff"

        is_mgr_target = role_clean == "branch_manager"
        if is_mgr_target:
            requested_perms = data.permissions if data.permissions is not None else HOSPITAL_STAFF_ROLE_DEFAULTS["branch_manager"]
            perms = [p for p in requested_perms if p in BRANCH_MANAGER_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["branch_manager"])
        else:
            requested_perms = data.permissions if data.permissions is not None else HOSPITAL_STAFF_ROLE_DEFAULTS[role_clean]
            perms = [p for p in requested_perms if p in HOSPITAL_STAFF_ALLOWED_PERMS] or list(HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"])

        if actor_role == "branch_manager":
            own_bid = _resolve_branch_scope_uc(db, current_user, data.branch_id)
            target_branch_id = own_bid
            can_manage_staff_flag = False
            can_view_finance_flag = False
            can_view_reports_flag = False
        else:
            if data.branch_id is not None:
                br = db.query(HospitalBranch).filter(
                    HospitalBranch.id == data.branch_id,
                    HospitalBranch.hospital_id == hid,
                    HospitalBranch.is_active == True,
                ).first()
                if not br:
                    raise HTTPException(status_code=403, detail="Branch does not belong to your hospital.")
                target_branch_id = br.id
            else:
                if is_mgr_target:
                    raise HTTPException(status_code=400, detail="Please assign a branch for this Branch Manager account.")
                target_branch_id = primary_branch.id
            can_manage_staff_flag = bool(getattr(data, "can_manage_staff", False)) if is_mgr_target else False
            can_view_finance_flag = bool(getattr(data, "can_view_finance", False)) if is_mgr_target else False
            can_view_reports_flag = bool(getattr(data, "can_view_branch_reports", True)) if is_mgr_target else False

        row = HospitalStaff(
            hospital_id=hid,
            organization_id=org.id,
            branch_id=target_branch_id,
            full_name=full_name_clean,
            username=username_clean,
            email=email_clean,
            phone=_clean(data.phone, 40) or None,
            password_hash=hash_password(data.password),
            role=role_clean,
            permissions_json=json.dumps(perms),
            can_manage_staff=can_manage_staff_flag,
            can_view_branch_reports=can_view_reports_flag,
            can_view_finance=can_view_finance_flag,
            created_by_user_id=current_user.get("actor_user_id") or hid,
            is_active=True,
        )
        db.add(row)
        db.flush()
        row.user_id = row.id
        db.commit()
        db.refresh(row)

        br_obj = db.query(HospitalBranch).filter(HospitalBranch.id == target_branch_id).first() if target_branch_id else None
        log_admin_action(
            db,
            admin_email=current_user.get("email") or f"hospital:{hid}",
            action="HOSPITAL_STAFF_CREATED",
            target_type="hospital_staff",
            target_id=row.id,
            details=f"Hospital #{hid} ({actor_role}) created {role_clean} account {email_clean} for branch #{target_branch_id}",
        )
        return {
            "success": True,
            "staff": {
                "id": row.id,
                "user_id": row.user_id,
                "organization_id": row.organization_id,
                "branch_id": row.branch_id,
                "branch_name": br_obj.branch_name if br_obj else None,
                "full_name": row.full_name,
                "username": row.username,
                "email": row.email,
                "role": row.role,
                "account_role": "branch_manager" if is_mgr_target else "hospital_staff",
                "permissions": perms,
                "can_manage_staff": row.can_manage_staff,
                "can_view_branch_reports": row.can_view_branch_reports,
                "can_view_finance": row.can_view_finance,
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
        actor_role = _ensure_staff_manager_access(
            current_user,
            "Only Hospital Owner or an authorized Branch Manager can update staff accounts.",
        )
        hid = int(current_user["user_id"])
        row = db.query(HospitalStaff).filter(HospitalStaff.id == staff_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Staff account not found.")
        if int(row.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized to modify another hospital's staff.")
        if actor_role == "branch_manager":
            own_bid = _resolve_branch_scope_uc(db, current_user, row.branch_id)
            if (row.role or "").strip().lower() == "branch_manager" or int(row.branch_id or 0) != int(own_bid or -1):
                raise HTTPException(status_code=403, detail="Branch Managers can only manage staff accounts in their own branch.")
            if data.role is not None and data.role.strip().lower() == "branch_manager":
                raise HTTPException(status_code=403, detail="Branch Managers cannot promote staff to Branch Manager.")
            if data.branch_id is not None and int(data.branch_id) != int(own_bid or -1):
                raise HTTPException(status_code=403, detail="Branch Managers cannot move staff to another branch.")

        if data.full_name is not None:
            row.full_name = _clean(data.full_name, 150)
        if data.username is not None:
            uname = data.username.strip().lower() or None
            if uname:
                dup_u = db.query(HospitalStaff).filter(
                    func.lower(func.coalesce(HospitalStaff.username, "")) == uname,
                    HospitalStaff.id != row.id,
                ).first()
                if dup_u:
                    raise HTTPException(status_code=409, detail="Username is already taken.")
            row.username = uname
        if data.phone is not None:
            row.phone = _clean(data.phone, 40)
        if data.branch_id is not None and actor_role == "hospital_owner":
            br = db.query(HospitalBranch).filter(
                HospitalBranch.id == data.branch_id,
                HospitalBranch.hospital_id == hid,
                HospitalBranch.is_active == True,
            ).first()
            if not br:
                raise HTTPException(status_code=403, detail="Target branch does not belong to your hospital.")
            row.branch_id = br.id
        if data.role is not None and data.role.strip().lower() in HOSPITAL_STAFF_ROLE_DEFAULTS:
            row.role = data.role.strip().lower()
            if data.permissions is None:
                row.permissions_json = json.dumps(HOSPITAL_STAFF_ROLE_DEFAULTS[row.role])
        if data.permissions is not None:
            allowed_set = BRANCH_MANAGER_ALLOWED_PERMS if (row.role == "branch_manager") else HOSPITAL_STAFF_ALLOWED_PERMS
            fallback = HOSPITAL_STAFF_ROLE_DEFAULTS["branch_manager"] if (row.role == "branch_manager") else HOSPITAL_STAFF_ROLE_DEFAULTS["hospital_staff"]
            safe_perms = [p for p in data.permissions if p in allowed_set] or list(fallback)
            row.permissions_json = json.dumps(safe_perms)
        if actor_role == "hospital_owner" and (row.role == "branch_manager"):
            if data.can_manage_staff is not None:
                row.can_manage_staff = bool(data.can_manage_staff)
            if data.can_view_branch_reports is not None:
                row.can_view_branch_reports = bool(data.can_view_branch_reports)
            if data.can_view_finance is not None:
                row.can_view_finance = bool(data.can_view_finance)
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
                details=f"Hospital #{hid} updated {row.email} is_active={row.is_active}",
            )
        return {"success": True, "message": "Staff account updated.", "is_active": bool(row.is_active)}

    @router.post("/hospital/staff/{staff_id}/reset-password", tags=["Hospital Management Center"])
    def reset_hospital_staff_password(
        staff_id: int,
        data: HospitalStaffResetPasswordRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        actor_role = _ensure_staff_manager_access(
            current_user,
            "Only Hospital Owner or an authorized Branch Manager can reset staff passwords.",
        )
        hid = int(current_user["user_id"])
        row = db.query(HospitalStaff).filter(HospitalStaff.id == staff_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Staff account not found.")
        if int(row.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized to reset another hospital's staff password.")
        if actor_role == "branch_manager":
            own_bid = _resolve_branch_scope_uc(db, current_user, row.branch_id)
            if (row.role or "").strip().lower() == "branch_manager" or int(row.branch_id or 0) != int(own_bid or -1):
                raise HTTPException(status_code=403, detail="Branch Managers can only reset passwords for staff in their own branch.")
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
            details=f"Hospital #{hid} reset password for staff {row.email}",
        )
        return {"success": True, "message": "Staff password reset successfully."}

    @router.delete("/hospital/staff/{staff_id}", tags=["Hospital Management Center"])
    def delete_hospital_staff(
        staff_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        actor_role = _ensure_staff_manager_access(
            current_user,
            "Only Hospital Owner or an authorized Branch Manager can delete staff accounts.",
        )
        hid = int(current_user["user_id"])
        row = db.query(HospitalStaff).filter(HospitalStaff.id == staff_id).first()
        if not row:
            raise HTTPException(status_code=404, detail="Staff account not found.")
        if int(row.hospital_id) != hid:
            raise HTTPException(status_code=403, detail="Unauthorized.")
        if actor_role == "branch_manager":
            own_bid = _resolve_branch_scope_uc(db, current_user, row.branch_id)
            if (row.role or "").strip().lower() == "branch_manager" or int(row.branch_id or 0) != int(own_bid or -1):
                raise HTTPException(status_code=403, detail="Branch Managers can only remove staff from their own branch.")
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
            details=f"Hospital #{hid} deleted staff {staff_email}",
        )
        return {"success": True, "message": "Staff account removed."}

    # --- BRANCH OPERATIONAL REPORTS (OWNER OR BRANCH MANAGER FOR OWN BRANCH) ---
    @router.get("/hospital/branch/reports", tags=["Hospital Management Center"])
    def hospital_branch_operational_reports(
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role = get_hospital_account_role(current_user)
        if acc_role not in ("hospital_owner", "branch_manager"):
            raise HTTPException(status_code=403, detail="Hospital Staff accounts cannot access branch management reports.")
        hid = int(current_user["user_id"])
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
        ist_today = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()

        docs_q = db.query(Doctor).filter(Doctor.hospital_id == hid)
        toks_q = db.query(Token).filter(Token.hospital_id == hid)
        if scoped_bid is not None:
            docs_q = docs_q.filter(Doctor.branch_id == scoped_bid)
            toks_q = toks_q.filter(Token.branch_id == scoped_bid)
        docs = docs_q.all()
        toks = toks_q.order_by(Token.id.desc()).limit(1000).all()

        by_status = {"waiting": 0, "serving": 0, "completed": 0, "skipped": 0, "cancelled": 0}
        by_type = {"ONLINE": 0, "WALK_IN": 0}
        today_count = 0
        for t in toks:
            st = (t.status or "waiting").lower()
            by_status[st] = by_status.get(st, 0) + 1
            bt = (t.booking_type or "ONLINE").upper()
            by_type[bt] = by_type.get(bt, 0) + 1
            if t.appointment_date == ist_today:
                today_count += 1

        return {
            "success": True,
            "account_role": acc_role,
            "branch_id": scoped_bid,
            "summary": {
                "total_doctors": len(docs),
                "doctors_on_duty": sum(1 for d in docs if bool(d.is_available)),
                "total_tokens": len(toks),
                "todays_tokens": today_count,
                "by_status": by_status,
                "by_booking_type": by_type,
            },
        }

    # --- CONSOLIDATED ORGANIZATION REPORTS (HOSPITAL OWNER ONLY) ---
    @router.get("/hospital/organization/reports", tags=["Hospital Management Center"])
    def hospital_consolidated_organization_reports(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_owner(current_user, "Only Hospital Owner can view consolidated organization-wide reports.")
        hid = int(current_user["user_id"])
        hosp = db.query(Hospital).filter(Hospital.id == hid).first()
        if not hosp:
            raise HTTPException(status_code=404, detail="Hospital not found.")
        org, _ = ensure_hospital_org_and_primary_branch(db, hosp)
        ist_today = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()

        branches = (
            db.query(HospitalBranch)
            .filter(HospitalBranch.hospital_id == hid, HospitalBranch.is_active == True)
            .order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc())
            .all()
        )
        all_docs = db.query(Doctor).options(defer(Doctor.photo_base64)).filter(Doctor.hospital_id == hid).all()
        unique_profiles_cnt = db.query(func.count(OrganizationDoctorProfile.id)).filter(
            OrganizationDoctorProfile.hospital_id == hid,
            OrganizationDoctorProfile.is_active == True,
        ).scalar() or 0
        all_staff = db.query(HospitalStaff).filter(HospitalStaff.hospital_id == hid, HospitalStaff.is_active == True).all()
        all_tokens = db.query(Token).filter(Token.hospital_id == hid).all()
        all_offers = db.query(Offer).filter(
            Offer.target_hospital_id == hid,
            Offer.is_active == True,
            Offer.approval_status == "APPROVED",
        ).all()

        breakdown = []
        total_revenue = ZERO
        for b in branches:
            b_docs = [d for d in all_docs if d.branch_id == b.id]
            b_staff = [s for s in all_staff if s.branch_id == b.id]
            b_toks = [t for t in all_tokens if t.branch_id == b.id]
            b_today = [t for t in b_toks if t.appointment_date == ist_today]
            b_paid = [t for t in b_toks if (t.payment_status or "").lower() == "paid"]
            b_rev = sum((_dec(t.hospital_amount if t.hospital_amount is not None else t.token_fee) for t in b_paid), ZERO)
            total_revenue += b_rev
            b_offers = [o for o in all_offers if getattr(o, "target_branch_id", None) in (b.id, None)]
            breakdown.append({
                "branch_id": b.id,
                "branch_name": b.branch_name,
                "branch_code": b.branch_code,
                "city": b.city,
                "is_primary": bool(b.is_primary),
                "doctors_count": len(b_docs),
                "doctors_on_duty": sum(1 for d in b_docs if bool(d.is_available)),
                "staff_count": len(b_staff),
                "managers_count": sum(1 for s in b_staff if (s.role or "").lower() == "branch_manager"),
                "total_tokens": len(b_toks),
                "todays_tokens": len(b_today),
                "online_tokens": sum(1 for t in b_toks if (t.booking_type or "ONLINE").upper() == "ONLINE"),
                "walkin_tokens": sum(1 for t in b_toks if (t.booking_type or "").upper() == "WALK_IN"),
                "completed_tokens": sum(1 for t in b_toks if (t.status or "").lower() == "completed"),
                "waiting_tokens": sum(1 for t in b_toks if (t.status or "").lower() == "waiting"),
                "net_revenue": float(b_rev),
                "active_offers_count": len(b_offers),
            })

        return {
            "success": True,
            "organization_id": org.id,
            "hospital_name": hosp.name,
            "totals": {
                "branches_count": len(branches),
                "unique_doctor_profiles": int(unique_profiles_cnt),
                "total_branch_doctor_assignments": len(all_docs),
                "total_staff": len(all_staff),
                "total_tokens": len(all_tokens),
                "todays_tokens": sum(1 for t in all_tokens if t.appointment_date == ist_today),
                "completed_tokens": sum(1 for t in all_tokens if (t.status or "").lower() == "completed"),
                "net_revenue": float(total_revenue),
            },
            "branches_breakdown": breakdown,
        }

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
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        hid = int(current_user["user_id"])
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
        q = db.query(HospitalAnnouncement).filter(HospitalAnnouncement.hospital_id == hid)
        if scoped_bid is not None:
            q = q.filter(or_(HospitalAnnouncement.branch_id == scoped_bid, HospitalAnnouncement.branch_id.is_(None)))
        rows = q.order_by(HospitalAnnouncement.id.desc()).all()
        return {
            "success": True,
            "announcements": [
                {"id": a.id, "branch_id": getattr(a, "branch_id", None), "title": a.title, "message": a.message, "audience": a.audience, "is_active": a.is_active, "created_at": a.created_at.isoformat()}
                for a in rows
            ],
        }

    @router.post("/hospital/announcements", tags=["Hospital Management Center"])
    def create_hospital_announcement(
        data: HospitalAnnouncementCreateRequest,
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        check_hospital_perm(current_user, "queue")
        hid = int(current_user["user_id"])
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
        a = HospitalAnnouncement(
            hospital_id=hid,
            branch_id=scoped_bid,
            title=_clean(data.title, 200),
            message=_clean(data.message, 2000),
            audience=data.audience if data.audience in ("patients", "staff", "all") else "patients",
            created_by=current_user.get("staff_role") or "owner",
        )
        db.add(a)
        db.commit()
        db.refresh(a)
        return {"success": True, "announcement": {"id": a.id, "branch_id": a.branch_id, "title": a.title, "message": a.message}}

    # --- HOSPITAL FINANCE CENTER (STRICTLY SCOPED TO OWN HOSPITAL + BRANCH + 'finance' PERM) ---
    @router.get("/hospital/finance/overview", tags=["Hospital Management Center"])
    def hospital_finance_overview(
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role = get_hospital_account_role(current_user)
        if acc_role != "hospital_owner" and not (acc_role == "branch_manager" and bool(current_user.get("can_view_finance"))):
            raise HTTPException(status_code=403, detail="Only Hospital Owner or authorized finance manager can access financial overview.")
        hid = int(current_user["user_id"])
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)

        paid_q = db.query(
            func.count(Token.id),
            func.coalesce(func.sum(func.coalesce(Token.original_consultation_fee, Token.token_fee)), 0),
            func.coalesce(func.sum(Token.hospital_discount), 0),
            func.coalesce(func.sum(Token.platform_discount), 0),
            func.coalesce(func.sum(Token.commission_amount), 0),
            func.coalesce(func.sum(Token.hospital_amount), 0),
        ).filter(Token.hospital_id == hid, Token.payment_status == "paid", Token.status != "cancelled")
        refund_q = db.query(func.count(Token.id)).filter(
            Token.hospital_id == hid,
            Token.payment_status.in_(["refunded", "refund_pending", "refund_failed"]),
        )
        if scoped_bid is not None:
            paid_q = paid_q.filter(Token.branch_id == scoped_bid)
            refund_q = refund_q.filter(Token.branch_id == scoped_bid)
        paid_agg = paid_q.one()

        settled_total = db.query(func.coalesce(func.sum(HospitalSettlement.amount), 0)).filter(HospitalSettlement.hospital_id == hid).scalar() or 0
        refund_cnt = refund_q.scalar() or 0

        net_earned = _dec(paid_agg[5])
        settled_dec = _dec(settled_total)
        return {
            "success": True,
            "branch_id": scoped_bid,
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
        branch_id: Optional[int] = Query(default=None),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=30, ge=1, le=100),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role = get_hospital_account_role(current_user)
        if acc_role != "hospital_owner" and not (acc_role == "branch_manager" and bool(current_user.get("can_view_finance"))):
            raise HTTPException(status_code=403, detail="Only Hospital Owner or authorized finance manager can access financial transactions.")
        hid = int(current_user["user_id"])
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
        q = db.query(Token).filter(Token.hospital_id == hid)
        if scoped_bid is not None:
            q = q.filter(Token.branch_id == scoped_bid)
        if status == "paid":
            q = q.filter(Token.payment_status == "paid")
        elif status == "refunded":
            q = q.filter(Token.payment_status.in_(["refunded", "refund_pending", "refund_failed"]))
        total = q.count()
        rows = q.order_by(Token.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        return {"success": True, "branch_id": scoped_bid, "total": total, "transactions": [token_to_dict(t) for t in rows]}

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
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role = get_hospital_account_role(current_user)
        if acc_role != "hospital_owner" and not (acc_role == "branch_manager" and bool(current_user.get("can_view_finance"))):
            raise HTTPException(status_code=403, detail="Only Hospital Owner or authorized finance manager can export financial statements.")
        hid = int(current_user["user_id"])
        scoped_bid = _resolve_branch_scope_uc(db, current_user, branch_id)
        q = db.query(Token).filter(Token.hospital_id == hid)
        if scoped_bid is not None:
            q = q.filter(Token.branch_id == scoped_bid)
        rows = q.order_by(Token.id.desc()).limit(500).all()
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
        org, _ = ensure_hospital_org_and_primary_branch(db, hosp)
        db.commit()

        branches = db.query(HospitalBranch).filter(
            HospitalBranch.hospital_id == hospital_id, HospitalBranch.is_active == True
        ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()
        staff = db.query(HospitalStaff).filter(HospitalStaff.hospital_id == hospital_id).order_by(HospitalStaff.id.asc()).all()
        doc_counts = dict(
            db.query(Doctor.branch_id, func.count(Doctor.id))
            .filter(Doctor.hospital_id == hospital_id, Doctor.branch_id != None)
            .group_by(Doctor.branch_id)
            .all()
        )
        tok_counts = dict(
            db.query(Token.branch_id, func.count(Token.id))
            .filter(Token.hospital_id == hospital_id, Token.branch_id != None)
            .group_by(Token.branch_id)
            .all()
        )
        br_map = {b.id: b.branch_name for b in branches}
        docs_cnt = db.query(func.count(Doctor.id)).filter(Doctor.hospital_id == hospital_id).scalar() or 0
        agg = db.query(
            func.count(Token.id),
            func.coalesce(func.sum(Token.hospital_amount), 0),
        ).filter(Token.hospital_id == hospital_id, Token.payment_status == "paid").one()
        return {
            "success": True,
            "organization": {
                "id": org.id,
                "name": org.name,
                "owner_user_id": org.owner_user_id or hosp.id,
                "owner_email": hosp.email,
                "owner_phone": hosp.phone,
            },
            "hospital": hospital_to_dict(hosp),
            "branches": [
                {
                    **_uc_branch_to_dict(b),
                    "doctors_count": int(doc_counts.get(b.id, 0)),
                    "tokens_count": int(tok_counts.get(b.id, 0)),
                }
                for b in branches
            ],
            "staff": [
                {
                    "id": s.id,
                    "user_id": getattr(s, "user_id", None) or s.id,
                    "full_name": s.full_name,
                    "username": getattr(s, "username", None),
                    "email": s.email,
                    "phone": s.phone,
                    "role": s.role,
                    "account_role": "branch_manager" if (s.role or "").strip().lower() == "branch_manager" else "hospital_staff",
                    "branch_id": s.branch_id,
                    "branch_name": br_map.get(s.branch_id),
                    "can_manage_staff": bool(getattr(s, "can_manage_staff", False)),
                    "is_active": bool(s.is_active),
                }
                for s in staff
            ],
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
