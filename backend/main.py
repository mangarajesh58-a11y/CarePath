# ============================================================
# Q-Arovia - FastAPI Backend
# ============================================================

import os
import json
import re
import base64
import hmac
import hashlib
import secrets
import uuid
import smtplib
import asyncio
import threading
import logging
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from decimal import Decimal, ROUND_HALF_UP

from datetime import datetime,date, timedelta
from typing import Optional, List, Union, Any, Dict, Set

import razorpay
import requests
from requests.adapters import HTTPAdapter

_ORIG_REQUESTS_GET = requests.get
_CASHFREE_HTTP_SESSION = requests.Session()
_CASHFREE_HTTP_SESSION.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=16))
_CASHFREE_HTTP_SESSION.mount("http://", HTTPAdapter(pool_connections=16, pool_maxsize=16))


def _cf_http_get(url: str, headers: dict, timeout: int = 12):
    """Use keep-alive Cashfree session in production while respecting monkeypatched requests.get in tests."""
    if requests.get is not _ORIG_REQUESTS_GET:
        return requests.get(url, headers=headers, timeout=timeout)
    return _CASHFREE_HTTP_SESSION.get(url, headers=headers, timeout=timeout)

from database import Base, engine, SessionLocal


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

from google import genai
import time

import jwt

from dotenv import load_dotenv

load_dotenv(override=False)

from google.oauth2 import id_token
from google.auth.transport import requests as google_requests

import fastapi
from fastapi import (
    FastAPI,
    Request,
    Response,
    Depends,
    HTTPException,
    UploadFile,
    File,
    Form,
    Header,
    BackgroundTasks,
    WebSocket,
    WebSocketDisconnect,
    Query,
)

from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

security = HTTPBearer()
optional_security = HTTPBearer(auto_error=False)

from fastapi.middleware.cors import CORSMiddleware

from pydantic import BaseModel

from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    Boolean,
    inspect,
    text,
    func,
    or_,
    and_,
    case,
)

from sqlalchemy.orm import Session, defer
from sqlalchemy.exc import IntegrityError

from passlib.context import CryptContext



from models import (
    Patient,
    Hospital,
    Doctor,
    DoctorWeeklySchedule,
    DoctorScheduleException,
    Token,
    Admin,
    RegistrationOTP,
    PlatformContact,
    PlatformFeeConfig,
    HospitalClosure,
    HospitalAdvertisement,
    SystemBroadcast,
    HospitalDirectMessage,
    HospitalSettlement,
    AdminAuditLog,
    UserPresence,
    MedicalDocument,
    UserSession,
    DistributedWSEvent,
    Offer,
    OfferCampaign,
    OfferFunding,
    SponsorshipRecord,
    OfferUsageLimit,
    OfferRedemption,
    DiscountLedger,
    OfferApprovalHistory,
    OfferNotification,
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
    HospitalBranch,
    HospitalBranchPhoto,
    HospitalOrganization,
    OrganizationDoctorProfile,
    HospitalStaff,
    HospitalSetting,
    HospitalAnnouncement,
    ApiActivityLog,
    AdminSystemPreference,
    DurableStorageObject,
    DistributedWsTicket,
    DistributedRateLimit,
    DistributedCacheEntry,
)
from storage_service import (
    BUCKET_MEDICAL_DOCS,
    BUCKET_HOSPITAL_BACKUPS,
    BUCKET_DOCTOR_PHOTOS,
    BUCKET_HOSPITAL_MEDIA,
    compute_sha256_bytes,
    store_object,
    fetch_object,
    delete_object,
)
from distributed_state import (
    issue_ws_ticket,
    consume_ws_ticket,
    SharedRateLimitDict,
    record_and_check_rate_limit,
    dist_cache_get,
    dist_cache_set,
    dist_cache_delete,
    dist_cache_invalidate_prefix,
    prune_expired_distributed_state,
)
from fee_service import (
    calculate_dynamic_fees,
    get_active_fee_config,
    to_decimal,
    FeeCalculationResult,
)
from offer_service import (
    reserve_offer_redemption,
    confirm_offer_redemption,
    release_offer_redemption,
    refund_offer_redemption,
    q_dec,
    TWOPLACES,
)
from offer_routes import build_offer_router
from account_center_routes import (
    build_account_center_router,
    award_consultation_rewards_and_referral,
)
from unified_centers_routes import (
    build_unified_centers_router,
    check_hospital_perm,
    has_hospital_perm,
    check_admin_perm,
    ADMIN_ROLE_DEFAULTS,
)
from fastapi.responses import FileResponse, Response, JSONResponse, RedirectResponse

import mimetypes

# ============================================================
# ENVIRONMENT
# ============================================================

# ============================================================
# ENVIRONMENT
# ============================================================

from pathlib import Path

# Load the .env file located in the same folder as main.py
ENV_FILE = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=ENV_FILE, override=False)

RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

CASHFREE_CLIENT_ID = (os.getenv("CASHFREE_CLIENT_ID") or "").strip()
CASHFREE_CLIENT_SECRET = (os.getenv("CASHFREE_CLIENT_SECRET") or "").strip()
cf_env_raw = (os.getenv("CASHFREE_ENV") or "").strip().lower()
if cf_env_raw in ("production", "prod", "live"):
    CASHFREE_ENV = "production"
elif cf_env_raw in ("sandbox", "test"):
    CASHFREE_ENV = "sandbox"
elif CASHFREE_CLIENT_SECRET.startswith("cfsk_ma_prod_"):
    CASHFREE_ENV = "production"
else:
    CASHFREE_ENV = "sandbox"

CASHFREE_BASE_URL = (
    "https://api.cashfree.com/pg"
    if CASHFREE_ENV == "production"
    else "https://sandbox.cashfree.com/pg"
)

CASHFREE_API_VERSION = "2023-08-01"

HOSPITAL_FRONTEND_URL = (os.getenv("HOSPITAL_FRONTEND_URL") or "https://carepath-hospital-ten.vercel.app").rstrip("/")
PATIENT_FRONTEND_URL = (os.getenv("PATIENT_FRONTEND_URL") or "https://carepath-patient-mx5v.vercel.app").rstrip("/")

def create_cashfree_vendor(
    vendor_id: str,
    name: str,
    email: str,
    phone: str,
    bank_account_number: str | None = None,
    bank_ifsc: str | None = None,
    bank_account_holder: str | None = None,
    upi_id: str | None = None,
):
    if not CASHFREE_CLIENT_ID or not CASHFREE_CLIENT_SECRET:
        raise HTTPException(
            status_code=500,
            detail="Cashfree is not configured.",
        )

    payload = {
        "vendor_id": vendor_id,
        "status": "ACTIVE",
        "name": name,
        "email": email,
        "phone": str(phone),
        "verify_account": True,
        "dashboard_access": False,
        "schedule_option": 1,
        "kyc_details": {
            "account_type": "BUSINESS",
            "business_type": "Healthcare",
        },
    }

    if bank_account_number and bank_ifsc:
        payload["bank"] = {
            "account_number": str(bank_account_number),
            "account_holder": bank_account_holder or name,
            "ifsc": bank_ifsc,
        }
    elif upi_id:
        payload["upi"] = {
            "vpa": upi_id,
            "account_holder": bank_account_holder or name,
        }

    if "bank" not in payload and "upi" not in payload:
        raise HTTPException(
            status_code=400,
            detail="Hospital must provide bank account or UPI details.",
        )

    headers = {
        "x-client-id": CASHFREE_CLIENT_ID,
        "x-client-secret": CASHFREE_CLIENT_SECRET,
        "x-api-version": CASHFREE_API_VERSION,
        "Content-Type": "application/json",
        "x-idempotency-key": str(uuid.uuid4()),
    }

    try:
        response = requests.post(
            f"{CASHFREE_BASE_URL}/easy-split/vendors",
            headers=headers,
            json=payload,
            timeout=30,
        )

        if response.status_code not in (200, 201):
            logging.warning("Cashfree vendor creation failed: %s %s", response.status_code, response.text)
            err_msg = "Unable to create Cashfree vendor."
            try:
                err_data = response.json()
                if "message" in err_data:
                    err_msg = f"Cashfree: {err_data['message']}"
            except Exception:
                pass

            raise HTTPException(
                status_code=400,
                detail=err_msg,
            )

        return response.json()

    except HTTPException:
        raise

    except requests.RequestException as error:
        print(
            "Cashfree connection error:",
            str(error),
        )

        raise HTTPException(
            status_code=502,
            detail="Unable to connect to Cashfree.",
        )

# JWT Authentication Configuration (Production Hardened)
JWT_SECRET_KEY = (os.getenv("JWT_SECRET_KEY") or "").strip()
if not JWT_SECRET_KEY or len(JWT_SECRET_KEY) < 32:
    raise RuntimeError(
        "FATAL SECURITY CONFIGURATION ERROR: JWT_SECRET_KEY environment variable is missing, empty, or insecure (must be >= 32 characters). "
        "Set a strong JWT_SECRET_KEY in backend/.env before running Q-Arovia."
    )
JWT_ALGORITHM = "HS256"
JWT_ALLOWED_ALGORITHMS = [JWT_ALGORITHM]
JWT_ISSUER = (os.getenv("JWT_ISSUER") or "q-arovia-api").strip()
JWT_AUDIENCE = (os.getenv("JWT_AUDIENCE") or "q-arovia-clients").strip()
JWT_ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", str(60 * 24 * 30)))  # 30-day persistent session (QA-AUTH-001)
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "30"))  # 30-day rotatable refresh token

# Cross-Worker PostgreSQL Security Rate Limiters & Magic-Byte Validators
_LOGIN_ATTEMPTS = SharedRateLimitDict("login")
_LOGIN_MAX_PER_MINUTE = 10
_AI_RATE_LIMITS = SharedRateLimitDict("ai")
_AI_MAX_PER_MINUTE = 15

def check_login_rate_limit(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    record_and_check_rate_limit(
        bucket_name="login",
        client_key=client_ip,
        window_seconds=60,
        max_requests=_LOGIN_MAX_PER_MINUTE,
        error_detail="Too many login attempts. Please wait a minute before retrying.",
    )

def check_ai_rate_limit(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    record_and_check_rate_limit(
        bucket_name="ai",
        client_key=client_ip,
        window_seconds=60,
        max_requests=_AI_MAX_PER_MINUTE,
        error_detail="Too many AI requests. Please wait a minute before trying again.",
    )

def validate_file_magic_bytes(content: bytes, allowed_types: set):
    """Validates that raw file bytes match authentic format headers to prevent polyglot/disguised file execution."""
    if not content or len(content) < 4:
        raise HTTPException(status_code=400, detail="Invalid or empty file content.")
    
    is_valid = False
    if "pdf" in allowed_types and content.startswith(b"%PDF"):
        is_valid = True
    elif ("jpg" in allowed_types or "jpeg" in allowed_types) and content.startswith(b"\xFF\xD8\xFF"):
        is_valid = True
    elif "png" in allowed_types and content.startswith(b"\x89PNG\r\n\x1a\n"):
        is_valid = True
    elif "webp" in allowed_types and content.startswith(b"RIFF") and b"WEBP" in content[:16]:
        is_valid = True
    
    if not is_valid:
        raise HTTPException(
            status_code=400,
            detail="Security validation error: Uploaded file signature does not match allowed types (PDF, JPEG, PNG, WEBP).",
        )

def verify_and_decode_jwt(raw_token: str) -> dict:
    """Strictly validates JWT signature, algorithm allowlist, expiration, and optional issuer/audience claims."""
    if not JWT_SECRET_KEY:
        raise HTTPException(status_code=500, detail="JWT authentication is not configured.")
    token_str = (raw_token or "").strip()
    if not token_str or token_str in ("null", "undefined"):
        raise HTTPException(status_code=401, detail="Authentication required.")
    try:
        payload = jwt.decode(
            token_str,
            JWT_SECRET_KEY,
            algorithms=JWT_ALLOWED_ALGORITHMS,
            options={
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iss": False,
                "verify_aud": False,
            },
        )
    except (jwt.PyJWTError, ValueError, TypeError):
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token.")

    if "iss" in payload and payload.get("iss") != JWT_ISSUER:
        raise HTTPException(status_code=401, detail="Invalid authentication token issuer.")
    if "aud" in payload:
        aud_val = payload.get("aud")
        if isinstance(aud_val, list):
            if JWT_AUDIENCE not in aud_val:
                raise HTTPException(status_code=401, detail="Invalid authentication token audience.")
        elif aud_val != JWT_AUDIENCE:
            raise HTTPException(status_code=401, detail="Invalid authentication token audience.")

    user_id = payload.get("sub")
    role = payload.get("role")
    try:
        uid_int = int(user_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    if role not in ("patient", "hospital", "admin"):
        raise HTTPException(status_code=401, detail="Invalid authentication token.")
    return payload


def _resolve_hospital_account_role(staff_id, staff_role: Optional[str] = None) -> str:
    if staff_id is None:
        return "hospital_owner"
    if str(staff_role or "").strip().lower() == "branch_manager":
        return "branch_manager"
    return "hospital_staff"


def get_hospital_account_role(user: Optional[dict]) -> str:
    """Resolve effective hospital account role from an authenticated actor dict."""
    if not user:
        return "hospital_staff"
    return user.get("account_role") or _resolve_hospital_account_role(
        user.get("staff_id"), user.get("staff_role")
    )


def _verify_active_actor_and_session(payload: dict, db: Optional[Session] = None) -> dict:
    """Verifies session revocation (`sid`) and active database standing/role for persisted accounts."""
    user_id = int(payload["sub"])
    role = payload["role"]
    sid = payload.get("sid")
    staff_id = payload.get("staff_id")
    staff_role = payload.get("staff_role")
    admin_role = payload.get("admin_role")
    permissions = payload.get("permissions")
    organization_id = payload.get("organization_id")
    branch_id = payload.get("branch_id")
    can_manage_staff = False if staff_id is not None else True
    can_view_branch_reports = True if staff_id is None else False
    can_view_finance = False if staff_id is not None else True
    staff_user_id = user_id

    resolved_email = payload.get("email")
    own_db = not hasattr(db, "query")
    db_session = db if not own_db else SessionLocal()
    try:
        if sid is not None:
            try:
                sid_int = int(sid)
            except (TypeError, ValueError):
                raise HTTPException(status_code=401, detail="Invalid session reference.")
            sess = db_session.query(UserSession).filter(UserSession.id == sid_int).first()
            if not sess or sess.is_revoked or sess.user_id != user_id or sess.role != role:
                raise HTTPException(status_code=401, detail="Session has been revoked or expired. Please log in again.")
            if sess.expires_at and sess.expires_at < datetime.utcnow():
                raise HTTPException(status_code=401, detail="Session has expired. Please log in again.")

        if role == "patient":
            pat = db_session.query(Patient).filter(Patient.id == user_id).first()
            if pat:
                if getattr(pat, "is_deleted", False):
                    raise HTTPException(status_code=401, detail="Patient account has been deactivated.")
                if str(getattr(pat, "account_status", "") or "").upper() in ("SUSPENDED", "ARCHIVED", "DEACTIVATED"):
                    raise HTTPException(status_code=403, detail="Patient account is suspended or deactivated.")
                if not resolved_email and getattr(pat, "email", None):
                    resolved_email = pat.email
            elif sid is not None or dist_cache_get(f"deleted_patient:{user_id}", db=db_session):
                raise HTTPException(status_code=401, detail="Patient account has been deactivated.")
        elif role == "hospital":
            hosp = db_session.query(Hospital).filter(Hospital.id == user_id).first()
            if hosp:
                if getattr(hosp, "is_deleted", False) or str(getattr(hosp, "account_status", "ACTIVE") or "").upper() in ("SUSPENDED", "DEACTIVATED"):
                    raise HTTPException(status_code=401, detail="Hospital account has been deactivated.")
                if str(getattr(hosp, "approval_status", "") or "").upper() in ("SUSPENDED", "REJECTED"):
                    raise HTTPException(status_code=403, detail="Hospital account is suspended or not approved.")
                if organization_id is None:
                    organization_id = getattr(hosp, "organization_id", None)
                if not resolved_email and getattr(hosp, "email", None):
                    resolved_email = hosp.email
            elif sid is not None:
                raise HTTPException(status_code=401, detail="Hospital account has been deactivated.")
            if staff_id is not None:
                try:
                    staff_int = int(staff_id)
                except (TypeError, ValueError):
                    raise HTTPException(status_code=401, detail="Invalid staff token.")
                staff = db_session.query(HospitalStaff).filter(HospitalStaff.id == staff_int).first()
                if staff:
                    if staff.hospital_id != user_id or not getattr(staff, "is_active", True):
                        raise HTTPException(status_code=403, detail="Staff account is inactive or unauthorized.")
                    staff_role = staff.role or staff_role
                    organization_id = getattr(staff, "organization_id", None) or organization_id
                    staff_user_id = getattr(staff, "user_id", None) or staff.id
                    if getattr(staff, "branch_id", None) is not None:
                        assigned_br = db_session.query(HospitalBranch).filter(
                            HospitalBranch.id == staff.branch_id,
                            HospitalBranch.hospital_id == user_id,
                        ).first()
                        if not assigned_br or not getattr(assigned_br, "is_active", True):
                            raise HTTPException(status_code=403, detail="Assigned hospital branch is inactive or unauthorized.")
                        branch_id = assigned_br.id
                    else:
                        prim_br = db_session.query(HospitalBranch).filter(
                            HospitalBranch.hospital_id == user_id,
                            HospitalBranch.is_active == True,
                        ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).first()
                        if prim_br:
                            branch_id = prim_br.id
                    can_manage_staff = bool(getattr(staff, "can_manage_staff", False)) and (_resolve_hospital_account_role(staff_id, staff_role) == "branch_manager")
                    can_view_branch_reports = bool(getattr(staff, "can_view_branch_reports", True)) and (_resolve_hospital_account_role(staff_id, staff_role) == "branch_manager")
                    can_view_finance = bool(getattr(staff, "can_view_finance", False)) and (_resolve_hospital_account_role(staff_id, staff_role) == "branch_manager")
                    if getattr(staff, "permissions_json", None):
                        try:
                            permissions = json.loads(staff.permissions_json)
                        except Exception:
                            pass
                    if getattr(staff, "email", None):
                        resolved_email = staff.email
                elif sid is not None:
                    raise HTTPException(status_code=403, detail="Staff account is inactive or unauthorized.")
        elif role == "admin":
            adm = db_session.query(Admin).filter(Admin.id == user_id).first()
            if adm:
                if getattr(adm, "is_deleted", False) or not getattr(adm, "is_active", True):
                    raise HTTPException(status_code=403, detail="Admin account is inactive or suspended.")
                if getattr(adm, "role", None):
                    admin_role = adm.role
                if getattr(adm, "permissions_json", None):
                    try:
                        permissions = json.loads(adm.permissions_json)
                    except Exception:
                        permissions = None
                if not permissions:
                    permissions = ADMIN_ROLE_DEFAULTS.get((admin_role or "superadmin").strip().lower(), [])
                if not resolved_email and getattr(adm, "email", None):
                    resolved_email = adm.email
            elif sid is not None:
                raise HTTPException(status_code=403, detail="Admin account is inactive or suspended.")
    finally:
        if own_db:
            db_session.close()

    resolved_account_role = _resolve_hospital_account_role(staff_id, staff_role) if role == "hospital" else role
    actor = {
        "user_id": user_id,
        "actor_user_id": staff_user_id if role == "hospital" else user_id,
        "role": role,
        "account_role": resolved_account_role,
        "organization_id": organization_id,
        "branch_id": branch_id,
        "sid": sid,
        "staff_id": staff_id,
        "staff_role": staff_role,
        "can_manage_staff": can_manage_staff,
        "can_view_branch_reports": can_view_branch_reports,
        "can_view_finance": can_view_finance,
        "admin_role": admin_role,
        "permissions": permissions,
    }
    if resolved_email:
        actor["email"] = resolved_email
    if payload.get("name"):
        actor["name"] = payload.get("name")
    return actor


def get_document_auth_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    token: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> dict:
    raw_token = None
    if credentials and credentials.credentials:
        raw_token = credentials.credentials.strip()
    elif token:
        raw_token = token.strip()

    if not raw_token or raw_token in ("null", "undefined", ""):
        raise HTTPException(
            status_code=401,
            detail="Authentication required: Please provide a valid authorization token to access medical documents."
        )

    payload = verify_and_decode_jwt(raw_token)
    actor = _verify_active_actor_and_session(payload, db=db)
    return actor


def create_access_token(user_id: int, role: str, extra_claims: Optional[dict] = None) -> str:
    if not JWT_SECRET_KEY:
        raise HTTPException(
            status_code=500,
            detail="JWT authentication is not configured."
        )

    expire_minutes = JWT_ACCESS_TOKEN_EXPIRE_MINUTES
    if role == "patient":
        expire_minutes = max(expire_minutes, 60 * 24 * 7)  # 7-day session for patients on web/mobile

    now = datetime.utcnow()
    expire = now + timedelta(minutes=expire_minutes)

    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": expire,
        "jti": secrets.token_hex(12),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
    }
    if extra_claims:
        for k, v in extra_claims.items():
            if k not in ("sub", "role", "exp", "iat", "iss", "aud", "jti"):
                payload[k] = v

    return jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM
    )


def decode_access_token(token: str) -> dict:
    return verify_and_decode_jwt(token)


def hash_refresh_token(token: str) -> str:
    """Computes a SHA-256 digest of raw refresh token for safe database persistence."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_user_session(
    db: Session,
    user_id: int,
    role: str,
    request: Optional[Request] = None,
    extra_claims: Optional[dict] = None,
) -> tuple[str, str, UserSession]:
    """Issues a new short-lived access token (bound to sid) and rotatable refresh token (QA-AUTH-001)."""
    raw_refresh_token = secrets.token_urlsafe(48)
    token_hash = hash_refresh_token(raw_refresh_token)

    client_ip = request.client.host if (request and request.client) else "unknown"
    base_device_info = (request.headers.get("user-agent") or "unknown") if request else "unknown"
    merged_claims = dict(extra_claims or {})
    if role == "hospital":
        if merged_claims.get("staff_id") is not None:
            merged_claims["account_role"] = _resolve_hospital_account_role(
                merged_claims.get("staff_id"),
                merged_claims.get("staff_role"),
            )
            staff_tag = f" | staff:{int(merged_claims['staff_id'])}"
            device_info = f"{base_device_info[:max(0, 250 - len(staff_tag))]}{staff_tag}"
        else:
            merged_claims.setdefault("account_role", "hospital_owner")
            device_info = base_device_info[:250]
    else:
        device_info = base_device_info[:250]
    expires_at = datetime.utcnow() + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)

    session = UserSession(
        user_id=user_id,
        role=role,
        refresh_token_hash=token_hash,
        device_info=device_info,
        ip_address=client_ip,
        is_revoked=False,
        created_at=datetime.utcnow(),
        last_active=datetime.utcnow(),
        expires_at=expires_at,
    )
    db.add(session)
    db.flush()

    merged_claims["sid"] = session.id
    access_token = create_access_token(user_id=user_id, role=role, extra_claims=merged_claims)

    db.commit()
    db.refresh(session)
    return access_token, raw_refresh_token, session


def rotate_user_session(
    db: Session,
    raw_refresh_token: str,
    request: Optional[Request] = None,
) -> tuple[str, str]:
    """Validates refresh token strictly, detects token reuse/theft immediately, invalidates current token, and issues fresh pair."""
    token_hash = hash_refresh_token(raw_refresh_token.strip())
    session = (
        db.query(UserSession)
        .filter(UserSession.refresh_token_hash == token_hash)
        .first()
    )

    if not session:
        raise HTTPException(status_code=401, detail="Invalid refresh token.")

    # REUSE DETECTION: If this refresh token was already revoked, immediately revoke active sessions for this specific actor
    if session.is_revoked:
        reuse_q = db.query(UserSession).filter(
            UserSession.user_id == session.user_id,
            UserSession.role == session.role,
            UserSession.is_revoked == False,
        )
        if session.role == "hospital":
            staff_reuse_match = re.search(r"\| staff:(\d+)$", session.device_info or "")
            if staff_reuse_match:
                reuse_q = reuse_q.filter(UserSession.device_info.like(f"%| staff:{int(staff_reuse_match.group(1))}"))
            else:
                reuse_q = reuse_q.filter(
                    or_(
                        ~UserSession.device_info.like("%| staff:%"),
                        UserSession.device_info.is_(None),
                    )
                )
        reuse_q.update({"is_revoked": True}, synchronize_session=False)
        db.commit()
        raise HTTPException(
            status_code=401,
            detail="Refresh token reuse detected. All active sessions have been revoked for your security. Please log in again.",
        )

    if session.expires_at < datetime.utcnow():
        session.is_revoked = True
        db.commit()
        raise HTTPException(
            status_code=401,
            detail="Refresh token has expired. Please log in again.",
        )

    refresh_extra_claims = None
    if session.role == "hospital":
        hosp = db.query(Hospital).filter(Hospital.id == session.user_id).first()
        if not hosp or getattr(hosp, "is_deleted", False) or getattr(hosp, "account_status", "ACTIVE") in ("SUSPENDED", "DEACTIVATED"):
            session.is_revoked = True
            db.commit()
            raise HTTPException(status_code=403, detail="Hospital account is inactive or suspended.")
        staff_match = re.search(r"\| staff:(\d+)$", session.device_info or "")
        if staff_match:
            staff = db.query(HospitalStaff).filter(HospitalStaff.id == int(staff_match.group(1))).first()
            if not staff or int(staff.hospital_id) != int(session.user_id) or not getattr(staff, "is_active", True):
                session.is_revoked = True
                db.commit()
                raise HTTPException(status_code=403, detail="Staff account is inactive or unauthorized.")
            try:
                staff_perms = json.loads(staff.permissions_json or "[]")
            except Exception:
                staff_perms = ["queue", "patients", "support"]
            resolved_acc_role = _resolve_hospital_account_role(staff.id, staff.role)
            refresh_extra_claims = {
                "staff_id": staff.id,
                "staff_role": staff.role,
                "staff_name": staff.full_name,
                "permissions": staff_perms,
                "account_role": resolved_acc_role,
                "organization_id": getattr(staff, "organization_id", None) or getattr(hosp, "organization_id", None),
                "branch_id": getattr(staff, "branch_id", None),
            }
        else:
            refresh_extra_claims = {
                "account_role": "hospital_owner",
                "organization_id": getattr(hosp, "organization_id", None),
            }
    elif session.role == "admin":
        adm = db.query(Admin).filter(Admin.id == session.user_id).first()
        if not adm or getattr(adm, "is_deleted", False) or not getattr(adm, "is_active", True):
            session.is_revoked = True
            db.commit()
            raise HTTPException(status_code=403, detail="Admin account is inactive or suspended.")
        adm_role = (getattr(adm, "role", None) or "superadmin").strip().lower()
        try:
            adm_perms = json.loads(adm.permissions_json) if getattr(adm, "permissions_json", None) else None
        except Exception:
            adm_perms = None
        if not adm_perms:
            adm_perms = ADMIN_ROLE_DEFAULTS.get(adm_role, [])
        refresh_extra_claims = {
            "admin_role": adm_role,
            "permissions": adm_perms,
        }
    elif session.role == "patient":
        pat = db.query(Patient).filter(Patient.id == session.user_id).first()
        if not pat or getattr(pat, "is_deleted", False) or str(getattr(pat, "account_status", "") or "").upper() in ("SUSPENDED", "ARCHIVED", "DEACTIVATED"):
            session.is_revoked = True
            db.commit()
            raise HTTPException(status_code=401, detail="Patient account has been deactivated.")

    # Invalidate current token (one-time use rotation)
    session.is_revoked = True
    session.last_active = datetime.utcnow()

    # Issue a fresh pair bound to the newly created session ID
    new_access, new_refresh, new_session = create_user_session(
        db=db,
        user_id=session.user_id,
        role=session.role,
        request=request,
        extra_claims=refresh_extra_claims,
    )
    return new_access, new_refresh


def revoke_user_session_by_token(db: Session, raw_refresh_token: str) -> bool:
    """Marks a single session as revoked using its refresh token."""
    token_hash = hash_refresh_token(raw_refresh_token.strip())
    session = (
        db.query(UserSession)
        .filter(UserSession.refresh_token_hash == token_hash)
        .first()
    )
    if session:
        session.is_revoked = True
        session.last_active = datetime.utcnow()
        db.commit()
        return True
    return False


def revoke_all_user_sessions(
    db: Session,
    user_id: int,
    role: str,
    staff_id: Optional[int] = None,
) -> int:
    """Invalidates all active sessions for a specific user/staff actor upon logout-all or password change."""
    q = db.query(UserSession).filter(
        UserSession.user_id == user_id,
        UserSession.role == role,
        UserSession.is_revoked == False,
    )
    if role == "hospital" and staff_id is not None:
        q = q.filter(UserSession.device_info.like(f"%| staff:{int(staff_id)}"))
    count = q.update({"is_revoked": True}, synchronize_session=False)
    db.commit()
    return count


def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    db: Session = Depends(get_db),
) -> Optional[dict]:
    if not JWT_SECRET_KEY or not credentials or not credentials.credentials:
        return None
    token = credentials.credentials.strip()
    if token in ("null", "undefined", ""):
        raise HTTPException(
            status_code=401,
            detail="Authentication required: Please log in."
        )
    try:
        payload = verify_and_decode_jwt(token)
        return _verify_active_actor_and_session(payload, db=db)
    except HTTPException:
        return None


def get_optional_auth_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    token: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> Optional[dict]:
    """Resolves optional user strictly from Bearer header credentials or token query param."""
    raw_token = None
    if credentials and getattr(credentials, "credentials", None):
        raw_token = credentials.credentials.strip()
    elif token:
        raw_token = token.strip()
    if not raw_token or not JWT_SECRET_KEY:
        return None
    try:
        payload = verify_and_decode_jwt(raw_token)
        return _verify_active_actor_and_session(payload, db=db)
    except HTTPException:
        return None


def normalize_phone_last10(phone: Optional[str]) -> str:
    """Normalizes phone string to terminal 10 digits for accurate matching."""
    if not phone:
        return ""
    digits = re.sub(r'\D', '', str(phone))
    return digits[-10:] if len(digits) >= 10 else digits


def mask_patient_name(name: Optional[str]) -> str:
    """Safely masks patient name for public display screens (e.g. 'Ra**** M****')."""
    if not name or not str(name).strip():
        return "Patient"
    parts = str(name).strip().split()
    masked_parts = []
    for part in parts:
        clean = part.strip()
        if len(clean) <= 2:
            masked_parts.append(clean[0] + "*")
        elif len(clean) <= 4:
            masked_parts.append(clean[0] + "**" + clean[-1])
        else:
            masked_parts.append(clean[:2] + "****" + clean[-1])
    return " ".join(masked_parts)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
):
    if not JWT_SECRET_KEY:
        raise HTTPException(
            status_code=500,
            detail="JWT authentication is not configured."
        )

    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=401,
            detail="Authentication required."
        )

    payload = verify_and_decode_jwt(credentials.credentials.strip())
    return _verify_active_actor_and_session(payload, db=db)


def require_role(required_role: str):
    def role_checker(
        current_user: dict = Depends(get_current_user),
    ):
        if current_user["role"] != required_role:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to access this resource."
            )

        return current_user

    return role_checker


def require_hospital_owner(
    current_user: dict = Depends(require_role("hospital")),
):
    """Restricts owner-only endpoints so hospital staff and branch manager accounts receive HTTP 403."""
    if current_user.get("staff_id") is not None:
        raise HTTPException(
            status_code=403,
            detail="Hospital Owner permission required. Staff and Branch Manager accounts cannot perform this action.",
        )
    return current_user


def require_hospital_owner_or_branch_manager(
    current_user: dict = Depends(require_role("hospital")),
):
    """Allows Main Owner or Branch Manager; blocks regular hospital_staff accounts with HTTP 403."""
    acc_role = current_user.get("account_role") or _resolve_hospital_account_role(
        current_user.get("staff_id"), current_user.get("staff_role")
    )
    if acc_role not in ("hospital_owner", "branch_manager"):
        raise HTTPException(
            status_code=403,
            detail="Hospital Owner or Branch Manager permission required.",
        )
    return current_user


def resolve_hospital_branch_scope(
    db: Session,
    current_user: dict,
    requested_branch_id: Optional[int] = None,
    require_branch_for_non_owner: bool = True,
) -> Optional[int]:
    """
    Backend-enforced branch authorization helper.
    - hospital_owner: may omit branch_id (returns None = all org branches) or specify any active branch of their org.
    - branch_manager / hospital_staff: locked strictly to their assigned branch_id; passing any other branch_id raises HTTP 403.
    """
    hid = int(current_user["user_id"])
    acc_role = current_user.get("account_role") or _resolve_hospital_account_role(
        current_user.get("staff_id"), current_user.get("staff_role")
    )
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
            raise HTTPException(status_code=403, detail="Unauthorized to access another organization's branch.")
        return int(br.id)

    assigned_bid = current_user.get("branch_id")
    if assigned_bid is None:
        prim = db.query(HospitalBranch).filter(
            HospitalBranch.hospital_id == hid,
            HospitalBranch.is_active == True,
        ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).first()
        if prim:
            assigned_bid = prim.id
        elif require_branch_for_non_owner:
            raise HTTPException(status_code=403, detail="No active branch is assigned to your account.")

    if requested_branch_id is not None and assigned_bid is not None and int(requested_branch_id) != int(assigned_bid):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to access another branch's resources.",
        )
    return int(assigned_bid) if assigned_bid is not None else None


def check_branch_entity_access(
    db: Session,
    current_user: dict,
    entity_branch_id: Optional[int],
    *,
    org_wide_owner_only: bool = False,
) -> Optional[int]:
    """
    Validates branch access against an existing entity whose branch_id may be None (legacy/org-wide).
    Prevents branch_manager / hospital_staff from mutating org-wide records or another branch's unlinked records.
    """
    acc_role = current_user.get("account_role") or _resolve_hospital_account_role(
        current_user.get("staff_id"), current_user.get("staff_role")
    )
    if acc_role == "hospital_owner":
        return resolve_hospital_branch_scope(db, current_user, entity_branch_id)
    assigned_bid = resolve_hospital_branch_scope(db, current_user, None)
    if entity_branch_id is None:
        if org_wide_owner_only or not _is_primary_branch(db, assigned_bid):
            raise HTTPException(
                status_code=403,
                detail="Only the Hospital Owner can modify organization-wide records.",
            )
        return assigned_bid
    if int(entity_branch_id) != int(assigned_bid):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to access another branch's resources.",
        )
    return assigned_bid


def _is_primary_branch(db: Session, branch_id: Optional[int]) -> bool:
    if branch_id is None:
        return False
    br = db.query(HospitalBranch).filter(HospitalBranch.id == int(branch_id)).first()
    return bool(br and br.is_primary)


def _branch_filter_clause(db: Session, model, branch_id: int):
    if _is_primary_branch(db, branch_id):
        return or_(model.branch_id == int(branch_id), model.branch_id.is_(None))
    return model.branch_id == int(branch_id)

# Check configuration without displaying secret values
print("Environment file exists:", ENV_FILE.is_file())
print("Razorpay Key ID loaded:", bool(RAZORPAY_KEY_ID))
print("Razorpay Key Secret loaded:", bool(RAZORPAY_KEY_SECRET))
print("Google Client ID loaded:", bool(GOOGLE_CLIENT_ID))


# ============================================================
# SETTINGS
# ============================================================

PLATFORM_FEE = 10

PLATFORM_NAME = "Q-Arovia"

# ============================================================
# HOSPITAL CERTIFICATE UPLOAD
# ============================================================

UPLOAD_DIR = os.path.join(
    os.path.dirname(__file__),
    "uploads",
    "hospital_certificates",
)

os.makedirs(
    UPLOAD_DIR,
    exist_ok=True,
)

ALLOWED_CERTIFICATE_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
}

MAX_CERTIFICATE_SIZE = 10 * 1024 * 1024  # 10 MB

# Public hospital photos used on the patient browsing cards.
HOSPITAL_PHOTO_DIR = os.path.join(
    os.path.dirname(__file__),
    "uploads",
    "hospital_photos",
)
os.makedirs(HOSPITAL_PHOTO_DIR, exist_ok=True)

ALLOWED_HOSPITAL_PHOTO_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
MAX_HOSPITAL_PHOTO_SIZE = 5 * 1024 * 1024  # 5 MB

# Public doctor photos used on patient browsing cards.
DOCTOR_PHOTO_DIR = os.path.join(
    os.path.dirname(__file__),
    "uploads",
    "doctor_photos",
)
os.makedirs(DOCTOR_PHOTO_DIR, exist_ok=True)

ALLOWED_DOCTOR_PHOTO_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
MAX_DOCTOR_PHOTO_SIZE = 5 * 1024 * 1024  # 5 MB

# Public hospital advertisement videos & banners
HOSPITAL_AD_DIR = os.path.join(
    os.path.dirname(__file__),
    "uploads",
    "hospital_ads",
)
os.makedirs(HOSPITAL_AD_DIR, exist_ok=True)
HOSPITAL_AD_VIDEO_DIR = os.path.join(HOSPITAL_AD_DIR, "videos")
os.makedirs(HOSPITAL_AD_VIDEO_DIR, exist_ok=True)
HOSPITAL_AD_FEE = 999.0  # INR 999 for 30-day banner placement
HOSPITAL_VIDEO_AD_FEE = 1999.0  # INR 1999 for 30-day video spotlight placement
ALLOWED_AD_VIDEO_TYPES = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/ogg": ".ogv",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
}
MAX_AD_VIDEO_SIZE = 30 * 1024 * 1024  # 30 MB

# ============================================================
# MEDICAL DOCUMENTS STORAGE
# ============================================================
MEDICAL_DOCUMENTS_DIR = os.path.join(
    os.path.dirname(__file__),
    "uploads",
    "medical_documents",
)
os.makedirs(MEDICAL_DOCUMENTS_DIR, exist_ok=True)
ALLOWED_DOCUMENT_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
ALLOWED_DOCUMENT_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/png",
    "image/jpg",
}
MAX_DOCUMENT_SIZE = 15 * 1024 * 1024  # 15 MB per file


def format_file_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    else:
        return f"{size_bytes / (1024 * 1024):.1f} MB"





# ============================================================
# PASSWORD HASHING
# ============================================================

pwd_context = CryptContext(
    schemes=["bcrypt"],
    deprecated="auto",
)


def hash_password(password: str):

    return pwd_context.hash(password)


def verify_password(
    password: str,
    hashed_password: str,
):

    try:

        return pwd_context.verify(
            password,
            hashed_password,
        )

    except Exception:

        return False


# ============================================================
# RAZORPAY
# ============================================================

razorpay_client = None

if (
    RAZORPAY_KEY_ID
    and RAZORPAY_KEY_SECRET
    and RAZORPAY_KEY_ID != "YOUR_RAZORPAY_KEY_ID"
    and RAZORPAY_KEY_SECRET != "YOUR_RAZORPAY_KEY_SECRET"
):

    razorpay_client = razorpay.Client(
        auth=(
            RAZORPAY_KEY_ID,
            RAZORPAY_KEY_SECRET,
        )
    )



# ============================================================
# FASTAPI
# ============================================================

_IS_PROD_RUNTIME = (
    (os.getenv("RENDER") or "").strip().lower() in ("true", "1", "yes")
    or (os.getenv("ENVIRONMENT") or "").strip().lower() in ("production", "prod")
    or (os.getenv("DISABLE_DOCS") or "").strip().lower() in ("true", "1", "yes")
)
_ENABLE_API_DOCS = (os.getenv("ENABLE_DOCS") or "").strip().lower() in ("true", "1", "yes") or (not _IS_PROD_RUNTIME)

app = FastAPI(
    title="Q-Arovia API",
    version="11.0.0",
    docs_url="/docs" if _ENABLE_API_DOCS else None,
    redoc_url="/redoc" if _ENABLE_API_DOCS else None,
    openapi_url="/openapi.json" if _ENABLE_API_DOCS else None,
)
# Keep hospital certificates in a private folder.
# Do not expose certificates through a public static URL.
CERTIFICATE_DIR = os.path.join(
    os.path.dirname(__file__),
    "uploads",
    "hospital_certificates",
)

os.makedirs(CERTIFICATE_DIR, exist_ok=True)

PATIENT_STATIC_DIR = os.path.join(os.path.dirname(__file__), "patient")
if not os.path.exists(PATIENT_STATIC_DIR):
    PATIENT_STATIC_DIR = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "patient")
    )
HOSPITAL_STATIC_DIR = os.path.join(os.path.dirname(__file__), "hospital")
if not os.path.exists(HOSPITAL_STATIC_DIR):
    HOSPITAL_STATIC_DIR = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "hospital")
    )
ADMIN_STATIC_DIR = os.path.join(os.path.dirname(__file__), "admin")
if not os.path.exists(ADMIN_STATIC_DIR):
    ADMIN_STATIC_DIR = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "admin")
    )


# ============================================================
# CORS
# ============================================================

ALLOWED_ORIGINS = [
    "https://carepath-patient-mx5v.vercel.app",
    "https://carepath-admin.vercel.app",
    "https://carepath-hospital-ten.vercel.app",
    "https://patient-mx5v.vercel.app",
    "https://hospital-ten.vercel.app",
    "https://q-arovia-hospital.vercel.app",
    "https://q-arovia-patient.vercel.app",
    "https://q-arovia-admin.vercel.app",
    "http://localhost",
    "https://localhost",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "capacitor://localhost",
    "ionic://localhost",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=r"^https:\/\/(q-arovia-[a-z0-9-]+|qarovia-[a-z0-9-]+|carepath-[a-z0-9-]+|hospital-ten|patient-mx5v)\.vercel\.app$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_ACTIVITY_LOG_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="activity-log")


def _persist_api_activity_log_sync(
    actor_role: Optional[str],
    actor_id: Optional[int],
    method: str,
    path: str,
    status_code: int,
    ip_address: str,
    duration_ms: float,
) -> None:
    s_log = SessionLocal()
    try:
        s_log.add(
            ApiActivityLog(
                actor_role=actor_role,
                actor_id=actor_id,
                method=method,
                path=path,
                status_code=status_code,
                ip_address=ip_address,
                duration_ms=duration_ms,
            )
        )
        s_log.commit()
    except Exception:
        try:
            s_log.rollback()
        except Exception:
            pass
    finally:
        s_log.close()


@app.middleware("http")
async def add_security_headers_middleware(request: Request, call_next):
    """Applies defensive HTTP security headers and asynchronously logs mutating API activity (QA-SEC-005)."""
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Permissions-Policy"] = "camera=(self), microphone=(self), geolocation=(self)"

    req_path = request.url.path or ""
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and req_path.startswith(
        ("/admin/", "/hospital/", "/hospital-staff/", "/patient/", "/patients/", "/hospitals/", "/payments/", "/auth/")
    ):
        try:
            actor_role, actor_id = None, None
            auth_h = request.headers.get("authorization") or ""
            if auth_h.lower().startswith("bearer ") and JWT_SECRET_KEY:
                raw_t = auth_h.split(" ", 1)[1].strip()
                dec = verify_and_decode_jwt(raw_t)
                actor_role = dec.get("role")
                sub = dec.get("sub")
                actor_id = int(sub) if sub and str(sub).isdigit() else None
            dur_ms = round((time.perf_counter() - started) * 1000.0, 2)
            _ACTIVITY_LOG_EXECUTOR.submit(
                _persist_api_activity_log_sync,
                actor_role,
                actor_id,
                request.method[:16],
                req_path[:255],
                int(response.status_code),
                (request.client.host if request.client else "unknown")[:64],
                dur_ms,
            )
        except Exception:
            pass
    return response

def is_trusted_cors_origin(origin: Optional[str]) -> bool:
    if not origin or origin == "null":
        return False
    if origin in ALLOWED_ORIGINS:
        return True
    if re.match(r"^https:\/\/(q-arovia-[a-z0-9-]+|qarovia-[a-z0-9-]+|carepath-[a-z0-9-]+|hospital-ten|patient-mx5v)\.vercel\.app$", origin):
        return True
    return False

def get_cors_headers(request: Request) -> dict:
    origin = request.headers.get("origin")
    headers = {
        "Access-Control-Allow-Methods": "DELETE, GET, HEAD, OPTIONS, PATCH, POST, PUT",
        "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept, Origin, X-Requested-With",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "SAMEORIGIN",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains; preload",
        "X-XSS-Protection": "1; mode=block",
        "Permissions-Policy": "camera=(self), microphone=(self), geolocation=(self)",
    }
    if is_trusted_cors_origin(origin):
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
    return headers

@app.exception_handler(HTTPException)
async def custom_http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "success": False},
        headers=get_cors_headers(request)
    )

@app.exception_handler(Exception)
async def custom_general_exception_handler(request: Request, exc: Exception):
    logging.exception("Unhandled Server Exception on %s: %s", request.url.path, exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred. Please try again later.", "success": False},
        headers=get_cors_headers(request)
    )

# Module-level cache to track if outbound SMTP sockets (465/587) are blocked by host firewall (e.g. on Render)
_smtp_blocked_until = 0

def send_qarovia_email(
    to_email: str,
    subject: str,
    text: str = "",
    html: str = "",
    body: str = "",
    from_name: str = "Q-Arovia",
    from_email: str = None,
    reply_to: str = None,
) -> bool:
    """
    Universal production-grade email dispatcher for Q-Arovia Healthcare.
    
    Deliverability & Security Standards:
    - Enforces RFC 5322 compliant headers (From, To, Reply-To, Date, Message-ID).
    - Prevents DMARC/SPF failure by prioritizing direct authenticated SMTP for @gmail.com addresses.
    - Automatic fast host-port fallback: If cloud firewall blocks raw SMTP ports (465/587),
      gracefully routes immediately through HTTPS Webhook / API on Port 443 without lag.
    - Supports authenticated custom sending domains (SMTP_HOST, RESEND_FROM, BREVO_FROM_EMAIL).
    - Dual logo rendering: Inline MIME Content-ID (CID) for desktop clients + HTTPS CDN fallback.
    - Multi-tier failover: Direct SMTP -> Google Apps Script Webhook (Port 443) -> Resend API -> Brevo API.
    """
    global _smtp_blocked_until
    import os
    import json
    import base64
    import urllib.request
    import logging
    import smtplib
    import time
    import email.utils
    from email.message import EmailMessage

    if not text and body:
        text = body
    if not html:
        html = f"<div style='font-family: -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif; white-space: pre-wrap;'>{text}</div>"

    delivery_errors = []

    # --- 1. SENDER & IDENTITY RESOLUTION ---
    display_name = (from_name or os.getenv("SMTP_FROM_NAME") or "Q-Arovia").strip()
    raw_sender = (
        from_email
        or os.getenv("SMTP_FROM_EMAIL")
        or os.getenv("MAIL_FROM")
        or os.getenv("SMTP_EMAIL")
        or "mangarajesh58@gmail.com"
    ).strip()

    # Extract clean email address if raw_sender contains angle brackets
    _, clean_from_email = email.utils.parseaddr(raw_sender)
    if not clean_from_email:
        clean_from_email = raw_sender

    formatted_from = email.utils.formataddr((display_name, clean_from_email))
    support_email = (reply_to or os.getenv("SUPPORT_EMAIL") or clean_from_email or "qaroviahealthcare@gmail.com").strip()
    if reply_to and reply_to.strip():
        formatted_reply_to = email.utils.formataddr((display_name, reply_to.strip()))
    else:
        # Default Reply-To directly to the authenticated sender address to eliminate
        # the high-penalty 'FREEMAIL_FROM_DIFFERENT_REPLYTO' phishing heuristic in Gmail/Yahoo
        formatted_reply_to = formatted_from
    sender_domain = clean_from_email.split("@")[-1].strip() if "@" in clean_from_email else "gmail.com"

    # Locate official Q-Arovia logo asset on disk
    logo_bytes = None
    possible_logo_paths = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "patient", "qarovia-ai-small.png")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "admin", "qarovia-ai-small.png")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "hospital", "qarovia-ai-small.png")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "qarovia-ai-small.png")),
    ]
    for p in possible_logo_paths:
        if os.path.exists(p):
            try:
                with open(p, "rb") as f_logo:
                    logo_bytes = f_logo.read()
                break
            except Exception:
                pass

    # Hosted CDN fallback for Web APIs and clients that block CID images
    cdn_logo_url = "https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png"
    api_html = html.replace("cid:qarovia_logo", cdn_logo_url) if "cid:qarovia_logo" in html else html

    # --- 2. BUILD RFC 5322 STANDARDS-COMPLIANT EMAIL MESSAGE ---
    def build_mime_message():
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = formatted_from
        msg["To"] = to_email
        msg["Reply-To"] = formatted_reply_to
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain=sender_domain)
        msg["MIME-Version"] = "1.0"
        msg["X-Priority"] = "3"
        msg["Importance"] = "Normal"

        # Plain-text primary content
        msg.set_content(text)

        # HTML alternative content
        msg.add_alternative(html, subtype="html")

        # Attach inline logo CID if present in HTML and file is on disk
        if logo_bytes and "cid:qarovia_logo" in html:
            try:
                msg.get_payload()[1].add_related(
                    logo_bytes,
                    maintype="image",
                    subtype="png",
                    cid="<qarovia_logo>",
                    disposition="inline",
                    filename="qarovia-ai-small.png",
                )
            except Exception as cid_err:
                logging.warning("Could not attach inline logo CID: %s", cid_err)

        return msg

    # --- CHANNEL PRIORITY LOGIC ---
    smtp_host = (
        os.getenv("SMTP_HOST")
        or ("smtp.gmail.com" if clean_from_email.endswith("@gmail.com") else "")
    ).strip()
    smtp_user = (os.getenv("SMTP_USER") or os.getenv("SMTP_EMAIL") or "").strip()
    smtp_pass = (os.getenv("SMTP_PASSWORD") or os.getenv("SMTP_APP_PASSWORD") or "").strip()
    is_gmail_sender = clean_from_email.endswith("@gmail.com")

    # --- CHANNEL A: DIRECT SMTP (Port 465 SSL & Port 587 STARTTLS) ---
    # Only attempted if SMTP has not recently failed due to host firewall blocking
    now_ts = time.time()
    if smtp_host and smtp_user and smtp_pass and now_ts > _smtp_blocked_until:
        try:
            msg = build_mime_message()
            # Fast socket timeout (3.5s) to avoid cloud dyno timeouts if port is blocked
            try:
                with smtplib.SMTP_SSL(smtp_host, 465, timeout=3.5) as server:
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
                    logging.info("Q-Arovia email delivered successfully via SMTP (SSL 465) to %s", to_email)
                    return True
            except Exception as e_ssl:
                delivery_errors.append(f"SMTP 465: {e_ssl}")

            # Fallback to Port 587 STARTTLS
            try:
                with smtplib.SMTP(smtp_host, 587, timeout=3.5) as server:
                    server.ehlo()
                    server.starttls()
                    server.ehlo()
                    server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
                    logging.info("Q-Arovia email delivered successfully via SMTP (STARTTLS 587) to %s", to_email)
                    return True
            except Exception as e_tls:
                delivery_errors.append(f"SMTP 587: {e_tls}")
                # If both SSL and TLS failed with connection/timeout errors, mark host as SMTP-blocked for 5 minutes
                _smtp_blocked_until = time.time() + 300
                logging.info("Host outbound SMTP restricted. Switching to HTTPS Webhook delivery for next 5 minutes.")
        except Exception as smtp_prep_err:
            delivery_errors.append(f"SMTP Prep: {smtp_prep_err}")

    # --- CHANNEL B: GOOGLE APPS SCRIPT WEBHOOK (Port 443 HTTPS - Ultra-Reliable Cloud Egress) ---
    webhook_url = (
        os.getenv("GMAIL_WEBHOOK_URL")
        or os.getenv("EMAIL_WEBHOOK_URL")
        or "https://script.google.com/macros/s/AKfycbxYV2k-rjBmqPZgXf71sh9mwwXyrifEIR-HhbTvk4Lk1X55UFuVx4d1iToqsNO7JqZr/exec"
    ).strip()
    if webhook_url:
        try:
            payload = json.dumps({
                "to": to_email,
                "subject": subject,
                "body": text,
                "html": api_html,
                "from_name": display_name,
            }, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                webhook_url,
                data=payload,
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "User-Agent": "Q-Arovia-Transactional-Mailer/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                resp_bytes = resp.read()
                try:
                    resp_json = json.loads(resp_bytes.decode("utf-8"))
                    if resp_json.get("status") == "success":
                        logging.info("Q-Arovia email delivered successfully via Webhook to %s", to_email)
                        return True
                    else:
                        logging.warning("Gmail Webhook returned: %s", resp_json.get("message"))
                        delivery_errors.append(f"Gmail Webhook: {resp_json.get('message')}")
                except Exception:
                    if resp.status in (200, 201, 302):
                        logging.info("Q-Arovia email delivered successfully via Webhook to %s", to_email)
                        return True
        except Exception as webhook_err:
            logging.warning("Gmail Webhook delivery failed: %s", webhook_err)
            delivery_errors.append(f"Gmail Webhook: {webhook_err}")

    # --- CHANNEL C: RESEND HTTPS API (Port 443) ---
    resend_api_key = (os.getenv("RESEND_API_KEY") or "").strip()
    if resend_api_key:
        try:
            resend_from = (os.getenv("RESEND_FROM") or "").strip()
            if not resend_from:
                if not is_gmail_sender:
                    resend_from = formatted_from
                else:
                    resend_from = f"{display_name} <onboarding@resend.dev>"

            payload = json.dumps({
                "from": resend_from,
                "to": [to_email],
                "subject": subject,
                "html": api_html,
                "text": text,
                "reply_to": support_email,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.resend.com/emails",
                data=payload,
                headers={
                    "Authorization": f"Bearer {resend_api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "Q-Arovia-Transactional-Mailer/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status in (200, 201):
                    logging.info("Q-Arovia email delivered successfully via Resend to %s", to_email)
                    return True
        except Exception as resend_err:
            logging.warning("Resend API delivery failed: %s", resend_err)
            delivery_errors.append(f"Resend API: {resend_err}")

    # --- CHANNEL D: BREVO (Sendinblue) HTTPS API (Port 443) ---
    brevo_key = (os.getenv("BREVO_API_KEY") or os.getenv("SENDINBLUE_API_KEY") or "").strip()
    if brevo_key:
        try:
            brevo_from = (os.getenv("BREVO_FROM_EMAIL") or os.getenv("SMTP_FROM_EMAIL") or clean_from_email).strip()
            payload = json.dumps({
                "sender": {
                    "name": display_name,
                    "email": brevo_from,
                },
                "to": [{"email": to_email}],
                "replyTo": {"email": support_email, "name": "Q-Arovia Support"},
                "subject": subject,
                "htmlContent": api_html,
                "textContent": text,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.brevo.com/v3/smtp/email",
                data=payload,
                headers={
                    "api-key": brevo_key,
                    "Content-Type": "application/json",
                    "User-Agent": "Q-Arovia-Transactional-Mailer/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status in (200, 201, 202):
                    logging.info("Q-Arovia email delivered successfully via Brevo to %s", to_email)
                    return True
        except Exception as brevo_err:
            logging.warning("Brevo API delivery failed: %s", brevo_err)
            delivery_errors.append(f"Brevo API: {brevo_err}")

    err_summary = "; ".join(delivery_errors) if delivery_errors else "No email credentials configured."
    logging.error("All email delivery channels failed for %s: %s", to_email, err_summary)
    return False


def send_otp_email(receiver_email: str, otp: str, purpose: str = "registration"):
    """
    Dispatches a high-deliverability branded OTP verification email for Q-Arovia.
    
    Compliance & Requirements:
    - Subject: 'Your Q-Arovia Verification Code' (Consistent, professional, anti-spam)
    - From Display Name: 'Q-Arovia'
    - Official Logo: Inline MIME CID attachment + HTTPS CDN fallback
    - High-contrast 6-digit monospace verification code
    - Clear 10-minute expiration notice
    - Anti-phishing / security warning
    - Complete RFC 5322 multipart/alternative plain-text fallback
    """
    subject = "Your Q-Arovia Verification Code"

    if purpose == "reset":
        context_title = "Password Reset Request"
        headline_title = "Reset Your Q-Arovia Password"
        intro_text = (
            "We received a request to reset your Q-Arovia account password. "
            "Use the verification code below to securely reset your credentials and access your account."
        )
    else:
        context_title = "Account Registration"
        headline_title = "Verify Your Email Address"
        intro_text = (
            "Thank you for choosing Q-Arovia Healthcare. "
            "Use the verification code below to verify your email address and activate your account."
        )

    # Clean plain-text fallback
    body_text = f"""Q-Arovia Healthcare
==================================================
YOUR VERIFICATION CODE: {otp}
==================================================

Hello,

{intro_text}

Your single-use verification code is: {otp}

This code will expire in 10 minutes.

SECURITY NOTICE:
Never share this verification code with anyone. Q-Arovia staff, healthcare providers, or doctors will never ask for your code or password.

If you did not request this verification code, please ignore this email. Your account remains completely secure.

Need assistance? Contact us at qaroviahealthcare@gmail.com

--
(c) 2026 Q-Arovia Healthcare Technologies. All rights reserved.
Automated transactional security notification. Please do not reply directly to this email.
"""

    # Modern, mobile-responsive HTML email template
    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="X-UA-Compatible" content="IE=edge">
  <title>Your Q-Arovia Verification Code</title>
  <style>
    body, table, td, p, a, li, blockquote {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
    table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; }}
    img {{ -ms-interpolation-mode: bicubic; border: 0; outline: none; text-decoration: none; }}
  </style>
</head>
<body style="margin: 0; padding: 0; background-color: #f8fafc; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased; color: #1e293b;">
  <!-- Hidden Preheader Preview Text -->
  <div style="display: none; max-height: 0px; overflow: hidden; mso-hide: all; font-size: 1px; line-height: 1px; opacity: 0;">
    Your Q-Arovia verification code is {otp}. Valid for 10 minutes.
  </div>

  <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="background-color: #f8fafc; padding: 36px 12px;">
    <tr>
      <td align="center">
        <!-- Main Card Container -->
        <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width: 520px; background-color: #ffffff; border: 1px solid #e2e8f0; border-radius: 16px; overflow: hidden; box-shadow: 0 4px 20px rgba(0, 0, 0, 0.05);">
          
          <!-- Brand Header with Official Logo -->
          <tr>
            <td style="padding: 28px 32px 20px; text-align: center; border-bottom: 1px solid #f1f5f9; background: #ffffff;">
              <table role="presentation" border="0" cellpadding="0" cellspacing="0" align="center" style="margin: 0 auto;">
                <tr>
                  <td style="vertical-align: middle; padding-right: 12px;">
                    <img src="cid:qarovia_logo" alt="Q-Arovia" width="44" height="44" style="display: block; width: 44px; height: 44px; border-radius: 10px; object-fit: cover;" />
                  </td>
                  <td style="vertical-align: middle; text-align: left;">
                    <span style="font-size: 24px; font-weight: 800; color: #0284c7; letter-spacing: -0.5px; line-height: 1.1; display: block;">Q-Arovia</span>
                    <span style="font-size: 12px; font-weight: 600; color: #64748b; letter-spacing: 0.5px; text-transform: uppercase;">Healthcare Platform</span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- Content Body -->
          <tr>
            <td style="padding: 32px 32px 24px;">
              <div style="font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: 1px; color: #0284c7; margin-bottom: 8px;">
                {context_title}
              </div>
              <h1 style="margin: 0 0 16px; font-size: 20px; font-weight: 700; color: #0f172a; line-height: 1.3;">
                {headline_title}
              </h1>
              <p style="margin: 0 0 16px; font-size: 15px; line-height: 1.6; color: #334155;">
                Hello,
              </p>
              <p style="margin: 0 0 24px; font-size: 15px; line-height: 1.6; color: #334155;">
                {intro_text}
              </p>

              <!-- OTP Code Display Card -->
              <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="margin: 24px 0; background: #f0f9ff; border: 2px dashed #0284c7; border-radius: 12px; text-align: center;">
                <tr>
                  <td style="padding: 24px 16px;">
                    <div style="font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 1.5px; color: #0369a1; margin-bottom: 8px;">
                      Verification Code
                    </div>
                    <div style="font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, Courier, monospace; font-size: 36px; font-weight: 800; letter-spacing: 8px; color: #0284c7; padding-left: 8px;">
                      {otp}
                    </div>
                    <div style="margin-top: 10px; font-size: 13px; font-weight: 600; color: #0369a1;">
                      Expires in 10 minutes
                    </div>
                  </td>
                </tr>
              </table>

              <!-- Security Warning Box -->
              <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="background-color: #fef2f2; border-left: 4px solid #ef4444; border-radius: 6px; margin: 24px 0 16px;">
                <tr>
                  <td style="padding: 14px 16px;">
                    <p style="margin: 0; font-size: 13px; line-height: 1.5; color: #991b1b;">
                      <strong>Security Notice:</strong> Never share this verification code with anyone. Q-Arovia staff or doctors will never ask for your code or password.
                    </p>
                  </td>
                </tr>
              </table>

              <p style="margin: 20px 0 0; font-size: 13px; line-height: 1.5; color: #64748b;">
                If you did not make this request, no action is needed. Your account remains completely secure.
              </p>
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="padding: 24px 32px; background-color: #f8fafc; border-top: 1px solid #e2e8f0; text-align: center;">
              <p style="margin: 0 0 8px; font-size: 13px; color: #64748b;">
                Need help? Contact <a href="mailto:qaroviahealthcare@gmail.com" style="color: #0284c7; text-decoration: none; font-weight: 600;">qaroviahealthcare@gmail.com</a>
              </p>
              <p style="margin: 0; font-size: 12px; color: #94a3b8; line-height: 1.4;">
                &copy; 2026 Q-Arovia Healthcare Technologies. All rights reserved.<br>
                Automated security message &bull; Please do not reply directly to this email.
              </p>
            </td>
          </tr>

        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""

    success = send_qarovia_email(
        to_email=receiver_email,
        subject=subject,
        text=body_text,
        html=html_content,
        from_name="Q-Arovia",
    )
    if not success:
        raise RuntimeError("Unable to send OTP email. Please check server email credentials.")
    return True


def send_family_token_pass_email(
    to_email: str,
    patient_name: str,
    booked_by_name: str,
    hospital_name: str,
    doctor_name: str,
    department: str,
    room_number: str,
    token_number: int,
    appointment_date: str,
    operating_hours: str = "09:00 AM - 09:00 PM",
):
    """Dispatches a dedicated OPD Appointment Pass to the family member who is visiting the hospital."""
    subject = f"Hospital OPD Pass: Token #{token_number} - {hospital_name}"
    body_text = f"""Hello {patient_name},

Your hospital OPD appointment pass for Token #{token_number} at {hospital_name} has been booked for you by {booked_by_name}!

Appointment Details:
- Token Number: #{token_number}
- Patient: {patient_name}
- Hospital: {hospital_name}
- Doctor: Dr. {doctor_name} ({department})
- Consultation Room: {room_number}
- Appointment Date: {appointment_date}
- OPD Timings: {operating_hours}
- Fee: Prepaid Online by {booked_by_name}

Instructions:
Please present this token #{token_number} or show this email pass at the hospital reception or doctor's room ({room_number}) when called.

Thank you for using Q-Arovia!
Q-Arovia Healthcare Team
"""

    html_content = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>OPD Pass #{token_number}</title>
</head>
<body style="margin: 0; padding: 20px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f1f5f9;">
  <div style="max-width: 540px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 10px 25px rgba(0,0,0,0.06);">
    <!-- Header with Q-Arovia App Logo -->
    <div style="background: linear-gradient(135deg, #0284c7, #2563eb); padding: 24px 20px; text-align: center; color: white;">
      <table role="presentation" border="0" cellpadding="0" cellspacing="0" style="margin: 0 auto; text-align: center;">
        <tr>
          <td style="vertical-align: middle; padding-right: 14px;">
            <img src="https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png" alt="Q-Arovia Logo" width="50" height="50" style="display: block; width: 50px; height: 50px; border-radius: 12px; border: 2px solid rgba(255,255,255,0.4); object-fit: cover; box-shadow: 0 4px 10px rgba(0,0,0,0.15);" />
          </td>
          <td style="vertical-align: middle; text-align: left;">
            <div style="font-size: 24px; font-weight: 800; letter-spacing: -0.5px; color: #ffffff; line-height: 1.1;">Q-Arovia</div>
            <div style="font-size: 13px; color: #e0f2fe; margin-top: 3px; font-weight: 500;">Hospital OPD Appointment Pass</div>
          </td>
        </tr>
      </table>
    </div>

    <!-- Big Token Highlight Circle -->
    <div style="padding: 24px 28px; text-align: center; background: #f8fafc; border-bottom: 1px solid #e2e8f0;">
      <span style="font-size: 13px; font-weight: 600; text-transform: uppercase; letter-spacing: 1px; color: #64748b;">Your OPD Consultation Token</span>
      <div style="margin: 12px auto; width: 100px; height: 100px; line-height: 100px; background: #0284c7; color: white; border-radius: 50%; font-size: 38px; font-weight: 800; box-shadow: 0 6px 20px rgba(2, 132, 199, 0.35);">
        #{token_number}
      </div>
      <span style="display: inline-block; background: #dcfce7; color: #15803d; font-size: 12px; font-weight: 700; padding: 4px 14px; border-radius: 20px;">
        CONFIRMED &amp; PREPAID
      </span>
      <p style="margin: 10px 0 0; font-size: 13px; color: #64748b;">Booked on your behalf by <strong>{booked_by_name}</strong></p>
    </div>

    <!-- Appointment Pass Table -->
    <div style="padding: 24px 28px;">
      <h3 style="margin: 0 0 14px; font-size: 16px; color: #0f172a; font-weight: 700;">Patient &amp; Hospital Details</h3>
      
      <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Patient</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">{patient_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Hospital</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">{hospital_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Doctor</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">Dr. {doctor_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Department</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">{department}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Consultation Room</td>
          <td style="padding: 10px 0; color: #0284c7; font-weight: 700; text-align: right;">{room_number}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Appointment Date</td>
          <td style="padding: 10px 0; color: #0284c7; font-weight: 700; text-align: right;">{appointment_date}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">OPD Timings</td>
          <td style="padding: 10px 0; color: #0f172a; text-align: right;">{operating_hours}</td>
        </tr>
        <tr>
          <td style="padding: 10px 0; color: #64748b;">Consultation Fee</td>
          <td style="padding: 10px 0; color: #16a34a; font-weight: 700; text-align: right;">Prepaid Online by {booked_by_name}</td>
        </tr>
      </table>

      <!-- Instructions Callout -->
      <div style="margin-top: 20px; background: #ecfdf5; border-left: 4px solid #10b981; padding: 14px 16px; border-radius: 6px; font-size: 13px; color: #065f46; line-height: 1.5;">
        <strong>How to use this pass:</strong> Simply show this digital token pass #{token_number} at the hospital reception or doctor room ({room_number}) when your turn is announced. No payment is needed at the counter.
      </div>
    </div>

    <!-- Footer -->
    <div style="background: #f8fafc; padding: 16px 24px; text-align: center; border-top: 1px solid #e2e8f0; font-size: 12px; color: #94a3b8;">
      &copy; 2026 Q-Arovia Healthcare Technologies. Official Patient Appointment Pass.
    </div>
  </div>
</body>
</html>"""

    return send_qarovia_email(to_email, subject, body_text, html_content)


def send_payer_payment_receipt_email(
    to_email: str,
    payer_name: str,
    beneficiary_name: str,
    beneficiary_email: str,
    hospital_name: str,
    doctor_name: str,
    department: str,
    token_number: int,
    appointment_date: str,
    payment_id: str,
    token_fee: float,
    platform_fee: float,
    total_amount: float,
):
    """Dispatches an official Payment Invoice & Tax Receipt to the account owner who paid the bill."""
    subject = f"Payment Receipt: Token #{token_number} at {hospital_name} (for {beneficiary_name})"
    body_text = f"""Hello {payer_name},

This is your official Q-Arovia payment receipt and tax invoice for the OPD consultation booked for {beneficiary_name}.

Payment & Booking Summary:
- Token Number: #{token_number}
- Beneficiary Patient: {beneficiary_name}
- Hospital: {hospital_name}
- Doctor: Dr. {doctor_name} ({department})
- Appointment Date: {appointment_date}
- Hospital Token Fee: ₹{token_fee:.2f}
- Platform Convenience Fee: ₹{platform_fee:.2f}
- Total Paid: ₹{total_amount:.2f}
- Payment Status: Paid & Verified
- Cashfree Transaction Ref: {payment_id}

Note: The official Hospital OPD Appointment Pass has been dispatched directly to {beneficiary_name} at {beneficiary_email}.

Thank you for choosing Q-Arovia!
Q-Arovia Healthcare Team
"""

    html_content = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Payment Receipt - Token #{token_number}</title>
</head>
<body style="margin: 0; padding: 20px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f1f5f9;">
  <div style="max-width: 540px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 10px 25px rgba(0,0,0,0.06);">
    <!-- Header with Q-Arovia App Logo -->
    <div style="background: linear-gradient(135deg, #0f172a, #1e293b); padding: 24px 20px; text-align: center; color: white;">
      <table role="presentation" border="0" cellpadding="0" cellspacing="0" style="margin: 0 auto; text-align: center;">
        <tr>
          <td style="vertical-align: middle; padding-right: 14px;">
            <img src="https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png" alt="Q-Arovia Logo" width="50" height="50" style="display: block; width: 50px; height: 50px; border-radius: 12px; border: 2px solid rgba(255,255,255,0.2); object-fit: cover;" />
          </td>
          <td style="vertical-align: middle; text-align: left;">
            <div style="font-size: 22px; font-weight: 800; letter-spacing: -0.5px; color: #ffffff; line-height: 1.1;">Q-Arovia Invoice</div>
            <div style="font-size: 13px; color: #94a3b8; margin-top: 3px; font-weight: 500;">Official Payment &amp; Tax Receipt</div>
          </td>
        </tr>
      </table>
    </div>

    <!-- Payment Highlight -->
    <div style="padding: 24px 28px; text-align: center; background: #f8fafc; border-bottom: 1px solid #e2e8f0;">
      <span style="font-size: 13px; font-weight: 600; text-transform: uppercase; letter-spacing: 1px; color: #64748b;">Total Amount Paid</span>
      <div style="margin: 8px 0; font-size: 38px; font-weight: 800; color: #16a34a;">
        ₹{total_amount:.2f}
      </div>
      <span style="display: inline-block; background: #dcfce7; color: #15803d; font-size: 12px; font-weight: 700; padding: 4px 14px; border-radius: 20px;">
        PAYMENT CONFIRMED &amp; VERIFIED
      </span>
      <p style="margin: 10px 0 0; font-size: 13px; color: #64748b;">Booked for <strong>{beneficiary_name}</strong> (Token #{token_number})</p>
    </div>

    <!-- Breakdown Details Table -->
    <div style="padding: 24px 28px;">
      <h3 style="margin: 0 0 14px; font-size: 16px; color: #0f172a; font-weight: 700;">Tax Invoice &amp; Payment Summary</h3>
      
      <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Payer (Account Owner)</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">{payer_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Beneficiary Patient</td>
          <td style="padding: 10px 0; color: #0284c7; font-weight: 700; text-align: right;">{beneficiary_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Token Allocated</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 700; text-align: right;">#{token_number}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Hospital</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">{hospital_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Doctor</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">Dr. {doctor_name} ({department})</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Appointment Date</td>
          <td style="padding: 10px 0; color: #0f172a; text-align: right;">{appointment_date}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Hospital Consultation Fee</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">₹{token_fee:.2f}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Q-Arovia Convenience Fee</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">₹{platform_fee:.2f}</td>
        </tr>
        <tr style="border-top: 2px solid #e2e8f0;">
          <td style="padding: 12px 0; color: #0f172a; font-weight: 800; font-size: 15px;">Total Paid</td>
          <td style="padding: 12px 0; color: #16a34a; font-weight: 800; font-size: 16px; text-align: right;">₹{total_amount:.2f}</td>
        </tr>
      </table>

      <!-- Dispatch Notice Callout -->
      <div style="margin-top: 20px; background: #eff6ff; border-left: 4px solid #2563eb; padding: 14px 16px; border-radius: 6px; font-size: 13px; color: #1e40af; line-height: 1.5;">
        <strong>Direct Pass Delivery:</strong> An official Hospital OPD Appointment Pass has been automatically dispatched directly to <strong>{beneficiary_name}</strong> at <code style="background: #dbeafe; padding: 2px 6px; border-radius: 4px; color: #1e3a8a;">{beneficiary_email}</code> so they can visit the hospital hassle-free.
      </div>
    </div>

    <!-- Footer -->
    <div style="background: #f8fafc; padding: 16px 24px; text-align: center; border-top: 1px solid #e2e8f0; font-size: 12px; color: #94a3b8;">
      Cashfree Payment Ref: <code style="font-size: 11px; background: #e2e8f0; padding: 2px 6px; border-radius: 4px; color: #334155;">{payment_id}</code><br>
      &copy; 2026 Q-Arovia Healthcare Technologies. All rights reserved.
    </div>
  </div>
</body>
</html>"""

    return send_qarovia_email(to_email, subject, body_text, html_content)


def send_token_confirmation_email(
    to_email: str,
    patient_name: str,
    hospital_name: str,
    doctor_name: str,
    department: str,
    token_number: int,
    appointment_date: str,
    payment_id: str,
    amount: float,
    operating_hours: str = "09:00 AM - 09:00 PM",
):
    """Sends a professional branded OPD Token Booking Confirmation and Receipt to the patient."""
    subject = f"Token #{token_number} Confirmed - {hospital_name}"
    body_text = f"""Hello {patient_name},

Your hospital OPD appointment token #{token_number} at {hospital_name} has been successfully confirmed and paid!

Booking Summary:
- Token Number: #{token_number}
- Doctor: Dr. {doctor_name} ({department})
- Hospital: {hospital_name}
- Appointment Date: {appointment_date}
- Consultation Hours: {operating_hours}
- Amount Paid: ₹{amount:.2f}
- Cashfree Payment Ref: {payment_id}

You can track your live queue position anytime in the Q-Arovia app under 'My Tokens'.

Thank you for booking with Q-Arovia!
Q-Arovia Healthcare Team
"""

    html_content = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Token #{token_number} Confirmed</title>
</head>
<body style="margin: 0; padding: 20px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #f1f5f9;">
  <div style="max-width: 540px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #e2e8f0; overflow: hidden; box-shadow: 0 10px 25px rgba(0,0,0,0.06);">
    <!-- Header with Q-Arovia App Logo (No emojis to avoid question mark diamonds) -->
    <div style="background: linear-gradient(135deg, #0284c7, #2563eb); padding: 24px 20px; text-align: center; color: white;">
      <table role="presentation" border="0" cellpadding="0" cellspacing="0" style="margin: 0 auto; text-align: center;">
        <tr>
          <td style="vertical-align: middle; padding-right: 14px;">
            <img src="https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png" alt="Q-Arovia Logo" width="50" height="50" style="display: block; width: 50px; height: 50px; border-radius: 12px; border: 2px solid rgba(255,255,255,0.4); object-fit: cover; box-shadow: 0 4px 10px rgba(0,0,0,0.15);" />
          </td>
          <td style="vertical-align: middle; text-align: left;">
            <div style="font-size: 24px; font-weight: 800; letter-spacing: -0.5px; color: #ffffff; line-height: 1.1;">Q-Arovia</div>
            <div style="font-size: 13px; color: #e0f2fe; margin-top: 3px; font-weight: 500;">OPD Token Booking Confirmation</div>
          </td>
        </tr>
      </table>
    </div>

    <!-- Big Token Highlight Circle -->
    <div style="padding: 24px 28px; text-align: center; background: #f8fafc; border-bottom: 1px solid #e2e8f0;">
      <span style="font-size: 13px; font-weight: 600; text-transform: uppercase; letter-spacing: 1px; color: #64748b;">Your OPD Token Number</span>
      <div style="margin: 12px auto; width: 100px; height: 100px; line-height: 100px; background: #0284c7; color: white; border-radius: 50%; font-size: 38px; font-weight: 800; box-shadow: 0 6px 20px rgba(2, 132, 199, 0.35);">
        #{token_number}
      </div>
      <span style="display: inline-block; background: #dcfce7; color: #15803d; font-size: 12px; font-weight: 700; padding: 4px 14px; border-radius: 20px;">
        CONFIRMED &amp; PAID
      </span>
    </div>

    <!-- Appointment Details Table -->
    <div style="padding: 24px 28px;">
      <h3 style="margin: 0 0 14px; font-size: 16px; color: #0f172a; font-weight: 700;">Appointment Details</h3>
      
      <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Patient</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">{patient_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Hospital</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">{hospital_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Doctor</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">Dr. {doctor_name}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Department</td>
          <td style="padding: 10px 0; color: #0f172a; font-weight: 600; text-align: right;">{department}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Date</td>
          <td style="padding: 10px 0; color: #0284c7; font-weight: 700; text-align: right;">{appointment_date}</td>
        </tr>
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 10px 0; color: #64748b;">Hours</td>
          <td style="padding: 10px 0; color: #0f172a; text-align: right;">{operating_hours}</td>
        </tr>
        <tr>
          <td style="padding: 10px 0; color: #64748b;">Total Paid</td>
          <td style="padding: 10px 0; color: #16a34a; font-weight: 700; text-align: right;">₹{amount:.2f}</td>
        </tr>
      </table>

      <!-- Tip Callout -->
      <div style="margin-top: 20px; background: #eff6ff; border-left: 4px solid #2563eb; padding: 12px 16px; border-radius: 6px; font-size: 13px; color: #1e40af; line-height: 1.5;">
        <strong>Live Queue Tracking:</strong> Open the Q-Arovia app anytime under 'My Tokens' to see how many patients are ahead of you and your real-time estimated consultation time.
      </div>
    </div>

    <!-- Footer -->
    <div style="background: #f8fafc; padding: 16px 24px; text-align: center; border-top: 1px solid #e2e8f0; font-size: 12px; color: #94a3b8;">
      Cashfree Ref: <code style="font-size: 11px; background: #e2e8f0; padding: 2px 6px; border-radius: 4px; color: #334155;">{payment_id}</code><br>
      &copy; 2026 Q-Arovia Healthcare Technologies. All rights reserved.
    </div>
  </div>
</body>
</html>"""

    return send_qarovia_email(to_email, subject, body_text, html_content)


# ============================================================
# CREATE TABLES & FAST SCHEMA PREFETCH
# ============================================================

_migration_table_columns_cache = {}


def _bootstrap_schema_and_column_cache():
    global _migration_table_columns_cache
    if engine.dialect.name == "postgresql":
        try:
            with engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT table_name, column_name "
                        "FROM information_schema.columns "
                        "WHERE table_schema = current_schema()"
                    )
                ).fetchall()
            prefetched = {}
            for tbl, col in rows:
                prefetched.setdefault(tbl, set()).add(col)
            _migration_table_columns_cache.update(prefetched)
            missing_tables = [t for t in Base.metadata.tables if t not in _migration_table_columns_cache]
            if not missing_tables:
                return
        except Exception as exc:
            logging.warning("Fast schema prefetch notice: %s", exc)
    Base.metadata.create_all(bind=engine)
    _migration_table_columns_cache.clear()


_bootstrap_schema_and_column_cache()


# ============================================================
# DATABASE MIGRATION
# ============================================================

def add_column_if_missing(
    table_name,
    column_name,
    column_definition,
):
    global _migration_table_columns_cache
    if table_name not in _migration_table_columns_cache:
        try:
            inspector = inspect(engine)
            _migration_table_columns_cache[table_name] = {
                column["name"]
                for column in inspector.get_columns(table_name)
            }
        except Exception as e:
            print(f"Warning inspecting table {table_name}:", e)
            _migration_table_columns_cache[table_name] = set()

    if column_name in _migration_table_columns_cache[table_name]:
        return

    col_def = column_definition
    if engine.dialect.name == "postgresql":
        col_def = re.sub(r'\bDATETIME\b', 'TIMESTAMP', col_def, flags=re.IGNORECASE)

    with engine.begin() as connection:
        connection.execute(
            text(
                f"""
                ALTER TABLE {table_name}
                ADD COLUMN {column_name}
                {col_def}
                """
            )
        )
    _migration_table_columns_cache[table_name].add(column_name)


def run_database_migration():


    # --------------------------------------------------------
    # HOSPITALS
    # --------------------------------------------------------

    hospital_columns = {

    "image_url":
        "VARCHAR(500) NULL",

    "password":
        "VARCHAR(255) NULL",

    "registration_number":
        "VARCHAR(255) NULL",

    "issuing_authority":
        "VARCHAR(255) NULL",

    "license_expiry_date":
        "DATE NULL",

    "license_certificate":
        "VARCHAR(500) NULL",

    "certificate_original_name":
        "VARCHAR(500) NULL",

    "certificate_content_type":
        "VARCHAR(100) NULL",

    "certificate_uploaded_at":
        "DATETIME NULL",

    "certificate_verification_status":
        "VARCHAR(30) NOT NULL DEFAULT 'PENDING'",

    "certificate_base64":
        "TEXT NULL",

    "photo_base64":
        "TEXT NULL",

        "google_id":
            "VARCHAR(255) NULL",

        "latitude":
            "VARCHAR(50) NULL",

        "longitude":
            "VARCHAR(50) NULL",

        "token_fee":
            "INT NOT NULL DEFAULT 0",

        "approval_status":
            "VARCHAR(30) NOT NULL DEFAULT 'PENDING'",

        "rejection_reason":
            "TEXT NULL",

        "is_published":
            "BOOLEAN NOT NULL DEFAULT FALSE",

        "payment_account_name":
            "VARCHAR(255) NULL",

        "payment_account_number":
            "VARCHAR(100) NULL",

        "payment_ifsc":
            "VARCHAR(30) NULL",

        "payment_upi":
            "VARCHAR(100) NULL",

        "payment_account_status":
            "VARCHAR(30) NULL DEFAULT 'NOT_ADDED'",

        "razorpay_account_id":
            "VARCHAR(255) NULL",

        "opening_time":
            "VARCHAR(10) DEFAULT '09:00' NULL",

        "closing_time":
            "VARCHAR(10) DEFAULT '21:00' NULL",

        "break_start_time":
            "VARCHAR(10) DEFAULT '13:00' NULL",

        "break_end_time":
            "VARCHAR(10) DEFAULT '14:00' NULL",

        "daily_token_limit":
            "INTEGER DEFAULT 100 NULL",

        "ambulance_phone":
            "VARCHAR(50) NULL",

        "is_deleted":
            "BOOLEAN NOT NULL DEFAULT FALSE",

        "deleted_at":
            "TIMESTAMP NULL",

        "deleted_by":
            "VARCHAR(255) NULL",

        "created_at":
            "TIMESTAMP NULL",
    }


    for column_name, definition in hospital_columns.items():

        try:

            add_column_if_missing(
                "hospitals",
                column_name,
                definition,
            )

        except Exception as error:

            print(
                f"Hospital migration warning "
                f"({column_name}):",
                error,
            )


    # --------------------------------------------------------
    # PATIENTS
    # --------------------------------------------------------

    patient_columns = {

        "phone":
            "VARCHAR(50) NULL",

        "password":
            "VARCHAR(255) NULL",

        "google_id":
            "VARCHAR(255) NULL",

        "age":
            "INT NULL",

        "gender":
            "VARCHAR(50) NULL",

        "blood_group":
            "VARCHAR(20) NULL",

        "address":
            "TEXT NULL",

        "emergency_contact":
            "VARCHAR(50) NULL",

        "created_at":
            "TIMESTAMP NULL",
    }


    for column_name, definition in patient_columns.items():

        try:

            add_column_if_missing(
                "patients",
                column_name,
                definition,
            )

        except Exception as error:

            print(
                f"Patient migration warning "
                f"({column_name}):",
                error,
            )


    # --------------------------------------------------------
    # DOCTORS
    # --------------------------------------------------------

    doctor_columns = {

        "specialization":
            "VARCHAR(255) NULL",

        "experience":
            "VARCHAR(100) NULL",

        "image_url":
            "VARCHAR(500) NULL",

        "photo_base64":
            "TEXT NULL",

        "room_number":
            "VARCHAR(50) NULL",

        "daily_token_limit":
            "INTEGER DEFAULT 50 NULL",

        "created_at":
            "TIMESTAMP NULL",
    }


    for column_name, definition in doctor_columns.items():

        try:

            add_column_if_missing(
                "doctors",
                column_name,
                definition,
            )

        except Exception as error:

            print(
                f"Doctor migration warning "
                f"({column_name}):",
                error,
            )


    # --------------------------------------------------------
    # TOKENS
    # --------------------------------------------------------

    token_columns = {

    "hospital_id":
        "INT NULL",

    "patient_id":
        "INT NULL",

    "doctor_id":
    "INT NULL",

    "platform":
        "VARCHAR(100) NULL",

    "token_fee":
        "INT NOT NULL DEFAULT 0",

    "platform_fee":
        f"INT NOT NULL DEFAULT {PLATFORM_FEE}",

        "total_amount":
            f"INT NOT NULL DEFAULT {PLATFORM_FEE}",

        "payment_status":
            "VARCHAR(50) DEFAULT 'pending'",

        "razorpay_order_id":
            "VARCHAR(255) NULL",

        "razorpay_payment_id":
            "VARCHAR(255) NULL",

        "razorpay_signature":
            "VARCHAR(500) NULL",

        "status":
            "VARCHAR(50) DEFAULT 'waiting'",

        "called_at":
            "TIMESTAMP NULL",

        "completed_at":
            "TIMESTAMP NULL",

        "diagnosis":
            "VARCHAR(500) NULL",

        "prescription":
            "TEXT NULL",

        "notes":
            "TEXT NULL",

        "room_number":
            "VARCHAR(50) NULL",

        "daily_token_limit":
            "INTEGER DEFAULT 50 NULL",

        "patient_email":
            "VARCHAR(255) NULL",

        "patient_phone":
            "VARCHAR(50) NULL",

        "booking_for":
            "VARCHAR(50) DEFAULT 'self' NULL",

        "patient_age":
            "INTEGER NULL",

        "patient_gender":
            "VARCHAR(20) NULL",

        "commission_percentage":
            "NUMERIC(5, 2) DEFAULT 0.00",

        "commission_amount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "hospital_amount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "booking_type":
            "VARCHAR(32) DEFAULT 'ONLINE' NULL",

        "hospital_token_fee":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "gst_percentage":
            "NUMERIC(5, 2) DEFAULT 18.00",

        "gst_amount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "gateway_fee_percentage":
            "NUMERIC(5, 2) DEFAULT 2.00",

        "gateway_fee_gst":
            "NUMERIC(5, 2) DEFAULT 18.00",

        "gateway_fee_amount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "total_extra_fee":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "final_amount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "fee_configuration_version":
            "INTEGER DEFAULT 1 NULL",

        "cashfree_order_id":
            "VARCHAR(255) NULL",

        "cashfree_payment_id":
            "VARCHAR(255) NULL",

        "refund_status":
            "VARCHAR(50) NULL",

        "refund_amount":
            "NUMERIC(10, 2) NULL",

        "cashfree_refund_id":
            "VARCHAR(255) NULL",

        "offer_id":
            "INTEGER NULL",

        "coupon_code":
            "VARCHAR(64) NULL",

        "original_consultation_fee":
            "NUMERIC(10, 2) NULL",

        "hospital_discount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "platform_discount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "bank_discount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "total_discount":
            "NUMERIC(10, 2) DEFAULT 0.00",

        "commission_basis":
            "VARCHAR(64) NULL",

        "family_member_id":
            "INTEGER NULL",

        "created_at":
            "TIMESTAMP NULL",
    }


    for column_name, definition in token_columns.items():

        try:

            add_column_if_missing(
                "tokens",
                column_name,
                definition,
            )

        except Exception as error:

            print(
                f"Token migration warning "
                f"({column_name}):",
                error,
            )


    # --------------------------------------------------------
    # ADMINS
    # --------------------------------------------------------

    admin_columns = {

        "password":
            "VARCHAR(255) NULL",

        "created_at":
            "TIMESTAMP NULL",
    }


    for column_name, definition in admin_columns.items():

        try:

            add_column_if_missing(
                "admins",
                column_name,
                definition,
            )

        except Exception as error:

            print(
                f"Admin migration warning "
                f"({column_name}):",
                error,
            )

    # --------------------------------------------------------
    # PLATFORM CONTACTS
    # --------------------------------------------------------
    platform_contact_columns = {
        "platform_fee": f"INT NOT NULL DEFAULT {PLATFORM_FEE}",
        "commission_percentage": "NUMERIC(5, 2) NOT NULL DEFAULT 10.00",
        "banner_ad_fee": "FLOAT NOT NULL DEFAULT 999.0",
        "video_ad_fee": "FLOAT NOT NULL DEFAULT 1999.0",
        "ad_duration_days": "INT NOT NULL DEFAULT 30",
    }
    for column_name, definition in platform_contact_columns.items():
        try:
            add_column_if_missing(
                "platform_contacts",
                column_name,
                definition,
            )
        except Exception as error:
            print(f"Platform contacts migration warning ({column_name}):", error)

    # --------------------------------------------------------
    # HOSPITAL ADVERTISEMENTS (Banner & Video Ads)
    # --------------------------------------------------------
    ad_columns = {
        "ad_type": "VARCHAR(50) NOT NULL DEFAULT 'banner'",
        "video_url": "VARCHAR(500) NULL",
        "video_duration_seconds": "INT NULL",
        "fee_charged": "FLOAT NULL",
    }
    for column_name, definition in ad_columns.items():
        try:
            add_column_if_missing(
                "hospital_advertisements",
                column_name,
                definition,
            )
        except Exception as error:
            print(f"Hospital ads migration warning ({column_name}):", error)

    # --------------------------------------------------------
    # HOSPITAL DIRECT MESSAGES (Patient Inquiries & Direct Replies)
    # --------------------------------------------------------
    hdm_columns = {
        "patient_phone": "VARCHAR(50) NULL",
        "patient_id": "INT NULL",
        "reply_to_id": "INT NULL",
    }
    for column_name, definition in hdm_columns.items():
        try:
            add_column_if_missing(
                "hospital_direct_messages",
                column_name,
                definition,
            )
        except Exception as error:
            print(f"Hospital direct messages migration warning ({column_name}):", error)


    # Ensure token_sequences table exists for concurrent safe token allocation
    try:
        if engine.dialect.name == "postgresql":
            with engine.connect() as ro_conn:
                idx_exists = ro_conn.execute(text("""
                    SELECT 1 FROM pg_indexes WHERE indexname = 'uq_token_sequences_branch_doc_norm' LIMIT 1;
                """)).scalar()
            if idx_exists:
                return
            with engine.begin() as connection:
                # Acquire advisory lock only when migration is actually needed
                advisory_locked = connection.execute(text("SELECT pg_try_advisory_lock(987654321);")).scalar()
                if not advisory_locked:
                    return
                try:
                    idx_exists = connection.execute(text("""
                        SELECT 1 FROM pg_indexes WHERE indexname = 'uq_token_sequences_branch_doc_norm' LIMIT 1;
                    """)).scalar()
                    if not idx_exists:
                        connection.execute(
                            text("""
                                CREATE TABLE IF NOT EXISTS token_sequences (
                                    id BIGSERIAL PRIMARY KEY,
                                    hospital_id INT NOT NULL,
                                    branch_id INT NULL,
                                    doctor_id INT NULL,
                                    department VARCHAR(255) NOT NULL,
                                    doctor VARCHAR(255) NOT NULL,
                                    appointment_date DATE NOT NULL,
                                    last_token_number INT NOT NULL DEFAULT 0
                                )
                            """)
                        )
                        connection.execute(text("ALTER TABLE token_sequences DROP CONSTRAINT IF EXISTS uq_token_sequences_legacy;"))
                        connection.execute(text("ALTER TABLE token_sequences DROP CONSTRAINT IF EXISTS uq_token_sequences;"))
                        connection.execute(text("ALTER TABLE tokens DROP CONSTRAINT IF EXISTS uq_tokens_queue_number;"))
                        connection.execute(text("ALTER TABLE token_sequences ADD COLUMN IF NOT EXISTS doctor_id INT NULL;"))
                        connection.execute(text("ALTER TABLE token_sequences ADD COLUMN IF NOT EXISTS branch_id INT NULL;"))
                        ts_pk_def = connection.execute(text("""
                            SELECT pg_get_constraintdef(oid)
                            FROM pg_constraint
                            WHERE conrelid = 'token_sequences'::regclass AND conname = 'token_sequences_pkey'
                        """)).scalar()
                        if ts_pk_def and "PRIMARY KEY (hospital_id, department, doctor, appointment_date)" in ts_pk_def:
                            connection.execute(text("ALTER TABLE token_sequences ADD COLUMN IF NOT EXISTS id BIGSERIAL;"))
                            connection.execute(text("ALTER TABLE token_sequences DROP CONSTRAINT IF EXISTS token_sequences_pkey;"))
                            connection.execute(text("ALTER TABLE token_sequences ADD CONSTRAINT token_sequences_pkey PRIMARY KEY (id);"))
                        connection.execute(text("""
                            UPDATE token_sequences ts
                            SET doctor_id = d.id,
                                branch_id = COALESCE(ts.branch_id, d.branch_id)
                            FROM doctors d
                            WHERE d.hospital_id = ts.hospital_id
                              AND ts.doctor_id IS NULL
                              AND (ts.branch_id IS NULL OR ts.branch_id = d.branch_id)
                              AND (
                                  LOWER(d.name) = LOWER(ts.doctor)
                                  OR LOWER(d.name) = LOWER(regexp_replace(ts.doctor, '^(dr\\.|dr|mr\\.|mr)\\s*', '', 'i'))
                                  OR LOWER(regexp_replace(d.name, '^(dr\\.|dr|mr\\.|mr)\\s*', '', 'i')) = LOWER(regexp_replace(ts.doctor, '^(dr\\.|dr|mr\\.|mr)\\s*', '', 'i'))
                              );
                        """))
                        connection.execute(text("""
                            UPDATE tokens t
                            SET doctor_id = d.id
                            FROM doctors d
                            WHERE d.hospital_id = t.hospital_id
                              AND t.doctor_id IS NULL
                              AND (t.branch_id IS NULL OR t.branch_id = d.branch_id)
                              AND (
                                  LOWER(d.name) = LOWER(t.doctor)
                                  OR LOWER(d.name) = LOWER(regexp_replace(t.doctor, '^(dr\\.|dr|mr\\.|mr)\\s*', '', 'i'))
                                  OR LOWER(regexp_replace(d.name, '^(dr\\.|dr|mr\\.|mr)\\s*', '', 'i')) = LOWER(regexp_replace(t.doctor, '^(dr\\.|dr|mr\\.|mr)\\s*', '', 'i'))
                              );
                        """))
                        connection.execute(text("DROP INDEX IF EXISTS uq_token_sequences_unlinked;"))
                        connection.execute(text("DROP INDEX IF EXISTS uq_token_sequences_doc_id;"))
                        connection.execute(text("""
                            CREATE UNIQUE INDEX IF NOT EXISTS uq_token_sequences_doc_id 
                            ON token_sequences (hospital_id, COALESCE(branch_id, 0), doctor_id, appointment_date) 
                            WHERE doctor_id IS NOT NULL;
                        """))
                        connection.execute(text("""
                            CREATE UNIQUE INDEX IF NOT EXISTS uq_token_sequences_branch_doc_norm 
                            ON token_sequences (hospital_id, COALESCE(branch_id, 0), LOWER(TRIM(doctor)), appointment_date) 
                            WHERE doctor_id IS NULL;
                        """))
                        connection.execute(text("""
                            CREATE UNIQUE INDEX IF NOT EXISTS uq_tokens_doc_date_num 
                            ON tokens (hospital_id, doctor_id, appointment_date, token_number) 
                            WHERE doctor_id IS NOT NULL;
                        """))
                        connection.execute(text("""
                            CREATE UNIQUE INDEX IF NOT EXISTS uq_tokens_branch_doc_name_date_num 
                            ON tokens (hospital_id, COALESCE(branch_id, 0), department, doctor, appointment_date, token_number) 
                            WHERE doctor_id IS NULL;
                        """))
                finally:
                    connection.execute(text("SELECT pg_advisory_unlock(987654321);"))
        else:
            with engine.begin() as connection:
                connection.execute(
                    text("""
                        CREATE TABLE IF NOT EXISTS token_sequences (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            hospital_id INT NOT NULL,
                            branch_id INT NULL,
                            doctor_id INT NULL,
                            department VARCHAR(255) NOT NULL,
                            doctor VARCHAR(255) NOT NULL,
                            appointment_date DATE NOT NULL,
                            last_token_number INT NOT NULL DEFAULT 0
                        )
                    """)
                )
                ts_cols = {
                    row[1]
                    for row in connection.execute(text("PRAGMA table_info(token_sequences)")).fetchall()
                }
                if "branch_id" not in ts_cols:
                    connection.execute(text("ALTER TABLE token_sequences ADD COLUMN branch_id INT NULL"))
                if "doctor_id" not in ts_cols:
                    connection.execute(text("ALTER TABLE token_sequences ADD COLUMN doctor_id INT NULL"))
                connection.execute(text("""
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_token_sequences_doc_id
                    ON token_sequences (hospital_id, COALESCE(branch_id, 0), doctor_id, appointment_date)
                    WHERE doctor_id IS NOT NULL
                """))
                connection.execute(text("""
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_token_sequences_branch_doc_norm
                    ON token_sequences (hospital_id, COALESCE(branch_id, 0), LOWER(TRIM(doctor)), appointment_date)
                    WHERE doctor_id IS NULL
                """))
    except Exception as error:
        print("token_sequences table creation notice:", error)

from migrate_multi_branch import (
    ensure_hospital_org_and_primary_branch,
    upgrade as run_multi_branch_migration,
)

try:

    run_database_migration()
    run_multi_branch_migration(target_engine=engine, run_backfill=True)

except Exception as error:

    print(
        "Database migration warning:",
        error,
    )


# ============================================================
# PYDANTIC SCHEMAS
# ============================================================

class PatientRegister(BaseModel):

    full_name: str

    email: str

    phone: Optional[str] = None

    password: str

class RegistrationOTPRequest(BaseModel):
    role: str
    email: str



class RegistrationOTPVerifyRequest(BaseModel):
    role: str
    email: str
    otp: str

class AIChatRequest(BaseModel):
    message: str
    language: Optional[str] = "en-IN"
    history: Optional[list] = None
    prescription_context: Optional[str] = None 
# ==========================================
# Q-AROVIA AI - DATABASE CONTEXT
# ==========================================

_QAROVIA_CONTEXT_CACHE = {"data": None, "timestamp": 0}

def get_qarovia_ai_context(db: Session, message: str):
    """
    Retrieve relevant Q-Arovia data for the AI with fast in-memory caching.
    """
    now = time.time()
    if _QAROVIA_CONTEXT_CACHE["data"] is not None and (now - _QAROVIA_CONTEXT_CACHE["timestamp"] < 300):
        return _QAROVIA_CONTEXT_CACHE["data"]

    try:
        hospitals = (
            db.query(Hospital)
            .filter(
                Hospital.is_published == True,
                Hospital.approval_status == "APPROVED"
            )
            .all()
        )

        context = []
        for hospital in hospitals:
            context.append({
                "name": hospital.name,
                "city": hospital.city or "",
                "phone": hospital.phone or "",
                "fee": hospital.token_fee or 0,
            })

        _QAROVIA_CONTEXT_CACHE["data"] = context
        _QAROVIA_CONTEXT_CACHE["timestamp"] = now
        return context
    except Exception as e:
        print("Context fetch warning:", e)
        return _QAROVIA_CONTEXT_CACHE["data"] or []


def check_instant_ai_response(message: str, language: str = "en-IN") -> Optional[str]:
    """
    Instant intent matcher (< 1ms latency) with full MULTILINGUAL support
    (Telugu, Hindi, Tamil, Kannada, English).
    """
    text = (message or "").strip().lower()

    # Detect Telugu
    has_telugu = bool(re.search(r"[ఀ-౿]", message))
    # Detect Hindi / Devanagari
    has_hindi = bool(re.search(r"[ऀ-ॿ]", message))
    # Detect Tamil
    has_tamil = bool(re.search(r"[஀-௿]", message))
    # Detect Kannada
    has_kannada = bool(re.search(r"[ಀ-೿]", message))

    # --- TELUGU INSTANT RESPONSES ---
    if has_telugu or language.startswith("te") or any(w in text for w in ["jvaram", "thalanopi", "mandulu", "daktaru", "ela undi"]):
        if any(w in message for w in ["నమస్కారం", "నమస్తే", "హలో", "హాయ్", "బాగున్నారా"]) or any(w in text for w in ["namaste", "namaskaram", "hello"]):
            return "నమస్కారం! 🙏 మీకు ఎలా సహాయపడగలను? మీ ఆరోగ్య ప్రశ్నలను అడగండి! 💙"
        if any(w in message for w in ["జ్వరం", "ఫీవర్", "వేడి"]) or "jvaram" in text or "fever" in text:
            return "🌡️ తేలికపాటి జ్వరానికి తగినంత నీరు లేదా ORS తాగి విశ్రాంతి తీసుకోండి. జ్వరం 102°F దాటితే వెంటనే OPD జనరల్ డాక్టర్‌ను సంప్రదించండి."
        if any(w in message for w in ["తలనొప్పి", "తల నొప్పి"]) or "thalanopi" in text:
            return "💆 తలనొప్పికి ప్రశాంతమైన గదిలో విశ్రాంతి తీసుకోండి, ఫోన్ స్క్రీన్ చూడకండి మరియు నీరు తాగండి. నొప్పి ఎక్కువైతే డాక్టర్‌ను సంప్రదించండి."
        if any(w in message for w in ["మందులు", "టాబ్లెట్", "1-0-1", "డోసేజ్"]):
            return "💊 1-0-1 అంటే ఉదయం 1 టాబ్లెట్, రాత్రి 1 టాబ్లెట్ భోజనం తర్వాత వేసుకోవాలి. TDS అంటే రోజుకు 3 సార్లు. ప్రిస్క్రిప్షన్ ఫోటో తీసి 📷 బటన్ నొక్కండి!"
        if any(w in message for w in ["టోకెన్", "క్యూ", "నంబర్"]):
            return "🎫 మీ లైవ్ క్యూ నంబర్ మరియు సమయాన్ని పైన ఉన్న 'My Tokens' విభాగంలో నేరుగా చూడవచ్చు."
        if any(w in message for w in ["గుండె నొప్పి", "శ్వాస", "ఎమర్జెన్సీ"]):
            return "🚨 అత్యవసర హెచ్చరిక: తీవ్రమైన గుండెనొప్పి లేదా శ్వాస ఇబ్బంది ఉంటే వెంటనే 108 / 112 కు కాల్ చేయండి లేదా ఎమర్జెన్సీ వార్డుకు వెళ్లండి!"

    # --- HINDI INSTANT RESPONSES ---
    if has_hindi or language.startswith("hi") or any(w in text for w in ["bukhar", "sir dard", "dawai", "kaisa hai"]):
        if any(w in message for w in ["नमस्ते", "प्रणाम", "हेलो", "हाय"]) or any(w in text for w in ["namaste", "pranam"]):
            return "नमस्ते! 🙏 मैं आपकी क्या मदद कर सकता हूँ? अपने स्वास्थ्य संबंधी प्रश्न पूछें! 💙"
        if any(w in message for w in ["बुखार", "तापमान"]) or "bukhar" in text:
            return "🌡️ हल्के बुखार में भरपूर पानी या ओआरएस (ORS) पिएं और आराम करें। यदि बुखार 102°F से अधिक है, तो तुरंत डॉक्टर से परामर्श लें।"
        if any(w in message for w in ["सिरदर्द", "सिर दर्द"]) or "sir dard" in text:
            return "💆 सिरदर्द में शांत कमरे में आराम करें और पानी पिएं। यदि गंभीर दर्द या उल्टी हो, तो तुरंत डॉक्टर को दिखाएं।"
        if any(w in message for w in ["दवाई", "दवा", "1-0-1", "खुराक"]):
            return "💊 1-0-1 का अर्थ है 1 गोली सुबह और 1 गोली रात को भोजन के बाद लेना। TDS का मतलब दिन में 3 बार। पर्चे की फोटो के लिए 📷 दबाएं!"
        if any(w in message for w in ["टोकन", "कतार", "नंबर"]):
            return "🎫 आप अपना लाइव कतार नंबर ऊपर 'My Tokens' पर वास्तविक समय में देख सकते हैं।"
        if any(w in message for w in ["सीने में दर्द", "सांस", "आपातकाल", "इमरजेंसी"]):
            return "🚨 आपातकालीन चेतावनी: गंभीर सीने में दर्द या सांस की तकलीफ में तुरंत 108 / 112 पर कॉल करें या नजदीकी अस्पताल जाएं!"

    # --- ENGLISH INSTANT RESPONSES ---
    clean = re.sub(r"[^a-zA-Z0-9\s]", "", text)
    tokens = set(clean.split())

    greeting_words = {"hi", "hello", "hey", "namaste", "hola", "greetings", "hii", "hiii", "helo", "good morning", "good evening", "good afternoon"}
    if clean in greeting_words or (len(tokens) <= 3 and tokens.intersection({"hi", "hello", "hey", "namaste", "hii"})):
        return (
            "Hello! 👋 I'm Q-Arovia AI, your instant healthcare assistant. "
            "How can I help you today? You can ask about symptoms, medicine dosage, or your token queue! 💙"
        )

    if any(phrase in text for phrase in ["what is q-arovia", "about q-arovia", "tell me about q-arovia", "what does q-arovia do"]):
        return (
            "Q-Arovia 💙 is a smart healthcare platform that lets you explore verified hospitals, "
            "check token fees, and book consultation queue tokens online to avoid long waiting times."
        )

    if any(phrase in text for phrase in ["how to book", "book token", "how can i book", "how do i book"]):
        return (
            "To book a token, choose any verified hospital from your dashboard, select your department or doctor, "
            "and confirm your token. You can track your live queue number in real-time under 'My Tokens'!"
        )

    emergency_phrases = ["chest pain", "cant breathe", "cannot breathe", "difficulty breathing", "heart attack", "unconscious", "heavy bleeding"]
    if any(phrase in text for phrase in emergency_phrases):
        return (
            "🚨 CRITICAL WARNING: If you or someone nearby is experiencing severe chest pain or breathing difficulty, "
            "please contact emergency services (112 / 108 in India) or visit the nearest trauma center immediately."
        )

    return None


def get_qarovia_ai_fallback(message: str) -> str:
    text = message.lower().strip()

    # Q-Arovia platform questions
    if any(word in text for word in [
        "what is q-arovia",
        "tell me about q-arovia",
        "about q-arovia",
        "what does q-arovia do",
        "q-arovia platform",
    ]):
        return (
            "Q-Arovia 💙 is a healthcare platform that helps patients "
            "find published hospitals and book tokens online. You can "
            "browse hospital information, check available details, and "
            "use the platform to navigate your healthcare options. "
            "Hospital information and fees should be checked against "
            "the details displayed in Q-Arovia."
        )

    # Finding hospitals
    if any(word in text for word in [
        "find hospital",
        "search hospital",
        "available hospitals",
        "list of hospitals",
        "nearby hospital",
    ]):
        return (
            "You can browse the published hospitals on the Q-Arovia "
            "dashboard. Open a hospital's details to review its "
            "available information. I can't verify live hospital "
            "availability while the AI service is unavailable."
        )

    # Booking tokens
    if any(word in text for word in [
        "book token",
        "booking token",
        "how to book",
        "get a token",
    ]):
        return (
            "To book a token, log in to Q-Arovia, select a published "
            "hospital, open its details, and follow the booking steps "
            "shown on the website. Check the displayed fee and payment "
            "status before assuming your booking is confirmed."
        )

    # Emergency safety
    if any(word in text for word in [
        "chest pain",
        "can't breathe",
        "cannot breathe",
        "difficulty breathing",
        "unconscious",
        "severe bleeding",
    ]):
        return (
            "These symptoms may be an emergency. Please seek emergency "
            "medical care immediately or contact your local emergency "
            "service. Do not wait for an online response."
        )

    return (
        "Q-Arovia AI is temporarily unavailable, so I can't answer "
        "that question reliably right now. Please try again shortly. "
        "For urgent medical concerns, seek professional medical care."
    )

#GEMINI AI

# ============================================================
# Q-AROVIA AI
# ============================================================

def detect_user_language_preference(message: str, history: Optional[list] = None) -> str:
    """
    Automatically detects which Indian language the user is speaking, typing, or requesting.
    Supports native Indic scripts as well as Romanized/transliterated words (Tenglish, Hinglish, Tanglish, etc.).
    Returns: 'te' (Telugu), 'hi' (Hindi), 'ta' (Tamil), 'kn' (Kannada), 'ml' (Malayalam),
             'mr' (Marathi), 'bn' (Bengali), 'gu' (Gujarati), 'pa' (Punjabi), 'or' (Odia), or 'en' (English).
    """
    msg_lower = (message or "").strip().lower()

    # 1. Explicit language request triggers
    if any(k in msg_lower for k in ["telugu", "తెలుగు", "tenglish", "telugulo", "telugu lo", "telugula"]):
        return "te"
    if any(k in msg_lower for k in ["hindi", "हिंदी", "hinglish", "hindi me", "hindi mein"]):
        return "hi"
    if any(k in msg_lower for k in ["tamil", "தமிழ்", "tamilil", "tanglish"]):
        return "ta"
    if any(k in msg_lower for k in ["kannada", "ಕನ್ನಡ", "kannadadalli"]):
        return "kn"
    if any(k in msg_lower for k in ["malayalam", "മലയാളം"]):
        return "ml"
    if any(k in msg_lower for k in ["marathi", "मराठी", "marathit"]):
        return "mr"
    if any(k in msg_lower for k in ["bengali", "বাংলা"]):
        return "bn"
    if any(k in msg_lower for k in ["gujarati", "ગુજરાતી"]):
        return "gu"
    if any(k in msg_lower for k in ["punjabi", "ਪੰਜਾਬੀ"]):
        return "pa"
    if any(k in msg_lower for k in ["odia", "oriya", "ଓଡ଼ିଆ"]):
        return "or"
    if any(k in msg_lower for k in ["english", "in english"]):
        return "en"

    # 2. Native Indic Unicode Script Detection
    if re.search(r"[ఀ-౿]", message):  # Telugu
        return "te"
    if re.search(r"[ऀ-ॿ]", message):  # Devanagari (Marathi vs Hindi)
        if any(w in message for w in ["आहे", "मला", "करावे", "नाही", "काय", "कसे", "औषध", "ताप"]):
            return "mr"
        return "hi"
    if re.search(r"[஀-௿]", message):  # Tamil
        return "ta"
    if re.search(r"[ಀ-೿]", message):  # Kannada
        return "kn"
    if re.search(r"[ഀ-ൿ]", message):  # Malayalam
        return "ml"
    if re.search(r"[ঀ-৿]", message):  # Bengali
        return "bn"
    if re.search(r"[઀-૿]", message):  # Gujarati
        return "gu"
    if re.search(r"[਀-੿]", message):  # Punjabi
        return "pa"
    if re.search(r"[଀-୿]", message):  # Odia
        return "or"

    def _has_word(haystack: str, words: list[str]) -> bool:
        for w in words:
            if re.search(r"\b" + re.escape(w) + r"\b", haystack):
                return True
        return False

    # 3. Comprehensive Romanized / Transliterated Phonetic Keywords (word-boundary safe)
    # Telugu phonetic tokens
    telugu_words = [
        "jvaram", "jwaram", "thalanopi", "thala noppi", "mandulu", "mandhu", "taggali", "daktaru",
        "kadupu", "noppi", "em cheyali", "ela undi", "cheppandi", "chudandi", "undi", "ledu", "baga",
        "pillalu", "gunde", "swasa", "daggu", "jalubu", "gonthu", "namaskaram", "asupathri", "aushadham",
        "naku", "enti", "kavali", "eppudu", "doctorgaru", "daktar"
    ]
    if _has_word(msg_lower, telugu_words):
        return "te"

    # Hindi phonetic tokens
    hindi_words = [
        "bukhar", "sir dard", "sar dard", "dawai", "dawa", "pet dard", "pet me", "ulti", "chakkar",
        "kya kare", "kaisa hai", "bataiye", "mujhe", "mera", "ho raha", "dard", "seene me", "khansi",
        "jukham", "gala kharab", "tabiyat", "aspatal", "ilaj", "kya karu", "chahiye", "batao", "kaise"
    ]
    if _has_word(msg_lower, hindi_words):
        return "hi"

    # Tamil phonetic tokens
    tamil_words = [
        "kaichal", "thalaivali", "marunthu", "marundhu", "valikuthu", "udambu", "mudiyala", "enna pannanum",
        "sari illa", "erukku", "illai", "maruthuvar", "nenju vali", "irukku", "enakku", "sollinga", "vanakkam"
    ]
    if _has_word(msg_lower, tamil_words):
        return "ta"

    # Kannada phonetic tokens
    kannada_words = [
        "jwara", "thalenovu", "aushadhi", "mathe", "hege", "beku", "madabeku", "hotte", "novu", "nanage", "helu", "namaskara"
    ]
    if _has_word(msg_lower, kannada_words):
        return "kn"

    # Malayalam phonetic tokens
    malayalam_words = ["pani", "thala vedhana", "marunnu", "entha cheyyuka", "vayaru", "vedhana", "enikku"]
    if _has_word(msg_lower, malayalam_words):
        return "ml"

    # Marathi phonetic tokens
    marathi_words = ["taap", "doke dukhat", "aushadh", "kay karu", "potat dukhate", "mala", "sangitla"]
    if _has_word(msg_lower, marathi_words):
        return "mr"

    # Bengali phonetic tokens
    bengali_words = ["jor", "matha betha", "osudh", "ki korbo", "pet betha", "amar", "bolun"]
    if _has_word(msg_lower, bengali_words):
        return "bn"

    # Gujarati phonetic tokens
    gujarati_words = ["taav", "mathu dukhe", "dava", "su karvu", "pet ma dukhe", "mane"]
    if _has_word(msg_lower, gujarati_words):
        return "gu"

    # Punjabi phonetic tokens
    punjabi_words = ["bukhar", "sir dukhda", "dawai", "ki karaan", "mainu"]
    if _has_word(msg_lower, punjabi_words):
        return "pa"

    # Odia phonetic tokens
    odia_words = ["jwara", "munda betha", "aushadha", "kana karibi", "peta betha", "mote"]
    if _has_word(msg_lower, odia_words):
        return "or"

    # 4. Contextual Continuity (Look back at recent user/assistant turns, never system context)
    if history and len(msg_lower.split()) <= 4:
        for prev in reversed(history[-6:]):
            if str(prev.get("role", "")).lower() == "system":
                continue
            prev_content = str(prev.get("content", ""))
            prev_lower = prev_content.lower()
            if re.search(r"[ఀ-౿]", prev_content) or _has_word(prev_lower, telugu_words):
                return "te"
            if re.search(r"[ऀ-ॿ]", prev_content) or _has_word(prev_lower, hindi_words):
                return "hi"
            if re.search(r"[஀-௿]", prev_content) or _has_word(prev_lower, tamil_words):
                return "ta"
            if re.search(r"[ಀ-೿]", prev_content) or _has_word(prev_lower, kannada_words):
                return "kn"

    return "en"


def check_specialist_routing_intent(message: str, history: Optional[list], target_lang: str) -> Optional[str]:
    """
    Directly answers questions like "which doctor", "who should I consult", "who to see for fever"
    by analyzing current and recent symptoms instead of giving unhelpful generic disclaimers.
    """
    msg_clean = message.lower().strip()
    combined_text = msg_clean
    if history:
        for item in reversed(history[-4:]):
            combined_text = str(item.get("content", "")).lower() + " " + combined_text

    # Is the user asking which doctor/specialist to see?
    is_asking_which_doctor = any(phrase in msg_clean for phrase in [
        "which doctor", "what doctor", "who should i consult", "who to consult",
        "which specialist", "who can i see", "recommend a doctor", "doctor for this",
        "who do i visit", "which department", "where should i go",
        "ఏ డాక్టర్", "ఎవరిని కలవాలి", "ఎవరిని సంప్రదించాలి", "డాక్టర్ ఎవరు",
        "कौन सा डॉक्टर", "किसे दिखाएं", "किस डॉक्टर", "डॉक्टर कौन"
    ]) or (msg_clean in ["which doctor", "who doctor", "doctor?", "which dr", "which one", "who?"])

    # If asking which doctor OR providing symptoms
    if is_asking_which_doctor or msg_clean in ["fever", "headache", "jvaram", "bukhar", "cold", "cough"]:
        # Fever, headache, cold, cough, stomach upset, nausea, flu, general weakness
        if any(s in combined_text for s in ["fever", "headache", "cold", "cough", "flu", "body pain", "fatigue", "vomit", "stomach", "జ్వరం", "తలనొప్పి", "బుఖార్", "బుఖార"]):
            if target_lang == "te":
                return (
                    "జ్వరం, తలనొప్పి లేదా సాధారణ లక్షణాల కోసం మీరు **జనరల్ ఫిజీషియన్ (సాధారణ వైద్యుడు / Internal Medicine)** ని సంప్రదించాలి. "
                    "Q-Arovia లో మీరు **జనరల్ మెడిసిన్** విభాగంలో OPD టోకెన్ బుక్ చేసుకుని డాక్టర్‌ను నేరుగా సంప్రదించవచ్చు! 🩺"
                )
            elif target_lang == "hi":
                return (
                    "बुखार, सिरदर्द या सामान्य कमजोरी के लिए आपको **जनरल फिजिशियन (सामान्य चिकित्सक / Internal Medicine)** से परामर्श करना चाहिए। "
                    "Q-Arovia पर आप **जनरल मेडिसिन** विभाग में आसानी से OPD टोकन बुक कर सकते हैं! 🩺"
                )
            else:
                return (
                    "For fever, headache, and general symptoms, you should consult a **General Physician (Internal Medicine specialist)**. "
                    "On Q-Arovia, you can book an OPD consultation token directly under the **General Medicine** department! 🩺"
                )

        # Heart, chest pain, palpitations
        if any(s in combined_text for s in ["chest pain", "heart", "bp", "palpitation", "గుండె", "छाती"]):
            if target_lang == "te":
                return (
                    "గుండె నొప్పి లేదా ఛాతీలో ఒత్తిడి ఉంటే మీరు వెంటనే **కార్డియాలజిస్ట్ (గుండె నిపుణుడు)** ని సంప్రదించాలి. తీవ్రమైన నొప్పి ఉంటే ఆలస్యం చేయకుండా ఎమర్జెన్సీ (108) కి వెళ్లండి! 🚨"
                )
            elif target_lang == "hi":
                return (
                    "सीने में दर्द या सांस लेने में तकलीफ के लिए तुरंत **कार्डियोलॉजिस्ट (हृदय रोग विशेषज्ञ)** से संपर्क करें या आपातकालीन सेवा (108) में जाएं! 🚨"
                )
            else:
                return (
                    "For chest pain, heart palpitations, or severe discomfort, you should consult a **Cardiologist**. If the pain is severe or radiating, seek emergency care (108) immediately! 🚨"
                )

        # Children under 18
        if any(s in combined_text for s in ["child", "baby", "kid", "infant", "పిల్ల", "बच्चा"]):
            if target_lang == "te":
                return (
                    "పిల్లల అనారోగ్యం లేదా జ్వరానికి **పీడియాట్రిషియన్ (పిల్లల నిపుణుడు)** ని సంప్రదించాలి. Q-Arovia లో పీడియాట్రిక్స్ కింద టోకెన్ బుక్ చేయండి. 👶"
                )
            elif target_lang == "hi":
                return (
                    "बच्चों के स्वास्थ्य या बुखार के लिए **पीडियाट्रिशियन (बाल रोग विशेषज्ञ)** से परामर्श लें। Q-Arovia पर पीडियाट्रिक्स में टोकन बुक करें। 👶"
                )
            else:
                return (
                    "For infants and children under 18, you should consult a **Pediatrician (Child Specialist)**. You can select Pediatrics in Q-Arovia to book an OPD token. 👶"
                )

        # Bones, joints, fractures, back pain
        if any(s in combined_text for s in ["bone", "joint", "fracture", "knee", "back pain", "నడుము నొప్పి", "కీళ్ల", "हड्डी", "जोड़"]):
            if target_lang == "te":
                return (
                    "ఎముకలు, కీళ్ళు లేదా నడుము నొప్పి కోసం **ఆర్థోపెడిక్ సర్జన్ (ఎముకల నిపుణుడు)** ని సంప్రదించాలి. Q-Arovia లో ఆర్థోపెడిక్స్ కింద టోకెన్ బుక్ చేసుకోవచ్చు. 🦴"
                )
            elif target_lang == "hi":
                return (
                    "हड्डियों, जोड़ों या पीठ दर्द के लिए **ऑर्थोपेडिक सर्जन (अस्थि रोग विशेषज्ञ)** से परामर्श लें। 🦴"
                )
            else:
                return (
                    "For bone fractures, joint issues, or severe back pain, you should consult an **Orthopedic Specialist**. 🦴"
                )

        # Skin, rashes, allergies
        if any(s in combined_text for s in ["skin", "rash", "itch", "pimples", "చర్మ", "దురద", "त्वचा", "खुजली"]):
            if target_lang == "te":
                return "చర్మ సమస్యలు లేదా దురద కోసం **డెర్మటాలజిస్ట్ (చర్మ రోగ నిపుణుడు)** ని సంప్రదించాలి. ✨"
            elif target_lang == "hi":
                return "त्वचा के दाने, खुजली या एलर्जी के लिए **डर्मेटोलॉजिस्ट (त्वचा रोग विशेषज्ञ)** से परामर्श लें। ✨"
            else:
                return "For skin rashes, allergies, or itching, you should consult a **Dermatologist (Skin Specialist)**. ✨"

        # Eyes
        if any(s in combined_text for s in ["eye", "vision", "కన్ను", "కంటి", "आंख"]):
            if target_lang == "te":
                return "కంటి నొప్పి లేదా చూపు సమస్యలకు **ఆప్తాల్మాలజిస్ట్ (కంటి నిపుణుడు)** ని సంప్రదించండి. 👁️"
            elif target_lang == "hi":
                return "आंखों के दर्द या दृष्टि संबंधी समस्या के लिए **नेत्र रोग विशेषज्ञ (ऑप्थल्मोलॉजिस्ट)** से परामर्श लें। 👁️"
            else:
                return "For eye pain, redness, or vision problems, you should consult an **Ophthalmologist (Eye Specialist)**. 👁️"

    return None


def _strip_ai_reasoning_tags(text: str) -> str:
    """Removes internal model <think>...</think> blocks cleanly."""
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>", "", str(text), flags=re.IGNORECASE | re.DOTALL).strip()
    return cleaned


def _extract_pdf_text_fallback(raw_bytes: bytes, max_chars: int = 4000) -> str:
    """Lightweight pure-Python PDF text extraction fallback when binary multimodal is unavailable."""
    if not raw_bytes:
        return ""
    import zlib
    parts = []
    # Extract plain UTF-8/Latin-1 text operators and FlateDecode streams
    blobs = [raw_bytes]
    for m in re.finditer(rb"stream[\r\n]+(.*?)[\r\n]+endstream", raw_bytes, flags=re.DOTALL):
        try:
            blobs.append(zlib.decompress(m.group(1)))
        except Exception:
            pass
    for blob in blobs:
        for txt_m in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", blob):
            s = txt_m.group(1).decode("latin-1", errors="ignore")
            s = re.sub(r"\s+", " ", s).strip()
            if len(s) >= 2 and any(c.isalnum() for c in s):
                parts.append(s)
    return " ".join(parts)[:max_chars].strip()


def _detect_uploaded_ai_file_mime(content_type: str, filename: str, raw_bytes: bytes) -> Optional[str]:
    """Determines verified MIME type for uploaded image, PDF, or plain-text medical files."""
    ct = (content_type or "").split(";")[0].strip().lower()
    ext = os.path.splitext(filename or "")[1].strip().lower()

    if raw_bytes.startswith(b"%PDF") or ct == "application/pdf" or ext == ".pdf":
        return "application/pdf"
    if raw_bytes.startswith(b"\xff\xd8\xff") or ct in ("image/jpeg", "image/jpg") or ext in (".jpg", ".jpeg", ".jfif"):
        return "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n") or ct == "image/png" or ext == ".png":
        return "image/png"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP" or ct == "image/webp" or ext == ".webp":
        return "image/webp"
    if raw_bytes.startswith((b"GIF87a", b"GIF89a")) or ct == "image/gif" or ext == ".gif":
        return "image/gif"
    if ext == ".bmp" or ct == "image/bmp":
        return "image/bmp"
    if ext == ".heic" or ct == "image/heic":
        return "image/heic"
    if ext == ".heif" or ct == "image/heif":
        return "image/heif"
    if ct.startswith("image/"):
        return ct
    if ct in ("text/plain", "text/csv", "application/csv") or ext in (".txt", ".csv", ".md", ".log"):
        return "text/plain"
    # If octet-stream or unknown extension, inspect UTF-8 text readability as last resort
    if ct in ("", "application/octet-stream"):
        sample = raw_bytes[:512]
        if sample and b"\x00" not in sample:
            try:
                sample.decode("utf-8")
                return "text/plain"
            except Exception:
                pass
    return None


@app.post("/ai/chat")
def qarovia_ai_chat(
    data: AIChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    check_ai_rate_limit(request)
    message = (data.message or "").strip()

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty.",
        )

    # 1. Automatic Language Detection (honors explicit UI language selector + message script)
    target_lang = detect_user_language_preference(message, data.history)
    if target_lang == "en" and getattr(data, "language", None):
        pref_short = str(data.language).split("-")[0].strip().lower()
        if pref_short in {"te", "hi", "ta", "kn", "ml", "mr", "bn", "gu", "pa", "or"}:
            target_lang = pref_short
    lang_names = {
        "te": "Telugu (తెలుగు)",
        "hi": "Hindi (हिंदी)",
        "ta": "Tamil (தமிழ்)",
        "kn": "Kannada (ಕನ್ನಡ)",
        "ml": "Malayalam (മലയാളം)",
        "mr": "Marathi (मराठी)",
        "bn": "Bengali (বাংলা)",
        "gu": "Gujarati (ગુજરાતી)",
        "pa": "Punjabi (ਪੰਜਾਬੀ)",
        "or": "Odia (ଓଡ଼ିଆ)",
        "en": "English",
    }
    target_lang_name = lang_names.get(target_lang, "English")

    has_rx_ctx = bool((data.prescription_context or "").strip())

    # 2. Context-Aware Specialist Routing Engine (skip when patient is asking about an uploaded document/prescription)
    if not has_rx_ctx:
        specialist_reply = check_specialist_routing_intent(message, data.history, target_lang)
        if specialist_reply:
            return {
                "success": True,
                "reply": specialist_reply,
                "detected_language": target_lang,
                "source": "specialist_router",
            }

    # 3. Instant Intent Engine (< 1ms for greetings/emergencies; never intercept report/precaution questions when a prescription or lab report is uploaded)
    instant_reply = check_instant_ai_response(message, target_lang)
    clean_words = re.sub(r"[^a-zA-Z0-9\s]", "", message.lower()).split()
    is_simple_greeting = bool(clean_words) and len(clean_words) <= 2 and all(
        w in {"hi", "hello", "hey", "namaste", "hii", "helo", "hola"} for w in clean_words
    )
    if instant_reply and (not has_rx_ctx or is_simple_greeting):
        return {
            "success": True,
            "reply": instant_reply,
            "detected_language": target_lang,
            "source": "instant_engine",
        }

    # 4. Fast Groq Engine (valid active models with clean reasoning stripping)
    groq_key = os.getenv("GROQ_API_KEY")
    if groq_key:
        groq_models = [
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
        ]

        rx_guidance = (
            "UPLOADED PRESCRIPTION / LAB REPORT MODE: A decoded document context is provided below. "
            "Answer using the specific medicines, dosages, lab test numbers, normal/abnormal findings, and doctor notes in that context. "
            "If the patient asks what is in the report, what precautions to take, diet/avoidance advice, or how to take medicines, "
            "give clear, complete bulleted guidance including practical precautions and when to consult a doctor. "
            if has_rx_ctx
            else "Keep answers concise (2-5 sentences), warm, and reassuring. "
        )

        system_instruction = (
            "You are Q-Arovia AI, a friendly, intelligent healthcare assistant on the Q-Arovia platform. "
            f"CRITICAL MULTILINGUAL MANDATE: The user expects their response strictly in {target_lang_name}. "
            f"You MUST write your response ONLY in {target_lang_name}. "
            "If Telugu was requested or spoken, respond in natural, polite Telugu script (తెలుగు). "
            "If Hindi, respond in Hindi script (हिंदी). If English, respond in English. "
            "Do NOT output <think> tags or internal reasoning. "
            "SPECIALIST GUIDANCE: If patient asks 'which doctor' or names symptoms (fever, headache, etc.), recommend the specific specialist/department (e.g. General Physician for fever/headache). "
            "PRESCRIPTION / LAB REPORT: If the user asks about an uploaded prescription or report ('what is in the report', 'what precautions', 'explain in telugu', 'how to take medicine', 'what does 1-0-1 mean'), thoroughly explain the findings/medicines, dosages, precautions, and doctor's advice in the requested language. "
            + rx_guidance
        )

        groq_messages = [{"role": "system", "content": system_instruction}]
        if data.prescription_context:
            groq_messages.append({
                "role": "system",
                "content": f"Context of Uploaded Medical Prescription / Lab Report:\n{data.prescription_context[:4500]}"
            })
        if data.history:
            for h in data.history[-6:]:
                r = "assistant" if h.get("role") in ["assistant", "model", "ai"] else "user"
                c = str(h.get("content", "")).strip()
                if c:
                    groq_messages.append({"role": r, "content": c})
        groq_messages.append({"role": "user", "content": message})

        for g_model in groq_models:
            try:
                # Groq caps qwen/qwen3.8-27b output at 1000 OTPM; cap max_tokens cleanly per model
                g_max_tokens = 850 if "qwen" in g_model else 1200
                groq_res = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": g_model,
                        "messages": groq_messages,
                        "max_tokens": g_max_tokens,
                        "temperature": 0.2,
                    },
                    timeout=15.0,
                )
                if groq_res.ok:
                    choices = groq_res.json().get("choices", [])
                    if choices:
                        reply = _strip_ai_reasoning_tags(choices[0].get("message", {}).get("content", ""))
                        if reply:
                            return {
                                "success": True,
                                "reply": reply,
                                "detected_language": target_lang,
                                "source": "groq_fast",
                                "model": g_model,
                            }
                else:
                    logging.warning("Groq model %s HTTP %s: %s", g_model, groq_res.status_code, groq_res.text[:200])
            except Exception as groq_err:
                logging.warning("Groq fast model %s error: %s", g_model, groq_err)
                continue

    # 5. Gemini Multimodal / Multilingual Fallback Engine
    if gemini_client:
        try:
            qarovia_context = get_qarovia_ai_context(db, message)
        except Exception:
            qarovia_context = []

        gemini_instruction = (
            "You are Q-Arovia AI, a friendly healthcare assistant on the Q-Arovia platform. "
            f"MANDATORY: Respond ONLY in {target_lang_name}. "
            "If the user asks 'which doctor' or has fever/headache, suggest a General Physician. "
            "If an uploaded prescription/lab report is provided below, directly explain its findings, abnormal values, medicines, and practical daily precautions clearly in the requested language."
        )

        history_summary = ""
        if data.history:
            history_summary = "\n".join([f"{h.get('role')}: {h.get('content')}" for h in data.history[-4:]])

        prompt_body = f"""Patient Question: {message}

Previous Conversation:
{history_summary}

Uploaded Prescription / Lab Report Context:
{(data.prescription_context or 'None')[:4500]}

Hospital Context: {qarovia_context}

Provide a helpful, caring response to the patient in {target_lang_name}:"""

        fast_models = [
            "gemini-3.5-flash-lite",
            "gemini-2.5-flash",
            "gemini-flash-latest",
            "gemini-3.5-flash",
        ]

        for model_name in fast_models:
            try:
                response = gemini_client.models.generate_content(
                    model=model_name,
                    contents=prompt_body,
                    config={
                        "system_instruction": gemini_instruction,
                        "max_output_tokens": 1200,
                        "temperature": 0.2,
                    },
                )
                reply = _strip_ai_reasoning_tags(response.text if response and response.text else "")
                if reply:
                    return {
                        "success": True,
                        "reply": reply,
                        "detected_language": target_lang,
                        "model": model_name,
                        "source": "gemini_fallback",
                    }
            except Exception as model_err:
                logging.warning("Fast AI model %s error: %s", model_name, model_err)
                continue

    # 6. Graceful Instant Fallback
    fallback_text = get_qarovia_ai_fallback(message)
    return {
        "success": True,
        "reply": fallback_text,
        "detected_language": target_lang,
        "fallback": True,
    }


# ============================================================
# Q-AROVIA AI - MULTILINGUAL AUDIO TTS & TRANSCRIBE ENGINE
# Supports All Indian Languages: Telugu, Hindi, Tamil, Kannada,
# Malayalam, Marathi, Bengali, Gujarati, Punjabi, Odia, English
# ============================================================

TTS_AUDIO_CACHE = {}


def split_text_into_tts_chunks(text: str, max_chunk_len: int = 180) -> list[str]:
    """
    Splits long explanation text into natural spoken phrases/sentences under max_chunk_len
    without breaking words or sentence flow. Supports Telugu, Hindi, Tamil, English, etc.
    """
    clean = re.sub(r'\s+', ' ', text).strip()
    if not clean:
        return []
    if len(clean) <= max_chunk_len:
        return [clean]

    sentences = re.split(r'([.!?।\n]+)', clean)
    chunks = []
    current = ''

    for i in range(0, len(sentences), 2):
        sentence = sentences[i]
        sep = sentences[i+1] if i + 1 < len(sentences) else ''
        piece = (sentence + sep).strip()
        if not piece:
            continue

        if len(piece) <= max_chunk_len:
            if current and len(current) + len(piece) + 1 > max_chunk_len:
                chunks.append(current.strip())
                current = piece
            else:
                current = (current + ' ' + piece).strip()
        else:
            words = piece.split(' ')
            for w in words:
                if not w:
                    continue
                if current and len(current) + len(w) + 1 > max_chunk_len:
                    chunks.append(current.strip())
                    current = w
                else:
                    current = (current + ' ' + w).strip()
    if current.strip():
        chunks.append(current.strip())
    return [c for c in chunks if c]


class QAroviaTTSRequest(BaseModel):
    text: str
    lang: str = "en"


@app.post("/ai/tts")
def qarovia_ai_text_to_speech_post(req: QAroviaTTSRequest):
    """Accepts JSON body for extra-long full-chat voice queries without URL limits."""
    return qarovia_ai_text_to_speech(req.text, req.lang)


@app.get("/ai/tts")
def qarovia_ai_text_to_speech(text: str, lang: str = "en"):
    """
    Streams crystal-clear native MP3 speech in ALL Indian languages.
    Plays on any phone speaker, Android WebView, and browser without
    requiring phone system voice packages to be installed.
    Supports complete multi-paragraph full-chat voice explanations with
    seamless MP3 chunk concatenation and in-memory caching.
    """
    clean_text = (text or "").strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text is required.")

    # Limit total speech text to 2000 characters (~2 minutes of full detailed voice explanation)
    clean_text = clean_text[:2000]

    lang_code = lang.split("-")[0].lower() if "-" in lang else lang.lower()
    valid_langs = {"te", "hi", "ta", "kn", "ml", "mr", "bn", "gu", "pa", "en"}
    if lang_code == "or":
        lang_code = "hi"
    if lang_code not in valid_langs:
        lang_code = "en"

    cache_key = (clean_text, lang_code)
    if cache_key in TTS_AUDIO_CACHE:
        return Response(
            content=TTS_AUDIO_CACHE[cache_key],
            media_type="audio/mpeg",
            headers={
                "Cache-Control": "public, max-age=86400",
                "Access-Control-Allow-Origin": "*",
            },
        )

    chunks = split_text_into_tts_chunks(clean_text, max_chunk_len=180)
    if not chunks:
        chunks = [clean_text[:180]]

    # Limit to max 12 chunks to prevent timeouts
    chunks = chunks[:12]

    audio_chunks = []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    }

    try:
        for chunk in chunks:
            chunk_cache_key = ("__chunk__" + chunk, lang_code)
            if chunk_cache_key in TTS_AUDIO_CACHE:
                audio_chunks.append(TTS_AUDIO_CACHE[chunk_cache_key])
                continue

            tts_url = (
                f"https://translate.google.com/translate_tts?ie=UTF-8&tl={lang_code}&client=tw-ob&q="
                + requests.utils.quote(chunk)
            )
            resp = requests.get(tts_url, headers=headers, timeout=5.0)
            if resp.ok and len(resp.content) > 100:
                if len(TTS_AUDIO_CACHE) < 1000:
                    TTS_AUDIO_CACHE[chunk_cache_key] = resp.content
                audio_chunks.append(resp.content)
            else:
                logging.warning("TTS chunk fetch failed for: %s", chunk[:30])

        if not audio_chunks:
            raise HTTPException(status_code=502, detail="TTS upstream failed.")

        combined_audio = b"".join(audio_chunks)
        if len(TTS_AUDIO_CACHE) < 1000:
            TTS_AUDIO_CACHE[cache_key] = combined_audio

        return Response(
            content=combined_audio,
            media_type="audio/mpeg",
            headers={
                "Cache-Control": "public, max-age=86400",
                "Access-Control-Allow-Origin": "*",
            },
        )
    except Exception as e:
        logging.warning("TTS audio fetch error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/ai/transcribe")
async def qarovia_ai_transcribe_audio(
    request: Request,
    audio: UploadFile = File(...),
    language: Optional[str] = Form("te-IN"),
):
    check_ai_rate_limit(request)
    """
    Transcribes audio speech in any Indian language using Groq Whisper or Gemini.
    """
    try:
        content = await audio.read()
        if not content:
            raise HTTPException(status_code=400, detail="Empty audio file.")

        groq_key = os.getenv("GROQ_API_KEY")
        if groq_key:
            try:
                whisper_res = requests.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {groq_key}"},
                    files={"file": (audio.filename or "speech.webm", content, audio.content_type or "audio/webm")},
                    data={"model": "whisper-large-v3", "temperature": 0.0},
                    timeout=5.0,
                )
                if whisper_res.ok:
                    transcription = whisper_res.json().get("text", "").strip()
                    if transcription:
                        return {"success": True, "text": transcription, "source": "groq_whisper"}
            except Exception as e:
                logging.warning("Groq whisper error: %s", e)

        return {"success": False, "error": "Transcription unavailable."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# Q-AROVIA AI - PRESCRIPTION & MEDICAL REPORT EXPLAINER
# ============================================================

@app.post("/ai/analyze-prescription")
@app.post("/ai/analyze-prescription/")
async def qarovia_ai_analyze_prescription(
    request: Request,
    photo: Optional[UploadFile] = File(None),
    file: Optional[UploadFile] = File(None),
    notes: Optional[str] = Form(""),
    language: Optional[str] = Form(""),
    db: Session = Depends(get_db),
):
    check_ai_rate_limit(request)
    """
    Q-Arovia AI Multimodal Vision & Document Engine:
    Reads doctor's handwriting, prescription photos, PDF reports, lab reports, and text/CSV files,
    and explains medicines, dosages, diagnosis, and precautions in simple language.
    """
    uploaded_file = photo or file
    if not uploaded_file:
        raise HTTPException(status_code=400, detail="Prescription image or medical file is required.")

    raw_bytes = await uploaded_file.read()
    if len(raw_bytes) == 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(raw_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds maximum limit of 10 MB.")

    detected_mime = _detect_uploaded_ai_file_mime(
        uploaded_file.content_type or "",
        uploaded_file.filename or "",
        raw_bytes,
    )
    if not detected_mime:
        raise HTTPException(
            status_code=400,
            detail="Please upload a valid photo (JPG, PNG, WebP) or medical document (PDF, TXT, CSV)."
        )

    user_note_str = (notes or "").strip()
    note_lower = user_note_str.lower()

    # Detect user requested language from note or explicit UI selector
    detected_target_lang = None
    if any(k in note_lower for k in ["telugu", "తెలుగు"]):
        detected_target_lang = "Telugu"
    elif any(k in note_lower for k in ["hindi", "हिंदी"]):
        detected_target_lang = "Hindi"
    elif any(k in note_lower for k in ["tamil", "தமிழ்"]):
        detected_target_lang = "Tamil"
    elif any(k in note_lower for k in ["kannada", "ಕನ್ನಡ"]):
        detected_target_lang = "Kannada"
    elif any(k in note_lower for k in ["marathi", "मराठी"]):
        detected_target_lang = "Marathi"
    elif any(k in note_lower for k in ["bengali", "বাংলা"]):
        detected_target_lang = "Bengali"
    elif any(k in note_lower for k in ["gujarati", "ગુજરાતી"]):
        detected_target_lang = "Gujarati"
    elif any(k in note_lower for k in ["malayalam", "മലയാളം"]):
        detected_target_lang = "Malayalam"
    elif any(k in note_lower for k in ["punjabi", "ਪੰਜਾਬੀ"]):
        detected_target_lang = "Punjabi"
    elif any(k in note_lower for k in ["urdu", "اردو"]):
        detected_target_lang = "Urdu"
    elif any(k in note_lower for k in ["odia", "oriya", "ଓଡ଼ିଆ"]):
        detected_target_lang = "Odia"
    elif language and language not in ("auto", "en-IN", "en"):
        lang_code_map = {
            "te": "Telugu", "hi": "Hindi", "ta": "Tamil", "kn": "Kannada",
            "ml": "Malayalam", "mr": "Marathi", "bn": "Bengali", "gu": "Gujarati",
            "pa": "Punjabi", "or": "Odia",
        }
        detected_target_lang = lang_code_map.get(str(language).split("-")[0].lower())

    if detected_target_lang:
        lang_directive = (
            f"CRITICAL LANGUAGE MANDATE: Respond in {detected_target_lang}. "
            f"You MUST write your entire response, headings, explanations, dosage instructions, and warnings in {detected_target_lang}. "
            f"Do NOT use English unless English was requested; generate all text naturally and fluently in {detected_target_lang}."
        )
    elif user_note_str:
        lang_directive = (
            f"LANGUAGE MANDATE: The patient provided this note: \"{user_note_str}\". "
            "If this note asks for a specific language, write in that language; otherwise write in clear English."
        )
    else:
        lang_directive = (
            "LANGUAGE MANDATE: Explain and decode everything clearly in English."
        )

    patient_note_context = f"Patient Note: {user_note_str}" if user_note_str else ""
    doc_kind_label = "medical document / PDF" if detected_mime == "application/pdf" else ("text medical report" if detected_mime == "text/plain" else "image")

    prescription_system_prompt = f"""You are Q-Arovia AI's Expert Medical Prescription & Lab Report Decoder.
A patient has uploaded a {doc_kind_label} ({uploaded_file.filename or 'upload'}).

{lang_directive}

Start directly with the structured headings below (skip long intro greetings) and make sure EVERY medicine or lab finding AND complete precautions fit cleanly without stopping mid-sentence.

1. IF THIS IS A LAB REPORT / DIAGNOSTIC REPORT / SCAN / DISCHARGE SUMMARY:
   - 📋 **WHAT IS IN THIS REPORT (SUMMARY)**: Clearly explain what tests/scan were done and the overall summary (what is normal vs what needs medical attention).
   - 🔬 **TEST VALUES & KEY FINDINGS DECODED**: List ALL key/abnormal values clearly (`Test: Patient Value vs Normal Range -> Normal / High / Low / Borderline`) and explain in simple patient-friendly words what each result means.
   - 🛡️ **PRECAUTIONS & DAILY CARE YOU CAN TAKE**: Give specific, safe, practical precautions tailored directly to the report's findings (hydration, diet & foods to eat/avoid, rest, monitoring tips, and things/self-medication to avoid). Remind the patient not to start or stop medicines without consulting their doctor.
   - 🩺 **DOCTOR FOLLOW-UP & ⚠️ RED FLAG WARNINGS**: Suggest the right specialist department to consult if needed and list urgent emergency symptoms.

2. IF THIS IS A DOCTOR'S PRESCRIPTION / MEDICINE SHEET / MEDICINE PACK:
   - 📋 **DOCTOR'S DIAGNOSIS & CLINICAL OBSERVATIONS**: Condition or symptoms the prescription appears to target.
   - 💊 **PRESCRIBED MEDICINES & HOW TO TAKE THEM**: Decode EVERY medicine completely (Name, what it is used for, exact schedule `1-0-1`, `TDS`, `OD`, `BBF` = before breakfast, `PC` = after food, `HS` = bedtime, `SOS` = only when needed, and duration).
   - 🛡️ **PRECAUTIONS WHILE TAKING THESE MEDICINES**: Practical safety precautions (taking after food, completing full antibiotic course, avoiding alcohol/driving if drowsy, avoiding double dosing, hydration/diet advice).
   - 🔬 **ADVISED LAB TESTS / FOLLOW-UP** (if written) + **⚠️ RED FLAG WARNINGS** (allergic rash, breathing difficulty, worsening high fever -> seek emergency care).
   - ℹ️ **PATIENT SAFETY NOTE**: Always verify exact medicine names, strengths, and dosages with your doctor or licensed pharmacist.

3. IF THIS UPLOADED FILE IS NOT A MEDICAL DOCUMENT (or is too blurry/unreadable):
   - Clearly explain what is visible (strictly honoring the {detected_target_lang if detected_target_lang else 'English'} language requirement above) and ask the patient to upload a clear, well-lit photo or PDF of their doctor's prescription or lab report.

Do NOT include <think> reasoning tags in your reply.
{patient_note_context}
"""

    groq_key = os.getenv("GROQ_API_KEY")
    is_image = detected_mime.startswith("image/")
    is_pdf = detected_mime == "application/pdf"
    is_text = detected_mime == "text/plain"
    gemini_doc_models = ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-flash-latest", "gemini-3.5-flash"]

    # --- PATH A: Plain Text / CSV Medical Files -> Groq Fast (openai/gpt-oss-120b) -> Gemini Fallback ---
    if is_text:
        decoded_text = raw_bytes.decode("utf-8", errors="replace").strip()[:12000]
        if decoded_text and groq_key:
            for g_txt_model, g_txt_max in [("openai/gpt-oss-120b", 1800), ("qwen/qwen3.8-27b", 900)]:
                try:
                    groq_res = requests.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                        json={
                            "model": g_txt_model,
                            "messages": [
                                {"role": "system", "content": prescription_system_prompt},
                                {"role": "user", "content": f"Uploaded Medical File Content:\n\n{decoded_text}"},
                            ],
                            "max_tokens": g_txt_max,
                            "temperature": 0.2,
                        },
                        timeout=20.0,
                    )
                    if groq_res.ok:
                        choices = groq_res.json().get("choices", [])
                        if choices:
                            analysis = _strip_ai_reasoning_tags(choices[0].get("message", {}).get("content", ""))
                            if analysis and len(analysis) > 20:
                                return {"success": True, "analysis": analysis, "model": g_txt_model, "source": "groq_text_file"}
                except Exception as gt_err:
                    logging.warning("Groq text file decode error (%s): %s", g_txt_model, gt_err)

        if gemini_client and decoded_text:
            for v_model in gemini_doc_models:
                try:
                    res = gemini_client.models.generate_content(
                        model=v_model,
                        contents=[prescription_system_prompt + "\n\nUploaded Medical File Content:\n\n" + decoded_text],
                        config={"max_output_tokens": 2048, "temperature": 0.2},
                    )
                    txt = _strip_ai_reasoning_tags(res.text if res and res.text else "")
                    if txt and len(txt) > 20:
                        return {"success": True, "analysis": txt, "model": v_model, "source": "gemini_text_file"}
                except Exception as gm_err:
                    logging.warning("Gemini text file model %s failed: %s", v_model, gm_err)

    # --- PATH B: PDF Medical Reports -> Gemini Native PDF -> Python Text + Groq Fallback ---
    if is_pdf:
        if gemini_client:
            try:
                from google.genai import types
                for v_model in gemini_doc_models:
                    try:
                        res = gemini_client.models.generate_content(
                            model=v_model,
                            contents=[
                                types.Part.from_bytes(data=raw_bytes, mime_type="application/pdf"),
                                prescription_system_prompt,
                            ],
                            config={"max_output_tokens": 2048, "temperature": 0.2},
                        )
                        txt = _strip_ai_reasoning_tags(res.text if res and res.text else "")
                        if txt and len(txt) > 20:
                            return {
                                "success": True,
                                "analysis": txt,
                                "model": v_model,
                                "source": "gemini_pdf_multimodal",
                            }
                    except Exception as pdf_m_err:
                        logging.warning("Gemini PDF model %s failed: %s", v_model, pdf_m_err)
            except Exception as pdf_err:
                logging.warning("Gemini PDF dispatcher error: %s", pdf_err)

        pdf_extracted = _extract_pdf_text_fallback(raw_bytes)
        if pdf_extracted and groq_key:
            for g_pdf_model, g_pdf_max in [("openai/gpt-oss-120b", 1800), ("qwen/qwen3.8-27b", 900)]:
                try:
                    groq_res = requests.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                        json={
                            "model": g_pdf_model,
                            "messages": [
                                {"role": "system", "content": prescription_system_prompt},
                                {"role": "user", "content": f"Extracted Medical PDF Text:\n\n{pdf_extracted}"},
                            ],
                            "max_tokens": g_pdf_max,
                            "temperature": 0.2,
                        },
                        timeout=20.0,
                    )
                    if groq_res.ok:
                        choices = groq_res.json().get("choices", [])
                        if choices:
                            analysis = _strip_ai_reasoning_tags(choices[0].get("message", {}).get("content", ""))
                            if analysis and len(analysis) > 20:
                                return {"success": True, "analysis": analysis, "model": g_pdf_model, "source": "groq_pdf_text_fallback"}
                except Exception as g_pdf_err:
                    logging.warning("Groq PDF fallback error (%s): %s", g_pdf_model, g_pdf_err)

    # --- PATH C: Photo / Image Prescriptions & Lab Reports -> Gemini Vision (Full 2048 tokens) -> Groq Vision Fallback ---
    if is_image:
        if gemini_client:
            try:
                from google.genai import types
                for v_model in gemini_doc_models:
                    try:
                        res = gemini_client.models.generate_content(
                            model=v_model,
                            contents=[
                                types.Part.from_bytes(data=raw_bytes, mime_type=detected_mime),
                                prescription_system_prompt
                            ],
                            config={"max_output_tokens": 2048, "temperature": 0.2},
                        )
                        txt = _strip_ai_reasoning_tags(res.text if res and res.text else "")
                        if txt and len(txt) > 20:
                            return {
                                "success": True,
                                "analysis": txt,
                                "model": v_model,
                                "source": "gemini_multimodal_vision"
                            }
                    except Exception as m_err:
                        logging.warning("Gemini Vision model %s failed: %s", v_model, m_err)
                        continue
            except Exception as gemini_err:
                logging.warning("Gemini vision dispatcher error: %s", gemini_err)

        if groq_key and detected_mime in ("image/jpeg", "image/png", "image/webp", "image/gif") and len(raw_bytes) <= 3_500_000:
            try:
                b64_image = base64.b64encode(raw_bytes).decode("utf-8")
                data_uri = f"data:{detected_mime};base64,{b64_image}"
                groq_res = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": "qwen/qwen3.8-27b",
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prescription_system_prompt},
                                    {"type": "image_url", "image_url": {"url": data_uri}}
                                ]
                            }
                        ],
                        "max_tokens": 900,
                        "temperature": 0.2,
                    },
                    timeout=22.0,
                )
                if groq_res.ok:
                    choices = groq_res.json().get("choices", [])
                    if choices:
                        analysis = _strip_ai_reasoning_tags(choices[0].get("message", {}).get("content", ""))
                        if analysis and len(analysis) > 20:
                            return {
                                "success": True,
                                "analysis": analysis,
                                "model": "qwen/qwen3.8-27b",
                                "source": "groq_fast_vision"
                            }
                else:
                    logging.warning("Groq vision HTTP %s: %s", groq_res.status_code, groq_res.text[:200])
            except Exception as groq_err:
                logging.warning("Groq fast vision error: %s", groq_err)

        # --- 3. Intelligent Clinical Guide Fallback ---
    clinical_guide = (
        "📋 **Doctor's Prescription & Medical Report Decoder (Q-Arovia AI)**\n\n"
        "Your medical document has been received, but the live AI vision service is temporarily busy. Here is a quick clinical reference while you retry:\n\n"
        "💊 **Dosage Schedule Abbreviations Explained:**\n"
        "• **OD (Once Daily)**: Take 1 time per day (usually morning)\n"
        "• **BD / BID (Twice Daily / 1-0-1)**: Take 1 in morning and 1 at night\n"
        "• **TDS / TID (Thrice Daily / 1-1-1)**: Take 1 morning, 1 afternoon, 1 night\n"
        "• **QID (Four Times Daily)**: Take every 6 hours\n"
        "• **BBF / AC**: Take before food on an empty stomach\n"
        "• **PC / AF**: Take after meals (to prevent stomach irritation)\n"
        "• **SOS**: Take only when needed (e.g. Paracetamol if fever > 100°F or severe pain)\n"
        "• **HS**: Take at bedtime right before sleeping\n\n"
        "🔬 **Common Lab Tests:**\n"
        "• **CBC**: Complete Blood Count (checks hemoglobin, WBC, platelets)\n"
        "• **LFT / KFT**: Liver / Kidney Function Tests\n"
        "• **RBS / FBS / HbA1c**: Blood Sugar & 3-month diabetes control\n\n"
        "⚠️ **Safety & Precautions:**\n"
        "1. Verify exact medicine brand and strength with your certified pharmacist.\n"
        "2. Do not stop antibiotic courses midway without consulting your doctor.\n"
        "3. Seek immediate emergency casualty care if experiencing chest pain, high fever with breathlessness, or severe allergic reaction."
    )
    return {
        "success": True,
        "analysis": clinical_guide,
        "source": "clinical_guide_fallback",
        "fallback": True,
    }

@app.post("/registration/request-otp")
def request_registration_otp(
    data: RegistrationOTPRequest,
    db: Session = Depends(get_db),
):
    role = data.role.strip().lower()
    email = data.email.strip().lower()

    if role not in ["patient", "hospital"]:
        raise HTTPException(
            status_code=400,
            detail="Role must be patient or hospital",
        )

    if not email or "@" not in email:
        raise HTTPException(
            status_code=400,
            detail="Please provide a valid email address",
        )

    if role == "patient":
        existing = (
            db.query(Patient)
            .filter(Patient.email == email)
            .first()
        )
    else:
        existing = (
            db.query(Hospital)
            .filter(Hospital.email == email)
            .first()
        )

    if existing:
        raise HTTPException(
            status_code=400,
            detail="This email is already registered",
        )

    # Check 60-second rate limit cooldown to prevent spamming
    recent_otp = (
        db.query(RegistrationOTP)
        .filter(
            RegistrationOTP.role == role,
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
            RegistrationOTP.created_at > datetime.utcnow() - timedelta(seconds=60),
        )
        .first()
    )
    if recent_otp:
        remaining_secs = int(60 - (datetime.utcnow() - recent_otp.created_at).total_seconds())
        remaining_secs = max(1, remaining_secs)
        raise HTTPException(
            status_code=429,
            detail=f"Please wait {remaining_secs} seconds before requesting a new OTP."
        )

    otp = f"{secrets.randbelow(1000000):06d}"
    otp_hash = hashlib.sha256(otp.encode()).hexdigest()

    try:
        db.query(RegistrationOTP).filter(
            RegistrationOTP.role == role,
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
        ).delete(synchronize_session=False)

        otp_record = RegistrationOTP(
            role=role,
            contact_method="email",
            contact_value=email,
            otp_hash=otp_hash,
            expires_at=datetime.utcnow() + timedelta(minutes=10),
            attempts=0,
            verified=False,
        )

        db.add(otp_record)
        db.commit()

        try:
            send_otp_email(email, otp)
        except Exception as exc:
            import logging
            logging.error("Registration OTP email sending failed to %s: %s", email, exc)
            logging.info("Registration OTP generated successfully for %s", email)
            raise HTTPException(
                status_code=500,
                detail="Unable to send verification email. Please verify your email address or try again later.",
            )

        return {
            "success": True,
            "message": "Verification code has been sent to your email address. Please check your inbox and spam folder.",
        }

    except Exception as exc:
        if isinstance(exc, HTTPException):
            raise exc
        import logging
        logging.exception("Registration OTP request failed")
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Unable to send verification code. Please try again later.",
        )

@app.post("/registration/verify-otp")
def verify_registration_otp(
    data: RegistrationOTPVerifyRequest,
    db: Session = Depends(get_db),
):
    role = data.role.strip().lower()
    email = data.email.strip().lower()
    otp = data.otp.strip()

    if role not in ["patient", "hospital"]:
        raise HTTPException(
            status_code=400,
            detail="Invalid registration role",
        )

    if len(otp) != 6 or not otp.isdigit():
        raise HTTPException(
            status_code=400,
            detail="Enter a valid 6-digit OTP",
        )

    otp_record = (
        db.query(RegistrationOTP)
        .filter(
            RegistrationOTP.role == role,
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
            RegistrationOTP.verified == False,
        )
        .order_by(RegistrationOTP.created_at.desc())
        .first()
    )

    if not otp_record:
        raise HTTPException(
            status_code=400,
            detail="OTP not found. Please request a new OTP.",
        )

    if otp_record.expires_at <= datetime.utcnow():
        db.delete(otp_record)
        db.commit()
        raise HTTPException(
            status_code=400,
            detail="OTP expired. Please request a new OTP.",
        )

    if otp_record.attempts >= 5:
        db.delete(otp_record)
        db.commit()
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Please request a new OTP.",
        )

    otp_record.attempts += 1
    submitted_hash = hashlib.sha256(otp.encode()).hexdigest()

    if not hmac.compare_digest(
        submitted_hash,
        otp_record.otp_hash,
    ):
        db.commit()
        raise HTTPException(
            status_code=400,
            detail="Incorrect OTP. Please try again.",
        )

    otp_record.verified = True
    db.commit()

    return {
        "success": True,
        "message": "Email verified successfully",
    }


# ============================================================
# FORGOT PASSWORD MODELS & ENDPOINTS
# ============================================================

class ForgotPasswordRequest(BaseModel):
    role: str = "patient"
    email: str

class ResetPasswordRequest(BaseModel):
    role: str = "patient"
    email: str
    otp: str
    new_password: str

@app.post("/auth/forgot-password/request-otp")
def request_forgot_password_otp(
    data: ForgotPasswordRequest,
    db: Session = Depends(get_db),
):
    role = data.role.strip().lower()
    email = data.email.strip().lower()

    if role not in ["patient", "hospital"]:
        raise HTTPException(
            status_code=400,
            detail="Role must be patient or hospital",
        )

    if not email or "@" not in email:
        raise HTTPException(
            status_code=400,
            detail="Please provide a valid email address",
        )

    if role == "patient":
        user = db.query(Patient).filter(Patient.email == email).first()
    else:
        user = db.query(Hospital).filter(Hospital.email == email).first()

    if not user:
        raise HTTPException(
            status_code=404,
            detail="No account found with this email address.",
        )

    # Check 60-second rate limit cooldown to prevent spamming
    recent_reset_otp = (
        db.query(RegistrationOTP)
        .filter(
            RegistrationOTP.role == f"reset_{role}",
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
            RegistrationOTP.created_at > datetime.utcnow() - timedelta(seconds=60),
        )
        .first()
    )
    if recent_reset_otp:
        remaining_secs = int(60 - (datetime.utcnow() - recent_reset_otp.created_at).total_seconds())
        remaining_secs = max(1, remaining_secs)
        raise HTTPException(
            status_code=429,
            detail=f"Please wait {remaining_secs} seconds before requesting another reset code."
        )

    otp = f"{secrets.randbelow(1000000):06d}"
    otp_hash = hashlib.sha256(otp.encode()).hexdigest()

    try:
        db.query(RegistrationOTP).filter(
            RegistrationOTP.role == f"reset_{role}",
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
        ).delete(synchronize_session=False)

        otp_record = RegistrationOTP(
            role=f"reset_{role}",
            contact_method="email",
            contact_value=email,
            otp_hash=otp_hash,
            expires_at=datetime.utcnow() + timedelta(minutes=10),
            attempts=0,
            verified=False,
        )

        db.add(otp_record)
        db.commit()

        try:
            send_otp_email(email, otp, purpose="reset")
        except Exception as exc:
            import logging
            logging.error("Password reset OTP email sending failed to %s: %s", email, exc)
            logging.info("Password reset OTP generated successfully for %s", email)
            raise HTTPException(
                status_code=500,
                detail="Unable to send password reset email. Please try again later.",
            )

        return {
            "success": True,
            "message": "Password reset code has been sent to your email address. Please check your inbox and spam folder.",
        }

    except Exception as exc:
        if isinstance(exc, HTTPException):
            raise exc
        import logging
        logging.exception("Forgot password OTP request failed")
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Unable to process password reset request. Please try again later.",
        )


@app.post("/auth/forgot-password/reset")
def reset_password(
    data: ResetPasswordRequest,
    db: Session = Depends(get_db),
):
    role = data.role.strip().lower()
    email = data.email.strip().lower()
    otp = data.otp.strip()
    new_password = data.new_password.strip()

    if role not in ["patient", "hospital"]:
        raise HTTPException(
            status_code=400,
            detail="Role must be patient or hospital",
        )

    if len(otp) != 6 or not otp.isdigit():
        raise HTTPException(
            status_code=400,
            detail="Enter a valid 6-digit OTP",
        )

    if len(new_password) < 6:
        raise HTTPException(
            status_code=400,
            detail="Password must be at least 6 characters long",
        )

    otp_record = (
        db.query(RegistrationOTP)
        .filter(
            RegistrationOTP.role == f"reset_{role}",
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
            RegistrationOTP.verified == False,
        )
        .order_by(RegistrationOTP.created_at.desc())
        .first()
    )

    if not otp_record:
        raise HTTPException(
            status_code=400,
            detail="OTP not found or expired. Please request a new OTP.",
        )

    if otp_record.expires_at <= datetime.utcnow():
        db.delete(otp_record)
        db.commit()
        raise HTTPException(
            status_code=400,
            detail="OTP expired. Please request a new OTP.",
        )

    if otp_record.attempts >= 5:
        db.delete(otp_record)
        db.commit()
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Please request a new OTP.",
        )

    otp_record.attempts += 1
    submitted_hash = hashlib.sha256(otp.encode()).hexdigest()

    if not hmac.compare_digest(submitted_hash, otp_record.otp_hash):
        db.commit()
        raise HTTPException(
            status_code=400,
            detail="Incorrect OTP. Please try again.",
        )

    if role == "patient":
        user = db.query(Patient).filter(Patient.email == email).first()
    else:
        user = db.query(Hospital).filter(Hospital.email == email).first()

    if not user:
        raise HTTPException(
            status_code=404,
            detail="Account not found",
        )

    user.password = hash_password(new_password)
    db.delete(otp_record)
    db.commit()

    # Revoke all active sessions for this account upon password change (QA-AUTH-001)
    revoke_all_user_sessions(db, user_id=user.id, role=role)

    return {
        "success": True,
        "message": "Password reset successfully! You can now log in with your new password.",
    }


# ============================================================
# SESSION MANAGEMENT (QA-AUTH-001)
# ============================================================

class RefreshTokenRequest(BaseModel):
    refresh_token: Optional[str] = None
    access_token: Optional[str] = None


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = None


@app.post("/auth/refresh")
async def refresh_session_token(
    request: Request,
    data: Optional[RefreshTokenRequest] = None,
    db: Session = Depends(get_db),
):
    """Rotates refresh token strictly and issues a new access token (QA-AUTH-001)."""
    token = None
    if data and data.refresh_token:
        token = data.refresh_token.strip()
    if not token:
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("refresh_token"):
                token = str(body["refresh_token"]).strip()
        except Exception:
            pass
    if not token and request.cookies.get("refresh_token"):
        token = request.cookies.get("refresh_token")

    if not token:
        raise HTTPException(status_code=401, detail="Missing or invalid refresh token.")

    new_access, new_refresh = rotate_user_session(db, token, request)
    response = JSONResponse(content={
        "success": True,
        "access_token": new_access,
        "refresh_token": new_refresh,
        "token_type": "bearer",
        "expires_in": 7 * 86400,
    })
    response.set_cookie(
        key="refresh_token",
        value=new_refresh,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=REFRESH_TOKEN_EXPIRE_DAYS * 86400,
    )
    return response


@app.post("/auth/logout")
async def logout_user(
    request: Request,
    data: Optional[LogoutRequest] = None,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_optional_auth_user),
):
    """Revokes session on logout (QA-AUTH-001)."""
    token = None
    if data and data.refresh_token:
        token = data.refresh_token.strip()
    if not token:
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("refresh_token"):
                token = str(body["refresh_token"]).strip()
        except Exception:
            pass
    if not token and request.cookies.get("refresh_token"):
        token = request.cookies.get("refresh_token")

    if token:
        revoke_user_session_by_token(db, token)
    elif current_user:
        revoke_all_user_sessions(
            db,
            current_user["user_id"],
            current_user["role"],
            staff_id=current_user.get("staff_id"),
        )

    response = JSONResponse(content={"success": True, "message": "Successfully logged out."})
    response.delete_cookie("refresh_token")
    return response


@app.post("/auth/logout-all")
def logout_all_sessions(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Revokes all active sessions for the authenticated user across all devices (QA-AUTH-001)."""
    count = revoke_all_user_sessions(
        db,
        current_user["user_id"],
        current_user["role"],
        staff_id=current_user.get("staff_id"),
    )
    return {"success": True, "message": f"Successfully revoked {count} active sessions."}


@app.get("/auth/sessions")
def list_user_sessions(
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Lists all active sessions for the authenticated user (QA-AUTH-001)."""
    q = db.query(UserSession).filter(
        UserSession.user_id == current_user["user_id"],
        UserSession.role == current_user["role"],
        UserSession.is_revoked == False,
        UserSession.expires_at > datetime.utcnow(),
    )
    if current_user["role"] == "hospital" and current_user.get("staff_id") is not None:
        q = q.filter(UserSession.device_info.like(f"%| staff:{int(current_user['staff_id'])}"))
    sessions = q.order_by(UserSession.last_active.desc()).all()

    return {
        "success": True,
        "sessions": [
            {
                "id": s.id,
                "device_info": s.device_info,
                "ip_address": s.ip_address,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "last_active": s.last_active.isoformat() if s.last_active else None,
                "expires_at": s.expires_at.isoformat() if s.expires_at else None,
            }
            for s in sessions
        ],
    }


@app.delete("/auth/sessions/{session_id}")
def revoke_specific_session(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Revokes a specific session owned by the authenticated user (QA-AUTH-001)."""
    q = db.query(UserSession).filter(
        UserSession.id == session_id,
        UserSession.user_id == current_user["user_id"],
        UserSession.role == current_user["role"],
    )
    if current_user["role"] == "hospital" and current_user.get("staff_id") is not None:
        q = q.filter(UserSession.device_info.like(f"%| staff:{int(current_user['staff_id'])}"))
    session = q.first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    session.is_revoked = True
    db.commit()
    return {"success": True, "message": "Session revoked successfully."}


class PatientLogin(BaseModel):

    email: str

    password: str


class PatientProfileUpdate(BaseModel):
    credential: Optional[str] = None
    phone: str


class PatientMeUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    age: Optional[int] = None
    date_of_birth: Optional[date] = None
    gender: Optional[str] = None
    blood_group: Optional[str] = None
    address: Optional[str] = None
    emergency_contact: Optional[str] = None
    profile_photo_url: Optional[str] = None


class HospitalRegister(BaseModel):

    name: str

    email: str

    phone: Optional[str] = None

    city: Optional[str] = None

    address: Optional[str] = None

    description: Optional[str] = None

    license_id: Optional[str] = None

    token_fee: int = 0

    password: str


class HospitalLogin(BaseModel):

    email: str

    password: str


class HospitalClosureRequest(BaseModel):
    closure_date: str
    reason: Optional[str] = "Scheduled Hospital Holiday / Maintenance"
    branch_id: Optional[int] = None

class DoctorLeaveRequest(BaseModel):
    leave_date: str
    reason: Optional[str] = "Doctor on Personal / Medical Leave"

class HospitalUpdate(BaseModel):

    name: Optional[str] = None
    phone: Optional[str] = None
    ambulance_phone: Optional[str] = None
    daily_token_limit: Optional[int] = None
    opening_time: Optional[str] = None
    closing_time: Optional[str] = None
    break_start_time: Optional[str] = None
    break_end_time: Optional[str] = None

    city: Optional[str] = None

    address: Optional[str] = None

    description: Optional[str] = None

    token_fee: Optional[int] = None

    latitude: Optional[Union[float, str]] = None

    longitude: Optional[Union[float, str]] = None

    registration_number: Optional[str] = None
    issuing_authority: Optional[str] = None
    license_id: Optional[str] = None


class GoogleCredentialRequest(BaseModel):

    credential: str


class GenericGoogleLoginRequest(BaseModel):

    credential: str

    role: str


class DoctorCreate(BaseModel):

    hospital_id: int

    name: str

    department: str

    specialization: Optional[str] = None

    experience: Optional[str] = None
    room_number: Optional[str] = None
    token_fee: Optional[int] = 50
    is_available: bool = True
    branch_id: Optional[int] = None
    branch_ids: Optional[List[int]] = None
    doctor_profile_id: Optional[int] = None

class HospitalDoctorCreate(BaseModel):
    name: str
    department: str
    specialization: Optional[str] = None
    experience: Optional[str] = None
    room_number: Optional[str] = None
    token_fee: Optional[int] = 50

    # Doctor availability
    available_days: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    is_available: bool = True
    image_url: Optional[str] = None
    branch_id: Optional[int] = None
    branch_ids: Optional[List[int]] = None
    doctor_profile_id: Optional[int] = None

class DoctorBranchAssignmentEntry(BaseModel):
    branch_id: int
    room_number: Optional[str] = None
    token_fee: Optional[int] = None
    daily_token_limit: Optional[int] = 50
    available_days: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    is_available: bool = True

class OrganizationDoctorProfileCreate(BaseModel):
    name: str
    department: str
    specialization: Optional[str] = None
    experience: Optional[str] = None
    qualification: Optional[str] = None
    bio: Optional[str] = None
    default_token_fee: Optional[int] = 50
    branch_assignments: Optional[List[DoctorBranchAssignmentEntry]] = None
    branch_ids: Optional[List[int]] = None
    room_number: Optional[str] = None
    available_days: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    is_available: bool = True

class OrganizationDoctorProfileUpdate(BaseModel):
    name: Optional[str] = None
    department: Optional[str] = None
    specialization: Optional[str] = None
    experience: Optional[str] = None
    qualification: Optional[str] = None
    bio: Optional[str] = None
    default_token_fee: Optional[int] = None
    is_active: Optional[bool] = None

class AssignDoctorBranchesRequest(BaseModel):
    branch_assignments: Optional[List[DoctorBranchAssignmentEntry]] = None
    branch_ids: Optional[List[int]] = None
    room_number: Optional[str] = None
    token_fee: Optional[Union[int, float]] = None
    daily_token_limit: Optional[int] = 50
    available_days: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    is_available: bool = True

class DoctorUpdateRequest(BaseModel):
    name: Optional[str] = None
    department: Optional[str] = None
    specialization: Optional[str] = None
    experience: Optional[str] = None
    room_number: Optional[str] = None
    token_fee: Optional[int] = None
    is_available: Optional[bool] = None
    available_days: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    branch_id: Optional[int] = None


class TokenRequest(BaseModel):
    patient_name: Optional[str] = None
    patient_email: Optional[str] = None
    patient_phone: Optional[str] = None
    booking_for: Optional[str] = "self"
    family_member_id: Optional[int] = None
    patient_relation: Optional[str] = None
    patient_age: Optional[int] = None
    patient_gender: Optional[str] = None
    hospital: Optional[str] = ""
    hospital_id: Optional[int] = None
    branch_id: Optional[int] = None
    doctor_id: Optional[int] = None
    department: Optional[str] = ""
    doctor: Optional[str] = ""
    appointment_date: Optional[date] = None
    cashfree_order_id: str

class EmailReceiptRequest(BaseModel):
    recipient_email: Optional[str] = None

class CreateOrderRequest(BaseModel):
    patient_name: Optional[str] = None
    patient_email: Optional[str] = None
    patient_phone: Optional[str] = None
    booking_for: Optional[str] = "self"
    family_member_id: Optional[int] = None
    patient_relation: Optional[str] = None
    patient_age: Optional[int] = None
    patient_gender: Optional[str] = None
    hospital: str
    hospital_id: Optional[int] = None
    branch_id: Optional[int] = None
    doctor_id: Optional[int] = None
    department: str
    doctor: str
    appointment_date: Optional[date] = None
    coupon_code: Optional[str] = None
    idempotency_key: Optional[str] = None


class PaymentAccountRequest(BaseModel):

    account_name: Optional[str] = None

    account_number: Optional[str] = None

    ifsc: Optional[str] = None

    upi: Optional[str] = None


class AdminLoginRequest(BaseModel):

    email: str

    password: str


class AdminActionRequest(BaseModel):

    reason: Optional[str] = ""


class WalkInTokenRequest(BaseModel):
    patient_name: str
    department: str
    doctor: str
    doctor_id: Optional[int] = None
    branch_id: Optional[int] = None
    token_number: Optional[int] = None
    patient_phone: Optional[str] = None
    notes: Optional[str] = None
    token_fee: Optional[int] = None
    payment_type: Optional[str] = None
    payment_status: Optional[str] = None
# ============================================================
# HELPER - HOSPITAL OPD & BREAK TIMINGS
# ============================================================

def check_is_on_break(break_start_str: str | None, break_end_str: str | None) -> bool:
    """Returns True if the current Indian Standard Time (IST) is within hospital break hours."""
    if not break_start_str or not break_end_str:
        return False
    try:
        ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
        curr_time = ist_now.strftime("%H:%M")
        b_start = str(break_start_str).strip()[:5]
        b_end = str(break_end_str).strip()[:5]
        return b_start <= curr_time < b_end
    except Exception:
        return False


def get_hospital_opd_status(hospital) -> dict:
    """
    Computes real-time OPD status based on opening hours, break hours, and current IST time.
    """
    opening = hospital.opening_time or "09:00"
    closing = hospital.closing_time or "21:00"
    b_start = getattr(hospital, "break_start_time", None) or "13:00"
    b_end = getattr(hospital, "break_end_time", None) or "14:00"

    ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
    curr_time = ist_now.strftime("%H:%M")

    b_start_12h = format_time_12h(b_start)
    b_end_12h = format_time_12h(b_end)
    open_12h = format_time_12h(opening)
    close_12h = format_time_12h(closing)

    # 1. Outside daily operating hours
    if curr_time < opening or curr_time >= closing:
        return {
            "status": "CLOSED",
            "label": "OPD CLOSED",
            "badge_color": "red",
            "is_active": False,
            "is_on_break": False,
            "detail": f"OPD is currently closed. Resumes tomorrow at {open_12h}.",
            "break_hours_12h": f"{b_start_12h} - {b_end_12h}",
            "operating_hours_12h": f"{open_12h} - {close_12h}",
        }

    # 2. Currently on break (lunch/shift break)
    if b_start <= curr_time < b_end:
        return {
            "status": "BREAK",
            "label": f"OPD ON BREAK ({b_start_12h} - {b_end_12h})",
            "badge_color": "amber",
            "is_active": False,
            "is_on_break": True,
            "detail": f"Doctors are currently on break ({b_start_12h} - {b_end_12h}). Consultations resume at {b_end_12h}.",
            "break_hours_12h": f"{b_start_12h} - {b_end_12h}",
            "operating_hours_12h": f"{open_12h} - {close_12h}",
        }

    # 3. Active
    return {
        "status": "ACTIVE",
        "label": "OPD ACTIVE",
        "badge_color": "green",
        "is_active": True,
        "is_on_break": False,
        "detail": f"OPD is open until {close_12h}. Break timing: {b_start_12h} - {b_end_12h}.",
        "break_hours_12h": f"{b_start_12h} - {b_end_12h}",
        "operating_hours_12h": f"{open_12h} - {close_12h}",
    }


# ============================================================
# HELPER - HOSPITAL RESPONSE
# ============================================================

def resolve_hospital_photo_url(hospital):
    if hospital.image_url and str(hospital.image_url).strip():
        return str(hospital.image_url).strip()
    return f"/hospital-photos/hospital_{hospital.id}.jpg" 



def log_admin_action(
    db: Session,
    admin_email: str,
    action: str,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    details: Optional[str] = None,
    ip_address: Optional[str] = None,
):
    try:
        log = AdminAuditLog(
            admin_email=admin_email,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id else None,
            details=details,
            ip_address=ip_address,
        )
        db.add(log)
        db.commit()
    except Exception as err:
        db.rollback()
        logging.warning("Audit log write error: %s", err)


def get_current_platform_fee(db: Session) -> float:
    try:
        cfg = get_active_fee_config(db)
        return float(cfg.get("platform_fee", 10.0))
    except Exception:
        pass
    return float(PLATFORM_FEE)


DEFAULT_COMMISSION_PERCENTAGE = Decimal("10.00")


def get_current_commission_percentage(db: Session) -> Decimal:
    """Returns the current admin-configured platform commission percentage as Decimal."""
    try:
        contact = db.query(PlatformContact).first()
        if contact and getattr(contact, "commission_percentage", None) is not None:
            val = Decimal(str(contact.commission_percentage))
            if Decimal("0.00") <= val <= Decimal("100.00"):
                return val
    except Exception as e:
        logging.warning("Error fetching current commission percentage: %s", e)
    return DEFAULT_COMMISSION_PERCENTAGE


def calculate_commission(
    eligible_booking_amount: Union[Decimal, float, int, str],
    commission_percentage: Union[Decimal, float, int, str],
    is_eligible: bool = True,
) -> Dict[str, Decimal]:
    """
    Q-Arovia Commission & Payout Calculation Engine
    Rules:
    1. Commission Amount = Eligible Booking Amount × Commission Percentage ÷ 100
    2. Calculates commission on backend using decimal arithmetic, not floating-point arithmetic.
    3. Uses actual eligible booking amount (token_fee), excluding separately collected platform fees/taxes.
    4. Never calculates commission on cancelled, failed, refunded, or unpaid bookings (returns 0.00).
    5. Stores and calculates monetary values with 2 decimal places in INR (₹0.01 paisa).
    6. Uses ROUND_HALF_UP rounding method.
    7. Hospital Amount = Eligible Booking Amount − Rounded Commission Amount.
    8. Mathematical guarantee: Commission Amount + Hospital Amount == Eligible Booking Amount (zero-leak).
    """
    ZERO = Decimal("0.00")
    PAISA = Decimal("0.01")
    HUNDRED = Decimal("100.00")

    if not is_eligible:
        return {
            "eligible_amount": ZERO,
            "commission_percentage": Decimal(str(commission_percentage or 0)).quantize(PAISA),
            "commission_amount": ZERO,
            "hospital_amount": ZERO,
        }

    try:
        amount_dec = Decimal(str(eligible_booking_amount)).quantize(PAISA, rounding=ROUND_HALF_UP)
    except Exception:
        amount_dec = ZERO

    if amount_dec <= ZERO:
        return {
            "eligible_amount": ZERO,
            "commission_percentage": Decimal(str(commission_percentage or 0)).quantize(PAISA),
            "commission_amount": ZERO,
            "hospital_amount": ZERO,
        }

    try:
        pct_dec = Decimal(str(commission_percentage).strip().rstrip("%"))
        if pct_dec.is_nan() or pct_dec.is_infinite():
            raise ValueError()
    except Exception:
        raise ValueError(f"Invalid commission percentage: {commission_percentage}")

    if pct_dec < ZERO or pct_dec > HUNDRED:
        raise ValueError(f"Commission percentage must be between 0.00% and 100.00%, got {pct_dec}")

    # Decimal arithmetic (not float)
    raw_commission = (amount_dec * pct_dec) / HUNDRED
    # Round half up to nearest paisa
    commission_amount = raw_commission.quantize(PAISA, rounding=ROUND_HALF_UP)
    # Hospital payable = Eligible Booking Amount - Rounded Commission Amount
    hospital_amount = amount_dec - commission_amount

    # Financial consistency sanity check
    if commission_amount + hospital_amount != amount_dec:
        raise ValueError("Reconciliation error: Commission + Hospital Amount != Eligible Booking Amount")

    return {
        "eligible_amount": amount_dec,
        "commission_percentage": pct_dec.quantize(PAISA),
        "commission_amount": commission_amount,
        "hospital_amount": hospital_amount,
    }


DEFAULT_CITY_COORDINATES = {
    "bhubaneswar": ("20.2961", "85.8245"),
    "cuttack": ("20.4625", "85.8828"),
    "hyderabad": ("17.3850", "78.4867"),
    "nagar kurnool": ("16.4855", "78.3150"),
    "nagarkurnool": ("16.4855", "78.3150"),
    "bangalore": ("12.9716", "77.5946"),
    "bengaluru": ("12.9716", "77.5946"),
    "mumbai": ("19.0760", "72.8777"),
    "delhi": ("28.6139", "77.2090"),
    "new delhi": ("28.6139", "77.2090"),
    "pune": ("18.5204", "73.8567"),
    "kolkata": ("22.5726", "88.3639"),
    "chennai": ("13.0827", "80.2707"),
}

def resolve_hospital_coordinates(hospital):
    if not hospital:
        return None, None
    lat = getattr(hospital, "latitude", None)
    lng = getattr(hospital, "longitude", None)
    if lat and lng and str(lat).strip() and str(lng).strip() and str(lat).strip().upper() != "NULL":
        return str(lat).strip(), str(lng).strip()
    city_str = str(getattr(hospital, "city", "") or getattr(hospital, "address", "") or "").lower()
    for c_name, (c_lat, c_lng) in DEFAULT_CITY_COORDINATES.items():
        if c_name in city_str:
            return c_lat, c_lng
    return (str(lat).strip() if lat else None), (str(lng).strip() if lng else None)

def _parse_branch_json_list(val) -> list:
    if not val:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    try:
        arr = json.loads(val)
        return [str(x).strip() for x in arr if str(x).strip()] if isinstance(arr, list) else []
    except Exception:
        return [x.strip() for x in str(val).split(",") if x.strip()]


def resolve_branch_coordinates(branch, hospital=None):
    if branch:
        lat = getattr(branch, "latitude", None)
        lng = getattr(branch, "longitude", None)
        if lat and lng and str(lat).strip() and str(lng).strip() and str(lat).strip().upper() != "NULL":
            return str(lat).strip(), str(lng).strip()
        city_str = str(getattr(branch, "city", "") or getattr(branch, "address", "") or "").lower()
        for c_name, (c_lat, c_lng) in DEFAULT_CITY_COORDINATES.items():
            if c_name in city_str:
                return c_lat, c_lng
    if hospital:
        return resolve_hospital_coordinates(hospital)
    return None, None


def _get_or_create_org_doctor_profile(
    db: Session,
    hospital: Hospital,
    org: HospitalOrganization,
    name: str,
    department: str,
    specialization: Optional[str] = None,
    experience: Optional[str] = None,
    image_url: Optional[str] = None,
    default_token_fee: Optional[int] = None,
    profile_id: Optional[int] = None,
) -> OrganizationDoctorProfile:
    if profile_id is not None:
        prof = db.query(OrganizationDoctorProfile).filter(
            OrganizationDoctorProfile.id == int(profile_id),
            OrganizationDoctorProfile.hospital_id == hospital.id,
        ).first()
        if not prof:
            raise HTTPException(status_code=404, detail="Organization doctor profile not found.")
        return prof

    prof = db.query(OrganizationDoctorProfile).filter(
        OrganizationDoctorProfile.hospital_id == hospital.id,
        func.lower(OrganizationDoctorProfile.name) == func.lower(name.strip()),
        func.lower(OrganizationDoctorProfile.department) == func.lower(department.strip()),
    ).first()
    if prof:
        if specialization and not prof.specialization:
            prof.specialization = specialization
        if experience and not prof.experience:
            prof.experience = experience
        if image_url and not prof.image_url:
            prof.image_url = image_url
        return prof

    prof = OrganizationDoctorProfile(
        organization_id=org.id,
        hospital_id=hospital.id,
        name=name.strip(),
        department=department.strip(),
        specialization=specialization,
        experience=experience,
        image_url=image_url,
        default_token_fee=default_token_fee if default_token_fee is not None else int(getattr(hospital, "token_fee", None) or 50),
        is_active=True,
    )
    db.add(prof)
    db.flush()
    return prof


def _branch_to_dict(branch, photos: Optional[list] = None, hospital=None, doctors_count: Optional[int] = None, active_offers_count: Optional[int] = None) -> dict:
    if not branch:
        return None
    photo_list = []
    cover_url = getattr(branch, "cover_image_url", None)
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
    elif cover_url:
        photo_list = [{
            "id": None,
            "branch_id": branch.id,
            "photo_type": "cover",
            "is_logo": False,
            "image_url": cover_url,
            "photo_url": cover_url,
            "caption": branch.branch_name,
            "is_cover": True,
            "sort_order": 0,
        }]

    lat, lng = resolve_branch_coordinates(branch, hospital if getattr(branch, "is_primary", False) else None)
    open_t = branch.opening_time or "09:00"
    close_t = branch.closing_time or "21:00"
    brk_s = getattr(branch, "break_start_time", None) or "13:00"
    brk_e = getattr(branch, "break_end_time", None) or "14:00"

    out = {
        "id": branch.id,
        "branch_id": branch.id,
        "hospital_id": branch.hospital_id,
        "organization_id": getattr(branch, "organization_id", None),
        "branch_code": getattr(branch, "branch_code", None) or f"BR-{branch.hospital_id}-{branch.id:02d}",
        "branch_name": branch.branch_name,
        "description": getattr(branch, "description", None),
        "city": branch.city,
        "address": branch.address,
        "phone": branch.phone,
        "email": branch.email,
        "logo_url": getattr(branch, "logo_url", None),
        "cover_image_url": cover_url,
        "image_url": cover_url,
        "photos": photo_list,
        "opening_time": open_t,
        "closing_time": close_t,
        "operating_hours_12h": f"{format_time_12h(open_t)} - {format_time_12h(close_t)}",
        "break_start_time": brk_s,
        "break_end_time": brk_e,
        "break_hours_12h": f"{format_time_12h(brk_s)} - {format_time_12h(brk_e)}",
        "available_days": getattr(branch, "available_days", None) or "Mon-Sat",
        "daily_token_limit": getattr(branch, "daily_token_limit", None) or 100,
        "token_fee": getattr(branch, "token_fee", None),
        "ambulance_phone": getattr(branch, "ambulance_phone", None),
        "latitude": lat,
        "longitude": lng,
        "opd_rooms": _parse_branch_json_list(getattr(branch, "opd_rooms_json", None)),
        "facilities": _parse_branch_json_list(getattr(branch, "facilities_json", None)),
        "departments": _parse_branch_json_list(getattr(branch, "departments_json", None)),
        "specialties": _parse_branch_json_list(getattr(branch, "specialties_json", None)),
        "is_primary": bool(getattr(branch, "is_primary", False)),
        "is_active": bool(getattr(branch, "is_active", True)),
    }
    if doctors_count is not None:
        out["doctors_count"] = int(doctors_count)
    if active_offers_count is not None:
        out["active_offers_count"] = int(active_offers_count)
    return out


def hospital_to_dict(hospital, include_finance: bool = True):


    return {
        "id": hospital.id,
        "organization_id": getattr(hospital, "organization_id", None) or hospital.id,
        "name": hospital.name,
        "email": hospital.email,
        "phone": hospital.phone,
        "city": hospital.city,
        "address": hospital.address,
        "description": hospital.description,
        "image_url": resolve_hospital_photo_url(hospital),
        "photo_base64": bool(hospital.__dict__.get("photo_base64")) if "photo_base64" in hospital.__dict__ else bool(hospital.image_url),

        "license_id": hospital.license_id,

        "registration_number": hospital.registration_number,
        "issuing_authority": hospital.issuing_authority,

        "license_expiry_date": (
            hospital.license_expiry_date.isoformat()
            if hospital.license_expiry_date
            else None
        ),
        "license_status": (
            "EXPIRED" if (hospital.license_expiry_date and hospital.license_expiry_date < date.today())
            else ("EXPIRING_SOON" if (hospital.license_expiry_date and (hospital.license_expiry_date - date.today()).days <= 30)
            else "VALID")
        ),
        "days_to_license_expiry": (
            (hospital.license_expiry_date - date.today()).days
            if hospital.license_expiry_date
            else None
        ),
        "rejection_reason": getattr(hospital, "rejection_reason", None),

        "approval_status": hospital.approval_status,
        "is_published": hospital.is_published,

        "token_fee": hospital.token_fee,
        "latitude": resolve_hospital_coordinates(hospital)[0],
        "longitude": resolve_hospital_coordinates(hospital)[1],

        "payment_account_status": (
            hospital.payment_account_status if include_finance else None
        ),
        "opening_time": hospital.opening_time or "09:00",
        "closing_time": hospital.closing_time or "21:00",
        "operating_hours_12h": f"{format_time_12h(hospital.opening_time or '09:00')} - {format_time_12h(hospital.closing_time or '21:00')}",
        "break_start_time": getattr(hospital, "break_start_time", None) or "13:00",
        "break_end_time": getattr(hospital, "break_end_time", None) or "14:00",
        "break_hours_12h": f"{format_time_12h(getattr(hospital, 'break_start_time', None) or '13:00')} - {format_time_12h(getattr(hospital, 'break_end_time', None) or '14:00')}",
        "daily_token_limit": getattr(hospital, "daily_token_limit", None) or 100,
        "ambulance_phone": getattr(hospital, "ambulance_phone", None),
        "is_on_break": check_is_on_break(getattr(hospital, "break_start_time", None) or "13:00", getattr(hospital, "break_end_time", None) or "14:00"),
        "opd_status": get_hospital_opd_status(hospital),
        "certificate_uploaded": bool(
            hospital.license_certificate
            or hospital.certificate_uploaded_at
            or (hospital.__dict__.get("certificate_base64") if "certificate_base64" in hospital.__dict__ else False)
        ),
        "certificate_uploaded_at": (
            hospital.certificate_uploaded_at.isoformat()
            if hospital.certificate_uploaded_at
            else None
        ),
        "certificate_original_name": hospital.certificate_original_name,
        "certificate_verification_status": (
            hospital.certificate_verification_status or "PENDING"
        ),
        "payment_account_name": getattr(hospital, "payment_account_name", None) if include_finance else None,
        "payment_account_number": getattr(hospital, "payment_account_number", None) if include_finance else None,
        "payment_ifsc": getattr(hospital, "payment_ifsc", None) if include_finance else None,
        "payment_upi": getattr(hospital, "payment_upi", None) if include_finance else None,
        "razorpay_account_id": getattr(hospital, "razorpay_account_id", None) if include_finance else None,
        "cashfree_vendor_id": getattr(hospital, "cashfree_vendor_id", None) if include_finance else None,
        "is_deleted": bool(getattr(hospital, "is_deleted", False)),
        "deleted_at": (
            hospital.deleted_at.isoformat()
            if getattr(hospital, "deleted_at", None)
            else None
        ),
        "deleted_by": getattr(hospital, "deleted_by", None),
    }


def public_hospital_to_dict(hospital):
    return {
        "id": hospital.id,
        "organization_id": getattr(hospital, "organization_id", None) or hospital.id,
        "name": hospital.name,
        "phone": hospital.phone,
        "city": hospital.city,
        "address": hospital.address,
        "description": hospital.description,
        "image_url": resolve_hospital_photo_url(hospital),
        "token_fee": hospital.token_fee,
        "latitude": resolve_hospital_coordinates(hospital)[0],
        "longitude": resolve_hospital_coordinates(hospital)[1],
        "approval_status": hospital.approval_status,
        "is_published": hospital.is_published,
        "opening_time": hospital.opening_time or "09:00",
        "closing_time": hospital.closing_time or "21:00",
        "operating_hours_12h": f"{format_time_12h(hospital.opening_time or '09:00')} - {format_time_12h(hospital.closing_time or '21:00')}",
        "break_start_time": getattr(hospital, "break_start_time", None) or "13:00",
        "break_end_time": getattr(hospital, "break_end_time", None) or "14:00",
        "break_hours_12h": f"{format_time_12h(getattr(hospital, 'break_start_time', None) or '13:00')} - {format_time_12h(getattr(hospital, 'break_end_time', None) or '14:00')}",
        "daily_token_limit": getattr(hospital, "daily_token_limit", None) or 100,
        "ambulance_phone": getattr(hospital, "ambulance_phone", None),
        "is_on_break": check_is_on_break(getattr(hospital, "break_start_time", None) or "13:00", getattr(hospital, "break_end_time", None) or "14:00"),
        "opd_status": get_hospital_opd_status(hospital),
    }
# ============================================================
# HELPER - DOCTOR RESPONSE
# ============================

def format_time_12h(time_str: str | None) -> str | None:
    """Converts a 'HH:MM' 24-hour time string into a 12-hour AM/PM string (e.g. '09:00' -> '9:00 AM', '17:30' -> '5:30 PM')."""
    if not time_str or not isinstance(time_str, str) or ":" not in time_str:
        return time_str
    try:
        dt = datetime.strptime(time_str.strip()[:5], "%H:%M")
        return dt.strftime("%I:%M %p").lstrip("0")
    except Exception:
        return time_str

def resolve_doctor_effective_fee(doctor, hospital=None, branch=None) -> int:
    """Authoritative consultation fee: explicit doctor fee -> branch fee -> hospital fee -> 0."""
    doc_fee = getattr(doctor, "token_fee", None)
    if doc_fee is not None and float(doc_fee) >= 0:
        return int(round(float(doc_fee)))
    br_fee = getattr(branch, "token_fee", None) if branch else None
    if br_fee is not None and float(br_fee) >= 0:
        return int(round(float(br_fee)))
    hosp_fee = getattr(hospital, "token_fee", None) if hospital else None
    if hosp_fee is not None and float(hosp_fee) >= 0:
        return int(round(float(hosp_fee)))
    return 0


def doctor_to_dict(doctor, hospital=None, branch=None):

    start_12h = format_time_12h(doctor.start_time)
    end_12h = format_time_12h(doctor.end_time)
    hours_12h = f"{start_12h} - {end_12h}" if (start_12h and end_12h) else None

    hosp_name = getattr(hospital, "name", None)
    hosp_city = getattr(branch, "city", None) or getattr(hospital, "city", None)
    hosp_address = getattr(branch, "address", None) or getattr(hospital, "address", None)
    hosp_lat, hosp_lng = resolve_branch_coordinates(branch, hospital) if branch else (resolve_hospital_coordinates(hospital) if hospital else (None, None))
    hosp_fee = getattr(branch, "token_fee", None) if (branch and getattr(branch, "token_fee", None) is not None) else getattr(hospital, "token_fee", 0)
    doc_fee = getattr(doctor, "token_fee", None)
    effective_fee = doc_fee if doc_fee is not None else hosp_fee

    # Respect SQLAlchemy defer(Doctor.photo_base64) so list endpoints avoid N+1 BLOB loads and 2MB+ payloads
    photo_b64 = doctor.__dict__.get("photo_base64") if "photo_base64" in doctor.__dict__ else None
    if photo_b64 and isinstance(photo_b64, str) and not photo_b64.startswith("data:"):
        mime = "image/png" if (getattr(doctor, "image_url", None) and str(doctor.image_url).lower().endswith(".png")) else "image/jpeg"
        photo_b64 = f"data:{mime};base64,{photo_b64}"

    return {
        "id": doctor.id,
        "hospital_id": doctor.hospital_id,
        "organization_id": getattr(doctor, "organization_id", None) or (getattr(hospital, "organization_id", None) if hospital else None),
        "branch_id": getattr(doctor, "branch_id", None),
        "doctor_profile_id": getattr(doctor, "doctor_profile_id", None),
        "branch_name": getattr(branch, "branch_name", None),
        "branch_city": getattr(branch, "city", None) or getattr(hospital, "city", None),
        "branch_address": getattr(branch, "address", None) or getattr(hospital, "address", None),
        "branch_phone": getattr(branch, "phone", None) or getattr(hospital, "phone", None),
        "branch_cover_image_url": getattr(branch, "cover_image_url", None) if branch else None,
        "branch_logo_url": getattr(branch, "logo_url", None) if branch else None,
        "name": doctor.name,
        "department": doctor.department,
        "specialization": doctor.specialization,
        "experience": doctor.experience,
        "image_url": doctor.image_url,
        "photo_base64": photo_b64,

        # Token fee (per doctor with hospital fallback)
        "token_fee": effective_fee,
        "doctor_token_fee": doc_fee,
        "hospital_token_fee": hosp_fee,

        # Doctor availability details
        "available_days": doctor.available_days,
        "start_time": doctor.start_time,
        "end_time": doctor.end_time,
        "start_time_12h": start_12h,
        "end_time_12h": end_12h,
        "consultation_hours_12h": hours_12h,
        "is_available": getattr(doctor, "is_available", True),
        "room_number": getattr(doctor, "room_number", None),

        # Hospital & location context for nearby doctors
        "hospital_name": hosp_name,
        "hospital_city": hosp_city,
        "hospital_address": hosp_address,
        "hospital_latitude": hosp_lat,
        "hospital_longitude": hosp_lng,
        "hospital_token_fee": hosp_fee,
    }

# ============================================================
# HELPER - TOKEN RESPONSE
# ============================================================



def token_to_dict(token):
    return {
        "id": token.id,
        "patient_name": token.patient_name,
        "hospital": token.hospital,
        "hospital_id": token.hospital_id,
        "organization_id": getattr(token, "organization_id", None),
        "branch_id": getattr(token, "branch_id", None),
        "branch_name": getattr(token, "branch_name", None),
        "doctor_id": getattr(token, "doctor_id", None),
        "department": token.department,
        "doctor": token.doctor,
        "token_number": token.token_number,
        "platform": token.platform or PLATFORM_NAME,
        "booking_type": token.booking_type or "ONLINE",
        "token_fee": float(token.token_fee or 0),
        "platform_fee": float(token.platform_fee or 0),
        "total_amount": float(token.total_amount or 0),
        # Dynamic fee breakdown snapshots
        "hospital_token_fee": float(getattr(token, "hospital_token_fee", None) or token.token_fee or 0),
        "gst_percentage": float(getattr(token, "gst_percentage", None) or 18.0),
        "gst_amount": float(getattr(token, "gst_amount", None) or 0.0),
        "gateway_fee_percentage": float(getattr(token, "gateway_fee_percentage", None) or 2.0),
        "gateway_fee_gst": float(getattr(token, "gateway_fee_gst", None) or 18.0),
        "gateway_fee_amount": float(getattr(token, "gateway_fee_amount", None) or 0.0),
        "total_extra_fee": float(getattr(token, "total_extra_fee", None) or token.platform_fee or 0.0),
        "final_amount": float(getattr(token, "final_amount", None) or token.total_amount or 0.0),
        "fee_configuration_version": int(getattr(token, "fee_configuration_version", None) or 1),
        "payment_status": token.payment_status,
        "cashfree_order_id": token.cashfree_order_id,
        "cashfree_payment_id": token.cashfree_payment_id,
        "status": token.status,
        "appointment_date": (
            str(token.appointment_date)
            if getattr(token, "appointment_date", None)
            else None
        ),
        "created_at": (
            token.created_at.isoformat()
            if token.created_at
            else None
        ),
        "called_at": (
            token.called_at.isoformat()
            if getattr(token, "called_at", None)
            else None
        ),
        "completed_at": (
            token.completed_at.isoformat()
            if getattr(token, "completed_at", None)
            else None
        ),
        "diagnosis": getattr(token, "diagnosis", None),
        "prescription": getattr(token, "prescription", None),
        "notes": getattr(token, "notes", None),
        "room_number": getattr(token, "room_number", None),
        "doctor_room_number": getattr(token, "room_number", None),
        "patient_email": getattr(token, "patient_email", None),
        "patient_phone": getattr(token, "patient_phone", None),
        "booking_for": getattr(token, "booking_for", None) or "self",
        "patient_age": getattr(token, "patient_age", None),
        "patient_gender": getattr(token, "patient_gender", None),
        "commission_percentage": float(token.commission_percentage) if getattr(token, "commission_percentage", None) is not None else 0.0,
        "commission_amount": float(token.commission_amount) if getattr(token, "commission_amount", None) is not None else 0.0,
        "hospital_amount": float(token.hospital_amount) if getattr(token, "hospital_amount", None) is not None else float(getattr(token, "token_fee", 0) or 0),
        "offer_id": getattr(token, "offer_id", None),
        "coupon_code": getattr(token, "coupon_code", None),
        "original_consultation_fee": float(token.original_consultation_fee) if getattr(token, "original_consultation_fee", None) is not None else float(getattr(token, "token_fee", 0) or 0),
        "hospital_discount": float(token.hospital_discount) if getattr(token, "hospital_discount", None) is not None else 0.0,
        "platform_discount": float(token.platform_discount) if getattr(token, "platform_discount", None) is not None else 0.0,
        "bank_discount": float(token.bank_discount) if getattr(token, "bank_discount", None) is not None else 0.0,
        "total_discount": float(token.total_discount) if getattr(token, "total_discount", None) is not None else 0.0,
        "commission_basis": getattr(token, "commission_basis", None) or "consultation_fee",
        "final_amount": float(token.final_amount) if getattr(token, "final_amount", None) is not None else float(getattr(token, "total_amount", 0) or 0),
    }


def get_ist_today() -> date:
    """Returns today's date in Indian Standard Time (UTC+5:30)."""
    return (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()


def _resolve_hospital_doctor_and_branch(
    db: Session,
    hospital_name: str = "",
    hospital_id: Optional[int] = None,
    branch_id: Optional[int] = None,
    doctor_id: Optional[int] = None,
    department: str = "",
    doctor_name: str = "",
    require_available: bool = False,
):
    """Resolves published Hospital, optional HospitalBranch, and Doctor scoped to that branch/hospital."""
    hospital = None
    if hospital_id is not None:
        hospital = (
            db.query(Hospital)
            .filter(
                Hospital.id == int(hospital_id),
                Hospital.approval_status == "APPROVED",
                Hospital.is_published == True,
                Hospital.is_deleted == False,
            )
            .first()
        )
        if not hospital:
            raise HTTPException(status_code=404, detail="Hospital not found or not published")
    else:
        clean_hosp = (hospital_name or "").strip()
        if not clean_hosp:
            raise HTTPException(status_code=400, detail="Hospital is required")
        hospital = find_published_hospital(db, clean_hosp)

    branch = None
    if branch_id is not None:
        branch = (
            db.query(HospitalBranch)
            .filter(
                HospitalBranch.id == int(branch_id),
                HospitalBranch.hospital_id == hospital.id,
                HospitalBranch.is_active == True,
            )
            .first()
        )
        if not branch:
            raise HTTPException(status_code=404, detail="Selected hospital branch was not found or is inactive.")

    doctor = None
    if doctor_id is not None:
        q = db.query(Doctor).filter(Doctor.id == int(doctor_id), Doctor.hospital_id == hospital.id)
        if branch is not None:
            q = q.filter(_branch_filter_clause(db, Doctor, branch.id))
        if require_available:
            q = q.filter(Doctor.is_available == True)
        doctor = q.first()

    if not doctor and (doctor_name or "").strip():
        raw_doc = doctor_name.strip()
        clean_doc_search = re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', raw_doc, flags=re.I).strip()
        clean_dept = (department or "").strip().lower()
        q = db.query(Doctor).filter(Doctor.hospital_id == hospital.id)
        if branch is not None:
            q = q.filter(_branch_filter_clause(db, Doctor, branch.id))
        if clean_dept:
            q = q.filter(func.lower(Doctor.department) == clean_dept)
        if require_available:
            q = q.filter(Doctor.is_available == True)
        doctor = q.filter(
            or_(
                func.lower(Doctor.name) == raw_doc.lower(),
                func.lower(Doctor.name) == clean_doc_search.lower(),
                Doctor.name.ilike(f"%{clean_doc_search}%"),
            )
        ).first()
        if not doctor and clean_dept:
            q2 = db.query(Doctor).filter(Doctor.hospital_id == hospital.id)
            if branch is not None:
                q2 = q2.filter(_branch_filter_clause(db, Doctor, branch.id))
            if require_available:
                q2 = q2.filter(Doctor.is_available == True)
            doctor = q2.filter(
                or_(
                    func.lower(Doctor.name) == raw_doc.lower(),
                    func.lower(Doctor.name) == clean_doc_search.lower(),
                    Doctor.name.ilike(f"%{clean_doc_search}%"),
                )
            ).first()

    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")

    if branch is None:
        if getattr(doctor, "branch_id", None):
            branch = db.query(HospitalBranch).filter(HospitalBranch.id == doctor.branch_id).first()
        if branch is None:
            branch = (
                db.query(HospitalBranch)
                .filter(HospitalBranch.hospital_id == hospital.id, HospitalBranch.is_active == True)
                .order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc())
                .first()
            )
    return hospital, doctor, branch


def allocate_token_number(
    db,
    hospital_id: int,
    department: str,
    doctor: str,
    appointment_date: date,
    doctor_id: Optional[int] = None,
    branch_id: Optional[int] = None,
) -> int:
    """
    Centralized, atomic token number allocation function for Q-Arovia.
    Used for both Online Bookings and Walk-in OPD Registrations.
    Uses PostgreSQL row locking (SELECT ... FOR UPDATE) on token_sequences
    to ensure 100% strict atomicity and zero duplicate allocations under concurrent registrations.
    Separates token counters per (hospital_id, branch_id, doctor_id, appointment_date).
    """
    if isinstance(appointment_date, str):
        try:
            appointment_date = datetime.strptime(appointment_date.strip(), "%Y-%m-%d").date()
        except Exception:
            try:
                appointment_date = date.fromisoformat(appointment_date.strip())
            except Exception:
                appointment_date = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    elif isinstance(appointment_date, datetime):
        appointment_date = appointment_date.date()
    elif not appointment_date:
        appointment_date = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()

    clean_dept = (department or "").strip()
    clean_doc = (doctor or "").strip()
    clean_doc_norm = (re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', clean_doc, flags=re.I).strip() or clean_doc)
    for_update_sql = "FOR UPDATE" if (db.bind and db.bind.dialect.name == "postgresql") else ""

    # Canonical doctor lookup to prevent case/prefix mismatches (scoped by branch_id if provided)
    if not doctor_id and (clean_doc or clean_dept):
        clean_doc_search = re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', clean_doc, flags=re.I).strip()
        dq = db.query(Doctor).filter(Doctor.hospital_id == hospital_id)
        if branch_id is not None:
            dq = dq.filter(Doctor.branch_id == int(branch_id))
        doc_record = dq.filter(
            or_(
                func.lower(Doctor.name) == clean_doc.lower(),
                func.lower(Doctor.name) == clean_doc_search.lower(),
                Doctor.name.ilike(f"%{clean_doc_search}%")
            )
        ).first()
        if doc_record:
            doctor_id = doc_record.id
            clean_doc = doc_record.name
            clean_dept = doc_record.department
            if branch_id is None:
                branch_id = getattr(doc_record, "branch_id", None)
    elif doctor_id:
        doc_record = db.query(Doctor).filter(Doctor.id == doctor_id, Doctor.hospital_id == hospital_id).first()
        if doc_record:
            clean_doc = doc_record.name
            clean_dept = doc_record.department
            if branch_id is None:
                branch_id = getattr(doc_record, "branch_id", None)

    eff_branch_id = int(branch_id) if branch_id is not None else None
    seq_doc_label = (re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', clean_doc, flags=re.I).strip() or clean_doc) if not doctor_id else clean_doc
    doc_candidates = list({clean_doc.strip().lower(), clean_doc_norm.strip().lower(), seq_doc_label.strip().lower()})

    # Check maximum existing token allocated in tokens table for this doctor, branch, and date
    tok_q = db.query(func.max(Token.token_number)).filter(
        Token.hospital_id == hospital_id,
        Token.appointment_date == appointment_date,
    )
    if doctor_id:
        tok_q = tok_q.filter(Token.doctor_id == doctor_id)
        if eff_branch_id is not None:
            tok_q = tok_q.filter(or_(Token.branch_id == eff_branch_id, Token.branch_id.is_(None)))
    else:
        if eff_branch_id is not None:
            tok_q = tok_q.filter(Token.branch_id == eff_branch_id)
        else:
            tok_q = tok_q.filter(Token.branch_id.is_(None))
        tok_q = tok_q.filter(func.lower(func.trim(Token.doctor)).in_(doc_candidates))
    max_in_tokens = tok_q.scalar() or 0

    # Atomically reserve/advance token_sequences row per (hospital_id, branch_id, doctor_id/normalized_doctor, appointment_date)
    if doctor_id:
        seq_row = db.execute(text(f"""
            SELECT last_token_number FROM token_sequences
            WHERE hospital_id = :h_id AND appointment_date = :dt
              AND doctor_id = :d_id
              AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id)
            ORDER BY (CASE WHEN branch_id = :b_id THEN 0 ELSE 1 END), last_token_number DESC
            LIMIT 1
            {for_update_sql}
        """), {"h_id": hospital_id, "d_id": doctor_id, "dt": appointment_date, "b_id": eff_branch_id}).first()
        if not seq_row:
            try:
                sp_ins = db.begin_nested()
                db.execute(text("""
                    INSERT INTO token_sequences (hospital_id, branch_id, doctor_id, department, doctor, appointment_date, last_token_number)
                    VALUES (:h_id, :b_id, :d_id, :dept, :d_name, :dt, 0)
                    ON CONFLICT DO NOTHING
                """), {
                    "h_id": hospital_id,
                    "b_id": eff_branch_id,
                    "d_id": doctor_id,
                    "dept": clean_dept,
                    "d_name": clean_doc,
                    "dt": appointment_date,
                })
                sp_ins.commit()
            except Exception:
                sp_ins.rollback()
        ret_row = db.execute(text("""
            UPDATE token_sequences
            SET last_token_number = (CASE WHEN last_token_number > :max_tok THEN last_token_number ELSE :max_tok END) + 1,
                branch_id = COALESCE(branch_id, :b_id),
                doctor = :d_name,
                department = :dept
            WHERE hospital_id = :h_id AND appointment_date = :dt
              AND doctor_id = :d_id
              AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id)
            RETURNING last_token_number
        """), {
            "max_tok": int(max_in_tokens),
            "b_id": eff_branch_id,
            "d_id": doctor_id,
            "d_name": clean_doc,
            "dept": clean_dept,
            "h_id": hospital_id,
            "dt": appointment_date,
        }).first()
        if ret_row and ret_row[0] is not None:
            return int(ret_row[0])
    else:
        seq_row = db.execute(text(f"""
            SELECT last_token_number FROM token_sequences
            WHERE hospital_id = :h_id AND appointment_date = :dt
              AND doctor_id IS NULL
              AND ((:b_id IS NOT NULL AND branch_id = :b_id) OR (:b_id IS NULL AND branch_id IS NULL))
              AND (LOWER(TRIM(doctor)) = :d_norm OR LOWER(TRIM(doctor)) = :d_raw)
            ORDER BY last_token_number DESC
            LIMIT 1
            {for_update_sql}
        """), {
            "h_id": hospital_id,
            "dt": appointment_date,
            "b_id": eff_branch_id,
            "d_norm": seq_doc_label.lower(),
            "d_raw": clean_doc.lower(),
        }).first()
        if not seq_row:
            try:
                sp_ins = db.begin_nested()
                db.execute(text("""
                    INSERT INTO token_sequences (hospital_id, branch_id, doctor_id, department, doctor, appointment_date, last_token_number)
                    VALUES (:h_id, :b_id, NULL, :dept, :d_name, :dt, 0)
                    ON CONFLICT DO NOTHING
                """), {
                    "h_id": hospital_id,
                    "b_id": eff_branch_id,
                    "dept": clean_dept,
                    "d_name": seq_doc_label,
                    "dt": appointment_date,
                })
                sp_ins.commit()
            except Exception:
                sp_ins.rollback()
        ret_row = db.execute(text("""
            UPDATE token_sequences
            SET last_token_number = (CASE WHEN last_token_number > :max_tok THEN last_token_number ELSE :max_tok END) + 1,
                department = :dept
            WHERE hospital_id = :h_id AND appointment_date = :dt
              AND doctor_id IS NULL
              AND ((:b_id IS NOT NULL AND branch_id = :b_id) OR (:b_id IS NULL AND branch_id IS NULL))
              AND (LOWER(TRIM(doctor)) = :d_norm OR LOWER(TRIM(doctor)) = :d_raw)
            RETURNING last_token_number
        """), {
            "max_tok": int(max_in_tokens),
            "dept": clean_dept,
            "h_id": hospital_id,
            "dt": appointment_date,
            "b_id": eff_branch_id,
            "d_norm": seq_doc_label.lower(),
            "d_raw": clean_doc.lower(),
        }).first()
        if ret_row and ret_row[0] is not None:
            return int(ret_row[0])

    # Defensive fallback if RETURNING row did not match
    seq_last = 0
    if seq_row and seq_row[0] is not None:
        seq_last = seq_row[0]

    next_token = max(int(seq_last), int(max_in_tokens)) + 1

    if seq_row:
        if doctor_id:
            db.execute(text("""
                UPDATE token_sequences
                SET last_token_number = :next_num,
                    branch_id = COALESCE(branch_id, :b_id),
                    doctor = :d_name,
                    department = :dept
                WHERE hospital_id = :h_id AND appointment_date = :dt
                  AND doctor_id = :d_id
                  AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id)
            """), {"next_num": next_token, "b_id": eff_branch_id, "d_id": doctor_id, "d_name": clean_doc, "dept": clean_dept, "h_id": hospital_id, "dt": appointment_date})
        else:
            db.execute(text("""
                UPDATE token_sequences
                SET last_token_number = :next_num,
                    department = :dept
                WHERE hospital_id = :h_id AND appointment_date = :dt
                  AND doctor_id IS NULL
                  AND ((:b_id IS NOT NULL AND branch_id = :b_id) OR (:b_id IS NULL AND branch_id IS NULL))
                  AND (LOWER(TRIM(doctor)) = :d_norm OR LOWER(TRIM(doctor)) = :d_raw)
            """), {
                "next_num": next_token,
                "dept": clean_dept,
                "h_id": hospital_id,
                "dt": appointment_date,
                "b_id": eff_branch_id,
                "d_norm": seq_doc_label.lower(),
                "d_raw": clean_doc.lower(),
            })
    else:
        try:
            savepoint = db.begin_nested()
            db.execute(text("""
                INSERT INTO token_sequences (hospital_id, branch_id, doctor_id, department, doctor, appointment_date, last_token_number)
                VALUES (:h_id, :b_id, :d_id, :dept, :d_name, :dt, :next_num)
            """), {
                "h_id": hospital_id,
                "b_id": eff_branch_id,
                "d_id": doctor_id,
                "dept": clean_dept,
                "d_name": seq_doc_label,
                "dt": appointment_date,
                "next_num": next_token,
            })
            savepoint.commit()
        except Exception:
            savepoint.rollback()
            # If concurrent insert occurred, lock and update atomically within same branch scope
            if doctor_id:
                seq_row2 = db.execute(text(f"""
                    SELECT last_token_number FROM token_sequences
                    WHERE hospital_id = :h_id AND appointment_date = :dt
                      AND doctor_id = :d_id
                      AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id)
                    {for_update_sql}
                """), {"h_id": hospital_id, "d_id": doctor_id, "dt": appointment_date, "b_id": eff_branch_id}).first()
            else:
                seq_row2 = db.execute(text(f"""
                    SELECT last_token_number FROM token_sequences
                    WHERE hospital_id = :h_id AND appointment_date = :dt
                      AND doctor_id IS NULL
                      AND ((:b_id IS NOT NULL AND branch_id = :b_id) OR (:b_id IS NULL AND branch_id IS NULL))
                      AND (LOWER(TRIM(doctor)) = :d_norm OR LOWER(TRIM(doctor)) = :d_raw)
                    {for_update_sql}
                """), {
                    "h_id": hospital_id,
                    "dt": appointment_date,
                    "b_id": eff_branch_id,
                    "d_norm": seq_doc_label.lower(),
                    "d_raw": clean_doc.lower(),
                }).first()
            seq_last2 = seq_row2[0] if seq_row2 and seq_row2[0] is not None else 0
            next_token = max(int(seq_last2), int(max_in_tokens)) + 1
            if doctor_id:
                db.execute(text("""
                    UPDATE token_sequences
                    SET last_token_number = :next_num,
                        branch_id = COALESCE(branch_id, :b_id)
                    WHERE hospital_id = :h_id AND appointment_date = :dt
                      AND doctor_id = :d_id
                      AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id)
                """), {"next_num": next_token, "h_id": hospital_id, "d_id": doctor_id, "dt": appointment_date, "b_id": eff_branch_id})
            else:
                db.execute(text("""
                    UPDATE token_sequences
                    SET last_token_number = :next_num
                    WHERE hospital_id = :h_id AND appointment_date = :dt
                      AND doctor_id IS NULL
                      AND ((:b_id IS NOT NULL AND branch_id = :b_id) OR (:b_id IS NULL AND branch_id IS NULL))
                      AND (LOWER(TRIM(doctor)) = :d_norm OR LOWER(TRIM(doctor)) = :d_raw)
                """), {
                    "next_num": next_token,
                    "h_id": hospital_id,
                    "dt": appointment_date,
                    "b_id": eff_branch_id,
                    "d_norm": seq_doc_label.lower(),
                    "d_raw": clean_doc.lower(),
                })

    return int(next_token)


@app.get("/tokens/next-available")
def get_next_available_token(
    hospital_id: int,
    department: str = "",
    doctor: str = "",
    doctor_id: Optional[int] = None,
    branch_id: Optional[int] = None,
    appointment_date: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """
    Returns the dynamic next available token number, currently serving token,
    and waiting queue count separately for each hospital, branch, and doctor.
    When All Doctors is selected, aggregates the selected branch/hospital queue without mixing statistics.
    Never hardcodes 8 or any other fixed number.
    """
    target_date = appointment_date or get_ist_today()
    clean_dept = (department or "").strip()
    clean_doc = (doctor or "").strip()

    # If specific doctor requested
    if clean_doc or doctor_id:
        if not doctor_id:
            clean_doc_search = re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', clean_doc, flags=re.I).strip()
            dq = db.query(Doctor).filter(Doctor.hospital_id == hospital_id)
            if branch_id is not None:
                dq = dq.filter(Doctor.branch_id == int(branch_id))
            doc_record = dq.filter(
                or_(
                    func.lower(Doctor.name) == clean_doc.lower(),
                    func.lower(Doctor.name) == clean_doc_search.lower(),
                    Doctor.name.ilike(f"%{clean_doc_search}%")
                )
            ).first()
            if doc_record:
                doctor_id = doc_record.id
                clean_doc = doc_record.name
                clean_dept = doc_record.department
                if branch_id is None:
                    branch_id = getattr(doc_record, "branch_id", None)
        elif doctor_id:
            doc_record = db.query(Doctor).filter(Doctor.id == doctor_id, Doctor.hospital_id == hospital_id).first()
            if doc_record:
                clean_doc = doc_record.name
                clean_dept = doc_record.department
                if branch_id is None:
                    branch_id = getattr(doc_record, "branch_id", None)

        # High-performance consolidated queue metrics query isolated per doctor_id when known
        stats_row = db.execute(text("""
            SELECT 
                COALESCE(MAX(t.token_number), 0) AS max_token,
                COUNT(*) FILTER (WHERE t.status = 'waiting') AS waiting_cnt,
                COUNT(*) FILTER (WHERE t.status = 'completed') AS completed_cnt,
                COALESCE((
                    SELECT MAX(last_token_number) FROM token_sequences 
                    WHERE hospital_id = :h_id AND appointment_date = :dt 
                      AND (
                          (:d_id IS NOT NULL AND doctor_id = :d_id AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id))
                          OR (:d_id IS NULL AND doctor_id IS NULL AND (:b_id IS NULL OR branch_id = :b_id) AND LOWER(TRIM(doctor)) = LOWER(TRIM(:d_name)))
                      )
                ), 0) AS seq_last,
                (
                    SELECT token_number FROM tokens 
                    WHERE hospital_id = :h_id AND appointment_date = :dt 
                      AND ((:d_id IS NOT NULL AND doctor_id = :d_id) OR (:d_id IS NULL AND (:b_id IS NULL OR branch_id = :b_id) AND LOWER(doctor) = LOWER(:d_name)))
                      AND status = 'serving' 
                    ORDER BY called_at DESC, id DESC LIMIT 1
                ) AS serving_tok
            FROM tokens t
            WHERE t.hospital_id = :h_id AND t.appointment_date = :dt
              AND ((:d_id IS NOT NULL AND t.doctor_id = :d_id) OR (:d_id IS NULL AND (:b_id IS NULL OR t.branch_id = :b_id) AND LOWER(t.doctor) = LOWER(:d_name)))
        """), {
            "h_id": hospital_id,
            "d_id": doctor_id,
            "b_id": branch_id,
            "d_name": clean_doc,
            "dt": target_date
        }).fetchone()

        max_existing = stats_row[0] or 0
        waiting_cnt = stats_row[1] or 0
        completed_cnt = stats_row[2] or 0
        seq_last = stats_row[3] or 0
        serving_tok = (stats_row[4],) if stats_row[4] is not None else None

        current_max = max(int(max_existing), int(seq_last))
        next_token = current_max + 1

        return {
            "hospital_id": hospital_id,
            "branch_id": branch_id,
            "doctor_id": doctor_id,
            "department": clean_dept,
            "doctor": clean_doc,
            "appointment_date": str(target_date),
            "is_all_doctors": False,
            "booked_count": int(current_max),
            "next_token_number": int(next_token),
            "serving_token": serving_tok[0] if serving_tok else None,
            "waiting_count": int(waiting_cnt),
            "completed_count": int(completed_cnt),
            "estimated_wait_minutes": int(waiting_cnt * 5),
        }
    else:
        # ALL DOCTORS OVERVIEW - Bulk Aggregated Queries scoped optionally by branch_id
        doc_q = db.query(Doctor).filter(Doctor.hospital_id == hospital_id)
        if branch_id is not None:
            doc_q = doc_q.filter(Doctor.branch_id == int(branch_id))
        doctors = doc_q.all()

        # 1. Bulk aggregate max token and waiting counts from tokens
        tok_agg_q = db.query(
            Token.doctor_id,
            func.lower(Token.doctor).label("doc_name_lower"),
            func.max(Token.token_number).label("max_token"),
            func.count(case((Token.status == "waiting", 1))).label("waiting_count"),
        ).filter(
            Token.hospital_id == hospital_id,
            Token.appointment_date == target_date,
            Token.status != "cancelled"
        )
        if branch_id is not None:
            tok_agg_q = tok_agg_q.filter(Token.branch_id == int(branch_id))
        tokens_agg = tok_agg_q.group_by(Token.doctor_id, func.lower(Token.doctor)).all()

        max_token_map = {}
        waiting_map = {}
        for row in tokens_agg:
            if row.doctor_id:
                max_token_map[f"id_{row.doctor_id}"] = row.max_token or 0
                waiting_map[f"id_{row.doctor_id}"] = row.waiting_count or 0
            if row.doc_name_lower and branch_id is None:
                max_token_map[f"name_{row.doc_name_lower}"] = row.max_token or 0
                waiting_map[f"name_{row.doc_name_lower}"] = row.waiting_count or 0

        # 2. Bulk aggregate from token_sequences
        seq_agg = db.execute(text("""
            SELECT doctor_id, LOWER(doctor) as doc_name_lower, MAX(last_token_number) as max_seq
            FROM token_sequences
            WHERE hospital_id = :h_id AND appointment_date = :dt
            GROUP BY doctor_id, LOWER(doctor)
        """), {"h_id": hospital_id, "dt": target_date}).fetchall()

        seq_map = {}
        for s_row in seq_agg:
            d_id = s_row[0]
            d_name = s_row[1]
            m_seq = s_row[2] or 0
            if d_id:
                seq_map[f"id_{d_id}"] = m_seq
            if d_name and branch_id is None:
                seq_map[f"name_{d_name}"] = m_seq

        # 3. Bulk fetch currently serving tokens
        srv_q = db.query(
            Token.doctor_id,
            func.lower(Token.doctor).label("doc_name_lower"),
            Token.token_number
        ).filter(
            Token.hospital_id == hospital_id,
            Token.appointment_date == target_date,
            Token.status == "serving"
        )
        if branch_id is not None:
            srv_q = srv_q.filter(Token.branch_id == int(branch_id))
        serving_agg = srv_q.order_by(Token.called_at.desc(), Token.id.desc()).all()

        serving_map = {}
        for srv in serving_agg:
            key_id = f"id_{srv.doctor_id}" if srv.doctor_id else None
            key_name = f"name_{srv.doc_name_lower}" if srv.doc_name_lower else None
            if key_id and key_id not in serving_map:
                serving_map[key_id] = srv.token_number
            if key_name and branch_id is None and key_name not in serving_map:
                serving_map[key_name] = srv.token_number

        doc_queues = []
        total_waiting = 0
        serving_tokens_list = []

        for d in doctors:
            d_name_l = d.name.lower().strip()
            m_tok = max_token_map.get(f"id_{d.id}", 0) or (max_token_map.get(f"name_{d_name_l}", 0) if branch_id is None else 0)
            s_tok = seq_map.get(f"id_{d.id}", 0) or (seq_map.get(f"name_{d_name_l}", 0) if branch_id is None else 0)
            n_tok = max(int(m_tok), int(s_tok)) + 1

            srv_tok = serving_map.get(f"id_{d.id}") or (serving_map.get(f"name_{d_name_l}") if branch_id is None else None)
            if srv_tok:
                serving_tokens_list.append(f"#{srv_tok} (Dr. {d.name})")

            w_cnt = waiting_map.get(f"id_{d.id}", 0) or (waiting_map.get(f"name_{d_name_l}", 0) if branch_id is None else 0)
            total_waiting += w_cnt

            doc_queues.append({
                "doctor_id": d.id,
                "branch_id": getattr(d, "branch_id", None),
                "doctor_name": d.name,
                "department": d.department,
                "next_token_number": n_tok,
                "serving_token": srv_tok,
                "waiting_count": w_cnt,
            })

        return {
            "hospital_id": hospital_id,
            "branch_id": branch_id,
            "doctor_id": None,
            "department": "",
            "doctor": "All Doctors",
            "appointment_date": str(target_date),
            "is_all_doctors": True,
            "next_token_number": None,
            "next_token_display": "Select Doctor",
            "serving_token": ", ".join(serving_tokens_list) if serving_tokens_list else None,
            "waiting_count": total_waiting,
            "estimated_wait_minutes": int(total_waiting * 5),
            "doctors": doc_queues,
        }


@app.post("/hospitals/{hospital_id}/reset-doctor-queue")
def reset_doctor_queue(
    hospital_id: int,
    doctor: str,
    appointment_date: Optional[date] = None,
    branch_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Resets the token counter for a specific doctor on a given date (authorized hospital or admin only)."""
    user_role = current_user.get("role")
    scoped_branch_id = branch_id
    if user_role == "hospital":
        acc_role = current_user.get("account_role") or _resolve_hospital_account_role(
            current_user.get("staff_id"), current_user.get("staff_role")
        )
        if acc_role == "hospital_staff":
            raise HTTPException(
                status_code=403,
                detail="Hospital Owner or Branch Manager permission required to reset doctor queues.",
            )
        check_hospital_perm(current_user, "queue")
        scoped_branch_id = resolve_hospital_branch_scope(db, current_user, branch_id)
    auth_user_id = current_user.get("user_id")

    if user_role == "hospital":
        if auth_user_id != hospital_id:
            raise HTTPException(
                status_code=403,
                detail="You do not have permission to reset queues for another hospital.",
            )
    elif user_role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Permission denied. Only authorized hospitals or administrators can reset queue counters.",
        )

    clean_doc = doctor.strip()
    clean_doc_search = re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', clean_doc, flags=re.I).strip()
    doc_q = db.query(Doctor).filter(
        Doctor.hospital_id == hospital_id,
        or_(
            func.lower(Doctor.name) == clean_doc.lower(),
            func.lower(Doctor.name) == clean_doc_search.lower(),
            Doctor.name.ilike(f"%{clean_doc_search}%"),
        ),
    )
    if scoped_branch_id is not None:
        doc_q = doc_q.filter(Doctor.branch_id == int(scoped_branch_id))
    doc_exists = doc_q.first()
    if not doc_exists:
        raise HTTPException(
            status_code=404,
            detail=f"Doctor '{clean_doc}' not found at hospital ID {hospital_id}.",
        )
    target_bid = scoped_branch_id if scoped_branch_id is not None else getattr(doc_exists, "branch_id", None)

    target_date = appointment_date or get_ist_today()

    act_q = db.query(func.count(Token.id)).filter(
        Token.hospital_id == hospital_id,
        or_(Token.doctor_id == doc_exists.id, func.lower(Token.doctor) == clean_doc.lower()),
        Token.appointment_date == target_date,
        Token.status.in_(["waiting", "serving"])
    )
    if target_bid is not None:
        act_q = act_q.filter(Token.branch_id == int(target_bid))
    active_tokens = act_q.scalar() or 0

    if active_tokens > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot reset token sequence while {active_tokens} active consultation tokens exist for Dr. {clean_doc} on {target_date}. Please complete or cancel active tokens first."
        )

    db.execute(
        text("""
            DELETE FROM token_sequences 
            WHERE hospital_id = :h_id 
              AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id)
              AND (doctor_id = :d_id OR LOWER(TRIM(doctor)) = LOWER(:doc) OR LOWER(TRIM(doctor)) = LOWER(:doc_norm))
              AND appointment_date = :dt
        """),
        {"h_id": hospital_id, "b_id": target_bid, "d_id": doc_exists.id, "doc": clean_doc, "doc_norm": clean_doc_search, "dt": target_date}
    )
    db.commit()
    return {
        "success": True,
        "message": f"Token queue sequence reset for Dr. {clean_doc} on {target_date}."
    }

# ============================================================
# GOOGLE VERIFICATION
# ============================================================

def verify_google_credential(
    credential: str
):

    if not GOOGLE_CLIENT_ID:

        raise HTTPException(
            status_code=500,
            detail=(
                "GOOGLE_CLIENT_ID is not configured "
                "in backend .env"
            ),
        )

    try:

        google_data = (
            id_token.verify_oauth2_token(
                credential,
                google_requests.Request(),
                GOOGLE_CLIENT_ID,
                clock_skew_in_seconds=10,
            )
        )

    except Exception as error:

        print(
            "Google verification error:",
            error,
        )

        raise HTTPException(
            status_code=401,
            detail="Invalid Google credential",
        )

    email = (
        google_data.get("email") or ""
    ).strip().lower()

    google_id = (
        google_data.get("sub") or ""
    )

    name = (
        google_data.get("name")
        or "Google User"
    )

    email_verified = google_data.get(
        "email_verified",
        False,
    )

    if not email:

        raise HTTPException(
            status_code=400,
            detail="Google email not available",
        )

    if not email_verified:

        raise HTTPException(
            status_code=401,
            detail="Google email is not verified",
        )

    if not google_id:

        raise HTTPException(
            status_code=400,
            detail="Google account ID not available",
        )

    return {

        "email":
            email,

        "google_id":
            google_id,

        "name":
            name,
    }


# ============================================================
# ROOT
# ============================================================

@app.get("/")
def root(request: Request):
    accept = request.headers.get("accept", "")
    if "text/html" in accept and os.path.exists(os.path.join(PATIENT_STATIC_DIR, "dashboard.html")):
        return FileResponse(os.path.join(PATIENT_STATIC_DIR, "dashboard.html"))
    return {
        "success": True,
        "message": "Q-Arovia API is running",
        "version": "11.0.0",
    }


# ============================================================
# HEALTH
# ============================================================

@app.get("/health")
def health():

    return {

        "success": True,

        "status": "healthy",
        "deploy_version": "2026-12-06-v5-fastboot-remediated",
        "fastapi_version": fastapi.__version__,
    }


# ============================================================
# PATIENT REGISTER
# ============================================================
@app.post("/patients/register")
def register_patient(
    data: PatientRegister,
    request: Request = None,
    db: Session = Depends(get_db),
):
    # Get and normalize registration details
    full_name = data.full_name.strip()
    email = data.email.strip().lower()

    phone = (
        data.phone.strip()
        if data.phone
        else None
    )

    # Validate required fields
    if not full_name:
        raise HTTPException(
            status_code=400,
            detail="Full name is required",
        )

    if not email:
        raise HTTPException(
            status_code=400,
            detail="Email is required",
        )

    if len(data.password) < 6:
        raise HTTPException(
            status_code=400,
            detail="Password must contain at least 6 characters",
        )

    # Check whether email OTP has been verified
    otp_record = (
        db.query(RegistrationOTP)
        .filter(
            RegistrationOTP.role == "patient",
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
            RegistrationOTP.verified == True,
        )
        .order_by(RegistrationOTP.created_at.desc())
        .first()
    )
    if not otp_record:
        raise HTTPException(
            status_code=400,
            detail="Please verify your email with OTP before registering.",
        )

    # Check for an existing email
    existing_email = (
        db.query(Patient)
        .filter(
            Patient.email == email
        )
        .first()
    )

    if existing_email:
        raise HTTPException(
            status_code=400,
            detail="Email already registered",
        )

    # Check for an existing phone number
    if phone:
        existing_phone = (
            db.query(Patient)
            .filter(
                Patient.phone == phone
            )
            .first()
        )

        if existing_phone:
            raise HTTPException(
                status_code=400,
                detail="Phone number already registered",
            )

    # Create patient
    patient = Patient(
        full_name=full_name,
        email=email,
        phone=phone,
        password=hash_password(
            data.password
        ),
    )

    try:
        db.add(patient)
        db.commit()
        db.refresh(patient)

        # Invalidate/delete verified OTP after successful registration
        db.query(RegistrationOTP).filter(
            RegistrationOTP.role == "patient",
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
        ).delete(synchronize_session=False)
        db.commit()
    except Exception as e:
        db.rollback()

        print(
            "PATIENT REGISTRATION DATABASE ERROR:",
            repr(e),
            flush=True,
        )

        raise HTTPException(
            status_code=500,
            detail="Patient registration failed. Please try again.",
        )

    # Generate JWT access token and rotatable refresh session
    access_token, refresh_token, session = create_user_session(
        db=db,
        user_id=patient.id,
        role="patient",
        request=request,
    )

    # Return registration response with access token
    return {
        "success": True,
        "message": "Patient registered successfully",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "patient": {
            "id": patient.id,
            "full_name": patient.full_name,
            "email": patient.email,
            "phone": patient.phone,
        },
    }
# ============================================================
# PATIENT LOGIN
# ============================================================

@app.post("/patients/login")
def patient_login(
    data: PatientLogin,
    request: Request,
    db: Session = Depends(get_db),
):
    check_login_rate_limit(request)
    login_value = data.email.strip()

    patient = (
        db.query(Patient)
        .filter(
            (
                Patient.email == login_value.lower()
            )
            |
            (
                Patient.phone == login_value
            )
        )
        .first()
    )

    if not patient:
        raise HTTPException(
            status_code=401,
            detail="Invalid email/phone or password",
        )

    if not verify_password(data.password, patient.password):
        raise HTTPException(
            status_code=401,
            detail="Invalid email/phone or password",
        )

    if getattr(patient, "account_status", "ACTIVE") == "SUSPENDED":
        raise HTTPException(
            status_code=403,
            detail="Your account is temporarily suspended. Please contact Q-Arovia support.",
        )

    access_token, refresh_token, session = create_user_session(
        db=db,
        user_id=patient.id,
        role="patient",
        request=request,
    )

    return {
        "success": True,
        "message": "Patient login successful",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "patient": {
            "id": patient.id,
            "full_name": patient.full_name,
            "email": patient.email,
            "phone": patient.phone,
        },
    }

# ============================================================
# PATIENT GOOGLE LOGIN
# ============================================================

def resolve_or_link_google_patient(db: Session, google_data: dict) -> Patient:
    """Resolve an existing patient by verified google_id or case-insensitive email, or create a new patient without duplicates."""
    email = google_data["email"]
    google_id = google_data["google_id"]
    name = google_data["name"]

    patient = None
    if google_id:
        patient = db.query(Patient).filter(Patient.google_id == google_id).first()
    if not patient:
        patient = db.query(Patient).filter(func.lower(Patient.email) == email).first()

    if not patient:
        patient = Patient(
            full_name=name,
            email=email,
            password=hash_password(secrets.token_urlsafe(24)),
            google_id=google_id,
        )
        db.add(patient)
    else:
        patient.google_id = google_id
        if not patient.full_name or patient.full_name in ("Google Patient", "Google User", "Patient"):
            patient.full_name = name

    db.commit()
    db.refresh(patient)
    return patient


@app.post("/patients/google-login")
def patient_google_login(
    data: GoogleCredentialRequest,
    request: Request = None,
    db: Session = Depends(get_db),
):

    google_data = verify_google_credential(
        data.credential
    )

    patient = resolve_or_link_google_patient(db, google_data)

    access_token, refresh_token, session = create_user_session(
        db=db,
        user_id=patient.id,
        role="patient",
        request=request,
    )

    return {
        "success": True,
        "message": "Google login successful",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "patient": {
            "id": patient.id,
            "full_name": patient.full_name,
            "email": patient.email,
            "phone": patient.phone,
        },
    }

# ============================================================
# PATIENT PROFILE MANAGEMENT
# ============================================================

class PatientDeletionRequest(BaseModel):
    identifier: str
    reason: Optional[str] = ""
    password: Optional[str] = None
    otp: Optional[str] = None

@app.post("/patients/request-account-deletion")
@app.post("/patients/request-account-deletion/")
def request_patient_account_deletion_public(
    data: PatientDeletionRequest,
    request: Request,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
):
    """Google Play Store compliant web endpoint for patient account deletion requests with verified identity."""
    check_login_rate_limit(request)
    if not (credentials and credentials.credentials) and not data.password and not data.otp:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized account deletion request. Please provide your patient account password, a verified OTP, or log in to confirm deletion.",
        )
    ident = data.identifier.strip().lower()
    patient = db.query(Patient).filter(
        (func.lower(Patient.email) == ident) | (Patient.phone == ident)
    ).first()
    if not patient:
        raise HTTPException(
            status_code=404,
            detail="Patient account not found with the provided email or phone number.",
        )

    auth_verified = False
    if credentials and credentials.credentials:
        try:
            payload = verify_and_decode_jwt(credentials.credentials.strip())
            actor = _verify_active_actor_and_session(payload, db=db)
            if actor.get("role") == "patient" and int(actor.get("user_id", 0)) == patient.id:
                auth_verified = True
            elif actor.get("role") == "admin":
                auth_verified = True
        except Exception:
            pass

    if not auth_verified and data.password and patient.password:
        if verify_password(data.password, patient.password):
            auth_verified = True

    if not auth_verified and data.otp and patient.email:
        clean_otp = data.otp.strip()
        otp_record = (
            db.query(RegistrationOTP)
            .filter(
                RegistrationOTP.role == "patient",
                RegistrationOTP.contact_value == patient.email.strip().lower(),
                RegistrationOTP.verified == False,
            )
            .order_by(RegistrationOTP.created_at.desc())
            .first()
        )
        if otp_record and otp_record.expires_at > datetime.utcnow() and (otp_record.attempts or 0) < 5:
            otp_record.attempts = (otp_record.attempts or 0) + 1
            otp_hash_str = str(otp_record.otp_hash or "")
            otp_matched = False
            if otp_hash_str.startswith("$2"):
                otp_matched = verify_password(clean_otp, otp_hash_str)
            else:
                submitted_hash = hashlib.sha256(clean_otp.encode()).hexdigest()
                otp_matched = hmac.compare_digest(submitted_hash, otp_hash_str)
            if otp_matched:
                auth_verified = True
                db.delete(otp_record)
            else:
                db.commit()

    if not auth_verified:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized account deletion request. Please provide your patient account password, a verified OTP, or log in to confirm deletion.",
        )

    try:
        db.query(HospitalDirectMessage).filter(HospitalDirectMessage.patient_id == patient.id).delete(synchronize_session=False)
        db.query(UserSession).filter(UserSession.user_id == patient.id, UserSession.role == "patient").update({"is_revoked": True}, synchronize_session=False)
        dist_cache_set(f"deleted_patient:{patient.id}", "1", ttl_seconds=86400 * 365, db=db)
    except Exception as e:
        logging.warning("Error cleaning up data for patient %s: %s", patient.id, e)
    db.delete(patient)
    db.commit()
    return {
        "success": True,
        "message": "Account and all associated personal data have been permanently deleted successfully."
    }

@app.delete("/patients/me")
@app.delete("/patients/me/")
def delete_current_patient_account(
    current_user: dict = Depends(require_role("patient")),
    db: Session = Depends(get_db),
):
    """Permanently delete patient account and all personal health data in-app."""
    patient_id = current_user["user_id"]
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient account not found")

    try:
        db.query(HospitalDirectMessage).filter(HospitalDirectMessage.patient_id == patient_id).delete(synchronize_session=False)
        db.query(UserSession).filter(UserSession.user_id == patient_id, UserSession.role == "patient").update({"is_revoked": True}, synchronize_session=False)
        dist_cache_set(f"deleted_patient:{patient_id}", "1", ttl_seconds=86400 * 365, db=db)
    except Exception as e:
        logging.warning("Error cleaning up patient data: %s", e)

    db.delete(patient)
    db.commit()

    return {
        "success": True,
        "message": "Your Q-Arovia account and personal data have been permanently deleted."
    }

@app.get("/patients/me")
@app.get("/patients/me/")
@app.get("/patient/profile")
@app.get("/patients/profile")
def get_current_patient_profile(
    current_user: dict = Depends(require_role("patient")),
    db: Session = Depends(get_db),
):
    patient = db.query(Patient).filter(Patient.id == current_user["user_id"]).first()
    if not patient:
        raise HTTPException(
            status_code=404,
            detail="Patient account not found",
        )

    return {
        "success": True,
        "patient": {
            "id": patient.id,
            "full_name": patient.full_name,
            "email": patient.email,
            "phone": patient.phone or "",
            "age": getattr(patient, "age", None),
            "date_of_birth": patient.date_of_birth.isoformat() if getattr(patient, "date_of_birth", None) else None,
            "gender": getattr(patient, "gender", None),
            "blood_group": getattr(patient, "blood_group", None),
            "address": getattr(patient, "address", None),
            "emergency_contact": getattr(patient, "emergency_contact", None),
            "profile_photo_url": getattr(patient, "profile_photo_url", None),
            "is_verified": bool(getattr(patient, "is_verified", False) or getattr(patient, "google_id", None)),
            "verification_method": getattr(patient, "verification_method", None) or ("google" if getattr(patient, "google_id", None) else None),
            "wallet_balance": float(getattr(patient, "wallet_balance", 0) or 0),
            "promo_credit_balance": float(getattr(patient, "promo_credit_balance", 0) or 0),
            "created_at": patient.created_at.isoformat() if getattr(patient, "created_at", None) else None,
        }
    }


@app.put("/patients/me")
@app.post("/patients/me")
@app.patch("/patients/me")
@app.put("/patients/me/")
@app.post("/patients/me/")
@app.patch("/patients/me/")
def update_current_patient_profile(
    data: PatientMeUpdateRequest,
    current_user: dict = Depends(require_role("patient")),
    db: Session = Depends(get_db),
):
    patient = db.query(Patient).filter(Patient.id == current_user["user_id"]).first()
    if not patient:
        raise HTTPException(
            status_code=404,
            detail="Patient account not found",
        )

    if data.full_name is not None and data.full_name.strip():
        patient.full_name = data.full_name.strip()

    if data.phone is not None and data.phone.strip():
        clean_phone = data.phone.strip()
        existing = db.query(Patient).filter(
            Patient.phone == clean_phone,
            Patient.id != patient.id,
        ).first()
        if existing:
            raise HTTPException(
                status_code=409,
                detail="Phone number already registered with another account.",
            )
        patient.phone = clean_phone

    if data.age is not None:
        patient.age = data.age

    if getattr(data, "date_of_birth", None) is not None:
        patient.date_of_birth = data.date_of_birth

    if data.gender is not None:
        patient.gender = data.gender.strip()

    if data.blood_group is not None:
        patient.blood_group = data.blood_group.strip()

    if data.address is not None:
        patient.address = data.address.strip()

    if data.emergency_contact is not None:
        patient.emergency_contact = data.emergency_contact.strip()

    if getattr(data, "profile_photo_url", None) is not None:
        patient.profile_photo_url = data.profile_photo_url

    try:
        db.commit()
        db.refresh(patient)
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Database error while saving profile changes",
        )

    return {
        "success": True,
        "message": "Profile updated successfully",
        "patient": {
            "id": patient.id,
            "full_name": patient.full_name,
            "email": patient.email,
            "phone": patient.phone or "",
            "age": getattr(patient, "age", None),
            "date_of_birth": patient.date_of_birth.isoformat() if getattr(patient, "date_of_birth", None) else None,
            "gender": getattr(patient, "gender", None),
            "blood_group": getattr(patient, "blood_group", None),
            "address": getattr(patient, "address", None),
            "emergency_contact": getattr(patient, "emergency_contact", None),
            "profile_photo_url": getattr(patient, "profile_photo_url", None),
            "is_verified": bool(getattr(patient, "is_verified", False) or getattr(patient, "google_id", None)),
        }
    }


# ============================================================
# LEGACY GOOGLE ONBOARDING PATIENT PROFILE
# ============================================================

@app.put("/patients/profile")
@app.post("/patients/profile")
@app.patch("/patients/profile")
@app.put("/patients/profile/")
@app.post("/patients/profile/")
@app.patch("/patients/profile/")
def update_patient_profile(
    data: PatientProfileUpdate,
    request: Request,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
):
    # Verify the Google credential
    google_data = verify_google_credential(
        data.credential
    )

    email = google_data["email"].strip().lower()
    phone = (data.phone or "").strip()

    # Validate phone number
    if not phone:
        raise HTTPException(
            status_code=400,
            detail="Phone number is required",
        )

    # Find the patient using the verified Google email
    patient = (
        db.query(Patient)
        .filter(Patient.email == email)
        .first()
    )

    if not patient:
        raise HTTPException(
            status_code=404,
            detail="Patient account not found",
        )

    # Check whether another patient uses this phone
    existing_phone = (
        db.query(Patient)
        .filter(
            Patient.phone == phone,
            Patient.id != patient.id,
        )
        .first()
    )

    if existing_phone:
        raise HTTPException(
            status_code=409,
            detail="Phone number already registered",
        )

    # Save the phone number
    try:
        patient.phone = phone

        db.commit()
        db.refresh(patient)

    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Unable to update patient profile",
        )

    access_token, refresh_token, _ = create_user_session(
        db=db,
        user_id=patient.id,
        role="patient",
        request=request,
    )

    return {
        "success": True,
        "message": "Patient profile updated successfully",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "patient": {
            "id": patient.id,
            "full_name": patient.full_name,
            "email": patient.email,
            "phone": patient.phone,
        },
    }

# ============================================================
# UNIVERSAL JWT TOKEN VERIFICATION & CURRENT USER PROFILE
# ============================================================

@app.get("/auth/me")
@app.get("/auth/verify")
def get_authenticated_user_profile(
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Universal JWT Verification endpoint.
    Accepts: Authorization: Bearer <token>
    Returns: Validated user_id, role ('hospital', 'patient', 'admin'), and full account object.
    """
    user_id = current_user["user_id"]
    role = current_user["role"]

    if role == "hospital":
        hospital = db.query(Hospital).filter(Hospital.id == user_id).first()
        if not hospital or getattr(hospital, "is_deleted", False):
            raise HTTPException(status_code=401, detail="Hospital account has been deactivated or deleted.")
        can_fin = (current_user.get("staff_id") is None) or bool(current_user.get("can_view_finance", False))
        return {
            "success": True,
            "authenticated": True,
            "role": "hospital",
            "account_role": get_hospital_account_role(current_user),
            "branch_id": current_user.get("branch_id"),
            "organization_id": current_user.get("organization_id") or getattr(hospital, "organization_id", None),
            "user_id": hospital.id,
            "hospital": hospital_to_dict(hospital, include_finance=can_fin),
        }
    elif role == "patient":
        patient = db.query(Patient).filter(Patient.id == user_id).first()
        if not patient:
            raise HTTPException(status_code=404, detail="Patient account not found.")
        return {
            "success": True,
            "authenticated": True,
            "role": "patient",
            "user_id": patient.id,
            "patient": {
                "id": patient.id,
                "full_name": patient.full_name,
                "email": patient.email,
                "phone": patient.phone,
                "age": patient.age,
                "gender": patient.gender,
                "blood_group": patient.blood_group,
            },
        }
    elif role == "admin":
        admin = db.query(Admin).filter(Admin.id == user_id).first()
        if not admin:
            raise HTTPException(status_code=404, detail="Admin account not found.")
        return {
            "success": True,
            "authenticated": True,
            "role": "admin",
            "user_id": admin.id,
            "admin": {
                "id": admin.id,
                "email": admin.email,
            },
        }

    return {
        "success": True,
        "authenticated": True,
        "role": role,
        "user_id": user_id,
    }

# ============================================================
# GENERIC GOOGLE LOGIN
#
# Supports:
#     role = patient
#     role = hospital
#     role = admin
#
# The admin account must already exist.
# ============================================================


@app.post("/auth/google")
def generic_google_login(
    data: GenericGoogleLoginRequest,
    request: Request = None,
    db: Session = Depends(get_db),
):
    role = data.role.strip().lower()

    google_data = verify_google_credential(
        data.credential
    )

    email = google_data["email"]
    google_id = google_data["google_id"]
    name = google_data["name"]

    # PATIENT
    if role == "patient":
        patient = resolve_or_link_google_patient(db, google_data)

        access_token, refresh_token, session = create_user_session(
            db=db,
            user_id=patient.id,
            role="patient",
            request=request,
        )

        return {
            "success": True,
            "role": "patient",
            "message": "Google login successful",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "patient": {
                "id": patient.id,
                "full_name": patient.full_name,
                "email": patient.email,
                "phone": patient.phone,
            },
        }

    # HOSPITAL
    if role == "hospital":
        hospital = (
            db.query(Hospital)
            .filter(
                func.lower(Hospital.email) == email,
                Hospital.approval_status == "APPROVED",
                Hospital.is_published == True,
                or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
            )
            .first()
        )

        if not hospital:
            raise HTTPException(
                status_code=404,
                detail=(
                    "Hospital is not registered "
                    "with this Google email."
                ),
            )
        if str(getattr(hospital, "account_status", "ACTIVE") or "").upper() in ("SUSPENDED", "DEACTIVATED"):
            raise HTTPException(status_code=403, detail="Hospital account is suspended or deactivated.")

        hospital.google_id = google_id
        org, pbr = ensure_hospital_org_and_primary_branch(db, hospital)
        db.commit()
        db.refresh(hospital)

        branches = db.query(HospitalBranch).filter(
            HospitalBranch.hospital_id == hospital.id,
            HospitalBranch.is_active == True,
        ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()

        access_token, refresh_token, session = create_user_session(
            db=db,
            user_id=hospital.id,
            role="hospital",
            request=request,
            extra_claims={
                "account_role": "hospital_owner",
                "organization_id": org.id,
            },
        )

        return {
            "success": True,
            "role": "hospital",
            "account_role": "hospital_owner",
            "organization_id": org.id,
            "branch_id": pbr.id if pbr else None,
            "branches": [{"id": b.id, "branch_name": b.branch_name, "branch_code": b.branch_code, "is_primary": bool(b.is_primary)} for b in branches],
            "message": "Google login successful",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "hospital": hospital_to_dict(hospital),
        }

    # ADMIN
    if role == "admin":
        admin = (
            db.query(Admin)
            .filter(
                func.lower(Admin.email)
                == email.strip().lower()
            )
            .first()
        )

        if not admin:
            raise HTTPException(
                status_code=403,
                detail=(
                    "This Google account is "
                    "not registered as an admin."
                ),
            )
        if getattr(admin, "is_deleted", False) or not getattr(admin, "is_active", True):
            raise HTTPException(status_code=403, detail="Admin account is disabled or suspended.")

        adm_role = (getattr(admin, "role", None) or "superadmin").strip().lower()
        try:
            adm_perms = json.loads(admin.permissions_json) if getattr(admin, "permissions_json", None) else None
        except Exception:
            adm_perms = None
        if not adm_perms:
            adm_perms = ADMIN_ROLE_DEFAULTS.get(adm_role, [])

        access_token, refresh_token, session = create_user_session(
            db=db,
            user_id=admin.id,
            role="admin",
            request=request,
            extra_claims={
                "admin_role": adm_role,
                "permissions": adm_perms,
            },
        )

        return {
            "success": True,
            "role": "admin",
            "message": "Google admin login successful",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "admin": {
                "id": admin.id,
                "name": admin.name,
                "email": admin.email,
                "role": adm_role,
                "permissions": adm_perms,
            },
        }

    raise HTTPException(
        status_code=400,
        detail=(
            "Invalid role. "
            "Use patient, hospital or admin."
        ),
    )

# ============================================================
# HOSPITAL REGISTER
# ============================================================

@app.post("/hospitals")
async def register_hospital(
    name: str = Form(...),
    email: str = Form(...),
    phone: Optional[str] = Form(None),
    city: Optional[str] = Form(None),
    address: Optional[str] = Form(None),
    description: Optional[str] = Form(None),

    registration_number: str = Form(...),
    issuing_authority: str = Form(...),

    license_expiry_date: Optional[str] = Form(None),

    token_fee: int = Form(0),
    password: str = Form(...),

    license_certificate: UploadFile = File(...),
    hospital_photo: Optional[UploadFile] = File(None),
    account_number: Optional[str] = Form(None),
    ifsc: Optional[str] = Form(None),
    upi: Optional[str] = Form(None),
    account_name: Optional[str] = Form(None),

    db: Session = Depends(get_db),
):
        # Normalize hospital email
    email = email.strip().lower()

    # Check whether hospital email OTP is verified
    otp_record = (
        db.query(RegistrationOTP)
        .filter(
            RegistrationOTP.role == "hospital",
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
            RegistrationOTP.verified == True,
        )
        .order_by(RegistrationOTP.created_at.desc())
        .first()
    )
    if not otp_record:
        raise HTTPException(
            status_code=400,
            detail="Please verify your hospital email with OTP before registering.",
        )

    # --------------------------------------------------------
    # CLEAN DATA
    # --------------------------------------------------------

    name = name.strip()

    email = email.strip().lower()

    registration_number = (
        registration_number.strip()
    )

    issuing_authority = (
        issuing_authority.strip()
    )

    # --------------------------------------------------------
    # VALIDATION
    # --------------------------------------------------------

    if not name:

        raise HTTPException(
            status_code=400,
            detail="Hospital name is required",
        )

    if not email:

        raise HTTPException(
            status_code=400,
            detail="Hospital email is required",
        )

    if not (phone and phone.strip()):

        raise HTTPException(
            status_code=400,
            detail="Hospital phone number is required",
        )

    if not (city and city.strip()):

        raise HTTPException(
            status_code=400,
            detail="City / district is required",
        )

    if not (address and address.strip()):

        raise HTTPException(
            status_code=400,
            detail="Hospital address is required",
        )

    if not (description and description.strip()):

        raise HTTPException(
            status_code=400,
            detail="Hospital description is required",
        )

    if not registration_number:

        raise HTTPException(
            status_code=400,
            detail="Registration number is required",
        )

    if not issuing_authority:

        raise HTTPException(
            status_code=400,
            detail="Issuing authority is required",
        )

    if not (license_expiry_date and license_expiry_date.strip()):

        raise HTTPException(
            status_code=400,
            detail="License expiry date is required",
        )

    if not hospital_photo:

        raise HTTPException(
            status_code=400,
            detail="Hospital facility photo is required",
        )

    if not (account_name and account_name.strip()):

        raise HTTPException(
            status_code=400,
            detail="Bank account holder name is required",
        )

    if not (account_number and account_number.strip()):

        raise HTTPException(
            status_code=400,
            detail="Bank account number is required",
        )

    if not (ifsc and ifsc.strip()):

        raise HTTPException(
            status_code=400,
            detail="IFSC code is required",
        )

    if not re.match(r"^[A-Z]{4}0[A-Z0-9]{6}$", ifsc.strip().upper()):

        raise HTTPException(
            status_code=400,
            detail="Invalid IFSC code format",
        )

    if not (upi and upi.strip()):

        raise HTTPException(
            status_code=400,
            detail="UPI ID is required",
        )

    if len(password) < 6:

        raise HTTPException(
            status_code=400,
            detail=(
                "Password must contain "
                "at least 6 characters"
            ),
        )

    if token_fee < 0:

        raise HTTPException(
            status_code=400,
            detail="Token fee cannot be negative",
        )

    # --------------------------------------------------------
    # CHECK EMAIL
    # --------------------------------------------------------

    existing = (
        db.query(Hospital)
        .filter(
            Hospital.email == email
        )
        .first()
    )

    if existing:

        raise HTTPException(
            status_code=400,
            detail="Hospital email already registered",
        )

    # --------------------------------------------------------
    # CHECK CERTIFICATE
    # --------------------------------------------------------

    if not license_certificate:

        raise HTTPException(
            status_code=400,
            detail="Hospital registration certificate is required",
        )

    raw_content_type = (
        license_certificate.content_type
        or ""
    ).split(";")[0].strip().lower()

    original_name = (
        license_certificate.filename
        or "certificate"
    )
    extension = os.path.splitext(original_name)[1].lower()
    ext_to_cert_mime = {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
    }
    if raw_content_type in {"image/jpg", "image/pjpeg"}:
        content_type = "image/jpeg"
    elif raw_content_type in {"", "application/octet-stream", "binary/octet-stream"} and extension in ext_to_cert_mime:
        content_type = ext_to_cert_mime[extension]
    else:
        content_type = raw_content_type

    if content_type not in ALLOWED_CERTIFICATE_TYPES:

        raise HTTPException(
            status_code=400,
            detail=(
                "Invalid certificate format. "
                "Only PDF, JPG and PNG files are allowed."
            ),
        )

    # --------------------------------------------------------
    # READ CERTIFICATE
    # --------------------------------------------------------

    certificate_data = await (
        license_certificate.read()
    )

    if not certificate_data:

        raise HTTPException(
            status_code=400,
            detail="Certificate file is empty",
        )

    if len(certificate_data) > MAX_CERTIFICATE_SIZE:

        raise HTTPException(
            status_code=400,
            detail="Certificate file must be 10 MB or smaller",
        )

    # --------------------------------------------------------
    # FILE EXTENSION
    # --------------------------------------------------------

    original_name = (
        license_certificate.filename
        or "certificate"
    )

    extension = os.path.splitext(
        original_name
    )[1].lower()

    allowed_extensions = {
        ".pdf",
        ".jpg",
        ".jpeg",
        ".png",
    }

    if extension not in allowed_extensions:

        raise HTTPException(
            status_code=400,
            detail="Invalid certificate file extension",
        )

    # --------------------------------------------------------
    # UNIQUE FILE NAME
    # --------------------------------------------------------

    unique_name = (
        f"hospital_"
        f"{secrets.token_hex(16)}"
        f"{extension}"
    )

    certificate_path = os.path.join(
        UPLOAD_DIR,
        unique_name,
    )

    # --------------------------------------------------------
    # SAVE FILE
    # --------------------------------------------------------

    store_object(BUCKET_HOSPITAL_MEDIA, f"certificates/{unique_name}", certificate_data, content_type, db=db)
    try:

        with open(
            certificate_path,
            "wb",
        ) as file:

            file.write(
                certificate_data
            )

    except Exception as error:

        print(
            "Certificate save error:",
            error,
        )

    # --------------------------------------------------------
    # EXPIRY DATE
    # --------------------------------------------------------

    expiry_date = None

    if license_expiry_date:

        try:

            expiry_date = date.fromisoformat(
                license_expiry_date
            )

        except ValueError:

            # Delete uploaded file
            try:

                os.remove(
                    certificate_path
                )

            except Exception:
                pass

            raise HTTPException(
                status_code=400,
                detail=(
                    "Invalid license expiry date. "
                    "Use YYYY-MM-DD."
                ),
            )

    # --------------------------------------------------------
    # HOSPITAL PHOTO (REQUIRED)
    # --------------------------------------------------------
    photo_base64_str = None
    photo_filename = None
    photo_ext = ".jpg"
    if hospital_photo:
        photo_data = await hospital_photo.read()
        if not photo_data:
            raise HTTPException(
                status_code=400,
                detail="Hospital facility photo file is empty",
            )
        if len(photo_data) > MAX_HOSPITAL_PHOTO_SIZE:
            raise HTTPException(
                status_code=400,
                detail="Hospital facility photo must be 5 MB or smaller",
            )
        photo_base64_str = base64.b64encode(photo_data).decode("utf-8")
        photo_ct = (hospital_photo.content_type or "").split(";")[0].strip().lower()
        photo_name_ext = os.path.splitext(hospital_photo.filename or "")[1].lower()
        if photo_ct in {"image/jpg", "image/pjpeg"}:
            photo_ct = "image/jpeg"
        elif photo_ct in {"", "application/octet-stream", "binary/octet-stream"}:
            photo_ct = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(photo_name_ext, "image/jpeg")
        if photo_ct not in ALLOWED_HOSPITAL_PHOTO_TYPES:
            raise HTTPException(
                status_code=400,
                detail="Invalid hospital facility photo format. Only JPG, PNG and WEBP are allowed.",
            )
        photo_ext = ALLOWED_HOSPITAL_PHOTO_TYPES.get(photo_ct, ".jpg")
        photo_filename = f"hospital_pending_{uuid.uuid4().hex}{photo_ext}"
        try:
            with open(os.path.join(HOSPITAL_PHOTO_DIR, photo_filename), "wb") as f:
                f.write(photo_data)
        except Exception as disk_err:
            logging.warning("Could not cache photo to disk: %s", disk_err)

    # --------------------------------------------------------
    # PAYMENT / BANK ACCOUNT DETAILS
    # --------------------------------------------------------
    clean_account_number = account_number.strip() if account_number else None
    clean_ifsc = ifsc.strip().upper() if ifsc else None
    clean_upi = upi.strip() if upi else None
    clean_account_name = (account_name.strip() if account_name else name.strip()) if (clean_account_number or clean_upi) else None
    initial_payment_status = "ADDED" if (clean_account_number or clean_upi) else "NOT_ADDED"

    # --------------------------------------------------------
    # CREATE HOSPITAL
    # --------------------------------------------------------

    hospital = Hospital(

        name=name,

        email=email,

        phone=(
            phone.strip()
            if phone
            else None
        ),

        city=(
            city.strip()
            if city
            else None
        ),

        address=(
            address.strip()
            if address
            else None
        ),

        description=(
            description.strip()
            if description
            else None
        ),

        registration_number=
            registration_number,

        issuing_authority=
            issuing_authority,

        license_expiry_date=
            expiry_date,

        license_certificate=
            unique_name,

        certificate_original_name=
            original_name,

        certificate_content_type=
            content_type,

        certificate_uploaded_at=
            datetime.utcnow(),

        certificate_verification_status=
            "PENDING",

        certificate_base64=
            base64.b64encode(certificate_data).decode("utf-8"),

        image_url=(
            f"/hospital-photos/{photo_filename}"
            if photo_filename
            else None
        ),

        photo_base64=
            photo_base64_str,

        # Keep old field compatible
        license_id=
            registration_number,

        password=
            hash_password(password),

        token_fee=
            token_fee,

        approval_status=
            "PENDING",

        is_published=
            False,

        payment_account_name=
            clean_account_name,

        payment_account_number=
            clean_account_number,

        payment_ifsc=
            clean_ifsc,

        payment_upi=
            clean_upi,

        payment_account_status=
            initial_payment_status,
    )
    db.add(hospital)

    db.commit()

    db.refresh(hospital)

    # Auto-create Hospital Organization & Initial Primary Branch (zero manual step needed)
    org_obj = None
    primary_branch = None
    try:
        org_obj, primary_branch = ensure_hospital_org_and_primary_branch(db, hospital)
        db.commit()
        db.refresh(hospital)
    except Exception as org_err:
        logging.warning("Organization/Primary branch auto-creation warning: %s", org_err)
        db.rollback()

    # Invalidate/delete verified OTP after successful hospital registration
    try:
        db.query(RegistrationOTP).filter(
            RegistrationOTP.role == "hospital",
            RegistrationOTP.contact_method == "email",
            RegistrationOTP.contact_value == email,
        ).delete(synchronize_session=False)
        db.commit()
    except Exception as otp_del_err:
        logging.warning("Could not delete hospital registration OTP: %s", otp_del_err)

    if photo_filename and photo_base64_str:
        try:
            final_filename = f"hospital_{hospital.id}_{uuid.uuid4().hex}{photo_ext}"
            photo_bytes = base64.b64decode(photo_base64_str)
            store_object(BUCKET_HOSPITAL_MEDIA, f"photos/{final_filename}", photo_bytes, "image/jpeg", db=db)
            old_p = os.path.join(HOSPITAL_PHOTO_DIR, photo_filename)
            new_p = os.path.join(HOSPITAL_PHOTO_DIR, final_filename)
            if os.path.exists(old_p):
                os.rename(old_p, new_p)
            else:
                with open(new_p, "wb") as f:
                    f.write(photo_bytes)
            hospital.image_url = f"/hospital-photos/{final_filename}"
            db.commit()
            db.refresh(hospital)
        except Exception as ren_err:
            logging.warning("Could not rename hospital photo to final filename: %s", ren_err)

    # Try Cashfree vendor onboarding if bank details provided
    if clean_account_number and clean_ifsc:
        try:
            vendor_id = f"qarovia_hospital_{hospital.id}"
            cf_res = create_cashfree_vendor(
                vendor_id=vendor_id,
                name=clean_account_name or hospital.name,
                email=hospital.email,
                phone=hospital.phone or "9999999999",
                bank_account_number=clean_account_number,
                bank_ifsc=clean_ifsc,
                bank_account_holder=clean_account_name or hospital.name,
                upi_id=clean_upi,
            )
            hospital.cashfree_vendor_id = cf_res.get("vendor_id") or vendor_id
            if cf_res.get("status"):
                hospital.payment_account_status = cf_res.get("status")
            db.commit()
            db.refresh(hospital)
        except Exception as cf_err:
            logging.warning("Cashfree vendor creation deferred on registration: %s", cf_err)

    # Delete verified OTP after successful registration




    invalidate_admin_hospitals_cache(db=db)

    # --------------------------------------------------------
    # RESPONSE
    # --------------------------------------------------------

    return {

        "success": True,

        "message": (
            "Hospital registered successfully. "
            "Certificate is waiting for admin verification."
        ),

        "hospital":
            hospital_to_dict(
                hospital
            ),
        "organization_id": org_obj.id if org_obj else getattr(hospital, "organization_id", None),
        "branch": {
            "id": primary_branch.id,
            "hospital_id": primary_branch.hospital_id,
            "organization_id": primary_branch.organization_id,
            "branch_name": primary_branch.branch_name,
            "branch_code": getattr(primary_branch, "branch_code", None),
            "city": primary_branch.city,
            "address": primary_branch.address,
            "phone": primary_branch.phone,
            "is_primary": True,
        } if primary_branch else None,

    }

# ============================================================
# HOSPITAL EMAIL AND PASSWORD LOGIN
# ============================================================


def _perform_staff_account_login(staff: HospitalStaff, request: Request, db: Session) -> dict:
    if not staff.is_active:
        raise HTTPException(status_code=403, detail="Account is deactivated. Contact hospital administrator.")

    hosp = db.query(Hospital).filter(Hospital.id == staff.hospital_id).first()
    if not hosp or getattr(hosp, "is_deleted", False) or getattr(hosp, "account_status", "ACTIVE") in ("SUSPENDED", "DEACTIVATED"):
        raise HTTPException(status_code=403, detail="Parent hospital account is inactive or suspended.")

    org, primary_branch = ensure_hospital_org_and_primary_branch(db, hosp)
    assigned_branch = None
    if getattr(staff, "branch_id", None) is not None:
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

    acc_role = _resolve_hospital_account_role(staff.id, staff.role)
    raw_perms = json.loads(staff.permissions_json or "[]")
    if acc_role == "branch_manager":
        perms = list(dict.fromkeys([p for p in raw_perms if p] or ["queue", "patients", "support", "doctors", "schedules", "branch_ops", "reports"]))
    else:
        allowed_staff_perms = {"queue", "patients", "support"}
        perms = [p for p in raw_perms if p in allowed_staff_perms] or ["queue", "patients", "support"]

    include_fin = bool(getattr(staff, "can_view_finance", False)) and acc_role == "branch_manager"
    extra = {
        "staff_id": staff.id,
        "staff_role": staff.role or acc_role,
        "staff_name": staff.full_name,
        "permissions": perms,
        "account_role": acc_role,
        "organization_id": org.id,
        "branch_id": assigned_branch.id if assigned_branch else None,
        "can_manage_staff": bool(getattr(staff, "can_manage_staff", False)) and acc_role == "branch_manager",
        "can_view_finance": include_fin,
    }
    access_token, refresh_token, _ = create_user_session(
        db=db, user_id=hosp.id, role="hospital", request=request, extra_claims=extra
    )
    staff.last_login_at = datetime.utcnow()
    db.commit()

    br_dict = _branch_to_dict(assigned_branch)
    return {
        "success": True,
        "message": "Login successful",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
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
            "can_manage_staff": bool(getattr(staff, "can_manage_staff", False)) and acc_role == "branch_manager",
            "can_view_branch_reports": bool(getattr(staff, "can_view_branch_reports", True)) and acc_role == "branch_manager",
            "can_view_finance": include_fin,
        },
        "hospital": hospital_to_dict(hosp, include_finance=include_fin),
    }


@app.post("/hospital-accounts/login")
@app.post("/hospitals/login")
def hospital_login(
    data: HospitalLogin,
    request: Request,
    db: Session = Depends(get_db),
):
    check_login_rate_limit(request)
    identifier = data.email.strip().lower()

    hospital = (
        db.query(Hospital)
        .filter(func.lower(Hospital.email) == identifier)
        .first()
    )

    if hospital:
        if not verify_password(data.password, hospital.password or ""):
            raise HTTPException(
                status_code=401,
                detail="Invalid hospital email or password",
            )

        if getattr(hospital, "is_deleted", False) or getattr(hospital, "account_status", "ACTIVE") in ("SUSPENDED", "DEACTIVATED"):
            raise HTTPException(
                status_code=403,
                detail="This hospital account has been suspended, deleted, or deactivated. Please contact Q-Arovia administrator.",
            )

        org, primary_branch = ensure_hospital_org_and_primary_branch(db, hospital)
        branches = (
            db.query(HospitalBranch)
            .filter(HospitalBranch.hospital_id == hospital.id, HospitalBranch.is_active == True)
            .order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc())
            .all()
        )
        access_token, refresh_token, session = create_user_session(
            db=db,
            user_id=hospital.id,
            role="hospital",
            request=request,
            extra_claims={
                "account_role": "hospital_owner",
                "organization_id": org.id,
            },
        )
        db.commit()

        return {
            "success": True,
            "message": "Hospital login successful",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "account_role": "hospital_owner",
            "user_id": hospital.id,
            "organization_id": org.id,
            "branch_id": primary_branch.id if primary_branch else None,
            "branch": _branch_to_dict(primary_branch),
            "branches": [_branch_to_dict(b) for b in branches],
            "hospital": hospital_to_dict(hospital),
        }

    # Unified fallback: check Branch Manager or Hospital Staff by email or username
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
        raise HTTPException(
            status_code=401,
            detail="Invalid email/username or password",
        )

    return _perform_staff_account_login(staff, request=request, db=db)

# ============================================================
# HOSPITAL GOOGLE LOGIN
# ============================================================

@app.post("/hospitals/google-login")
def hospital_google_login(
    data: GoogleCredentialRequest,
    request: Request = None,
    db: Session = Depends(get_db),
):

    google_data = verify_google_credential(
        data.credential
    )

    hospital = (
        db.query(Hospital)
        .filter(
            func.lower(Hospital.email) ==
            google_data["email"]
        )
        .first()
    )

    if not hospital:

        raise HTTPException(
            status_code=404,
            detail=(
                "Hospital not registered with "
                "this Google email. Please register "
                "the hospital first."
            ),
        )

    if getattr(hospital, "is_deleted", False) or getattr(hospital, "account_status", "ACTIVE") in ("SUSPENDED", "DEACTIVATED"):
        raise HTTPException(
            status_code=403,
            detail="This hospital account has been suspended, deleted, or deactivated. Please contact Q-Arovia administrator.",
        )

    hospital.google_id = (
        google_data["google_id"]
    )

    db.commit()

    db.refresh(hospital)

    access_token, refresh_token, session = create_user_session(
        db=db,
        user_id=hospital.id,
        role="hospital",
        request=request,
        extra_claims={"account_role": "hospital_owner"},
    )

    return {
        "success": True,
        "message": "Google login successful",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "account_role": "hospital_owner",
        "hospital": hospital_to_dict(hospital),
    }


# ============================================================
# GET PUBLISHED HOSPITALS
#
# Patient App uses this endpoint.
#
# Hospital appears only when:
#
# approval_status = APPROVED
# AND
# is_published = TRUE
# ============================================================

@app.post("/hospitals/{hospital_id}/photo")
async def upload_hospital_photo(
    hospital_id: int,
    photo: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    """Upload a public hospital cover photo for patient browsing cards."""
    hospital = (
        db.query(Hospital)
        .filter(Hospital.id == hospital_id)
        .first()
    )
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")
    if hospital.id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot upload a photo for another hospital",
        )
    content_type = (photo.content_type or "").lower()
    if content_type not in ALLOWED_HOSPITAL_PHOTO_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Please upload a JPG, PNG, or WEBP image.",
        )

    content = await photo.read(MAX_HOSPITAL_PHOTO_SIZE + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The photo is empty.")
    if len(content) > MAX_HOSPITAL_PHOTO_SIZE:
        raise HTTPException(status_code=413, detail="Photo must be 5 MB or smaller.")

    extension = ALLOWED_HOSPITAL_PHOTO_TYPES[content_type]
    filename = f"hospital_{hospital_id}_{uuid.uuid4().hex}{extension}"
    store_object(BUCKET_HOSPITAL_MEDIA, f"photos/{filename}", content, content_type, db=db)
    destination = os.path.join(HOSPITAL_PHOTO_DIR, filename)
    try:
        with open(destination, "wb") as output_file:
            output_file.write(content)
    except Exception:
        pass

    old_url = hospital.image_url
    hospital.image_url = f"/hospital-photos/{filename}"
    hospital.photo_base64 = base64.b64encode(content).decode("utf-8")
    db.commit()
    db.refresh(hospital)

    # Remove the previous uploaded photo after the new photo is saved.
    if old_url and old_url.startswith("/hospital-photos/"):
        old_name = os.path.basename(old_url)
        if old_name != filename:
            try:
                delete_object(BUCKET_HOSPITAL_MEDIA, f"photos/{old_name}", db=db)
            except Exception:
                pass
            old_path = os.path.join(HOSPITAL_PHOTO_DIR, old_name)
            if os.path.isfile(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    pass

    invalidate_hospital_cache(hospital_id, db=db)
    invalidate_admin_hospitals_cache(db=db)

    return {
        "success": True,
        "message": "Hospital photo uploaded successfully.",
        "hospital": hospital_to_dict(hospital),
    }


@app.get("/hospital-photos/{filename}")
def get_hospital_photo(filename: str, db: Session = Depends(get_db)):
    """Serve hospital photos from durable object storage, disk cache, database base64, or SVG placeholder."""
    safe_name = os.path.basename(filename)
    file_path = os.path.join(HOSPITAL_PHOTO_DIR, safe_name)

    fetched = fetch_object(BUCKET_HOSPITAL_MEDIA, f"photos/{safe_name}", db=db)
    if fetched:
        raw_bytes, stored_ct, _ = fetched
        media_type = mimetypes.guess_type(safe_name)[0] or stored_ct or "image/jpeg"
        return Response(content=raw_bytes, media_type=media_type)

    # 1. Check local disk and backfill durably if found
    if os.path.isfile(file_path):
        media_type = mimetypes.guess_type(file_path)[0] or "image/jpeg"
        try:
            with open(file_path, "rb") as rf:
                disk_bytes = rf.read()
            if disk_bytes:
                store_object(BUCKET_HOSPITAL_MEDIA, f"photos/{safe_name}", disk_bytes, media_type, db=db)
        except Exception:
            pass
        return FileResponse(file_path, media_type=media_type)

    # 2. Check persistent database photo_base64
    hospital = db.query(Hospital).filter(Hospital.image_url.like(f"%{safe_name}")).first()
    if not hospital and safe_name.startswith("hospital_"):
        name_no_ext = os.path.splitext(safe_name)[0]
        parts = name_no_ext.split("_")
        if len(parts) >= 2 and parts[1].isdigit():
            hospital = db.query(Hospital).filter(Hospital.id == int(parts[1])).first()

    if hospital and hospital.photo_base64:
        try:
            photo_bytes = base64.b64decode(hospital.photo_base64)
            try:
                with open(file_path, "wb") as f:
                    f.write(photo_bytes)
            except Exception:
                pass
            media_type = mimetypes.guess_type(safe_name)[0] or "image/jpeg"
            return Response(content=photo_bytes, media_type=media_type)
        except Exception:
            pass

    # 3. Safe fallback placeholder SVG (never 404)
    h_name = (hospital.name if hospital else "Q-Arovia Hospital").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400" viewBox="0 0 800 400">
  <defs>
    <linearGradient id="g" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0284c7"/>
      <stop offset="100%" stop-color="#0369a1"/>
    </linearGradient>
  </defs>
  <rect width="800" height="400" fill="url(#g)"/>
  <g fill="#ffffff" opacity="0.92" transform="translate(360, 100)">
    <rect x="30" y="0" width="20" height="80" rx="4"/>
    <rect x="0" y="30" width="80" height="20" rx="4"/>
  </g>
  <text x="400" y="240" font-family="system-ui, -apple-system, sans-serif" font-size="26" font-weight="700" fill="#ffffff" text-anchor="middle">
    {h_name}
  </text>
  <text x="400" y="275" font-family="system-ui, -apple-system, sans-serif" font-size="15" fill="#e0f2fe" text-anchor="middle">
    Verified OPD &amp; Healthcare Facility
  </text>
</svg>"""
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/branch-photos/{filename}")
def get_branch_photo(filename: str, db: Session = Depends(get_db)):
    """Serve branch photographs and logos from durable storage, disk cache, or branch DB record (strict branch isolation)."""
    safe_name = os.path.basename(filename)
    fetched = fetch_object(BUCKET_HOSPITAL_MEDIA, f"branch_photos/{safe_name}", db=db)
    if fetched:
        raw_bytes, stored_ct, _ = fetched
        media_type = mimetypes.guess_type(safe_name)[0] or stored_ct or "image/jpeg"
        return Response(content=raw_bytes, media_type=media_type)

    file_path = os.path.join(HOSPITAL_PHOTO_DIR, safe_name)
    if os.path.isfile(file_path):
        media_type = mimetypes.guess_type(file_path)[0] or "image/jpeg"
        try:
            with open(file_path, "rb") as rf:
                disk_bytes = rf.read()
            if disk_bytes:
                store_object(BUCKET_HOSPITAL_MEDIA, f"branch_photos/{safe_name}", disk_bytes, media_type, db=db)
        except Exception:
            pass
        return FileResponse(file_path, media_type=media_type)

    ph = db.query(HospitalBranchPhoto).filter(HospitalBranchPhoto.image_url.like(f"%{safe_name}")).first()
    if ph and ph.photo_base64:
        try:
            raw_b = base64.b64decode(ph.photo_base64)
            media_type = getattr(ph, "content_type", None) or mimetypes.guess_type(safe_name)[0] or "image/jpeg"
            return Response(content=raw_b, media_type=media_type)
        except Exception:
            pass

    br_logo = db.query(HospitalBranch).filter(HospitalBranch.logo_url.like(f"%{safe_name}")).first()
    if br_logo and getattr(br_logo, "logo_base64", None):
        try:
            raw_b = base64.b64decode(br_logo.logo_base64)
            media_type = mimetypes.guess_type(safe_name)[0] or "image/jpeg"
            return Response(content=raw_b, media_type=media_type)
        except Exception:
            pass

    raise HTTPException(status_code=404, detail="Branch photo not found")


# ============================================================
# PUBLIC HOSPITALS & INDEPENDENT BRANCH DIRECTORY
# ============================================================
_PUBLIC_HOSPITALS_CACHE_TTL = 60.0

def get_cached_public_hospitals(db: Optional[Session] = None):
    return dist_cache_get("public_hospitals:all", db=db)

def set_cached_public_hospitals(data, db: Optional[Session] = None):
    dist_cache_set("public_hospitals:all", data, ttl_seconds=_PUBLIC_HOSPITALS_CACHE_TTL, db=db)

def invalidate_public_hospitals_cache(db: Optional[Session] = None):
    dist_cache_delete("public_hospitals:all", db=db)


@app.get("/hospitals")
def get_hospitals(
    response: Response = None,
    db: Session = Depends(get_db),
):
    cached = get_cached_public_hospitals(db=db)
    if cached is not None:
        if response:
            response.headers["Cache-Control"] = "public, max-age=60"
            response.headers["X-Cache"] = "HIT"
        return cached

    hospitals = (
        db.query(Hospital)
        .options(
            defer(Hospital.certificate_base64),
            defer(Hospital.photo_base64),
        )
        .filter(
            Hospital.approval_status == "APPROVED",
            Hospital.is_published == True,
            Hospital.is_deleted == False,
        )
        .order_by(Hospital.name.asc())
        .all()
    )

    data = [
        public_hospital_to_dict(hospital)
        for hospital in hospitals
    ]
    if hospitals:
        hosp_ids = [h.id for h in hospitals]
        hosp_by_id = {h.id: h for h in hospitals}
        br_rows = db.query(HospitalBranch).filter(
            HospitalBranch.hospital_id.in_(hosp_ids),
            HospitalBranch.is_active == True,
        ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()
        br_ids = [b.id for b in br_rows]
        photos_by_br = {}
        if br_ids:
            for ph in (
                db.query(HospitalBranchPhoto)
                .options(defer(HospitalBranchPhoto.photo_base64))
                .filter(HospitalBranchPhoto.branch_id.in_(br_ids))
                .all()
            ):
                photos_by_br.setdefault(ph.branch_id, []).append(ph)
        doc_counts_by_br = dict(
            db.query(Doctor.branch_id, func.count(Doctor.id))
            .filter(Doctor.hospital_id.in_(hosp_ids), Doctor.branch_id != None)
            .group_by(Doctor.branch_id)
            .all()
        )
        br_map = {}
        for b in br_rows:
            br_map.setdefault(b.hospital_id, []).append(b)
        for item in data:
            blist = br_map.get(item["id"], [])
            h_obj = hosp_by_id.get(item["id"])
            item["branches_count"] = len(blist) if blist else 1
            item["primary_branch_id"] = blist[0].id if blist else None
            item["branches"] = [
                _branch_to_dict(
                    b,
                    photos=photos_by_br.get(b.id, []),
                    hospital=h_obj,
                    doctors_count=doc_counts_by_br.get(b.id, 0),
                )
                for b in blist
            ]
    set_cached_public_hospitals(data, db=db)
    if response:
        response.headers["Cache-Control"] = "public, max-age=60"
        response.headers["X-Cache"] = "MISS"
    return data


@app.get("/patient/branches")
@app.get("/branches")
def get_public_branches_directory(
    hospital_id: Optional[int] = None,
    city: Optional[str] = None,
    specialty: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Returns every active branch of approved & published hospitals independently for Patient discovery."""
    hq = (
        db.query(Hospital)
        .options(defer(Hospital.certificate_base64), defer(Hospital.photo_base64))
        .filter(
            Hospital.approval_status == "APPROVED",
            Hospital.is_published == True,
            Hospital.is_deleted == False,
        )
    )
    if hospital_id is not None:
        hq = hq.filter(Hospital.id == int(hospital_id))
    hospitals = hq.order_by(Hospital.name.asc()).all()
    if not hospitals:
        return {"success": True, "branches": []}

    hosp_map = {h.id: h for h in hospitals}
    hosp_ids = list(hosp_map.keys())
    branches = (
        db.query(HospitalBranch)
        .filter(HospitalBranch.hospital_id.in_(hosp_ids), HospitalBranch.is_active == True)
        .order_by(HospitalBranch.hospital_id.asc(), HospitalBranch.is_primary.desc(), HospitalBranch.id.asc())
        .all()
    )
    br_ids = [b.id for b in branches]
    photos_by_br = {}
    if br_ids:
        for ph in (
            db.query(HospitalBranchPhoto)
            .options(defer(HospitalBranchPhoto.photo_base64))
            .filter(HospitalBranchPhoto.branch_id.in_(br_ids))
            .all()
        ):
            photos_by_br.setdefault(ph.branch_id, []).append(ph)

    docs = db.query(Doctor.id, Doctor.branch_id, Doctor.department, Doctor.specialization).filter(
        Doctor.hospital_id.in_(hosp_ids),
        Doctor.branch_id != None,
    ).all()
    doc_cnt_map = {}
    doc_depts_map = {}
    for _, bid, dept, spec in docs:
        doc_cnt_map[bid] = doc_cnt_map.get(bid, 0) + 1
        if dept:
            doc_depts_map.setdefault(bid, set()).add(dept.strip())
        if spec:
            doc_depts_map.setdefault(bid, set()).add(spec.strip())

    out = []
    city_l = (city or "").strip().lower()
    spec_l = (specialty or "").strip().lower()
    for b in branches:
        h_obj = hosp_map.get(b.hospital_id)
        bd = _branch_to_dict(b, photos=photos_by_br.get(b.id, []), hospital=h_obj, doctors_count=doc_cnt_map.get(b.id, 0))
        combined_depts = sorted(set(bd.get("departments") or []) | doc_depts_map.get(b.id, set()))
        bd["departments"] = combined_depts
        if not bd.get("specialties") and combined_depts:
            bd["specialties"] = combined_depts
        bd["hospital_name"] = h_obj.name if h_obj else b.branch_name
        bd["display_name"] = (
            b.branch_name
            if (h_obj and b.branch_name and h_obj.name.lower() in b.branch_name.lower())
            else f"{h_obj.name} — {b.branch_name}" if h_obj else b.branch_name
        )
        bd["token_fee"] = bd.get("token_fee") if bd.get("token_fee") is not None else getattr(h_obj, "token_fee", 0)
        bd["approval_status"] = getattr(h_obj, "approval_status", "APPROVED")
        bd["is_published"] = bool(getattr(h_obj, "is_published", True))
        if city_l and city_l not in (bd.get("city") or "").lower() and city_l not in (bd.get("address") or "").lower():
            continue
        if spec_l:
            hay = " ".join((bd.get("specialties") or []) + (bd.get("departments") or []) + (bd.get("facilities") or [])).lower()
            if spec_l not in hay:
                continue
        out.append(bd)

    return {"success": True, "branches": out}

# ============================================================
# GET HOSPITAL BY ID
# ============================================================

# ============================================================
# HIGH-SPEED CROSS-WORKER HOSPITAL CACHE
# ============================================================
_HOSPITAL_CACHE_TTL = 60.0

def get_cached_hospital(hosp_id: int, db: Optional[Session] = None):
    return dist_cache_get(f"hospital:{int(hosp_id)}", db=db)

def set_cached_hospital(hosp_id: int, data, db: Optional[Session] = None):
    dist_cache_set(f"hospital:{int(hosp_id)}", data, ttl_seconds=_HOSPITAL_CACHE_TTL, db=db)

def invalidate_hospital_cache(hosp_id: Optional[int] = None, db: Optional[Session] = None):
    if hosp_id is not None:
        dist_cache_delete(f"hospital:{int(hosp_id)}", db=db)
    else:
        dist_cache_invalidate_prefix("hospital:", db=db)
    invalidate_public_hospitals_cache(db=db)

@app.get("/hospitals/me")
@app.get("/api/hospitals/me")
def get_my_hospital_profile(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    hospital_id = current_user["user_id"]
    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital or getattr(hospital, "is_deleted", False):
        raise HTTPException(status_code=404, detail="Hospital account not found or has been deactivated.")
    org, primary_branch = ensure_hospital_org_and_primary_branch(db, hospital)
    db.commit()

    is_staff = current_user.get("staff_id") is not None
    acc_role = current_user.get("account_role") or _resolve_hospital_account_role(
        current_user.get("staff_id"), current_user.get("staff_role")
    )
    can_fin = (not is_staff) or (acc_role == "branch_manager" and bool(current_user.get("can_view_finance")))

    if acc_role == "hospital_owner":
        branches = (
            db.query(HospitalBranch)
            .filter(HospitalBranch.hospital_id == hospital.id, HospitalBranch.is_active == True)
            .order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc())
            .all()
        )
        assigned_branch = primary_branch
    else:
        bid = current_user.get("branch_id") or (primary_branch.id if primary_branch else None)
        assigned_branch = (
            db.query(HospitalBranch)
            .filter(HospitalBranch.id == bid, HospitalBranch.hospital_id == hospital.id, HospitalBranch.is_active == True)
            .first()
        ) if bid else primary_branch
        branches = [assigned_branch] if assigned_branch else []

    result = hospital_to_dict(hospital, include_finance=can_fin)
    result["account_role"] = acc_role
    result["user_id"] = current_user.get("actor_user_id") or hospital.id
    result["organization_id"] = current_user.get("organization_id") or org.id
    result["branch_id"] = assigned_branch.id if assigned_branch else None
    result["branch"] = _branch_to_dict(assigned_branch)
    result["branches"] = [_branch_to_dict(b) for b in branches]
    result["is_staff"] = is_staff
    result["staff_id"] = current_user.get("staff_id")
    result["staff_role"] = current_user.get("staff_role") or "owner"
    result["can_manage_staff"] = bool(current_user.get("can_manage_staff", not is_staff))
    result["can_view_branch_reports"] = bool(current_user.get("can_view_branch_reports", not is_staff))
    result["can_view_finance"] = can_fin
    return result

@app.get("/hospitals/{hospital_id}")
def get_hospital(
    hospital_id: int,
    response: Response = None,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
):
    # Check if request has hospital or admin auth for this hospital
    is_authorized = False
    include_finance = False
    if credentials and credentials.credentials:
        try:
            payload = verify_and_decode_jwt(credentials.credentials.strip())
            actor = _verify_active_actor_and_session(payload, db=db)
            role = actor.get("role")
            user_id = actor.get("user_id")
            if (role == "hospital" and user_id and int(user_id) == hospital_id) or role == "admin":
                is_authorized = True
                include_finance = (role == "admin") or (actor.get("staff_id") is None)
        except Exception:
            pass

    if is_authorized:
        hospital = (
            db.query(Hospital)
            .filter(Hospital.id == hospital_id)
            .first()
        )
        if not hospital or getattr(hospital, "is_deleted", False):
            raise HTTPException(
                status_code=404,
                detail="Hospital not found",
            )
        return hospital_to_dict(hospital, include_finance=include_finance)

    # Public patient view
    cached = get_cached_hospital(hospital_id, db=db)
    if cached is not None:
        if response:
            response.headers["Cache-Control"] = "public, max-age=60, s-maxage=120, stale-while-revalidate=300"
            response.headers["X-Cache"] = "HIT"
        return cached

    hospital = (
        db.query(Hospital)
        .options(
            defer(Hospital.certificate_base64),
            defer(Hospital.photo_base64),
        )
        .filter(
            Hospital.id == hospital_id,
            Hospital.approval_status == "APPROVED",
            Hospital.is_published == True,
            Hospital.is_deleted == False,
        )
        .first()
    )
    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    result = public_hospital_to_dict(hospital)
    branches = db.query(HospitalBranch).filter(
        HospitalBranch.hospital_id == hospital_id,
        HospitalBranch.is_active == True,
    ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()
    br_ids = [b.id for b in branches]
    photos_by_br = {}
    if br_ids:
        for ph in (
            db.query(HospitalBranchPhoto)
            .options(defer(HospitalBranchPhoto.photo_base64))
            .filter(HospitalBranchPhoto.branch_id.in_(br_ids))
            .all()
        ):
            photos_by_br.setdefault(ph.branch_id, []).append(ph)
    doc_counts = dict(
        db.query(Doctor.branch_id, func.count(Doctor.id))
        .filter(Doctor.hospital_id == hospital_id, Doctor.branch_id != None)
        .group_by(Doctor.branch_id)
        .all()
    )
    result["branches"] = [
        _branch_to_dict(b, photos=photos_by_br.get(b.id, []), hospital=hospital, doctors_count=doc_counts.get(b.id, 0))
        for b in branches
    ]
    result["branches_count"] = len(branches)
    result["primary_branch_id"] = branches[0].id if branches else None
    set_cached_hospital(hospital_id, result, db=db)
    if response:
        response.headers["Cache-Control"] = "public, max-age=60, s-maxage=120, stale-while-revalidate=300"
        response.headers["X-Cache"] = "MISS"
    return result


@app.get("/hospitals/{hospital_id}/branches")
def get_public_hospital_branches(
    hospital_id: int,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
):
    """Returns active branches for Patient selection (or internal hospital/admin view)."""
    allow_unpublished = False
    if credentials and credentials.credentials:
        try:
            payload = verify_and_decode_jwt(credentials.credentials.strip())
            actor = _verify_active_actor_and_session(payload, db=db)
            if actor.get("role") == "admin" or (actor.get("role") == "hospital" and int(actor.get("user_id") or 0) == hospital_id):
                allow_unpublished = True
        except Exception:
            pass

    q = db.query(Hospital).filter(Hospital.id == hospital_id)
    if not allow_unpublished:
        q = q.filter(
            Hospital.approval_status == "APPROVED",
            Hospital.is_published == True,
            or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
        )
    hospital = q.first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found or not published.")

    org, _ = ensure_hospital_org_and_primary_branch(db, hospital)
    db.commit()
    branches = db.query(HospitalBranch).filter(
        HospitalBranch.hospital_id == hospital_id,
        HospitalBranch.is_active == True,
    ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()

    br_ids = [b.id for b in branches]
    photos_by_br = {}
    if br_ids:
        for ph in (
            db.query(HospitalBranchPhoto)
            .options(defer(HospitalBranchPhoto.photo_base64))
            .filter(HospitalBranchPhoto.branch_id.in_(br_ids))
            .all()
        ):
            photos_by_br.setdefault(ph.branch_id, []).append(ph)
    doc_counts = dict(
        db.query(Doctor.branch_id, func.count(Doctor.id))
        .filter(Doctor.hospital_id == hospital_id, Doctor.branch_id != None)
        .group_by(Doctor.branch_id)
        .all()
    )
    out = [
        _branch_to_dict(b, photos=photos_by_br.get(b.id, []), hospital=hospital, doctors_count=doc_counts.get(b.id, 0))
        for b in branches
    ]
    return {
        "success": True,
        "hospital_id": hospital.id,
        "hospital_name": hospital.name,
        "organization_id": org.id,
        "branches": out,
    }


@app.get("/hospitals/{hospital_id}/branches/{branch_id}/photos")
def get_public_branch_photos(
    hospital_id: int,
    branch_id: int,
    db: Session = Depends(get_db),
):
    """Returns photographs strictly belonging to the requested branch_id (never leaks other branches' photos)."""
    hosp = db.query(Hospital).filter(
        Hospital.id == hospital_id,
        Hospital.approval_status == "APPROVED",
        Hospital.is_published == True,
        or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
    ).first()
    if not hosp:
        raise HTTPException(status_code=404, detail="Hospital not found or not published.")
    br = db.query(HospitalBranch).filter(
        HospitalBranch.id == branch_id,
        HospitalBranch.hospital_id == hospital_id,
        HospitalBranch.is_active == True,
    ).first()
    if not br:
        raise HTTPException(status_code=404, detail="Hospital branch not found.")
    rows = (
        db.query(HospitalBranchPhoto)
        .options(defer(HospitalBranchPhoto.photo_base64))
        .filter(HospitalBranchPhoto.branch_id == br.id)
        .order_by(HospitalBranchPhoto.is_cover.desc(), HospitalBranchPhoto.sort_order.asc(), HospitalBranchPhoto.id.asc())
        .all()
    )
    return {
        "success": True,
        "hospital_id": hosp.id,
        "branch_id": br.id,
        "branch_name": br.branch_name,
        "logo_url": getattr(br, "logo_url", None),
        "cover_image_url": getattr(br, "cover_image_url", None),
        "photos": [
            {
                "id": p.id,
                "branch_id": p.branch_id,
                "photo_type": p.photo_type,
                "image_url": p.image_url,
                "caption": p.caption,
                "is_cover": bool(p.is_cover),
            }
            for p in rows
            if (p.photo_type or "gallery") != "logo"
        ],
    }
# ============================================================
# DELETE DOCTOR
# ============================================================

@app.delete("/doctors/{doctor_id}")
def delete_doctor(
    doctor_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    doctor = (
        db.query(Doctor)
        .filter(Doctor.id == doctor_id)
        .first()
    )

    if not doctor:
        raise HTTPException(
            status_code=404,
            detail="Doctor not found",
        )
    if doctor.hospital_id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot delete another hospital's doctor",
        )
    check_branch_entity_access(db, current_user, getattr(doctor, "branch_id", None))

    db.delete(doctor)
    db.commit()
    invalidate_doctor_cache()

    return {
        "success": True,
        "message": "Doctor deleted successfully",
    }

# ============================================================
# UPDATE DOCTOR (ROOM NUMBER, STATUS, DETAILS)
# ============================================================

@app.patch("/doctors/{doctor_id}")
@app.put("/doctors/{doctor_id}")
def update_doctor(
    doctor_id: int,
    data: DoctorUpdateRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    if doctor.hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="You do not have permission to manage this doctor.")
    check_branch_entity_access(db, current_user, getattr(doctor, "branch_id", None))

    if getattr(data, "branch_id", None) is not None:
        scoped = resolve_hospital_branch_scope(db, current_user, data.branch_id)
        if scoped is not None:
            doctor.branch_id = scoped
    if data.name is not None and data.name.strip():
        doctor.name = data.name.strip()
    if data.department is not None and data.department.strip():
        doctor.department = data.department.strip()
    if data.specialization is not None:
        doctor.specialization = data.specialization.strip() or None
    if data.experience is not None:
        doctor.experience = data.experience.strip() or None
    if data.room_number is not None:
        doctor.room_number = data.room_number.strip() or None
    if data.token_fee is not None:
        doctor.token_fee = max(0, int(data.token_fee))
    if data.is_available is not None:
        doctor.is_available = bool(data.is_available)
    if data.available_days is not None:
        doctor.available_days = data.available_days.strip() or None
    if data.start_time is not None:
        doctor.start_time = data.start_time.strip() or None
    if data.end_time is not None:
        doctor.end_time = data.end_time.strip() or None

    db.commit()
    db.refresh(doctor)
    invalidate_doctor_cache()
    br = db.query(HospitalBranch).filter(HospitalBranch.id == doctor.branch_id).first() if getattr(doctor, "branch_id", None) else None
    try:
        broadcast_now(ws_manager.broadcast_doctor_availability_event(
            doctor_to_dict(doctor, branch=br), doctor.hospital_id
        ))
    except Exception as ws_err:
        logging.warning("Doctor update WS broadcast skipped: %s", ws_err)
    return {"success": True, "message": "Doctor updated successfully", "doctor": doctor_to_dict(doctor, branch=br)}


@app.post("/doctors/{doctor_id}/toggle-availability")
def toggle_doctor_availability_endpoint(
    doctor_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    if doctor.hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="You do not have permission to manage this doctor.")
    check_branch_entity_access(db, current_user, getattr(doctor, "branch_id", None))

    doctor.is_available = not bool(doctor.is_available)
    db.commit()
    db.refresh(doctor)
    invalidate_doctor_cache()
    br = db.query(HospitalBranch).filter(HospitalBranch.id == doctor.branch_id).first() if getattr(doctor, "branch_id", None) else None
    try:
        broadcast_now(ws_manager.broadcast_doctor_availability_event(
            doctor_to_dict(doctor, branch=br), doctor.hospital_id
        ))
    except Exception as ws_err:
        logging.warning("Doctor toggle availability WS broadcast skipped: %s", ws_err)
    status_label = "On Duty (Available)" if doctor.is_available else "Off Duty (Unavailable)"
    return {
        "success": True,
        "is_available": doctor.is_available,
        "message": f"Doctor status changed to {status_label}",
        "doctor": doctor_to_dict(doctor, branch=br),
    }


@app.patch("/hospitals/{hospital_id}/doctors/{doctor_id}")
@app.put("/hospitals/{hospital_id}/doctors/{doctor_id}")
def update_hospital_doctor(
    hospital_id: int,
    doctor_id: int,
    data: DoctorUpdateRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    return update_doctor(doctor_id, data, db, current_user)


@app.post("/hospitals/{hospital_id}/doctors/{doctor_id}/toggle-availability")
def toggle_hospital_doctor_availability(
    hospital_id: int,
    doctor_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    return toggle_doctor_availability_endpoint(doctor_id, db, current_user)


class DoctorWeeklyScheduleEntry(BaseModel):
    weekday: int  # 0=Mon..6=Sun
    is_working: bool = True
    start_time: Optional[str] = "09:00"
    end_time: Optional[str] = "17:00"
    break_start: Optional[str] = "13:00"
    break_end: Optional[str] = "14:00"
    consultation_minutes: int = 7


class DoctorWeeklyScheduleBulkRequest(BaseModel):
    schedules: List[DoctorWeeklyScheduleEntry]


@app.get("/hospitals/{hospital_id}/doctors/{doctor_id}/schedule")
@app.get("/doctors/{doctor_id}/schedule")
def get_doctor_weekly_schedule(
    doctor_id: int,
    hospital_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    rows = db.query(DoctorWeeklySchedule).filter(
        DoctorWeeklySchedule.doctor_id == doctor_id
    ).order_by(DoctorWeeklySchedule.weekday.asc()).all()
    return {
        "success": True,
        "doctor_id": doctor.id,
        "branch_id": getattr(doctor, "branch_id", None),
        "schedules": [
            {
                "weekday": r.weekday,
                "is_working": bool(r.is_working),
                "start_time": r.start_time,
                "end_time": r.end_time,
                "break_start": r.break_start,
                "break_end": r.break_end,
                "consultation_minutes": r.consultation_minutes,
            }
            for r in rows
        ],
    }


@app.put("/hospitals/{hospital_id}/doctors/{doctor_id}/schedule")
@app.put("/doctors/{doctor_id}/schedule")
def upsert_doctor_weekly_schedule(
    doctor_id: int,
    data: DoctorWeeklyScheduleBulkRequest,
    hospital_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    if doctor.hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="You cannot manage schedules for another hospital's doctor.")
    resolve_hospital_branch_scope(db, current_user, getattr(doctor, "branch_id", None))

    existing = {
        r.weekday: r
        for r in db.query(DoctorWeeklySchedule).filter(DoctorWeeklySchedule.doctor_id == doctor.id).all()
    }
    for entry in data.schedules:
        if entry.weekday < 0 or entry.weekday > 6:
            continue
        row = existing.get(entry.weekday)
        if not row:
            row = DoctorWeeklySchedule(
                doctor_id=doctor.id,
                organization_id=getattr(doctor, "organization_id", None),
                branch_id=getattr(doctor, "branch_id", None),
                weekday=entry.weekday,
            )
            db.add(row)
        row.is_working = bool(entry.is_working)
        row.start_time = entry.start_time
        row.end_time = entry.end_time
        row.break_start = entry.break_start
        row.break_end = entry.break_end
        row.consultation_minutes = max(2, min(60, int(entry.consultation_minutes or 7)))
    db.commit()
    return {"success": True, "message": "Doctor OPD schedule updated."}

# ============================================================
# UPDATE HOSPITAL PROFILE
# ============================================================

@app.put("/hospitals/{hospital_id}")
def update_hospital(
    hospital_id: int,
    data: HospitalUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id ==
            hospital_id
        )
        .first()
    )

    if not hospital:

        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )
    if hospital.id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot update another hospital's profile.",
        )

    if hasattr(data, "ambulance_phone") and data.ambulance_phone is not None:
        amb_str = data.ambulance_phone.strip()
        hospital.ambulance_phone = amb_str if amb_str else None

    if hasattr(data, "daily_token_limit") and data.daily_token_limit is not None:
        if data.daily_token_limit <= 0:
            raise HTTPException(
                status_code=400,
                detail="Daily token capacity limit must be greater than 0",
            )
        hospital.daily_token_limit = data.daily_token_limit

    if data.phone is not None:

        hospital.phone = (
            data.phone.strip()
        )

    if data.city is not None:

        hospital.city = (
            data.city.strip()
        )

    if data.address is not None:

        hospital.address = (
            data.address.strip()
        )

    if data.description is not None:

        hospital.description = (
            data.description.strip()
        )

    if data.opening_time is not None:
        hospital.opening_time = data.opening_time.strip()

    if data.closing_time is not None:
        hospital.closing_time = data.closing_time.strip()

    if getattr(data, "break_start_time", None) is not None:
        hospital.break_start_time = data.break_start_time.strip()

    if getattr(data, "break_end_time", None) is not None:
        hospital.break_end_time = data.break_end_time.strip()

    if data.token_fee is not None:

        if data.token_fee < 0:

            raise HTTPException(
                status_code=400,
                detail="Token fee cannot be negative",
            )

        hospital.token_fee = (
            data.token_fee
        )

    if data.name is not None and data.name.strip():
        hospital.name = data.name.strip()

    if data.registration_number is not None:
        hospital.registration_number = data.registration_number.strip()

    if data.issuing_authority is not None:
        hospital.issuing_authority = data.issuing_authority.strip()

    if data.license_id is not None:
        hospital.license_id = data.license_id.strip()

    if data.latitude is not None:
        try:
            hospital.latitude = float(data.latitude) if str(data.latitude).strip() else None
        except Exception:
            hospital.latitude = None

    if data.longitude is not None:
        try:
            hospital.longitude = float(data.longitude) if str(data.longitude).strip() else None
        except Exception:
            hospital.longitude = None

    db.commit()

    db.refresh(hospital)

    invalidate_hospital_cache(hospital_id, db=db)
    invalidate_admin_hospitals_cache(db=db)

    return {

        "success": True,

        "message":
            "Hospital profile updated successfully",

        "hospital":
            hospital_to_dict(hospital),
    }


# ============================================================
# SAVE HOSPITAL LOCATION
# ============================================================

@app.put("/hospitals/{hospital_id}/location")
def save_hospital_location(
    hospital_id: int,
    latitude: str,
    longitude: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):

    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id ==
            hospital_id
        )
        .first()
    )

    if not hospital:

        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )
    if hospital.id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot update another hospital's location.",
        )
    hospital.latitude = latitude

    hospital.longitude = longitude

    db.commit()

    db.refresh(hospital)

    return {

        "success": True,

        "message":
            "Hospital location saved",

        "latitude":
            hospital.latitude,

        "longitude":
            hospital.longitude,
    }


# ============================================================
# HOSPITAL DEPARTMENTS
# ============================================================

def _is_hospital_publicly_visible(hospital) -> bool:
    return bool(
        hospital
        and str(getattr(hospital, "approval_status", "") or "").upper() == "APPROVED"
        and bool(getattr(hospital, "is_published", False))
        and not bool(getattr(hospital, "is_deleted", False))
    )


def _caller_is_hospital_owner_or_admin(credentials: Optional[HTTPAuthorizationCredentials], hospital_id: int, db: Session) -> Optional[dict]:
    if not credentials or not credentials.credentials:
        return None
    try:
        payload = verify_and_decode_jwt(credentials.credentials.strip())
        actor = _verify_active_actor_and_session(payload, db=db)
        if actor.get("role") == "admin":
            return actor
        if actor.get("role") == "hospital" and int(actor.get("user_id") or 0) == int(hospital_id):
            return actor
    except HTTPException:
        raise
    except Exception:
        return None
    return None


@app.get(
    "/hospitals/{hospital_id}/departments"
)
def get_departments(
    hospital_id: int,
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
):
    actor = _caller_is_hospital_owner_or_admin(credentials, hospital_id, db)

    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id ==
            hospital_id
        )
        .first()
    )

    if not hospital or (not actor and not _is_hospital_publicly_visible(hospital)):

        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    dq = db.query(Doctor).filter(Doctor.hospital_id == hospital_id)
    explicit_depts = set()
    if branch_id is not None:
        dq = dq.filter(_branch_filter_clause(db, Doctor, branch_id))
        br_row = db.query(HospitalBranch).filter(
            HospitalBranch.id == int(branch_id),
            HospitalBranch.hospital_id == hospital_id,
        ).first()
        if br_row:
            explicit_depts.update(_parse_branch_json_list(getattr(br_row, "departments_json", None)))
    doctors = dq.all()

    departments = sorted(
        list(
            {
                doctor.department
                for doctor in doctors
                if doctor.department
            }
            | explicit_depts
        )
    )

    return departments


# ============================================================
# HIGH-SPEED CROSS-WORKER DOCTOR CACHE
# ============================================================
_DOCTOR_CACHE_TTL = 60.0  # Cache for 60 seconds

def get_cached_doctors(cache_key: str, db: Optional[Session] = None):
    return dist_cache_get(f"doctors:{cache_key}", db=db)

def set_cached_doctors(cache_key: str, data, db: Optional[Session] = None):
    dist_cache_set(f"doctors:{cache_key}", data, ttl_seconds=_DOCTOR_CACHE_TTL, db=db)

def invalidate_doctor_cache(db: Optional[Session] = None):
    dist_cache_invalidate_prefix("doctors:", db=db)

# ============================================================
# GET DOCTORS (CACHED & FAST)
# ============================================================

@app.get("/doctors")
def get_doctors(
    hospital_id: Optional[int] = None,
    branch_id: Optional[int] = None,
    department: Optional[str] = None,
    response: Response = None,
    db: Session = Depends(get_db),
):
    cache_key = f"all_{hospital_id}_{branch_id}_{department}"
    cached = get_cached_doctors(cache_key, db=db)
    if cached is not None:
        if response:
            response.headers["Cache-Control"] = "public, max-age=60, s-maxage=120, stale-while-revalidate=300"
            response.headers["X-Cache"] = "HIT"
        return cached

    if hospital_id is not None:
        hospital = (
            db.query(Hospital)
            .filter(
                Hospital.id == hospital_id,
                Hospital.approval_status == "APPROVED",
                Hospital.is_published == True,
                or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
            )
            .first()
        )

        if not hospital:
            raise HTTPException(
                status_code=404,
                detail="Hospital not found or not published",
            )

        query = (
            db.query(Doctor)
            .options(defer(Doctor.photo_base64))
            .filter(Doctor.hospital_id == hospital_id)
        )
    else:
        query = (
            db.query(Doctor)
            .options(defer(Doctor.photo_base64))
            .join(Hospital, Hospital.id == Doctor.hospital_id)
            .filter(
                Hospital.approval_status == "APPROVED",
                Hospital.is_published == True,
                or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
            )
        )

    if branch_id is not None:
        query = query.filter(_branch_filter_clause(db, Doctor, branch_id))

    if department:
        query = query.filter(
            Doctor.department == department
        )

    doctors = (
        query
        .order_by(
            Doctor.name.asc()
        )
        .all()
    )

    # Pre-fetch hospitals & branches for location & branch-specific details
    hosp_ids = {d.hospital_id for d in doctors if d.hospital_id}
    hospitals_by_id = {}
    if hosp_ids:
        for h in db.query(Hospital).filter(Hospital.id.in_(hosp_ids)).all():
            hospitals_by_id[h.id] = h
    br_ids = {d.branch_id for d in doctors if getattr(d, "branch_id", None)}
    branches_by_id = {}
    if br_ids:
        for b in db.query(HospitalBranch).filter(HospitalBranch.id.in_(br_ids)).all():
            branches_by_id[b.id] = b

    result = [
        doctor_to_dict(doctor, hospitals_by_id.get(doctor.hospital_id), branches_by_id.get(getattr(doctor, "branch_id", None)))
        for doctor in doctors
    ]
    set_cached_doctors(cache_key, result, db=db)

    if response:
        response.headers["Cache-Control"] = "public, max-age=60, s-maxage=120, stale-while-revalidate=300"
        response.headers["X-Cache"] = "MISS"

    return result

# ============================================================
# GET HOSPITAL DOCTORS (CACHED & FAST)
# ============================================================

@app.get(
    "/hospitals/{hospital_id}/doctors"
)
def get_hospital_doctors(
    hospital_id: int,
    branch_id: Optional[int] = None,
    department: Optional[str] = None,
    response: Response = None,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
):
    effective_branch_id = branch_id
    actor = None
    if credentials and credentials.credentials:
        try:
            payload = verify_and_decode_jwt(credentials.credentials.strip())
            actor = _verify_active_actor_and_session(payload, db=db)
            if actor.get("role") == "hospital":
                if int(actor.get("user_id") or 0) != int(hospital_id):
                    raise HTTPException(status_code=403, detail="Unauthorized to view another hospital's doctors.")
                effective_branch_id = resolve_hospital_branch_scope(db, actor, branch_id, require_branch_for_non_owner=False)
        except HTTPException:
            raise
        except Exception:
            actor = None

    is_priv = bool(actor and (actor.get("role") == "admin" or (actor.get("role") == "hospital" and int(actor.get("user_id") or 0) == int(hospital_id))))
    cache_key = f"hosp_{hospital_id}_{effective_branch_id}_{department}_{'priv' if is_priv else 'pub'}"
    cached = get_cached_doctors(cache_key, db=db)
    if cached is not None:
        if response:
            response.headers["Cache-Control"] = "public, max-age=60, s-maxage=120, stale-while-revalidate=300"
            response.headers["X-Cache"] = "HIT"
        return cached

    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id ==
            hospital_id
        )
        .first()
    )

    if not hospital or (not is_priv and not _is_hospital_publicly_visible(hospital)):
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    query = (
        db.query(Doctor)
        .options(defer(Doctor.photo_base64))
        .filter(
            Doctor.hospital_id ==
            hospital_id
        )
    )

    if effective_branch_id is not None:
        query = query.filter(_branch_filter_clause(db, Doctor, effective_branch_id))

    if department:
        query = query.filter(
            Doctor.department ==
            department
        )

    doctors = (
        query
        .order_by(
            Doctor.name.asc()
        )
        .all()
    )

    br_ids = {d.branch_id for d in doctors if getattr(d, "branch_id", None)}
    branches_by_id = {}
    if br_ids:
        for b in db.query(HospitalBranch).filter(HospitalBranch.id.in_(br_ids)).all():
            branches_by_id[b.id] = b

    result = [
        doctor_to_dict(doctor, hospital, branches_by_id.get(getattr(doctor, "branch_id", None)))
        for doctor in doctors
    ]
    set_cached_doctors(cache_key, result, db=db)

    if response:
        response.headers["Cache-Control"] = "public, max-age=60, s-maxage=120, stale-while-revalidate=300"
        response.headers["X-Cache"] = "MISS"

    return result


@app.get("/doctors/{doctor_id}")
def get_doctor_by_id(
    doctor_id: int,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
):
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(
            status_code=404,
            detail="Doctor not found",
        )
    hospital = db.query(Hospital).filter(Hospital.id == doctor.hospital_id).first()
    actor = _caller_is_hospital_owner_or_admin(credentials, doctor.hospital_id, db) if hospital else None
    if not hospital or (not actor and not _is_hospital_publicly_visible(hospital)):
        raise HTTPException(status_code=404, detail="Doctor not found or hospital unavailable")
    br = db.query(HospitalBranch).filter(HospitalBranch.id == doctor.branch_id).first() if getattr(doctor, "branch_id", None) else None
    return doctor_to_dict(doctor, hospital, br)


# ============================================================
# ADD DOCTOR
# ============================================================


@app.post("/doctors")
def add_doctor(
    data: DoctorCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):

    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id ==
            data.hospital_id
        )
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    if hospital.id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot add doctors to another hospital.",
        )

    org, primary_branch = ensure_hospital_org_and_primary_branch(db, hospital)
    name = data.name.strip()
    department = data.department.strip()

    if not name:
        raise HTTPException(status_code=400, detail="Doctor name is required")
    if not department:
        raise HTTPException(status_code=400, detail="Department is required")

    spec_clean = data.specialization.strip() if data.specialization else None
    exp_clean = data.experience.strip() if data.experience else None
    fee_val = max(0, int(data.token_fee)) if getattr(data, "token_fee", None) is not None else int(hospital.token_fee or 50)

    prof = _get_or_create_org_doctor_profile(
        db=db,
        hospital=hospital,
        org=org,
        name=name,
        department=department,
        specialization=spec_clean,
        experience=exp_clean,
        default_token_fee=fee_val,
        profile_id=getattr(data, "doctor_profile_id", None),
    )

    requested_branch_ids = getattr(data, "branch_ids", None)
    if requested_branch_ids:
        target_bids = []
        for raw_bid in requested_branch_ids:
            sb = resolve_hospital_branch_scope(db, current_user, int(raw_bid))
            if sb is not None and sb not in target_bids:
                target_bids.append(sb)
    else:
        scoped_bid = resolve_hospital_branch_scope(db, current_user, getattr(data, "branch_id", None))
        target_bids = [scoped_bid if scoped_bid is not None else primary_branch.id]

    created_or_updated = []
    for t_bid in target_bids:
        target_branch = db.query(HospitalBranch).filter(HospitalBranch.id == t_bid).first()
        existing_doc = db.query(Doctor).filter(
            Doctor.hospital_id == data.hospital_id,
            Doctor.branch_id == t_bid,
            or_(
                Doctor.doctor_profile_id == prof.id,
                and_(
                    func.lower(Doctor.name) == func.lower(prof.name),
                    func.lower(Doctor.department) == func.lower(prof.department),
                ),
            ),
        ).first()
        if existing_doc:
            existing_doc.doctor_profile_id = prof.id
            existing_doc.is_available = bool(getattr(data, "is_available", True))
            if spec_clean:
                existing_doc.specialization = spec_clean
            if exp_clean:
                existing_doc.experience = exp_clean
            if getattr(data, "room_number", None):
                existing_doc.room_number = data.room_number.strip()
            if getattr(data, "token_fee", None) is not None:
                existing_doc.token_fee = fee_val
            if prof.image_url and not existing_doc.image_url:
                existing_doc.image_url = prof.image_url
            db.flush()
            created_or_updated.append(doctor_to_dict(existing_doc, hospital, target_branch))
        else:
            doc = Doctor(
                hospital_id=data.hospital_id,
                organization_id=org.id,
                branch_id=t_bid,
                doctor_profile_id=prof.id,
                name=prof.name,
                department=prof.department,
                specialization=spec_clean or prof.specialization,
                experience=exp_clean or prof.experience,
                image_url=prof.image_url,
                room_number=data.room_number.strip() if getattr(data, "room_number", None) else None,
                token_fee=fee_val,
                is_available=bool(getattr(data, "is_available", True)),
            )
            db.add(doc)
            db.flush()
            created_or_updated.append(doctor_to_dict(doc, hospital, target_branch))

    db.commit()
    invalidate_doctor_cache(db=db)
    invalidate_hospital_cache(hospital.id, db=db)

    return {
        "success": True,
        "message": "Doctor added successfully",
        "doctor_profile_id": prof.id,
        "doctor": created_or_updated[0],
        "doctors": created_or_updated,
    }


# ============================================================
# ORGANIZATION DOCTOR PROFILES & MULTI-BRANCH ASSIGNMENTS
# ============================================================

def _serialize_org_doctor_profiles(db: Session, hospital: Hospital, scoped_branch_id: Optional[int] = None) -> list:
    profiles = (
        db.query(OrganizationDoctorProfile)
        .options(defer(OrganizationDoctorProfile.photo_base64))
        .filter(
            OrganizationDoctorProfile.hospital_id == hospital.id,
            OrganizationDoctorProfile.is_active == True,
        )
        .order_by(OrganizationDoctorProfile.name.asc(), OrganizationDoctorProfile.id.asc())
        .all()
    )
    if not profiles:
        return []
    prof_ids = [p.id for p in profiles]
    aq = db.query(Doctor).options(defer(Doctor.photo_base64)).filter(
        Doctor.hospital_id == hospital.id,
        Doctor.doctor_profile_id.in_(prof_ids),
    )
    if scoped_branch_id is not None:
        aq = aq.filter(Doctor.branch_id == scoped_branch_id)
    assignments = aq.all()
    br_ids = {a.branch_id for a in assignments if a.branch_id}
    br_map = {
        b.id: b
        for b in db.query(HospitalBranch).filter(HospitalBranch.id.in_(br_ids)).all()
    } if br_ids else {}

    assign_by_prof = {}
    for a in assignments:
        assign_by_prof.setdefault(a.doctor_profile_id, []).append(a)

    out = []
    for p in profiles:
        plist = assign_by_prof.get(p.id, [])
        if scoped_branch_id is not None and not plist:
            continue
        out.append({
            "id": p.id,
            "organization_id": p.organization_id,
            "hospital_id": p.hospital_id,
            "name": p.name,
            "department": p.department,
            "specialization": p.specialization,
            "experience": p.experience,
            "qualification": p.qualification,
            "bio": p.bio,
            "image_url": p.image_url,
            "default_token_fee": p.default_token_fee,
            "assigned_branch_ids": [a.branch_id for a in plist if a.branch_id],
            "assignments": [
                {
                    "doctor_id": a.id,
                    "branch_id": a.branch_id,
                    "branch_name": br_map[a.branch_id].branch_name if a.branch_id in br_map else None,
                    "branch_city": br_map[a.branch_id].city if a.branch_id in br_map else None,
                    "room_number": a.room_number,
                    "token_fee": a.token_fee,
                    "daily_token_limit": a.daily_token_limit,
                    "available_days": a.available_days,
                    "start_time": a.start_time,
                    "end_time": a.end_time,
                    "is_available": bool(a.is_available),
                }
                for a in plist
            ],
        })
    return out


@app.get("/hospital/doctor-profiles")
def list_organization_doctor_profiles(
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    hid = int(current_user["user_id"])
    hosp = db.query(Hospital).filter(Hospital.id == hid).first()
    if not hosp:
        raise HTTPException(status_code=404, detail="Hospital not found.")
    org, _ = ensure_hospital_org_and_primary_branch(db, hosp)
    scoped_bid = resolve_hospital_branch_scope(db, current_user, branch_id, require_branch_for_non_owner=False)
    return {
        "success": True,
        "organization_id": org.id,
        "branch_id": scoped_bid,
        "profiles": _serialize_org_doctor_profiles(db, hosp, scoped_branch_id=scoped_bid),
    }


@app.post("/hospital/doctor-profiles")
def create_organization_doctor_profile(
    data: OrganizationDoctorProfileCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    hid = int(current_user["user_id"])
    hosp = db.query(Hospital).filter(Hospital.id == hid).first()
    if not hosp:
        raise HTTPException(status_code=404, detail="Hospital not found.")
    org, primary_branch = ensure_hospital_org_and_primary_branch(db, hosp)
    name = (data.name or "").strip()
    dept = (data.department or "").strip()
    if not name or not dept:
        raise HTTPException(status_code=400, detail="Doctor name and department are required.")

    prof = _get_or_create_org_doctor_profile(
        db=db,
        hospital=hosp,
        org=org,
        name=name,
        department=dept,
        specialization=data.specialization.strip() if data.specialization else None,
        experience=data.experience.strip() if data.experience else None,
        default_token_fee=data.default_token_fee,
    )
    if data.qualification is not None:
        prof.qualification = data.qualification.strip() or None
    if data.bio is not None:
        prof.bio = data.bio.strip() or None

    entries = list(data.branch_assignments or [])
    if not entries and data.branch_ids:
        for raw_bid in data.branch_ids:
            entries.append(
                DoctorBranchAssignmentEntry(
                    branch_id=int(raw_bid),
                    room_number=data.room_number,
                    token_fee=data.default_token_fee,
                    available_days=data.available_days,
                    start_time=data.start_time,
                    end_time=data.end_time,
                    is_available=data.is_available,
                )
            )
    if not entries:
        own_bid = resolve_hospital_branch_scope(db, current_user, None)
        entries.append(
            DoctorBranchAssignmentEntry(
                branch_id=own_bid if own_bid is not None else primary_branch.id,
                room_number=data.room_number,
                token_fee=data.default_token_fee,
                available_days=data.available_days,
                start_time=data.start_time,
                end_time=data.end_time,
                is_available=data.is_available,
            )
        )

    for entry in entries:
        sb = resolve_hospital_branch_scope(db, current_user, int(entry.branch_id))
        doc = db.query(Doctor).filter(
            Doctor.hospital_id == hid,
            Doctor.branch_id == sb,
            or_(
                Doctor.doctor_profile_id == prof.id,
                and_(func.lower(Doctor.name) == func.lower(prof.name), func.lower(Doctor.department) == func.lower(prof.department)),
            ),
        ).first()
        if not doc:
            doc = Doctor(
                hospital_id=hid,
                organization_id=org.id,
                branch_id=sb,
                doctor_profile_id=prof.id,
                name=prof.name,
                department=prof.department,
                specialization=prof.specialization,
                experience=prof.experience,
                image_url=prof.image_url,
            )
            db.add(doc)
        doc.doctor_profile_id = prof.id
        doc.room_number = entry.room_number.strip() if entry.room_number else doc.room_number
        doc.token_fee = max(0, int(entry.token_fee)) if entry.token_fee is not None else (prof.default_token_fee if prof.default_token_fee is not None else int(hosp.token_fee or 50))
        doc.daily_token_limit = max(1, int(entry.daily_token_limit or 50))
        doc.available_days = entry.available_days.strip() if entry.available_days else doc.available_days
        doc.start_time = entry.start_time.strip() if entry.start_time else doc.start_time
        doc.end_time = entry.end_time.strip() if entry.end_time else doc.end_time
        doc.is_available = bool(entry.is_available)

    db.commit()
    invalidate_doctor_cache(db=db)
    invalidate_hospital_cache(hid, db=db)
    profiles = _serialize_org_doctor_profiles(db, hosp)
    created_prof = next((x for x in profiles if x["id"] == prof.id), None)
    return {"success": True, "profile": created_prof}


@app.post("/hospital/doctor-profiles/{profile_id}/assign-branches")
def assign_org_doctor_to_branches(
    profile_id: int,
    data: AssignDoctorBranchesRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    hid = int(current_user["user_id"])
    hosp = db.query(Hospital).filter(Hospital.id == hid).first()
    if not hosp:
        raise HTTPException(status_code=404, detail="Hospital not found.")
    prof = db.query(OrganizationDoctorProfile).filter(
        OrganizationDoctorProfile.id == profile_id,
        OrganizationDoctorProfile.hospital_id == hid,
    ).first()
    if not prof:
        raise HTTPException(status_code=404, detail="Organization doctor profile not found.")

    org, _ = ensure_hospital_org_and_primary_branch(db, hosp)
    entries: List[DoctorBranchAssignmentEntry] = list(data.branch_assignments or [])
    if not entries and data.branch_ids:
        entries = [
            DoctorBranchAssignmentEntry(
                branch_id=int(bid),
                room_number=data.room_number,
                token_fee=int(round(float(data.token_fee))) if data.token_fee is not None else None,
                daily_token_limit=data.daily_token_limit,
                available_days=data.available_days,
                start_time=data.start_time,
                end_time=data.end_time,
                is_available=data.is_available,
            )
            for bid in data.branch_ids
        ]
    if not entries:
        raise HTTPException(status_code=400, detail="Select at least one branch assignment.")

    touched_docs = []
    for entry in entries:
        sb = resolve_hospital_branch_scope(db, current_user, int(entry.branch_id))
        doc = db.query(Doctor).filter(
            Doctor.hospital_id == hid,
            Doctor.branch_id == sb,
            Doctor.doctor_profile_id == prof.id,
        ).first()
        if not doc:
            doc = Doctor(
                hospital_id=hid,
                organization_id=org.id,
                branch_id=sb,
                doctor_profile_id=prof.id,
                name=prof.name,
                department=prof.department,
                specialization=prof.specialization,
                experience=prof.experience,
                image_url=prof.image_url,
            )
            db.add(doc)
        if entry.room_number is not None:
            doc.room_number = entry.room_number.strip() or None
        if entry.token_fee is not None:
            doc.token_fee = max(0, int(entry.token_fee))
        elif doc.token_fee is None:
            doc.token_fee = prof.default_token_fee if prof.default_token_fee is not None else int(hosp.token_fee or 50)
        if entry.daily_token_limit is not None:
            doc.daily_token_limit = max(1, int(entry.daily_token_limit))
        if entry.available_days is not None:
            doc.available_days = entry.available_days.strip() or None
        if entry.start_time is not None:
            doc.start_time = entry.start_time.strip() or None
        if entry.end_time is not None:
            doc.end_time = entry.end_time.strip() or None
        doc.is_available = bool(entry.is_available)
        touched_docs.append(doc)

    db.commit()
    for d in touched_docs:
        db.refresh(d)
    invalidate_doctor_cache(db=db)
    invalidate_hospital_cache(hid, db=db)
    profiles = _serialize_org_doctor_profiles(db, hosp)
    updated_prof = next((x for x in profiles if x["id"] == prof.id), None)
    touched_bids = {int(d.branch_id) for d in touched_docs if d.branch_id is not None}
    assigned_out = [
        a for a in (updated_prof.get("assignments", []) if updated_prof else [])
        if int(a.get("branch_id") or 0) in touched_bids
    ]
    return {"success": True, "profile": updated_prof, "assignments": assigned_out}


@app.put("/hospital/doctor-profiles/{profile_id}")
def update_org_doctor_profile(
    profile_id: int,
    data: OrganizationDoctorProfileUpdate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    hid = int(current_user["user_id"])
    prof = db.query(OrganizationDoctorProfile).filter(
        OrganizationDoctorProfile.id == profile_id,
        OrganizationDoctorProfile.hospital_id == hid,
    ).first()
    if not prof:
        raise HTTPException(status_code=404, detail="Doctor profile not found.")
    if data.name is not None and data.name.strip():
        prof.name = data.name.strip()
    if data.department is not None and data.department.strip():
        prof.department = data.department.strip()
    if data.specialization is not None:
        prof.specialization = data.specialization.strip() or None
    if data.experience is not None:
        prof.experience = data.experience.strip() or None
    if data.qualification is not None:
        prof.qualification = data.qualification.strip() or None
    if data.bio is not None:
        prof.bio = data.bio.strip() or None
    if data.default_token_fee is not None:
        prof.default_token_fee = max(0, int(data.default_token_fee))
    if data.is_active is not None:
        prof.is_active = bool(data.is_active)

    # Sync shared doctor identity fields across all assigned branches without touching branch timings/fees
    linked_docs = db.query(Doctor).filter(Doctor.doctor_profile_id == prof.id, Doctor.hospital_id == hid).all()
    for d in linked_docs:
        d.name = prof.name
        d.department = prof.department
        d.specialization = prof.specialization
        d.experience = prof.experience
    db.commit()
    invalidate_doctor_cache(db=db)
    hosp = db.query(Hospital).filter(Hospital.id == hid).first()
    profiles = _serialize_org_doctor_profiles(db, hosp)
    return {"success": True, "profile": next((x for x in profiles if x["id"] == prof.id), None)}


@app.delete("/hospital/doctor-profiles/{profile_id}/branches/{branch_id}")
def unassign_org_doctor_from_branch(
    profile_id: int,
    branch_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    hid = int(current_user["user_id"])
    sb = resolve_hospital_branch_scope(db, current_user, branch_id)
    doc = db.query(Doctor).filter(
        Doctor.doctor_profile_id == profile_id,
        Doctor.hospital_id == hid,
        Doctor.branch_id == sb,
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Doctor assignment not found on this branch.")
    db.delete(doc)
    db.commit()
    invalidate_doctor_cache(db=db)
    invalidate_hospital_cache(hid, db=db)
    return {"success": True, "message": "Doctor unassigned from branch cleanly."}


@app.post("/hospital/doctor-profiles/{profile_id}/photo")
async def upload_org_doctor_profile_photo(
    profile_id: int,
    photo: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    """Upload portrait once for an organization doctor profile and sync across assigned branches."""
    hid = int(current_user["user_id"])
    prof = db.query(OrganizationDoctorProfile).filter(
        OrganizationDoctorProfile.id == profile_id,
        OrganizationDoctorProfile.hospital_id == hid,
    ).first()
    if not prof:
        raise HTTPException(status_code=404, detail="Organization doctor profile not found.")
    if get_hospital_account_role(current_user) != "hospital_owner":
        own_bid = resolve_hospital_branch_scope(db, current_user, None)
        assigned_here = db.query(Doctor.id).filter(
            Doctor.doctor_profile_id == prof.id,
            Doctor.hospital_id == hid,
            Doctor.branch_id == own_bid,
        ).first()
        if not assigned_here:
            raise HTTPException(status_code=403, detail="Unauthorized: doctor is not assigned to your branch.")

    content_type = (photo.content_type or "").lower()
    if content_type not in ALLOWED_DOCTOR_PHOTO_TYPES:
        raise HTTPException(status_code=400, detail="Please upload a JPG, PNG, or WEBP image.")
    content = await photo.read(MAX_DOCTOR_PHOTO_SIZE + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The photo is empty.")
    if len(content) > MAX_DOCTOR_PHOTO_SIZE:
        raise HTTPException(status_code=413, detail="Photo must be 5 MB or smaller.")

    extension = ALLOWED_DOCTOR_PHOTO_TYPES[content_type]
    filename = f"docprofile_{profile_id}_{uuid.uuid4().hex}{extension}"
    store_object(BUCKET_DOCTOR_PHOTOS, filename, content, content_type or "image/jpeg", db=db)
    try:
        with open(os.path.join(DOCTOR_PHOTO_DIR, filename), "wb") as out_f:
            out_f.write(content)
    except Exception:
        pass

    served_url = f"/doctor-photos/{filename}"
    prof.image_url = served_url
    db.query(Doctor).filter(
        Doctor.doctor_profile_id == prof.id,
        Doctor.hospital_id == hid,
    ).update({"image_url": served_url}, synchronize_session=False)
    db.commit()
    invalidate_doctor_cache(db=db)
    return {"success": True, "image_url": served_url, "profile_id": prof.id}


@app.delete("/hospital/doctor-profiles/{profile_id}")
def delete_org_doctor_profile(
    profile_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    """Owner-only deletion of an organization doctor profile and all its branch assignments."""
    hid = int(current_user["user_id"])
    prof = db.query(OrganizationDoctorProfile).filter(
        OrganizationDoctorProfile.id == profile_id,
        OrganizationDoctorProfile.hospital_id == hid,
    ).first()
    if not prof:
        raise HTTPException(status_code=404, detail="Organization doctor profile not found.")
    db.query(Doctor).filter(
        Doctor.doctor_profile_id == prof.id,
        Doctor.hospital_id == hid,
    ).delete(synchronize_session=False)
    db.delete(prof)
    db.commit()
    invalidate_doctor_cache(db=db)
    invalidate_hospital_cache(hid, db=db)
    return {"success": True, "message": "Doctor profile and branch assignments removed."}

# ============================================================
# HOSPITAL PAYMENT ACCOUNT
# ============================================================

@app.put("/hospitals/{hospital_id}/payment-account")
def save_payment_account(
    hospital_id: int,
    data: PaymentAccountRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    hospital = (
        db.query(Hospital)
        .filter(Hospital.id == hospital_id)
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    if hospital.id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot update another hospital's payment details",
        )

    # Require at least one payment method
    if not data.account_number and not data.upi:
        raise HTTPException(
            status_code=400,
            detail="Please provide bank account details or UPI details.",
        )

    # ------------------------------------------------------------
    # SAVE PAYMENT DETAILS IN Q-AROVIA
    # ------------------------------------------------------------

    hospital.payment_account_name = data.account_name
    hospital.payment_account_number = data.account_number
    hospital.payment_ifsc = data.ifsc
    hospital.payment_upi = data.upi

    # ------------------------------------------------------------
    # CREATE CASHFREE VENDOR (Easy Split)
    # ------------------------------------------------------------

    if not hospital.cashfree_vendor_id:
        vendor_id = f"qarovia_hospital_{hospital.id}"
        try:
            cashfree_response = create_cashfree_vendor(
                vendor_id=vendor_id,
                name=hospital.name,
                email=hospital.email,
                phone=hospital.phone,
                bank_account_number=data.account_number,
                bank_ifsc=data.ifsc,
                bank_account_holder=data.account_name,
                upi_id=data.upi,
            )
            hospital.cashfree_vendor_id = (
                cashfree_response.get("vendor_id")
                or vendor_id
            )
            hospital.payment_account_status = cashfree_response.get("status") or "ACTIVE"
        except Exception as cf_err:
            logging.warning("Cashfree vendor creation deferred: %s", cf_err)
            hospital.cashfree_vendor_id = None
            hospital.payment_account_status = "SAVED_LOCAL"

    else:
        # Vendor already exists in Cashfree
        hospital.payment_account_status = "ACTIVE"

    db.commit()
    db.refresh(hospital)

    return {
        "success": True,
        "message": "Payment account submitted to Cashfree successfully.",
        "payment_account_status": hospital.payment_account_status,
        "cashfree_vendor_id": hospital.cashfree_vendor_id,
    }
# ============================================================
# FIND PUBLISHED HOSPITAL
# ============================================================

def find_published_hospital(
    db,
    hospital_name,
):

    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.name ==
            hospital_name,

            Hospital.approval_status ==
            "APPROVED",

            Hospital.is_published ==
            True,

            Hospital.is_deleted ==
            False,
        )
        .first()
    )

    if not hospital:

        raise HTTPException(
            status_code=404,
            detail=(
                "Hospital not found "
                "or not published"
            ),
        )

    return hospital


# ============================================================
# CREATE RAZORPAY ORDER
# ============================================================

@app.post("/api/create-order")
@app.post("/payments/create-order")
def create_cashfree_order(
    data: CreateOrderRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("patient")),
):
    patient = (
        db.query(Patient)
        .filter(Patient.id == current_user["user_id"])
        .first()
    )

    if not patient:
        raise HTTPException(
            status_code=401,
            detail="Patient account not found.",
        )

    if not CASHFREE_CLIENT_ID or not CASHFREE_CLIENT_SECRET:
        raise HTTPException(
            status_code=500,
            detail="Cashfree payment gateway credentials are not configured on server.",
        )

    hospital_name = data.hospital.strip()
    department_name = data.department.strip()
    doctor_name = data.doctor.strip()

    if not hospital_name and not getattr(data, "hospital_id", None):
        raise HTTPException(status_code=400, detail="Hospital is required")

    if not department_name and not getattr(data, "doctor_id", None):
        raise HTTPException(status_code=400, detail="Department is required")

    if not doctor_name and not getattr(data, "doctor_id", None):
        raise HTTPException(status_code=400, detail="Doctor is required")

    hospital, doctor, target_branch = _resolve_hospital_doctor_and_branch(
        db=db,
        hospital_name=hospital_name,
        hospital_id=getattr(data, "hospital_id", None),
        branch_id=getattr(data, "branch_id", None),
        doctor_id=getattr(data, "doctor_id", None),
        department=department_name,
        doctor_name=doctor_name,
        require_available=True,
    )

    target_appt_date = data.appointment_date or (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    if isinstance(target_appt_date, str):
        try:
            target_appt_date = datetime.strptime(target_appt_date, "%Y-%m-%d").date()
        except Exception:
            pass

    # Doctor appointment booking window: 0 to 3 days (Today / Present time up to 3 days in advance)
    ist_today = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    max_advance_date = ist_today + timedelta(days=3)

    if target_appt_date < ist_today:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot book an appointment for a past date ({target_appt_date}). Please select today (present) or up to 3 days in advance."
        )
    if target_appt_date > max_advance_date:
        raise HTTPException(
            status_code=400,
            detail=f"Doctor appointments can only be booked from today up to 3 days in advance (until {max_advance_date.strftime('%d %b %Y')})."
        )

    # Block booking if hospital (or specifically this branch) has scheduled a closure on this appointment date
    closure = db.query(HospitalClosure).filter(
        HospitalClosure.hospital_id == hospital.id,
        HospitalClosure.closure_date == target_appt_date,
        or_(
            HospitalClosure.branch_id == target_branch.id if target_branch else False,
            HospitalClosure.branch_id.is_(None),
        ),
    ).first()
    if closure:
        raise HTTPException(
            status_code=400,
            detail=f"{hospital.name} is closed on {target_appt_date} ({closure.reason or 'Scheduled Closure'}). Online token booking is unavailable for this date."
        )

    # Block booking if doctor is on leave on this appointment date
    doc_leave = db.query(DoctorScheduleException).filter(
        DoctorScheduleException.doctor_id == doctor.id,
        DoctorScheduleException.exception_date == target_appt_date,
        DoctorScheduleException.is_closed == True
    ).first()
    if doc_leave:
        raise HTTPException(
            status_code=400,
            detail=f"Dr. {doctor.name} is on leave on {target_appt_date} ({doc_leave.reason or 'Unavailable'}). Please select another date or doctor."
        )

    # Check Daily Token Capacity Limit
    hosp_limit = getattr(hospital, "daily_token_limit", None) or 100
    daily_cap = getattr(doctor, "daily_token_limit", None) or hosp_limit

    existing_active_tokens = (
        db.query(func.count(Token.id))
        .filter(
            Token.hospital_id == hospital.id,
            Token.doctor_id == doctor.id,
            Token.appointment_date == target_appt_date,
            Token.status != "cancelled",
        )
        .scalar() or 0
    )

    if existing_active_tokens >= daily_cap:
        raise HTTPException(
            status_code=400,
            detail=f"Daily patient booking capacity of {daily_cap} reached for Dr. {doctor.name} on {target_appt_date}. Please choose another date or doctor.",
        )

    doctor_token_fee = resolve_doctor_effective_fee(doctor, hospital, target_branch)
    platform_fee = get_current_platform_fee(db)

    # Genuine Membership Benefit Enforcement: waive platform fee if patient holds active Plus pass
    active_mem = (
        db.query(PatientMembership, MembershipPlan)
        .join(MembershipPlan, MembershipPlan.id == PatientMembership.plan_id)
        .filter(
            PatientMembership.patient_id == patient.id,
            PatientMembership.status == "ACTIVE",
            or_(PatientMembership.expires_at == None, PatientMembership.expires_at > datetime.utcnow()),
            MembershipPlan.free_platform_fee == True,
        )
        .first()
    )
    if active_mem:
        platform_fee = 0

    base_total_amount = doctor_token_fee + platform_fee

    order_id = f"qarovia_{hospital.id}_{secrets.token_hex(8)}"

    reserved_red = None
    offer_fin = None
    total_amount_dec = Decimal(str(base_total_amount)).quantize(TWOPLACES)
    coupon_input = (getattr(data, "coupon_code", None) or "").strip().upper()
    if coupon_input and base_total_amount > 0:
        comm_pct = Decimal(str(get_current_commission_percentage(db)))
        try:
            reserved_red, offer_fin = reserve_offer_redemption(
                db=db,
                coupon_code=coupon_input,
                patient_id=patient.id,
                hospital_id=hospital.id,
                doctor_id=doctor.id,
                original_consultation=Decimal(str(doctor_token_fee)),
                platform_fee=Decimal(str(platform_fee)),
                commission_percentage=comm_pct,
                cashfree_order_id=order_id,
                idempotency_key=getattr(data, "idempotency_key", None),
                branch_id=target_branch.id if target_branch else None,
            )
            db.commit()
            total_amount_dec = offer_fin["final_payable_amount"]
            if reserved_red.cashfree_order_id:
                order_id = reserved_red.cashfree_order_id
        except ValueError as err:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(err))

    # Zero-rupee checkout bypass when a 100%-discount offer or ₹0 fee + Plus membership yields ₹0.00
    if total_amount_dec <= Decimal("0.00"):
        existing_zero = db.query(Token).filter(Token.cashfree_order_id == order_id).first()
        if existing_zero:
            return {
                "success": True,
                "zero_payment": True,
                "order_id": order_id,
                "amount": 0,
                "currency": "INR",
                "total_amount": 0.0,
                "token": token_to_dict(existing_zero),
            }
        next_tok_num = allocate_token_number(
            db=db,
            hospital_id=hospital.id,
            department=doctor.department,
            doctor=doctor.name,
            appointment_date=target_appt_date,
            doctor_id=doctor.id,
            branch_id=target_branch.id if target_branch else None,
        )
        zero_tok = Token(
            patient_id=patient.id,
            patient_name=(getattr(data, "patient_name", None) or patient.full_name or "Patient").strip(),
            patient_email=(getattr(data, "patient_email", None) or patient.email),
            patient_phone=(getattr(data, "patient_phone", None) or getattr(patient, "phone", None)),
            booking_for=(getattr(data, "booking_for", None) or "self").strip().lower(),
            patient_age=getattr(data, "patient_age", None),
            patient_gender=(getattr(data, "patient_gender", None) or "").strip() or None,
            hospital=hospital.name,
            hospital_id=hospital.id,
            organization_id=getattr(hospital, "organization_id", None) or (getattr(target_branch, "organization_id", None) if target_branch else None),
            branch_id=target_branch.id if target_branch else None,
            branch_name=target_branch.branch_name if target_branch else None,
            doctor_id=doctor.id,
            department=doctor.department,
            doctor=doctor.name,
            room_number=doctor.room_number,
            token_number=next_tok_num,
            appointment_date=target_appt_date,
            platform=PLATFORM_NAME,
            booking_type="ONLINE",
            token_fee=0,
            platform_fee=int(platform_fee),
            total_amount=0,
            hospital_token_fee=Decimal("0.00"),
            final_amount=Decimal("0.00"),
            payment_status="paid",
            cashfree_order_id=order_id,
            cashfree_payment_id=f"zero_{order_id}",
            status="waiting",
        )
        db.add(zero_tok)
        db.flush()
        if reserved_red:
            confirm_offer_redemption(db, order_id, zero_tok)
        db.commit()
        db.refresh(zero_tok)
        return {
            "success": True,
            "zero_payment": True,
            "order_id": order_id,
            "amount": 0,
            "currency": "INR",
            "token_fee": 0,
            "platform_fee": platform_fee,
            "total_amount": 0.0,
            "original_consultation_fee": float(doctor_token_fee),
            "coupon_code": reserved_red.coupon_code if reserved_red else None,
            "hospital_discount": float(reserved_red.hospital_discount or 0) if reserved_red else 0.0,
            "platform_discount": float(reserved_red.platform_discount or 0) if reserved_red else 0.0,
            "bank_discount": float(reserved_red.bank_discount or 0) if reserved_red else 0.0,
            "total_discount": float(reserved_red.total_discount or 0) if reserved_red else 0.0,
            "redemption_id": reserved_red.id if reserved_red else None,
            "token": token_to_dict(zero_tok),
        }

    total_amount = float(total_amount_dec)

    # Format customer phone (needs 10 valid digits for Cashfree production)
    raw_phone = "".join([c for c in str(getattr(patient, "phone", "") or "9999999999") if c.isdigit()])
    clean_cust_phone = raw_phone[-10:] if len(raw_phone) >= 10 else "9999999999"

    order_tags_dict = {
        "hospital_id": str(hospital.id),
        "branch_id": str(target_branch.id) if target_branch else "",
        "organization_id": str(getattr(hospital, "organization_id", "") or ""),
        "doctor_id": str(doctor.id),
        "appointment_date": str(target_appt_date),
        "token_fee": str(doctor_token_fee),
        "platform_fee": str(platform_fee),
        "total_amount": str(total_amount_dec),
    }
    if reserved_red and offer_fin:
        order_tags_dict.update({
            "offer_id": str(reserved_red.offer_id),
            "redemption_id": str(reserved_red.id),
            "coupon_code": reserved_red.coupon_code,
            "original_consultation_fee": str(offer_fin["original_consultation_amount"]),
            "hospital_discount": str(offer_fin["hospital_discount"]),
            "platform_discount": str(offer_fin["platform_discount"]),
            "bank_discount": str(offer_fin["bank_discount"]),
            "total_discount": str(offer_fin["total_discount"]),
            "payable_consultation_amount": str(offer_fin["payable_consultation_amount"]),
        })

    payload = {
        "order_id": order_id,
        "order_amount": total_amount,
        "order_currency": "INR",
        "customer_details": {
            "customer_id": str(patient.id),
            "customer_name": (patient.full_name or "Q-Arovia Patient")[:50],
            "customer_email": patient.email or "patient@q-arovia.in",
            "customer_phone": clean_cust_phone,
        },
        "order_meta": {
            "return_url": (
                "https://carepath-patient-mx5v.vercel.app/"
                "token.html?cashfree_order_id={order_id}"
            )
        },
        "order_note": f"Q-Arovia Token - {hospital.name[:35]} (Dr. {doctor.name[:25]})",
        "order_tags": order_tags_dict,
    }

    # ------------------------------------------------------------
    # AUTOMATIC PAYMENT SPLIT (Cashfree Easy Split)
    # - Hospital Share respects net payable & commission basis; never exceeds order_amount - platform_fee
    # ------------------------------------------------------------
    if hospital.cashfree_vendor_id and doctor_token_fee > 0:
        max_split_available = max(Decimal("0.00"), total_amount_dec - Decimal(str(platform_fee)))
        if reserved_red and offer_fin:
            split_amt = min(offer_fin["payable_consultation_amount"], max_split_available)
        else:
            split_amt = Decimal(str(doctor_token_fee))
        if split_amt > Decimal("0.00"):
            payload["order_splits"] = [
                {
                    "vendor_id": hospital.cashfree_vendor_id,
                    "amount": float(split_amt),
                }
            ]

    headers = {
        "Content-Type": "application/json",
        "x-client-id": CASHFREE_CLIENT_ID,
        "x-client-secret": CASHFREE_CLIENT_SECRET,
        "x-api-version": CASHFREE_API_VERSION,
        "x-idempotency-key": str(uuid.uuid4()),
    }

    def _release_reserved_on_gateway_failure(reason_msg: str):
        if reserved_red:
            try:
                release_offer_redemption(db, redemption_id=reserved_red.id, reason=reason_msg)
                db.commit()
            except Exception:
                db.rollback()

    try:
        response = requests.post(
            f"{CASHFREE_BASE_URL}/orders",
            json=payload,
            headers=headers,
            timeout=20,
        )

        # Resilient fallback: If Cashfree rejects the order specifically because of vendor/split configuration,
        # fallback to direct collection so the patient's urgent appointment booking is never blocked.
        if response.status_code in (400, 422) and "order_splits" in payload:
            err_text = response.text.lower()
            if any(term in err_text for term in ("split", "vendor", "beneficiary", "transfer")):
                logging.warning("Cashfree split payment unavailable (%s). Retrying order directly...", response.text)
                payload.pop("order_splits", None)
                response = requests.post(
                    f"{CASHFREE_BASE_URL}/orders",
                    json=payload,
                    headers=headers,
                    timeout=20,
                )

        if response.status_code not in (200, 201):
            logging.error("Cashfree order error: %s %s", response.status_code, response.text)
            _release_reserved_on_gateway_failure(f"Cashfree error {response.status_code}")
            err_msg = "Cashfree could not create the payment order."
            try:
                err_data = response.json()
                if "message" in err_data:
                    err_msg = err_data["message"]
            except Exception:
                pass
            raise HTTPException(
                status_code=502,
                detail=f"Cashfree Payment Gateway: {err_msg}",
            )

        order = response.json()

        return {
            "success": True,
            "order_id": order.get("order_id", order_id),
            "payment_session_id": order.get("payment_session_id"),
            "amount": int(round(total_amount * 100)),
            "currency": "INR",
            "token_fee": float(offer_fin["payable_consultation_amount"]) if offer_fin else doctor_token_fee,
            "original_consultation_fee": float(doctor_token_fee),
            "platform_fee": platform_fee,
            "total_amount": total_amount,
            "coupon_code": reserved_red.coupon_code if reserved_red else None,
            "redemption_id": reserved_red.id if reserved_red else None,
            "hospital_discount": float(offer_fin["hospital_discount"]) if offer_fin else 0.0,
            "platform_discount": float(offer_fin["platform_discount"]) if offer_fin else 0.0,
            "bank_discount": float(offer_fin["bank_discount"]) if offer_fin else 0.0,
            "total_discount": float(offer_fin["total_discount"]) if offer_fin else 0.0,
            "hospital_id": hospital.id,
            "cashfree_mode": CASHFREE_ENV,
            "is_split": bool(payload.get("order_splits")),
        }

    except HTTPException:
        raise
    except requests.exceptions.Timeout:
        logging.error("Cashfree order request timed out.")
        _release_reserved_on_gateway_failure("Cashfree order timeout")
        raise HTTPException(
            status_code=504,
            detail="Cashfree Payment Gateway: Request timed out. Please try again.",
        )
    except requests.exceptions.RequestException as req_err:
        logging.error("Cashfree network connection error: %s", str(req_err))
        _release_reserved_on_gateway_failure("Cashfree connection error")
        raise HTTPException(
            status_code=502,
            detail="Unable to connect to Cashfree payment gateway. Please check your network or try again.",
        )
    except Exception as error:
        logging.error("Cashfree order error: %s", str(error), exc_info=True)
        _release_reserved_on_gateway_failure("Cashfree unexpected error")
        raise HTTPException(
            status_code=502,
            detail="Unable to connect to Cashfree payment gateway.",
        )


# ============================================================
# CASHFREE REFUND ENGINE (QBUG-005)
# ============================================================

def execute_cashfree_refund(db: Session, token: Token, reason: str) -> dict:
    """
    Executes an actual server-to-server refund request via Cashfree Payments API v2023-08-01.
    Updates Token payment_status to 'refunded', 'refund_pending', or 'refund_failed'.
    Idempotent: will not issue duplicate refunds if already marked refunded.
    """
    if not token:
        return {"success": False, "error": "Token not found"}

    if token.payment_status in ("refunded", "refund_processed"):
        return {"success": True, "message": "Already refunded", "status": token.payment_status}

    # Free or walk-in consultation without cashfree order
    if not token.cashfree_order_id or (token.total_amount or 0) <= 0:
        token.payment_status = "refunded"
        token.refund_status = "SUCCESS"
        token.refund_amount = q_dec(token.final_amount if token.final_amount is not None else token.total_amount or 0)
        token.notes = (token.notes or "") + f" [Refund recorded: Free/Counter consultation, Reason: {reason}]"
        refund_offer_redemption(
            db,
            token,
            token.refund_amount,
            reason,
        )
        db.commit()
        return {"success": True, "status": "refunded", "mode": "counter_free"}

    if not CASHFREE_CLIENT_ID or not CASHFREE_CLIENT_SECRET:
        logging.error("Cashfree credentials missing for refund execution.")
        token.payment_status = "refund_pending"
        token.refund_status = "PENDING"
        token.refund_amount = q_dec(token.final_amount if getattr(token, "final_amount", None) is not None else (token.total_amount or 0))
        token.notes = (token.notes or "") + f" [Refund pending: Gateway credentials unconfigured on server. Reason: {reason}]"
        db.commit()
        return {"success": False, "error": "Gateway credentials missing"}

    refund_id = f"ref_{token.id}_{secrets.token_hex(4)}"
    refund_amount = float(token.final_amount if getattr(token, "final_amount", None) is not None else (token.total_amount or 0))

    headers = {
        "x-client-id": CASHFREE_CLIENT_ID,
        "x-client-secret": CASHFREE_CLIENT_SECRET,
        "x-api-version": CASHFREE_API_VERSION,
        "Content-Type": "application/json",
        "x-idempotency-key": str(uuid.uuid4()),
    }

    payload = {
        "refund_amount": refund_amount,
        "refund_id": refund_id,
        "refund_note": f"Q-Arovia: {reason[:80]}",
        "refund_speed": "STANDARD"
    }

    try:
        url = f"{CASHFREE_BASE_URL}/orders/{token.cashfree_order_id}/refunds"
        resp = requests.post(url, headers=headers, json=payload, timeout=20)
        
        if resp.status_code in (200, 201):
            data = resp.json()
            cf_refund_status = str(data.get("refund_status", "PENDING")).upper()
            cf_refund_id = data.get("cf_refund_id") or refund_id
            
            if cf_refund_status == "SUCCESS":
                token.payment_status = "refunded"
            else:
                token.payment_status = "refund_pending"
            token.refund_status = cf_refund_status
            token.refund_amount = q_dec(refund_amount)
            token.cashfree_refund_id = str(cf_refund_id)
                
            token.notes = (token.notes or "") + f" [Cashfree Refund: {cf_refund_status}, ID: {cf_refund_id}, Reason: {reason}]"
            refund_offer_redemption(
                db,
                token,
                q_dec(refund_amount),
                f"Cashfree Refund ({cf_refund_status}): {reason}",
            )
            db.commit()
            return {"success": True, "status": token.payment_status, "cf_refund_id": cf_refund_id, "data": data}
        else:
            logging.error("Cashfree refund API failed: %s %s", resp.status_code, resp.text)
            token.payment_status = "refund_failed"
            token.refund_status = "FAILED"
            token.refund_amount = q_dec(refund_amount)
            token.notes = (token.notes or "") + f" [Cashfree Refund Failed: {resp.status_code} - {resp.text[:120]}]"
            db.commit()
            return {"success": False, "status": "refund_failed", "error": resp.text}
    except Exception as e:
        logging.error("Cashfree refund exception: %s", e)
        token.payment_status = "refund_pending"
        token.refund_status = "PENDING"
        token.refund_amount = q_dec(refund_amount)
        token.notes = (token.notes or "") + f" [Cashfree Refund Network Error: {str(e)[:100]}]"
        db.commit()
        return {"success": False, "status": "refund_pending", "error": str(e)}


# ============================================================
# CASHFREE WEBHOOK LISTENER (QBUG-004)
# ============================================================

def verify_cashfree_webhook_signature(raw_body: bytes, timestamp: str, signature: str) -> bool:
    """
    Verifies Cashfree webhook signature using HMAC-SHA256 according to Cashfree v2023-08-01 documentation.
    Signature = Base64(HMAC-SHA256(timestamp + raw_body, CASHFREE_CLIENT_SECRET))
    """
    if not CASHFREE_CLIENT_SECRET or not timestamp or not signature:
        return False
    try:
        data_to_sign = timestamp.encode("utf-8") + raw_body
        expected_sig_bytes = hmac.new(
            CASHFREE_CLIENT_SECRET.encode("utf-8"),
            data_to_sign,
            hashlib.sha256
        ).digest()
        expected_sig = base64.b64encode(expected_sig_bytes).decode("utf-8")
        return hmac.compare_digest(expected_sig, signature)
    except Exception as e:
        logging.warning("Error verifying Cashfree webhook signature: %s", e)
        return False


@app.post("/payments/cashfree-webhook")
async def cashfree_payment_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Asynchronous Server-to-Server Cashfree Webhook Listener.
    Idempotently processes PAYMENT_SUCCESS_WEBHOOK, ORDER_PAID, and REFUND events.
    Recovers bookings even if patient device disconnects right after payment.
    """
    raw_body = await request.body()
    signature = request.headers.get("x-webhook-signature") or request.headers.get("X-Webhook-Signature") or ""
    timestamp = request.headers.get("x-webhook-timestamp") or request.headers.get("X-Webhook-Timestamp") or ""

    # Strictly enforce mandatory Cashfree signature and timestamp headers (QA-SEC-004)
    if not signature or not timestamp:
        logging.warning("Cashfree webhook rejected: Missing signature or timestamp header.")
        raise HTTPException(
            status_code=401,
            detail="Cashfree webhook authentication required: x-webhook-signature and x-webhook-timestamp headers are mandatory."
        )

    # Replay protection: Verify timestamp freshness within 300 seconds (5 minutes)
    try:
        ts_val = float(timestamp)
        if ts_val > 1e11:  # Milliseconds
            ts_val /= 1000.0
        if abs(time.time() - ts_val) > 300:
            logging.warning("Cashfree webhook timestamp expired or clock skew exceeded: %s vs %s", ts_val, time.time())
            raise HTTPException(status_code=400, detail="Webhook timestamp expired or clock skew too large.")
    except (ValueError, TypeError):
        try:
            parsed_dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            if abs(time.time() - parsed_dt.timestamp()) > 300:
                raise HTTPException(status_code=400, detail="Webhook timestamp expired or clock skew too large.")
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid webhook timestamp format.")

    # Cryptographic HMAC-SHA256 signature verification
    if not verify_cashfree_webhook_signature(raw_body, timestamp, signature):
        logging.warning("Invalid Cashfree webhook signature rejected.")
        raise HTTPException(status_code=400, detail="Invalid Cashfree webhook signature.")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    event_type = payload.get("type") or payload.get("event") or ""
    data = payload.get("data") or {}
    order_data = data.get("order") or {}
    payment_data = data.get("payment") or {}
    refund_data = data.get("refund") or {}

    order_id = order_data.get("order_id") or payload.get("order_id") or ""
    if not order_id and "order" in data and isinstance(data["order"], dict):
        order_id = data["order"].get("order_id", "")

    logging.info("Cashfree webhook received: event=%s, order_id=%s", event_type, order_id)

    # 1. Handle Refund Events
    if "REFUND" in event_type.upper():
        cf_refund_id = refund_data.get("cf_refund_id")
        refund_status = str(refund_data.get("refund_status", "")).upper()
        if order_id:
            token = db.query(Token).filter(Token.cashfree_order_id == order_id).first()
            if token:
                if refund_status == "SUCCESS":
                    token.payment_status = "refunded"
                    refund_offer_redemption(
                        db,
                        token,
                        q_dec(refund_data.get("refund_amount") or token.final_amount or token.total_amount or 0),
                        f"Cashfree webhook refund {cf_refund_id or ''}",
                    )
                elif refund_status == "FAILED":
                    token.payment_status = "refund_failed"
                token.notes = (token.notes or "") + f" [Webhook Refund: {refund_status}, ID: {cf_refund_id or 'N/A'}]"
                db.commit()
        return {"status": "success", "event": event_type, "order_id": order_id}

    # 2. Handle Payment Success / Order Paid Events
    is_paid_event = any(term in event_type.upper() for term in ("PAYMENT_SUCCESS", "ORDER_PAID", "SUCCESS"))
    if not is_paid_event:
        return {"status": "acknowledged", "event": event_type}

    if not order_id:
        return {"status": "ignored", "reason": "No order_id in webhook payload"}

    # Idempotency check: if token already allocated for this order_id, return 200 OK
    existing_token = db.query(Token).filter(Token.cashfree_order_id == order_id).first()
    if existing_token:
        logging.info("Token already exists for order_id %s (Token #%s). Idempotent return.", order_id, existing_token.token_number)
        return {"status": "idempotent_ok", "token_id": existing_token.id, "token_number": existing_token.token_number}

    headers = {
        "x-client-id": CASHFREE_CLIENT_ID,
        "x-client-secret": CASHFREE_CLIENT_SECRET,
        "x-api-version": CASHFREE_API_VERSION,
        "Content-Type": "application/json",
    }
    
    try:
        cf_resp = requests.get(f"{CASHFREE_BASE_URL}/orders/{order_id}", headers=headers, timeout=15)
        if cf_resp.status_code != 200:
            logging.warning("Could not fetch order %s from Cashfree API: %s", order_id, cf_resp.text)
            return {"status": "retry_later"}
        cf_order = cf_resp.json()
        if cf_order.get("order_status") != "PAID":
            logging.warning("Cashfree order %s status is %s (not PAID).", order_id, cf_order.get("order_status"))
            return {"status": "order_not_paid"}
    except Exception as e:
        logging.error("Error communicating with Cashfree API for order %s: %s", order_id, e)
        return {"status": "gateway_error"}

    customer_details = cf_order.get("customer_details") or {}
    order_tags = cf_order.get("order_tags") or {}
    customer_id = customer_details.get("customer_id")

    patient = None
    if customer_id and str(customer_id).isdigit():
        patient = db.query(Patient).filter(Patient.id == int(customer_id)).first()

    hospital_id = order_tags.get("hospital_id")
    hospital = None
    if hospital_id and str(hospital_id).isdigit():
        hospital = db.query(Hospital).filter(Hospital.id == int(hospital_id)).first()

    doctor_id = order_tags.get("doctor_id")
    doctor = None
    if doctor_id and str(doctor_id).isdigit():
        doctor = db.query(Doctor).filter(Doctor.id == int(doctor_id)).first()

    if not patient or not hospital or not doctor:
        logging.error("Webhook could not resolve patient (%s), hospital (%s), or doctor (%s) for order %s", customer_id, hospital_id, doctor_id, order_id)
        return {"status": "resolution_failed", "order_id": order_id}

    target_date = get_ist_today()
    tag_appt_date = str(order_tags.get("appointment_date") or "").strip()
    if tag_appt_date:
        try:
            target_date = datetime.strptime(tag_appt_date, "%Y-%m-%d").date()
        except Exception:
            pass

    target_branch = None
    tag_branch_id = order_tags.get("branch_id")
    if tag_branch_id and str(tag_branch_id).isdigit():
        target_branch = db.query(HospitalBranch).filter(
            HospitalBranch.id == int(tag_branch_id),
            HospitalBranch.hospital_id == hospital.id,
        ).first()
    if not target_branch and getattr(doctor, "branch_id", None) is not None:
        target_branch = db.query(HospitalBranch).filter(
            HospitalBranch.id == int(doctor.branch_id),
            HospitalBranch.hospital_id == hospital.id,
        ).first()
    if not target_branch:
        _, target_branch = ensure_hospital_org_and_primary_branch(db, hospital)
    resolved_wh_branch_id = target_branch.id if target_branch else None
    resolved_wh_org_id = (
        getattr(target_branch, "organization_id", None)
        or getattr(hospital, "organization_id", None)
    )

    reserved_red = db.query(OfferRedemption).filter(OfferRedemption.cashfree_order_id == order_id).first()

    raw_doc_fee = int(round(float(order_tags.get("original_consultation_fee") or order_tags.get("token_fee", 0) or 0)))
    platform_fee = int(round(float(order_tags.get("platform_fee", 10) or 10)))

    if reserved_red:
        token_fee = int(round(float(reserved_red.payable_consultation_amount or 0)))
        total_amount = int(round(float(reserved_red.final_payable_amount or 0)))
        comm_pct = float(reserved_red.commission_percentage or 0)
        comm_amount = float(reserved_red.commission_amount or 0)
        hosp_amount = float(reserved_red.hospital_settlement_amount or 0)
    else:
        token_fee = raw_doc_fee
        total_amount = int(round(float(order_tags.get("total_amount", token_fee + platform_fee) or (token_fee + platform_fee))))
        comm_pct = get_current_commission_percentage(db)
        comm_split = calculate_commission(
            eligible_booking_amount=token_fee,
            commission_percentage=comm_pct,
            is_eligible=True,
        )
        comm_amount = comm_split["commission_amount"]
        hosp_amount = comm_split["hospital_amount"]

    allocated_num = allocate_token_number(
        db,
        hospital.id,
        doctor.department,
        doctor.name,
        target_date,
        doctor.id,
        branch_id=resolved_wh_branch_id,
    )
    cf_payment_id = payment_data.get("cf_payment_id") or f"cf_wh_{secrets.token_hex(6)}"

    new_token = Token(
        patient_id=patient.id,
        patient_name=patient.full_name or "Patient",
        patient_email=patient.email,
        patient_phone=patient.phone or customer_details.get("customer_phone"),
        booking_for="self",
        patient_age=patient.age,
        patient_gender=patient.gender,
        hospital=hospital.name,
        hospital_id=hospital.id,
        organization_id=resolved_wh_org_id,
        branch_id=resolved_wh_branch_id,
        branch_name=target_branch.branch_name if target_branch else None,
        doctor=doctor.name,
        doctor_id=doctor.id,
        department=doctor.department,
        room_number=doctor.room_number,
        token_number=allocated_num,
        appointment_date=target_date,
        token_fee=token_fee,
        platform_fee=platform_fee,
        total_amount=total_amount,
        hospital_token_fee=reserved_red.payable_consultation_amount if reserved_red else Decimal(str(token_fee)),
        final_amount=reserved_red.final_payable_amount if reserved_red else Decimal(str(total_amount)),
        payment_status="paid",
        commission_percentage=comm_pct,
        commission_amount=comm_amount,
        hospital_amount=hosp_amount,
        cashfree_order_id=order_id,
        cashfree_payment_id=str(cf_payment_id),
        status="waiting",
        created_at=datetime.utcnow()
    )
    try:
        db.add(new_token)
        db.flush()
        if reserved_red:
            confirm_offer_redemption(db, order_id, new_token)
        db.commit()
        db.refresh(new_token)
    except IntegrityError:
        db.rollback()
        existing_race = db.query(Token).filter(Token.cashfree_order_id == order_id).first()
        if existing_race:
            return {"status": "idempotent_ok", "token_id": existing_race.id, "token_number": existing_race.token_number}
        raise

    logging.info("Webhook successfully created Token #%s (ID: %s) for order %s", allocated_num, new_token.id, order_id)

    try:
        broadcast_now(ws_manager.broadcast_token_event(
            event_type="token_created",
            token_data={
                "id": new_token.id,
                "token_number": new_token.token_number,
                "branch_id": new_token.branch_id,
                "status": new_token.status,
                "patient_name": new_token.patient_name,
                "doctor": new_token.doctor,
                "department": new_token.department,
            },
            hospital_id=hospital.id,
            patient_phone=new_token.patient_phone,
        ))
        broadcast_now(ws_manager.broadcast_payment_event(
            event_type="PAYMENT_SUCCESS",
            payment_data={
                "order_id": order_id,
                "payment_id": str(cf_payment_id),
                "token_id": new_token.id,
                "branch_id": getattr(new_token, "branch_id", None),
                "amount": float(new_token.total_amount or 0),
            },
            hospital_id=hospital.id,
            patient_phone=new_token.patient_phone,
        ))
    except Exception as ws_err:
        logging.warning("Webhook WS broadcast error: %s", ws_err)

    return {"status": "success", "token_id": new_token.id, "token_number": new_token.token_number}


# ============================================================
# PATIENT APPOINTMENT CANCELLATION (QBUG-008)
# ============================================================

@app.post("/patient/tokens/{token_id}/cancel")
def cancel_patient_token(
    token_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("patient")),
):
    """
    Allows a patient to cancel their upcoming appointment up to 2 hours before scheduled time.
    Triggers automated Cashfree refund if consultation was paid.
    Releases queue slot and broadcasts live update.
    """
    patient_id = current_user.get("user_id")
    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        raise HTTPException(status_code=404, detail="Appointment token not found.")

    if token.patient_id is not None and token.patient_id != patient_id:
        raise HTTPException(status_code=403, detail="You do not have permission to cancel this appointment.")

    if token.patient_id is None:
        patient = db.query(Patient).filter(Patient.id == patient_id).first()
        is_match = False
        if patient and patient.phone and token.patient_phone:
            p10 = normalize_phone_last10(patient.phone)
            t10 = normalize_phone_last10(token.patient_phone)
            if p10 and t10 and p10 == t10:
                is_match = True
        if not is_match:
            raise HTTPException(status_code=403, detail="You do not have permission to cancel this appointment.")
        # Auto-link unlinked token to this patient
        token.patient_id = patient_id

    if token.status == "cancelled":
        return {"success": True, "message": "This appointment has already been cancelled.", "status": "cancelled"}

    if token.status in ("serving", "completed"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot cancel appointment because it is already {token.status}."
        )

    # 2-Hour Cancellation Window Check
    ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
    appt_date = token.appointment_date
    if isinstance(appt_date, str):
        try:
            appt_date = datetime.strptime(appt_date, "%Y-%m-%d").date()
        except Exception:
            pass

    doctor = db.query(Doctor).filter(Doctor.id == token.doctor_id).first() if token.doctor_id else None
    sched_start = None
    if doctor and isinstance(appt_date, date):
        ws_row = db.query(DoctorWeeklySchedule).filter(
            DoctorWeeklySchedule.doctor_id == doctor.id,
            DoctorWeeklySchedule.weekday == appt_date.weekday(),
            DoctorWeeklySchedule.is_working == True,
        ).first()
        if ws_row and getattr(ws_row, "start_time", None):
            sched_start = ws_row.start_time
    start_time_str = (sched_start or (doctor.start_time if doctor and doctor.start_time else None) or "09:00").strip()
    try:
        sh, sm = map(int, start_time_str.split(":")[:2])
    except Exception:
        sh, sm = 9, 0

    appt_start_dt = datetime(appt_date.year, appt_date.month, appt_date.day, sh, sm)
    diff = (appt_start_dt - ist_now).total_seconds()

    if diff < 7200: # Less than 2 hours (7200 seconds)
        raise HTTPException(
            status_code=400,
            detail="Appointments can only be cancelled up to 2 hours before the scheduled consultation window."
        )

    token.status = "cancelled"

    refund_result = None
    if token.cashfree_order_id and (token.total_amount or 0) > 0:
        refund_result = execute_cashfree_refund(db, token, "Cancelled by patient > 2h before consultation")
    else:
        token.payment_status = "cancelled"
        token.refund_status = "CANCELLED"
        refund_offer_redemption(db, token, Decimal("0.00"), "Cancelled by patient > 2h before consultation")
        db.commit()

    try:
        broadcast_now(ws_manager.broadcast_token_event(
            event_type="token_cancelled",
            token_data={
                "id": token.id,
                "token_number": token.token_number,
                "branch_id": getattr(token, "branch_id", None),
                "status": "cancelled",
                "patient_name": token.patient_name,
                "doctor": token.doctor,
                "department": token.department,
            },
            hospital_id=token.hospital_id,
            patient_phone=token.patient_phone,
        ))
        if refund_result or token.refund_status:
            broadcast_now(ws_manager.broadcast_payment_event(
                event_type="REFUND_UPDATED",
                payment_data={
                    "token_id": token.id,
                    "branch_id": getattr(token, "branch_id", None),
                    "refund_status": token.refund_status,
                    "refund_amount": float(token.refund_amount or 0),
                    "cashfree_refund_id": token.cashfree_refund_id,
                },
                hospital_id=token.hospital_id,
                patient_phone=token.patient_phone,
            ))
    except Exception as ws_err:
        logging.warning("Cancellation WS broadcast error: %s", ws_err)

    return {
        "success": True,
        "message": "Appointment cancelled successfully.",
        "token_id": token.id,
        "status": "cancelled",
        "refund": refund_result
    }


# ============================================================
# FREE CONSULTATION BOOKING (QBUG-009)
# ============================================================

class FreeTokenRequest(BaseModel):
    hospital: Optional[str] = ""
    hospital_id: Optional[int] = None
    branch_id: Optional[int] = None
    doctor_id: Optional[int] = None
    department: Optional[str] = ""
    doctor: Optional[str] = ""
    appointment_date: Optional[str] = None
    booking_for: Optional[str] = "self"

@app.post("/tokens/free")
def create_free_token(
    data: FreeTokenRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("patient")),
):
    """
    Creates an appointment token for a consultation where doctor_token_fee is 0 and platform_fee is 0.
    Bypasses Cashfree gateway order creation securely, preventing 400 errors for free OPD clinics.
    """
    patient = db.query(Patient).filter(Patient.id == current_user["user_id"]).first()
    if not patient:
        raise HTTPException(status_code=401, detail="Patient account not found.")

    hospital, doctor, target_branch = _resolve_hospital_doctor_and_branch(
        db=db,
        hospital_name=(data.hospital or "").strip(),
        hospital_id=getattr(data, "hospital_id", None),
        branch_id=getattr(data, "branch_id", None),
        doctor_id=getattr(data, "doctor_id", None),
        department=(data.department or "").strip(),
        doctor_name=(data.doctor or "").strip(),
        require_available=True,
    )

    doc_fee = resolve_doctor_effective_fee(doctor, hospital, target_branch)
    if doc_fee > 0:
        raise HTTPException(
            status_code=400,
            detail=f"Dr. {doctor.name} consultation fee is ₹{doc_fee}. Please use standard booking flow."
        )

    ist_today = get_ist_today()
    max_advance_date = ist_today + timedelta(days=3)
    target_date = ist_today
    if data.appointment_date:
        try:
            target_date = datetime.strptime(data.appointment_date, "%Y-%m-%d").date()
        except Exception:
            pass

    if target_date < ist_today:
        raise HTTPException(status_code=400, detail="Cannot book appointment for past date.")
    if target_date > max_advance_date:
        raise HTTPException(status_code=400, detail="Appointments can only be booked up to 3 days in advance.")

    closure = db.query(HospitalClosure).filter(
        HospitalClosure.hospital_id == hospital.id,
        HospitalClosure.closure_date == target_date,
        or_(
            HospitalClosure.branch_id == target_branch.id if target_branch else False,
            HospitalClosure.branch_id.is_(None),
        ),
    ).first()
    if closure:
        raise HTTPException(status_code=400, detail=f"{hospital.name} is closed on {target_date}.")

    doc_leave = db.query(DoctorScheduleException).filter(
        DoctorScheduleException.doctor_id == doctor.id,
        DoctorScheduleException.exception_date == target_date,
        DoctorScheduleException.is_closed == True,
    ).first()
    if doc_leave:
        raise HTTPException(status_code=400, detail=f"Dr. {doctor.name} is on leave on {target_date}.")

    hosp_limit = (getattr(target_branch, "daily_token_limit", None) if target_branch else None) or getattr(hospital, "daily_token_limit", None) or 100
    daily_cap = getattr(doctor, "daily_token_limit", None) or hosp_limit
    existing_active_tokens = (
        db.query(func.count(Token.id))
        .filter(
            Token.hospital_id == hospital.id,
            Token.doctor_id == doctor.id,
            Token.appointment_date == target_date,
            Token.status != "cancelled",
        )
        .scalar() or 0
    )
    if existing_active_tokens >= daily_cap:
        raise HTTPException(status_code=400, detail=f"Daily patient booking capacity of {daily_cap} reached for Dr. {doctor.name} on {target_date}.")

    allocated_num = allocate_token_number(
        db,
        hospital.id,
        doctor.department,
        doctor.name,
        target_date,
        doctor.id,
        branch_id=target_branch.id if target_branch else None,
    )

    new_token = Token(
        patient_id=patient.id,
        patient_name=patient.full_name or "Patient",
        patient_email=patient.email,
        patient_phone=patient.phone,
        booking_for=data.booking_for or "self",
        patient_age=patient.age,
        patient_gender=patient.gender,
        hospital=hospital.name,
        hospital_id=hospital.id,
        organization_id=getattr(hospital, "organization_id", None) or (getattr(target_branch, "organization_id", None) if target_branch else None),
        branch_id=target_branch.id if target_branch else None,
        branch_name=target_branch.branch_name if target_branch else None,
        doctor=doctor.name,
        doctor_id=doctor.id,
        department=doctor.department,
        room_number=doctor.room_number,
        token_number=allocated_num,
        appointment_date=target_date,
        token_fee=0,
        platform_fee=0,
        total_amount=0,
        payment_status="not_required",
        status="waiting",
        booking_type="ONLINE",
        created_at=datetime.utcnow()
    )
    db.add(new_token)
    db.commit()
    db.refresh(new_token)

    try:
        broadcast_now(ws_manager.broadcast_token_event(
            event_type="token_created",
            token_data={
                "id": new_token.id,
                "token_number": new_token.token_number,
                "branch_id": new_token.branch_id,
                "status": "waiting",
                "patient_name": new_token.patient_name,
                "doctor": new_token.doctor,
                "department": new_token.department,
            },
            hospital_id=hospital.id,
            patient_phone=new_token.patient_phone,
        ))
    except Exception as ws_err:
        logging.warning("Free token WS broadcast error: %s", ws_err)

    return {
        "success": True,
        "message": f"Free consultation token #{allocated_num} confirmed!",
        "token": token_to_dict(new_token)
    }
# ============================================================
# RAZORPAY SIGNATURE
# ============================================================

def verify_razorpay_signature(
    order_id,
    payment_id,
    signature,
):

    if not RAZORPAY_KEY_SECRET:

        return False

    generated_signature = hmac.new(

        RAZORPAY_KEY_SECRET.encode(
            "utf-8"
        ),

        (
            order_id
            + "|"
            + payment_id
        ).encode(
            "utf-8"
        ),

        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(
        generated_signature,
        signature,
    )


# ============================================================
# CREATE TOKEN AFTER PAYMENT
# ============================================================




@app.post("/tokens")
@app.post("/payments/verify")
def create_token(
    data: TokenRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("patient")),
):
    patient = (
        db.query(Patient)
        .filter(Patient.id == current_user["user_id"])
        .first()
    )

    if not patient:
        raise HTTPException(status_code=401, detail="Patient account not found.")

    order_id = data.cashfree_order_id.strip()

    if not order_id:
        raise HTTPException(status_code=400, detail="Cashfree order ID is required.")

    # Fast-Path: return immediately from DB without external Cashfree HTTP calls if webhook/prior request already created the token
    existing_token = (
        db.query(Token)
        .filter(Token.cashfree_order_id == order_id)
        .first()
    )
    if existing_token:
        if existing_token.patient_id and existing_token.patient_id != patient.id:
            raise HTTPException(status_code=403, detail="This order belongs to another patient.")
        return {
            "success": True,
            "message": "Token already created",
            "payment_id": existing_token.cashfree_payment_id or order_id,
            "token": token_to_dict(existing_token),
        }

    if not CASHFREE_CLIENT_ID or not CASHFREE_CLIENT_SECRET:
        raise HTTPException(
            status_code=500,
            detail="Cashfree payment gateway credentials are not configured on server.",
        )

    headers = {
        "x-client-id": CASHFREE_CLIENT_ID,
        "x-client-secret": CASHFREE_CLIENT_SECRET,
        "x-api-version": CASHFREE_API_VERSION,
        "Content-Type": "application/json",
    }

    try:
        # Run both Cashfree gateway verification calls in parallel over keep-alive HTTP session (~2x faster)
        with ThreadPoolExecutor(max_workers=2) as cf_pool:
            order_future = cf_pool.submit(
                _cf_http_get, f"{CASHFREE_BASE_URL}/orders/{order_id}", headers, 12
            )
            payments_future = cf_pool.submit(
                _cf_http_get, f"{CASHFREE_BASE_URL}/orders/{order_id}/payments", headers, 12
            )
            order_response = order_future.result()
            payments_response = payments_future.result()

        if order_response.status_code != 200:
            raise HTTPException(status_code=400, detail="Unable to verify Cashfree order.")

        order = order_response.json()

        if order.get("order_status") != "PAID":
            cf_stat = str(order.get("order_status") or "").upper()
            if cf_stat in ("EXPIRED", "TERMINATED", "CANCELLED"):
                try:
                    release_offer_redemption(db, cashfree_order_id=order_id, reason=f"Cashfree order {cf_stat}")
                    db.commit()
                except Exception:
                    db.rollback()
            raise HTTPException(status_code=400, detail="Payment is not confirmed as paid.")

        customer_details = order.get("customer_details") or {}

        if str(customer_details.get("customer_id", "")) != str(patient.id):
            raise HTTPException(status_code=403, detail="This order does not belong to this patient.")

        if payments_response.status_code != 200:
            raise HTTPException(status_code=400, detail="Unable to verify Cashfree payment.")

        payments = payments_response.json()

        if not isinstance(payments, list):
            raise HTTPException(status_code=400, detail="Unexpected Cashfree payment response.")

        payment = next(
            (
                item for item in payments
                if item.get("payment_status") == "SUCCESS"
            ),
            None,
        )

        if not payment:
            raise HTTPException(status_code=400, detail="No successful Cashfree payment was found.")

        payment_id = str(payment.get("cf_payment_id") or "").strip()

        if not payment_id:
            raise HTTPException(status_code=400, detail="Cashfree payment ID is missing.")

    except HTTPException:
        raise
    except Exception as error:
        print("Cashfree verification error:", str(error))
        raise HTTPException(status_code=502, detail="Unable to verify Cashfree payment.")

    order_tags = order.get("order_tags") or {}
    hosp_query = (data.hospital or "").strip()
    tag_hosp_id = order_tags.get("hospital_id")
    hospital = None
    if tag_hosp_id and str(tag_hosp_id).isdigit():
        hospital = (
            db.query(Hospital)
            .filter(
                Hospital.id == int(tag_hosp_id),
                Hospital.approval_status == "APPROVED",
                Hospital.is_published == True,
                Hospital.is_deleted == False,
            )
            .first()
        )
    if not hospital:
        if hosp_query:
            hospital = find_published_hospital(db, hosp_query)
        else:
            raise HTTPException(status_code=400, detail="Hospital information is missing for this order.")

    # Doctor appointment booking window: 0 to 3 days (Today / Present time up to 3 days in advance)
    raw_appt_date = data.appointment_date or (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    if isinstance(raw_appt_date, str):
        try:
            target_token_date = datetime.strptime(raw_appt_date, "%Y-%m-%d").date()
        except Exception:
            target_token_date = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    else:
        target_token_date = raw_appt_date

    ist_today = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    max_advance_date = ist_today + timedelta(days=3)

    if target_token_date < ist_today:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot book an appointment for a past date ({target_token_date}). Please select today (present) or up to 3 days in advance."
        )
    if target_token_date > max_advance_date:
        raise HTTPException(
            status_code=400,
            detail=f"Doctor appointments can only be booked from today up to 3 days in advance (until {max_advance_date.strftime('%d %b %Y')})."
        )

    raw_doc_input = (data.doctor or "").strip()
    raw_dept_input = (data.department or "").strip()
    clean_doc_search = re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', raw_doc_input, flags=re.I).strip() if raw_doc_input else ""
    clean_dept_search = raw_dept_input.lower()

    tag_branch_id = order_tags.get("branch_id")
    requested_branch_id = getattr(data, "branch_id", None)
    if requested_branch_id is None and tag_branch_id and str(tag_branch_id).isdigit():
        requested_branch_id = int(tag_branch_id)

    doctor = None
    tag_doc_id = order_tags.get("doctor_id") or getattr(data, "doctor_id", None)
    if tag_doc_id and str(tag_doc_id).isdigit():
        doctor = (
            db.query(Doctor)
            .filter(
                Doctor.id == int(tag_doc_id),
                Doctor.hospital_id == hospital.id,
            )
            .first()
        )

    if not doctor and clean_doc_search and clean_dept_search:
        dq1 = db.query(Doctor).filter(
            Doctor.hospital_id == hospital.id,
            func.lower(Doctor.department) == clean_dept_search,
        )
        if requested_branch_id is not None:
            dq1 = dq1.filter(Doctor.branch_id == int(requested_branch_id))
        doctor = dq1.filter(
            or_(
                func.lower(Doctor.name) == raw_doc_input.lower(),
                func.lower(Doctor.name) == clean_doc_search.lower(),
                Doctor.name.ilike(f"%{clean_doc_search}%")
            )
        ).first()

    if not doctor and clean_doc_search:
        dq2 = db.query(Doctor).filter(Doctor.hospital_id == hospital.id)
        if requested_branch_id is not None:
            dq2 = dq2.filter(Doctor.branch_id == int(requested_branch_id))
        doctor = dq2.filter(
            or_(
                func.lower(Doctor.name) == raw_doc_input.lower(),
                func.lower(Doctor.name) == clean_doc_search.lower(),
                Doctor.name.ilike(f"%{clean_doc_search}%")
            )
        ).first()

    if not doctor and order_tags.get("doctor_id") and str(order_tags.get("doctor_id")).isdigit():
        doctor = (
            db.query(Doctor)
            .filter(
                Doctor.id == int(order_tags.get("doctor_id")),
                Doctor.hospital_id == hospital.id,
            )
            .first()
        )

    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found.")

    resolved_branch_id = requested_branch_id if requested_branch_id is not None else getattr(doctor, "branch_id", None)
    target_branch = None
    if resolved_branch_id is not None:
        target_branch = db.query(HospitalBranch).filter(
            HospitalBranch.id == int(resolved_branch_id),
            HospitalBranch.hospital_id == hospital.id,
        ).first()
    if not target_branch:
        target_branch = db.query(HospitalBranch).filter(
            HospitalBranch.hospital_id == hospital.id,
            HospitalBranch.is_active == True,
        ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).first()

    canonical_doctor = doctor.name
    canonical_dept = doctor.department

    orig_token_fee = resolve_doctor_effective_fee(doctor, hospital, target_branch)
    platform_fee = int(round(float(get_current_platform_fee(db))))
    if str(order_tags.get("platform_fee", "")).strip() == "0":
        platform_fee = 0
    else:
        active_mem = (
            db.query(PatientMembership, MembershipPlan)
            .join(MembershipPlan, MembershipPlan.id == PatientMembership.plan_id)
            .filter(
                PatientMembership.patient_id == patient.id,
                PatientMembership.status == "ACTIVE",
                or_(PatientMembership.expires_at == None, PatientMembership.expires_at > datetime.utcnow()),
                MembershipPlan.free_platform_fee == True,
            )
            .first()
        )
        if active_mem:
            platform_fee = 0
    base_total_amount = orig_token_fee + platform_fee

    reserved_red = db.query(OfferRedemption).filter(OfferRedemption.cashfree_order_id == order_id).first()
    if reserved_red:
        expected_payable = float(reserved_red.final_payable_amount or 0)
        token_fee = int(round(float(reserved_red.payable_consultation_amount or 0)))
        total_amount = int(round(expected_payable))
    else:
        expected_payable = float(base_total_amount)
        token_fee = orig_token_fee
        total_amount = base_total_amount

    try:
        order_amount = float(order.get("order_amount", 0))
        payment_amount = float(payment.get("payment_amount", 0))

        if (
            abs(order_amount - expected_payable) > 0.01
            or abs(payment_amount - expected_payable) > 0.01
            or order.get("order_currency") != "INR"
            or payment.get("payment_currency") != "INR"
        ):
            raise HTTPException(
                status_code=400,
                detail=f"Payment amount mismatch. Expected ₹{expected_payable}, got order ₹{order_amount} and payment ₹{payment_amount}.",
            )
    except HTTPException:
        raise
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid Cashfree payment amount.")

    appointment_date = target_token_date

    # Check Daily Token Capacity Limit
    hosp_limit = getattr(hospital, "daily_token_limit", None) or 100
    daily_cap = getattr(doctor, "daily_token_limit", None) or hosp_limit

    existing_active_tokens = (
        db.query(func.count(Token.id))
        .filter(
            Token.hospital_id == hospital.id,
            Token.doctor_id == doctor.id,
            Token.appointment_date == appointment_date,
            Token.status != "cancelled",
        )
        .scalar() or 0
    )

    if existing_active_tokens >= daily_cap:
        raise HTTPException(
            status_code=400,
            detail=f"Daily patient booking capacity of {daily_cap} reached for Dr. {canonical_doctor} on {appointment_date}. Please choose another date or doctor.",
        )

    next_token_number = allocate_token_number(
        db=db,
        hospital_id=hospital.id,
        department=canonical_dept,
        doctor=canonical_doctor,
        appointment_date=appointment_date,
        doctor_id=doctor.id if doctor else None,
        branch_id=target_branch.id if target_branch else None,
    )


    booking_for = (getattr(data, "booking_for", None) or "self").strip().lower()
    raw_custom_name = (getattr(data, "patient_name", None) or "").strip()
    raw_custom_email = (getattr(data, "patient_email", None) or "").strip()
    raw_custom_phone = (getattr(data, "patient_phone", None) or "").strip()
    raw_relation = (getattr(data, "patient_relation", None) or "").strip()
    patient_age = getattr(data, "patient_age", None)
    patient_gender = (getattr(data, "patient_gender", None) or "").strip() or None

    if booking_for != "self" and raw_custom_name:
        clean_name = re.sub(r'\s*\([^)]*\)$', '', raw_custom_name).strip()
        if raw_relation and raw_relation.lower() != "other":
            actual_patient_name = f"{clean_name} ({raw_relation.capitalize()})"
        else:
            actual_patient_name = clean_name
        recipient_email = raw_custom_email if raw_custom_email else patient.email
        patient_contact_phone = raw_custom_phone if raw_custom_phone else getattr(patient, "phone", None)
    else:
        booking_for = "self"
        actual_patient_name = patient.full_name
        recipient_email = patient.email
        patient_contact_phone = getattr(patient, "phone", None)

    if reserved_red:
        token_commission_pct = float(reserved_red.commission_percentage or 0)
        token_commission_amt = float(reserved_red.commission_amount or 0)
        token_hospital_amt = float(reserved_red.hospital_settlement_amount or 0)
    else:
        active_commission_pct = get_current_commission_percentage(db)
        comm_split = calculate_commission(
            eligible_booking_amount=token_fee,
            commission_percentage=active_commission_pct,
            is_eligible=True,
        )
        token_commission_pct = comm_split["commission_percentage"]
        token_commission_amt = comm_split["commission_amount"]
        token_hospital_amt = comm_split["hospital_amount"]

    verified_family_member_id = None
    if getattr(data, "family_member_id", None) is not None:
        fm = db.query(FamilyMember).filter(
            FamilyMember.id == int(data.family_member_id),
            FamilyMember.patient_id == patient.id,
        ).first()
        if not fm:
            raise HTTPException(status_code=403, detail="Invalid family member for this patient.")
        verified_family_member_id = fm.id

    token = Token(
        patient_id=patient.id,
        patient_name=actual_patient_name,
        patient_email=recipient_email,
        patient_phone=patient_contact_phone,
        booking_for=booking_for,
        family_member_id=verified_family_member_id,
        patient_age=patient_age,
        patient_gender=patient_gender,
        hospital=hospital.name,
        hospital_id=hospital.id,
        organization_id=getattr(hospital, "organization_id", None) or (getattr(target_branch, "organization_id", None) if target_branch else None),
        branch_id=target_branch.id if target_branch else None,
        branch_name=target_branch.branch_name if target_branch else None,
        doctor_id=doctor.id if doctor else None,
        department=canonical_dept,
        doctor=canonical_doctor,
        room_number=doctor.room_number if doctor else None,
        token_number=next_token_number,
        appointment_date=target_token_date,
        platform=PLATFORM_NAME,
        booking_type="ONLINE",
        token_fee=int(token_fee),
        platform_fee=int(platform_fee),
        total_amount=int(total_amount),
        hospital_token_fee=reserved_red.payable_consultation_amount if reserved_red else Decimal(str(token_fee)),
        final_amount=reserved_red.final_payable_amount if reserved_red else Decimal(str(total_amount)),
        payment_status="paid",
        commission_percentage=token_commission_pct,
        commission_amount=token_commission_amt,
        hospital_amount=token_hospital_amt,
        cashfree_order_id=order_id,
        cashfree_payment_id=payment_id,
        status="waiting",
    )

    try:
        db.add(token)
        db.flush()
        if reserved_red:
            confirm_offer_redemption(db, order_id, token)
        award_consultation_rewards_and_referral(db, token)
        db.commit()
        db.refresh(token)
    except IntegrityError:
        db.rollback()
        race_token = db.query(Token).filter(Token.cashfree_order_id == order_id).first()
        if race_token:
            if race_token.patient_id and race_token.patient_id != patient.id:
                raise HTTPException(status_code=403, detail="This order belongs to another patient.")
            return {
                "success": True,
                "message": "Token already created",
                "payment_id": race_token.cashfree_payment_id or payment_id,
                "token": token_to_dict(race_token),
            }
        raise HTTPException(status_code=500, detail="Unable to create the hospital token.")
    except Exception as error:
        db.rollback()
        print("Token creation error:", str(error))
        raise HTTPException(status_code=500, detail="Unable to create the hospital token.")

    # Non-blocking background WebSocket broadcast so HTTP OPD token response returns immediately
    token_payload = token_to_dict(token)
    contact_phone_for_ws = token.patient_phone or getattr(patient, "phone", None)
    def _dispatch_token_ws(tok_data, hosp_id_val, phone_val, oid_val, pid_val, tok_id_val, amt_val):
        try:
            broadcast_now(ws_manager.broadcast_token_event(
                event_type="token_booked",
                token_data=tok_data,
                hospital_id=hosp_id_val,
                patient_phone=phone_val,
            ))
            broadcast_now(ws_manager.broadcast_payment_event(
                event_type="PAYMENT_SUCCESS",
                payment_data={
                    "order_id": oid_val,
                    "payment_id": pid_val,
                    "token_id": tok_id_val,
                    "branch_id": tok_data.get("branch_id") if isinstance(tok_data, dict) else None,
                    "amount": float(amt_val or 0),
                },
                hospital_id=hosp_id_val,
                patient_phone=phone_val,
            ))
        except Exception as ws_err:
            logging.warning("Token creation WS broadcast skipped: %s", ws_err)

    background_tasks.add_task(
        _dispatch_token_ws,
        token_payload,
        token.hospital_id,
        contact_phone_for_ws,
        order_id,
        payment_id,
        token.id,
        token.total_amount,
    )

    # --- ASYNC HIGH-CONCURRENCY EMAIL DISPATCH (ZERO-LAG BACKGROUND TASKS) ---
    try:
        op_hours = hospital.operating_hours_12h if hasattr(hospital, "operating_hours_12h") else f"{hospital.opening_time or '09:00'} - {hospital.closing_time or '21:00'}"
        room_display = (doctor.room_number if doctor and doctor.room_number else "OPD Consultation Room")
        if not room_display.startswith("Room") and not room_display.startswith("Cabin"):
            room_display = f"Room {room_display}"

        if booking_for != "self" and recipient_email:
            # 1. Non-blocking Background Task: Family Member's Hospital OPD Appointment Pass
            background_tasks.add_task(
                send_family_token_pass_email,
                to_email=recipient_email,
                patient_name=actual_patient_name,
                booked_by_name=patient.full_name or "Family Member",
                hospital_name=hospital.name,
                doctor_name=doctor.name,
                department=doctor.department or data.department,
                room_number=room_display,
                token_number=token.token_number,
                appointment_date=str(appointment_date),
                operating_hours=op_hours,
            )

            # 2. Non-blocking Background Task: Main Account Owner's Payment Invoice & Tax Receipt
            if patient.email:
                background_tasks.add_task(
                    send_payer_payment_receipt_email,
                    to_email=patient.email,
                    payer_name=patient.full_name or "Account Owner",
                    beneficiary_name=actual_patient_name,
                    beneficiary_email=recipient_email,
                    hospital_name=hospital.name,
                    doctor_name=doctor.name,
                    department=doctor.department or data.department,
                    token_number=token.token_number,
                    appointment_date=str(appointment_date),
                    payment_id=payment_id,
                    token_fee=float(token_fee or 0.0),
                    platform_fee=float(platform_fee or 0.0),
                    total_amount=float(total_amount or 0.0),
                )
        else:
            # Booking for self: non-blocking combined pass & payment confirmation
            target_email = patient.email or recipient_email
            if target_email:
                background_tasks.add_task(
                    send_token_confirmation_email,
                    to_email=target_email,
                    patient_name=actual_patient_name,
                    hospital_name=hospital.name,
                    doctor_name=doctor.name,
                    department=doctor.department or data.department,
                    token_number=token.token_number,
                    appointment_date=str(appointment_date),
                    payment_id=payment_id,
                    amount=total_amount,
                    operating_hours=op_hours,
                )
    except Exception as email_err:
        logging.warning("Background email queuing failed: %s", email_err)

    return {
        "success": True,
        "message": "Hospital token created successfully",
        "payment_id": payment_id,
        "token": token_to_dict(token),
    }


@app.post("/patient/tokens/{token_id}/send-receipt")
@app.post("/tokens/{token_id}/email-receipt")
def resend_token_receipt(
    token_id: int,
    background_tasks: BackgroundTasks,
    body: Optional[EmailReceiptRequest] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("patient")),
):
    """Sends or resends the official appointment token receipt to family email or specified email."""
    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        raise HTTPException(status_code=404, detail="Token not found.")
    patient = db.query(Patient).filter(Patient.id == current_user["user_id"]).first()
    authorized = (token.patient_id == current_user["user_id"])
    if not authorized and patient and token.patient_id is None:
        if patient.email and token.patient_email and patient.email.strip().lower() == token.patient_email.strip().lower():
            authorized = True
            token.patient_id = patient.id
        elif patient.phone and token.patient_phone and patient.phone.strip().replace(" ", "").replace("-", "") == str(token.patient_phone).strip().replace(" ", "").replace("-", ""):
            authorized = True
            token.patient_id = patient.id
    if not authorized:
        raise HTTPException(status_code=403, detail="Not authorized to access this token.")
    hospital = db.query(Hospital).filter(Hospital.id == token.hospital_id).first()
    h_name = hospital.name if hospital else (token.hospital or "Q-Arovia Hospital")
    op_hours = (
        hospital.operating_hours_12h 
        if hospital and hasattr(hospital, "operating_hours_12h") and hospital.operating_hours_12h 
        else "09:00 AM - 09:00 PM"
    )

    custom_to = body.recipient_email.strip() if (body and body.recipient_email) else None
    target_email = custom_to or token.patient_email or (patient.email if patient else None)

    if not target_email or "@" not in target_email:
        raise HTTPException(status_code=400, detail="No valid recipient email address provided.")

    payment_ref = token.cashfree_payment_id or token.cashfree_order_id or str(token.id)
    room_display = (token.room_number if token.room_number else "OPD Consultation Room")
    if not room_display.startswith("Room") and not room_display.startswith("Cabin"):
        room_display = f"Room {room_display}"

    is_family_booking = (token.booking_for or "").strip().lower() != "self"
    is_main_account = patient and patient.email and target_email.strip().lower() == patient.email.strip().lower()

    if is_family_booking and not is_main_account:
        # 1. Non-blocking Background Task: Dedicated OPD Appointment Pass for family member
        background_tasks.add_task(
            send_family_token_pass_email,
            to_email=target_email,
            patient_name=token.patient_name or "Family Member",
            booked_by_name=(patient.full_name if patient else "Family Member"),
            hospital_name=h_name,
            doctor_name=token.doctor or "Doctor",
            department=token.department or "General",
            room_number=room_display,
            token_number=token.token_number,
            appointment_date=str(token.appointment_date),
            operating_hours=op_hours,
        )
    elif is_family_booking and is_main_account:
        # 2. Non-blocking Background Task: Dedicated Payment Invoice for the main account owner
        background_tasks.add_task(
            send_payer_payment_receipt_email,
            to_email=target_email,
            payer_name=(patient.full_name if patient else "Account Owner"),
            beneficiary_name=token.patient_name or "Family Member",
            beneficiary_email=token.patient_email or "Family Member",
            hospital_name=h_name,
            doctor_name=token.doctor or "Doctor",
            department=token.department or "General",
            token_number=token.token_number,
            appointment_date=str(token.appointment_date),
            payment_id=payment_ref,
            token_fee=float(token.token_fee or 0.0),
            platform_fee=float(token.platform_fee or 0.0),
            total_amount=float(token.total_amount or 0.0),
        )
    else:
        # Standard combined token confirmation
        background_tasks.add_task(
            send_token_confirmation_email,
            to_email=target_email,
            patient_name=token.patient_name or "Patient",
            hospital_name=h_name,
            doctor_name=token.doctor or "Doctor",
            department=token.department or "General",
            token_number=token.token_number,
            appointment_date=str(token.appointment_date),
            payment_id=payment_ref,
            amount=float(token.total_amount or 0.0),
            operating_hours=op_hours,
        )

    # Update token.patient_email if updated
    if custom_to and custom_to != token.patient_email:
        token.patient_email = custom_to
        db.commit()

    return {
        "success": True,
        "message": f"Token receipt is being dispatched to {target_email}",
        "recipient_email": target_email
    }
# ============================================================
# PATIENT - TOKEN HISTORY
# ============================================================

@app.get("/patient/tokens")
@app.get("/patient/token-history")
@app.get("/patient/my-tokens")
def get_patient_token_history(
    phone: Optional[str] = Query(None),
    email: Optional[str] = Query(None),
    name: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("patient")),
):
    patient_id = current_user["user_id"]
    patient = db.query(Patient).filter(Patient.id == patient_id).first()

    # Strict patient database identity isolation:
    # 1. All tokens directly linked to this authenticated patient
    filter_conditions = [Token.patient_id == patient_id]

    # 2. Only unlinked tokens (patient_id is None) that match verified patient phone or email
    if patient:
        unlinked_conditions = []
        if patient.phone and patient.phone.strip():
            clean_p = patient.phone.strip().replace(" ", "").replace("-", "")
            p_digits = re.sub(r"\D", "", patient.phone.strip())
            unlinked_conditions.append(Token.patient_phone == patient.phone.strip())
            unlinked_conditions.append(Token.patient_phone == clean_p)
            if len(p_digits) >= 10:
                unlinked_conditions.append(Token.patient_phone.ilike(f"%{p_digits[-10:]}%"))
        if patient.email and patient.email.strip():
            unlinked_conditions.append(func.lower(Token.patient_email) == patient.email.strip().lower())

        if unlinked_conditions:
            filter_conditions.append(and_(Token.patient_id.is_(None), or_(*unlinked_conditions)))

    tokens_query = db.query(Token).filter(or_(*filter_conditions))

    # Optional narrowing filters supplied by patient (never widens scope)
    if phone and phone.strip():
        p_clean = phone.strip().replace(" ", "").replace("-", "")
        tokens_query = tokens_query.filter(or_(Token.patient_phone == phone.strip(), Token.patient_phone == p_clean))
    if email and email.strip():
        tokens_query = tokens_query.filter(func.lower(Token.patient_email) == email.strip().lower())
    if name and name.strip():
        tokens_query = tokens_query.filter(func.lower(Token.patient_name).ilike(f"%{name.strip().lower()}%"))

    tokens = (
        tokens_query
        .order_by(
            Token.appointment_date.desc(),
            Token.created_at.desc()
        )
        .all()
    )

    # Auto-link tokens to this patient so future queries are instant
    updated = False
    for token in tokens:
        if token.patient_id != patient_id:
            token.patient_id = patient_id
            updated = True
    if updated:
        try:
            db.commit()
        except Exception:
            db.rollback()

    results = []
    queue_cache = build_queue_status_cache(db, tokens)
    for token in tokens:
        d = token_to_dict(token)
        if token.status in ("waiting", "serving"):
            d.update(get_queue_status_for_token(db, token, cache=queue_cache))
        results.append(d)

    return results


@app.get("/patient/tokens/lookup")
def lookup_patient_tokens(
    phone: Optional[str] = Query(None),
    email: Optional[str] = Query(None),
    name: Optional[str] = Query(None),
    patient_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """
    Token queue status lookup.
    If authenticated as the patient, returns full appointment information.
    If unauthenticated, requires phone or email identifier and returns sanitized queue status without private clinical notes.
    """
    filter_conditions = []
    is_authenticated_owner = False
    auth_pid = None

    if current_user and current_user.get("role") == "patient":
        auth_pid = current_user.get("user_id")
        if patient_id is None or patient_id == auth_pid:
            filter_conditions.append(Token.patient_id == auth_pid)
            is_authenticated_owner = True
            patient = db.query(Patient).filter(Patient.id == auth_pid).first()
            if patient:
                unlinked_match = []
                if patient.phone:
                    p_digits = re.sub(r"\D", "", patient.phone)
                    unlinked_match.append(Token.patient_phone == patient.phone)
                    if len(p_digits) >= 10:
                        unlinked_match.append(Token.patient_phone.ilike(f"%{p_digits[-10:]}%"))
                if patient.email:
                    unlinked_match.append(func.lower(Token.patient_email) == patient.email.strip().lower())
                if unlinked_match:
                    filter_conditions.append(and_(Token.patient_id.is_(None), or_(*unlinked_match)))

    if not is_authenticated_owner and not phone and not email:
        raise HTTPException(
            status_code=400,
            detail="At least a phone number or email address is required for token lookup.",
        )

    # For unauthenticated lookups, patient_id is strictly ignored to prevent enumeration IDOR
    if is_authenticated_owner and patient_id is not None:
        filter_conditions.append(Token.patient_id == patient_id)
    if email and email.strip():
        clean_email = email.strip().lower()
        email_cond = func.lower(Token.patient_email) == clean_email
        filter_conditions.append(email_cond if is_authenticated_owner else and_(Token.patient_id.is_(None), email_cond))
    if phone and phone.strip():
        raw_phone = phone.strip()
        clean_p = raw_phone.replace(" ", "").replace("-", "")
        digits_only = re.sub(r"\D", "", raw_phone)
        phone_conds = [Token.patient_phone == raw_phone, Token.patient_phone == clean_p]
        if digits_only and len(digits_only) >= 10:
            last10 = digits_only[-10:]
            phone_conds.append(Token.patient_phone.ilike(f"%{last10}%"))
        filter_conditions.append(or_(*phone_conds) if is_authenticated_owner else and_(Token.patient_id.is_(None), or_(*phone_conds)))

    if not filter_conditions:
        return []

    lookup_q = db.query(Token).filter(or_(*filter_conditions))
    if name and name.strip():
        clean_name = name.strip().lower()
        lookup_q = lookup_q.filter(
            or_(
                func.lower(Token.patient_name) == clean_name,
                func.lower(Token.patient_name).ilike(f"{clean_name} (%"),
            )
        )

    tokens = (
        lookup_q
        .order_by(
            Token.appointment_date.desc(),
            Token.created_at.desc()
        )
        .all()
    )

    # Auto-link unlinked tokens to authenticated patient
    if is_authenticated_owner and auth_pid:
        updated = False
        for token in tokens:
            if token.patient_id is None:
                token.patient_id = auth_pid
                updated = True
        if updated:
            try:
                db.commit()
            except Exception:
                db.rollback()

    results = []
    queue_cache = build_queue_status_cache(db, tokens)
    for token in tokens:
        d = token_to_dict(token)
        if not is_authenticated_owner:
            d.pop("notes", None)
            d.pop("diagnosis", None)
            d.pop("prescription", None)
            if d.get("patient_phone"):
                raw_p = str(d["patient_phone"])
                d["patient_phone"] = (raw_p[:2] + "****" + raw_p[-4:]) if len(raw_p) >= 6 else "****"
            if d.get("patient_email"):
                raw_e = str(d["patient_email"])
                if "@" in raw_e:
                    parts = raw_e.split("@")
                    d["patient_email"] = (parts[0][:2] + "***@" + parts[1])
        if token.status in ("waiting", "serving"):
            d.update(get_queue_status_for_token(db, token, cache=queue_cache))
        results.append(d)

    return results


@app.get("/patient/tokens/{token_id}")
def get_patient_single_token(
    token_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("patient")),
):
    patient_id = current_user["user_id"]
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient account not found.")

    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        raise HTTPException(status_code=404, detail="Token record not found.")

    if token.patient_id is not None and token.patient_id != patient_id:
        raise HTTPException(status_code=403, detail="You do not have permission to view this token.")

    if token.patient_id is None:
        is_match = False
        if patient.phone and token.patient_phone:
            clean_p = patient.phone.strip().replace(" ", "").replace("-", "")
            t_clean = str(token.patient_phone).strip().replace(" ", "").replace("-", "")
            if clean_p == t_clean or (len(clean_p) >= 10 and clean_p[-10:] == t_clean[-10:]):
                is_match = True
        if patient.email and token.patient_email and patient.email.strip().lower() == str(token.patient_email).strip().lower():
            is_match = True
        if not is_match:
            raise HTTPException(status_code=403, detail="You do not have permission to view this token.")
        # Auto-link unlinked token to this authenticated patient
        token.patient_id = patient_id
        try:
            db.commit()
        except Exception:
            db.rollback()

    d = token_to_dict(token)
    if token.status in ("waiting", "serving"):
        d.update(get_queue_status_for_token(db, token))
    return d


# ============================================================
# MEDICAL DOCUMENT UPLOAD & MANAGEMENT FOR TOKENS
# ============================================================

@app.post("/patient/tokens/{token_id}/documents")
@app.post("/tokens/{token_id}/documents")
async def upload_token_documents(
    token_id: int,
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    token: Optional[str] = Query(None),
):
    """
    Securely uploads one or multiple medical documents (PDF, JPG, JPEG, PNG) for a specific token.
    Validates token ownership, file magic bytes, file extensions, and file sizes.
    """
    current_user = get_document_auth_user(credentials, token, db=db)
    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        raise HTTPException(status_code=404, detail="Token record not found.")

    role = current_user.get("role")
    auth_user_id = current_user.get("user_id")

    if role == "patient":
        is_authorized = False
        if token.patient_id == auth_user_id:
            is_authorized = True
        elif token.patient_id is None:
            patient = db.query(Patient).filter(Patient.id == auth_user_id).first()
            if patient:
                p_phone = normalize_phone_last10(patient.phone)
                t_phone = normalize_phone_last10(token.patient_phone)
                if p_phone and t_phone and p_phone == t_phone:
                    is_authorized = True
                    token.patient_id = auth_user_id
                    db.commit()
                elif patient.email and token.patient_email and patient.email.strip().lower() == str(token.patient_email).strip().lower():
                    is_authorized = True
                    token.patient_id = auth_user_id
                    db.commit()
        if not is_authorized:
            raise HTTPException(status_code=403, detail="You do not have permission to upload documents for this token.")
    elif role == "hospital":
        if token.hospital_id != auth_user_id:
            raise HTTPException(status_code=403, detail="You do not have permission to upload documents for another hospital's token.")
        check_branch_entity_access(db, current_user, getattr(token, "branch_id", None))
    elif role != "admin":
        raise HTTPException(status_code=403, detail="Unauthorized.")

    if not files or len(files) == 0:
        raise HTTPException(status_code=400, detail="No files provided for upload.")

    uploaded_records = []
    for f in files:
        orig_name = f.filename or "medical_document"
        ext = os.path.splitext(orig_name)[1].lower()
        content_type = (f.content_type or "").lower()

        if ext not in ALLOWED_DOCUMENT_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=f"File '{orig_name}' has an unsupported format. Allowed types: PDF, JPG, JPEG, PNG."
            )

        content = await f.read()
        if not content or len(content) == 0:
            raise HTTPException(status_code=400, detail=f"File '{orig_name}' is empty.")

        if len(content) > MAX_DOCUMENT_SIZE:
            raise HTTPException(
                status_code=400,
                detail=f"File '{orig_name}' exceeds maximum allowed size of {MAX_DOCUMENT_SIZE // (1024 * 1024)}MB."
            )

        clean_ext = ext.lstrip(".")
        validate_file_magic_bytes(content, {clean_ext})

        unique_name = f"med_doc_{token.id}_{secrets.token_hex(12)}{ext}"
        detected_ct = content_type or (mimetypes.guess_type(orig_name)[0] or "application/octet-stream")
        sha = compute_sha256_bytes(content)

        try:
            store_object(BUCKET_MEDICAL_DOCS, unique_name, content, detected_ct, db=db)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to store document: {str(e)}")

        file_path = os.path.join(MEDICAL_DOCUMENTS_DIR, unique_name)
        try:
            with open(file_path, "wb") as out_f:
                out_f.write(content)
        except Exception:
            pass

        resolved_patient_id = token.patient_id or (auth_user_id if role == "patient" else None)

        resolved_org_id = getattr(token, "organization_id", None)
        resolved_branch_id = getattr(token, "branch_id", None)
        if resolved_org_id is None and token.hospital_id:
            h_row = db.query(Hospital).filter(Hospital.id == token.hospital_id).first()
            if h_row:
                org_row, pbr_row = ensure_hospital_org_and_primary_branch(db, h_row)
                resolved_org_id = org_row.id
                if resolved_branch_id is None:
                    resolved_branch_id = pbr_row.id

        doc = MedicalDocument(
            token_id=token.id,
            patient_id=resolved_patient_id,
            hospital_id=token.hospital_id,
            organization_id=resolved_org_id,
            branch_id=resolved_branch_id,
            original_filename=orig_name,
            stored_filename=unique_name,
            file_type=detected_ct,
            file_size=len(content),
            storage_bucket=BUCKET_MEDICAL_DOCS,
            storage_object_key=unique_name,
            file_sha256=sha,
            created_at=datetime.utcnow()
        )
        db.add(doc)
        db.flush()

        uploaded_records.append({
            "id": doc.id,
            "token_id": doc.token_id,
            "hospital_id": doc.hospital_id,
            "organization_id": doc.organization_id,
            "branch_id": doc.branch_id,
            "original_filename": doc.original_filename,
            "file_type": doc.file_type,
            "file_size": doc.file_size,
            "file_size_formatted": format_file_size(doc.file_size),
            "created_at": doc.created_at.isoformat()
        })

    db.commit()

    # Real-Time WebSocket broadcast (instant sync across website and mobile apps, branch-isolated)
    try:
        ev_org_id = getattr(token, "organization_id", None) or (uploaded_records[0].get("organization_id") if uploaded_records else None)
        ev_branch_id = getattr(token, "branch_id", None) or (uploaded_records[0].get("branch_id") if uploaded_records else None)
        broadcast_now(ws_manager.broadcast_document_event(
            event_type="document_uploaded",
            token_id=token.id,
            hospital_id=token.hospital_id,
            organization_id=ev_org_id,
            branch_id=ev_branch_id,
            patient_phone=token.patient_phone,
            documents=uploaded_records,
        ))
    except Exception as ws_err:
        logging.warning("Document upload WS broadcast skipped: %s", ws_err)

    return {
        "success": True,
        "message": f"Successfully uploaded {len(uploaded_records)} document(s).",
        "documents": uploaded_records
    }


@app.get("/patient/tokens/{token_id}/documents")
@app.get("/tokens/{token_id}/documents")
def get_token_documents(
    token_id: int,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    token: Optional[str] = Query(None),
):
    """Retrieves all medical documents uploaded for a specific token with verified authorization."""
    current_user = get_document_auth_user(credentials, token, db=db)
    token_record = db.query(Token).filter(Token.id == token_id).first()
    if not token_record:
        raise HTTPException(status_code=404, detail="Token record not found.")

    role = current_user.get("role")
    auth_user_id = current_user.get("user_id")

    if role == "patient":
        is_authorized = False
        if token_record.patient_id == auth_user_id:
            is_authorized = True
        elif token_record.patient_id is None:
            patient = db.query(Patient).filter(Patient.id == auth_user_id).first()
            if patient:
                p_phone = normalize_phone_last10(patient.phone)
                t_phone = normalize_phone_last10(token_record.patient_phone)
                if p_phone and t_phone and p_phone == t_phone:
                    is_authorized = True
                    token_record.patient_id = auth_user_id
                    db.commit()
                elif patient.email and token_record.patient_email and patient.email.strip().lower() == str(token_record.patient_email).strip().lower():
                    is_authorized = True
                    token_record.patient_id = auth_user_id
                    db.commit()
        if not is_authorized:
            raise HTTPException(status_code=403, detail="You do not have permission to view documents for this token.")
    elif role == "hospital":
        if token_record.hospital_id != auth_user_id:
            raise HTTPException(status_code=403, detail="You do not have permission to view documents for another hospital's token.")
        check_branch_entity_access(db, current_user, getattr(token_record, "branch_id", None))
    elif role != "admin":
        raise HTTPException(status_code=403, detail="Unauthorized.")

    docs = (
        db.query(MedicalDocument)
        .filter(MedicalDocument.token_id == token_id)
        .order_by(MedicalDocument.created_at.asc())
        .all()
    )

    return {
        "success": True,
        "token_id": token_id,
        "count": len(docs),
        "documents": [
            {
                "id": d.id,
                "token_id": d.token_id,
                "patient_id": d.patient_id,
                "hospital_id": d.hospital_id,
                "organization_id": getattr(d, "organization_id", None) or getattr(token_record, "organization_id", None),
                "branch_id": getattr(d, "branch_id", None) or getattr(token_record, "branch_id", None),
                "original_filename": d.original_filename,
                "file_type": d.file_type,
                "file_size": d.file_size,
                "file_size_formatted": format_file_size(d.file_size),
                "created_at": d.created_at.isoformat() if d.created_at else None
            }
            for d in docs
        ]
    }


@app.get("/patient/documents/{document_id}/download")
@app.get("/patient/documents/{document_id}/preview")
@app.get("/patient/documents/{document_id}")
def get_medical_document_file(
    document_id: int,
    preview: bool = Query(False),
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    token: Optional[str] = Query(None),
):
    """Allows authorized patients and hospitals to preview (inline) or download an uploaded medical document."""
    current_user = get_document_auth_user(credentials, token, db=db)
    doc = db.query(MedicalDocument).filter(MedicalDocument.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Medical document not found.")

    role = current_user.get("role")
    auth_user_id = current_user.get("user_id")

    if role == "patient":
        is_authorized = False
        if doc.patient_id is not None and doc.patient_id == auth_user_id:
            is_authorized = True
        elif doc.patient_id is None:
            token_record = db.query(Token).filter(Token.id == doc.token_id).first()
            patient = db.query(Patient).filter(Patient.id == auth_user_id).first()
            if token_record and patient:
                if token_record.patient_id == auth_user_id:
                    is_authorized = True
                    doc.patient_id = auth_user_id
                    db.commit()
                elif token_record.patient_id is None:
                    p_phone = normalize_phone_last10(patient.phone)
                    t_phone = normalize_phone_last10(token_record.patient_phone)
                    if p_phone and t_phone and p_phone == t_phone:
                        is_authorized = True
                        doc.patient_id = auth_user_id
                        token_record.patient_id = auth_user_id
                        db.commit()
                    elif patient.email and token_record.patient_email and patient.email.strip().lower() == str(token_record.patient_email).strip().lower():
                        is_authorized = True
                        doc.patient_id = auth_user_id
                        token_record.patient_id = auth_user_id
                        db.commit()
        if not is_authorized:
            raise HTTPException(status_code=403, detail="You do not have permission to access another patient's medical document.")
    elif role == "hospital":
        if doc.hospital_id != auth_user_id:
            raise HTTPException(status_code=403, detail="You do not have permission to access another hospital's patient document.")
        doc_bid = getattr(doc, "branch_id", None)
        if doc_bid is None and doc.token_id:
            t_ref = db.query(Token.branch_id).filter(Token.id == doc.token_id).first()
            doc_bid = t_ref[0] if t_ref else None
        check_branch_entity_access(db, current_user, doc_bid)
    elif role != "admin":
        raise HTTPException(status_code=403, detail="Unauthorized access.")

    safe_filename = os.path.basename(doc.stored_filename)
    disposition = "inline" if preview else "attachment"
    safe_disp_name = (doc.original_filename or safe_filename or "document").replace('"', "_")

    bucket = doc.storage_bucket or BUCKET_MEDICAL_DOCS
    obj_key = doc.storage_object_key or safe_filename
    try:
        fetched = fetch_object(bucket, obj_key, db=db, expected_sha256=doc.file_sha256)
    except ValueError as integrity_err:
        raise HTTPException(status_code=500, detail=str(integrity_err))

    if fetched:
        raw_bytes, stored_ct, _ = fetched
        return Response(
            content=raw_bytes,
            media_type=doc.file_type or stored_ct or "application/octet-stream",
            headers={"Content-Disposition": f'{disposition}; filename="{safe_disp_name}"'},
        )

    file_path = os.path.abspath(os.path.join(MEDICAL_DOCUMENTS_DIR, safe_filename))
    if not file_path.startswith(os.path.abspath(MEDICAL_DOCUMENTS_DIR)) or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Physical document file missing from storage.")

    # Opportunistic durable backfill on read
    try:
        with open(file_path, "rb") as disk_f:
            disk_bytes = disk_f.read()
        if disk_bytes:
            res = store_object(bucket, obj_key, disk_bytes, doc.file_type or "application/octet-stream", db=db)
            doc.storage_bucket = bucket
            doc.storage_object_key = obj_key
            doc.file_sha256 = res["sha256"]
            db.commit()
    except Exception:
        pass

    return FileResponse(
        path=file_path,
        media_type=doc.file_type or "application/octet-stream",
        filename=doc.original_filename,
        content_disposition_type=disposition
    )


@app.delete("/patient/documents/{document_id}")
def delete_medical_document(
    document_id: int,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    token: Optional[str] = Query(None),
):
    """Allows authorized patient or hospital to delete an uploaded document."""
    current_user = get_document_auth_user(credentials, token, db=db)
    doc = db.query(MedicalDocument).filter(MedicalDocument.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Medical document not found.")

    role = current_user.get("role")
    auth_user_id = current_user.get("user_id")

    if role == "patient":
        is_authorized = False
        if doc.patient_id is not None and doc.patient_id == auth_user_id:
            is_authorized = True
        elif doc.patient_id is None:
            token_record = db.query(Token).filter(Token.id == doc.token_id).first()
            patient = db.query(Patient).filter(Patient.id == auth_user_id).first()
            if token_record and patient:
                if token_record.patient_id == auth_user_id:
                    is_authorized = True
                elif token_record.patient_id is None:
                    if patient.phone and token_record.patient_phone and patient.phone.strip().replace(" ", "").replace("-", "") == str(token_record.patient_phone).strip().replace(" ", "").replace("-", ""):
                        is_authorized = True
                    elif patient.email and token_record.patient_email and patient.email.strip().lower() == str(token_record.patient_email).strip().lower():
                        is_authorized = True
        if not is_authorized:
            raise HTTPException(status_code=403, detail="You do not have permission to delete this document.")
    elif role == "hospital":
        if doc.hospital_id != auth_user_id:
            raise HTTPException(status_code=403, detail="You do not have permission to delete another hospital's document.")
        doc_bid = getattr(doc, "branch_id", None)
        if doc_bid is None and doc.token_id:
            t_ref = db.query(Token.branch_id).filter(Token.id == doc.token_id).first()
            doc_bid = t_ref[0] if t_ref else None
        check_branch_entity_access(db, current_user, doc_bid)
    elif role != "admin":
        raise HTTPException(status_code=403, detail="Unauthorized.")

    safe_filename = os.path.basename(doc.stored_filename)
    try:
        delete_object(
            bucket=doc.storage_bucket or BUCKET_MEDICAL_DOCS,
            object_key=doc.storage_object_key or safe_filename,
            db=db,
        )
    except Exception as e:
        logging.warning("Notice: could not delete durable storage object: %s", e)

    file_path = os.path.abspath(os.path.join(MEDICAL_DOCUMENTS_DIR, safe_filename))
    if file_path.startswith(os.path.abspath(MEDICAL_DOCUMENTS_DIR)) and os.path.exists(file_path):
        try:
            os.remove(file_path)
        except Exception as e:
            print("Notice: could not delete physical file:", e)

    t_id = doc.token_id
    h_id = doc.hospital_id
    d_id = doc.id
    tok_ctx = db.query(Token).filter(Token.id == t_id).first() if t_id else None
    ev_org_id = getattr(doc, "organization_id", None) or (getattr(tok_ctx, "organization_id", None) if tok_ctx else None)
    ev_branch_id = getattr(doc, "branch_id", None) or (getattr(tok_ctx, "branch_id", None) if tok_ctx else None)
    ev_patient_phone = getattr(tok_ctx, "patient_phone", None) if tok_ctx else None
    db.delete(doc)
    db.commit()

    # Real-Time WebSocket broadcast (instant sync across website and mobile apps, branch-isolated)
    try:
        broadcast_now(ws_manager.broadcast_document_event(
            event_type="document_deleted",
            token_id=t_id,
            hospital_id=h_id,
            organization_id=ev_org_id,
            branch_id=ev_branch_id,
            patient_phone=ev_patient_phone,
            document_id=d_id,
        ))
    except Exception as ws_err:
        logging.warning("Document delete WS broadcast skipped: %s", ws_err)

    return {"success": True, "message": "Document deleted successfully."}


@app.get("/patient/tokens-documents-batch")
def get_batch_token_documents(
    token_ids: str = Query(..., description="Comma-separated token IDs"),
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    token: Optional[str] = Query(None),
):
    """Fast batch retrieval of documents for authorized tokens."""
    try:
        ids = [int(tid.strip()) for tid in token_ids.split(",") if tid.strip().isdigit()]
    except Exception:
        ids = []

    if not ids:
        return {"success": True, "documents_by_token": {}}

    # Strictly enforce mandatory authentication on batch medical documents (QA-SEC-003)
    current_user = get_document_auth_user(credentials, token, db=db)
    if not current_user:
        raise HTTPException(
            status_code=401,
            detail="Authentication required: Please provide a valid authorization token to access medical documents."
        )

    role = current_user.get("role")
    auth_user_id = current_user.get("user_id")

    # Determine strictly authorized token IDs for caller
    authorized_token_ids = set()
    if role == "patient":
        patient = db.query(Patient).filter(Patient.id == auth_user_id).first()
        p_phone = normalize_phone_last10(patient.phone) if patient and patient.phone else None
        p_email = patient.email.strip().lower() if patient and patient.email else None

        matched_tokens = db.query(Token).filter(Token.id.in_(ids)).all()
        linked_any = False
        for t in matched_tokens:
            if t.patient_id == auth_user_id:
                authorized_token_ids.add(t.id)
            elif t.patient_id is None:
                if p_phone and t.patient_phone and normalize_phone_last10(t.patient_phone) == p_phone:
                    authorized_token_ids.add(t.id)
                    t.patient_id = auth_user_id
                    linked_any = True
                elif p_email and t.patient_email and str(t.patient_email).strip().lower() == p_email:
                    authorized_token_ids.add(t.id)
                    t.patient_id = auth_user_id
                    linked_any = True
        if linked_any:
            db.commit()

    elif role == "hospital":
        scoped_bid = resolve_hospital_branch_scope(db, current_user, None)
        tok_q = db.query(Token).filter(Token.id.in_(ids), Token.hospital_id == auth_user_id)
        if scoped_bid is not None:
            tok_q = tok_q.filter(Token.branch_id == int(scoped_bid))
        matched_tokens = tok_q.all()
        authorized_token_ids = {t.id for t in matched_tokens}

    elif role == "admin":
        authorized_token_ids = set(ids)

    else:
        raise HTTPException(status_code=403, detail="Unauthorized access to medical documents.")

    if not authorized_token_ids:
        return {"success": True, "documents_by_token": {}}

    query = db.query(MedicalDocument).filter(MedicalDocument.token_id.in_(authorized_token_ids))
    if role == "patient":
        query = query.filter(
            or_(
                MedicalDocument.patient_id == auth_user_id,
                MedicalDocument.token_id.in_(authorized_token_ids)
            )
        )
    elif role == "hospital":
        query = query.filter(MedicalDocument.hospital_id == auth_user_id)

    docs = query.order_by(MedicalDocument.created_at.asc()).all()

    grouped = {}
    for d in docs:
        tid_str = str(d.token_id)
        if tid_str not in grouped:
            grouped[tid_str] = []
        grouped[tid_str].append({
            "id": d.id,
            "token_id": d.token_id,
            "original_filename": d.original_filename,
            "file_type": d.file_type,
            "file_size": d.file_size,
            "file_size_formatted": format_file_size(d.file_size),
            "created_at": d.created_at.isoformat() if d.created_at else None
        })

    return {"success": True, "documents_by_token": grouped}


# ============================================================
# HOSPITAL TOKEN RETENTION: 90-DAY COMPLIANCE PURGE
# ============================================================

_LAST_PURGE_TIMES = {}  # hospital_id: datetime
_GLOBAL_LAST_PURGE = None

def purge_expired_hospital_tokens(db: Session, hospital_id: Optional[int] = None) -> int:
    """
    Healthcare Compliance & Data Hygiene:
    Automatically deletes hospital tokens and old sequence records older than 90 days.
    Throttled to run at most once every 24 hours per hospital to ensure ZERO-WAIT latency.
    """
    global _GLOBAL_LAST_PURGE
    now = datetime.utcnow()
    if hospital_id is not None:
        last = _LAST_PURGE_TIMES.get(hospital_id)
        if last and (now - last) < timedelta(hours=24):
            return 0
        _LAST_PURGE_TIMES[hospital_id] = now
    else:
        if _GLOBAL_LAST_PURGE and (now - _GLOBAL_LAST_PURGE) < timedelta(hours=24):
            return 0
        _GLOBAL_LAST_PURGE = now
    try:
        ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
        cutoff_date = (ist_now - timedelta(days=90)).date()
        cutoff_datetime = datetime.utcnow() - timedelta(days=90)

        query = db.query(Token).filter(
            or_(
                Token.appointment_date < cutoff_date,
                and_(Token.appointment_date.is_(None), Token.created_at < cutoff_datetime),
            )
        )
        if hospital_id is not None:
            query = query.filter(Token.hospital_id == hospital_id)

        deleted = query.delete(synchronize_session=False)

        # Also purge old sequences older than 90 days
        try:
            db.execute(
                text("DELETE FROM token_sequences WHERE appointment_date < :cutoff_date"),
                {"cutoff_date": cutoff_date}
            )
        except Exception as seq_err:
            logging.debug("token_sequences prune note: %s", seq_err)

        if deleted > 0:
            db.commit()
            logging.info(
                "Auto-deleted %d expired hospital token(s) older than 90 days (Cutoff: %s)",
                deleted,
                cutoff_date,
            )
        return deleted
    except Exception as exc:
        db.rollback()
        logging.warning("Error auto-purging 90-day expired hospital tokens: %s", exc)
        return 0


# ============================================================
# HOSPITAL - OWN TOKENS (ORDERED BY APPOINTMENT DATE & TOKEN NUMBER)
# ============================================================

@app.get("/hospital/tokens")
def get_hospital_tokens(
    date: Optional[str] = None,
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    hospital_id = current_user["user_id"]
    scoped_branch_id = resolve_hospital_branch_scope(db, current_user, branch_id)
    # 1. Automatic 90-day retention purge
    purge_expired_hospital_tokens(db, hospital_id=hospital_id)

    query = db.query(Token).filter(Token.hospital_id == hospital_id)
    if scoped_branch_id is not None:
        query = query.filter(_branch_filter_clause(db, Token, scoped_branch_id))

    if date:
        try:
            parsed_date = datetime.strptime(date.strip(), "%Y-%m-%d").date()
            query = query.filter(Token.appointment_date == parsed_date)
        except ValueError:
            pass

    # Stored and returned as per appointment date (newest first) and token number (ascending)
    tokens = (
        query.order_by(
            Token.appointment_date.desc(),
            Token.token_number.asc(),
        )
        .all()
    )

    return [
        token_to_dict(token)
        for token in tokens
    ]

# ============================================================
# NEXT PATIENT - HOSPITAL AUTHENTICATION REQUIRED
# ============================================================

@app.post("/hospital/walk-in-tokens")
@app.post("/walk-in-tokens")
@app.post("/walk-in-token")
@app.post("/tokens/walk-in")
def create_walk_in_token(
    data: WalkInTokenRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    authenticated_hospital_id = current_user["user_id"]

    hospital = (
        db.query(Hospital)
        .filter(Hospital.id == authenticated_hospital_id)
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=401,
            detail="Hospital account not found",
        )

    patient_name = data.patient_name.strip()
    department = data.department.strip()
    doctor_name = data.doctor.strip()

    if not patient_name or not (doctor_name or getattr(data, "doctor_id", None)):
        raise HTTPException(
            status_code=400,
            detail="Patient name and doctor are required",
        )

    scoped_branch_id = resolve_hospital_branch_scope(db, current_user, getattr(data, "branch_id", None))
    clean_doc_search = re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', doctor_name, flags=re.I).strip() if doctor_name else ""
    clean_dept_search = department.strip().lower()

    doctor = None
    if getattr(data, "doctor_id", None):
        dq_id = db.query(Doctor).filter(
            Doctor.id == int(data.doctor_id),
            Doctor.hospital_id == authenticated_hospital_id,
        )
        doctor = dq_id.first()

    if not doctor and clean_doc_search:
        dq1 = db.query(Doctor).filter(
            Doctor.hospital_id == authenticated_hospital_id,
            func.lower(Doctor.department) == clean_dept_search,
        )
        if scoped_branch_id is not None:
            dq1 = dq1.filter(_branch_filter_clause(db, Doctor, scoped_branch_id))
        doctor = dq1.filter(
            or_(
                func.lower(Doctor.name) == doctor_name.lower(),
                func.lower(Doctor.name) == clean_doc_search.lower(),
                Doctor.name.ilike(f"%{clean_doc_search}%")
            )
        ).first()

    if not doctor and clean_doc_search:
        dq2 = db.query(Doctor).filter(Doctor.hospital_id == authenticated_hospital_id)
        if scoped_branch_id is not None:
            dq2 = dq2.filter(_branch_filter_clause(db, Doctor, scoped_branch_id))
        doctor = dq2.filter(
            or_(
                func.lower(Doctor.name) == doctor_name.lower(),
                func.lower(Doctor.name) == clean_doc_search.lower(),
                Doctor.name.ilike(f"%{clean_doc_search}%")
            )
        ).first()

    if not doctor:
        raise HTTPException(
            status_code=404,
            detail=f"Doctor '{doctor_name}' not found in this hospital branch and department",
        )

    doc_branch_id = getattr(doctor, "branch_id", None)
    if doc_branch_id is not None:
        resolve_hospital_branch_scope(db, current_user, doc_branch_id)
    target_branch_id = doc_branch_id if doc_branch_id is not None else scoped_branch_id
    target_branch = None
    if target_branch_id is not None:
        target_branch = db.query(HospitalBranch).filter(
            HospitalBranch.id == int(target_branch_id),
            HospitalBranch.hospital_id == authenticated_hospital_id,
        ).first()
    if not target_branch:
        target_branch = db.query(HospitalBranch).filter(
            HospitalBranch.hospital_id == authenticated_hospital_id,
            HospitalBranch.is_active == True,
        ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).first()

    # Standardize to canonical doctor and department from database
    doctor_name = doctor.name
    department = doctor.department

    appointment_date = get_ist_today()

    # Check Daily Token Capacity Limit (isolated per doctor_id)
    hosp_limit = getattr(hospital, "daily_token_limit", None) or 100
    daily_cap = getattr(doctor, "daily_token_limit", None) or hosp_limit

    existing_active_tokens = (
        db.query(func.count(Token.id))
        .filter(
            Token.hospital_id == authenticated_hospital_id,
            Token.doctor_id == doctor.id,
            Token.appointment_date == appointment_date,
            Token.status != "cancelled",
        )
        .scalar() or 0
    )

    if existing_active_tokens >= daily_cap:
        raise HTTPException(
            status_code=400,
            detail=f"Daily patient capacity of {daily_cap} reached for Dr. {doctor_name} today. Update hospital daily capacity in settings if you wish to accept more walk-in patients.",
        )

    try:
        next_token_number = allocate_token_number(
            db=db,
            hospital_id=authenticated_hospital_id,
            department=department,
            doctor=doctor_name,
            appointment_date=appointment_date,
            doctor_id=doctor.id if doctor else None,
            branch_id=target_branch.id if target_branch else None,
        )

        notes_parts = []
        if getattr(data, "patient_phone", None) and str(data.patient_phone).strip():
            notes_parts.append(f"Phone: {str(data.patient_phone).strip()}")
        if getattr(data, "notes", None) and str(data.notes).strip():
            notes_parts.append(str(data.notes).strip())
        walkin_notes = " | ".join(notes_parts) if notes_parts else None

        phone_val = str(data.patient_phone).strip() if getattr(data, "patient_phone", None) and str(data.patient_phone).strip() else None
        matching_patient = None
        if phone_val:
            clean_p = phone_val.replace(" ", "").replace("-", "")
            digits_only = re.sub(r"\D", "", phone_val)
            last10 = digits_only[-10:] if len(digits_only) >= 10 else digits_only
            p_queries = [Patient.phone == phone_val, Patient.phone == clean_p]
            if last10:
                p_queries.append(Patient.phone.ilike(f"%{last10}%"))
            if clean_p.startswith("+91"):
                p_queries.append(Patient.phone == clean_p[3:])
            elif len(clean_p) == 10:
                p_queries.append(Patient.phone == f"+91{clean_p}")
            matching_patient = db.query(Patient).filter(or_(*p_queries)).first()

        # If not found by phone, fallback to unique full name match
        if not matching_patient and patient_name:
            clean_pname = patient_name.strip().lower()
            name_matches = db.query(Patient).filter(func.lower(Patient.full_name) == clean_pname).all()
            if len(name_matches) == 1:
                matching_patient = name_matches[0]

        if getattr(hospital, "is_deleted", False):
            raise HTTPException(
                status_code=400,
                detail="This hospital account has been deleted or deactivated. New walk-in registrations are disabled.",
            )

        # Determine walk-in token fee & payment collection status:
        # Walk-in registrations are completely separated from online payment collections
        fee_to_charge = 0
        pay_status = "not_required"

        token = Token(
            patient_id=matching_patient.id if matching_patient else None,
            patient_name=patient_name,
            patient_phone=phone_val or (matching_patient.phone if matching_patient else None),
            patient_email=matching_patient.email if matching_patient else None,
            hospital=hospital.name,
            hospital_id=authenticated_hospital_id,
            organization_id=getattr(hospital, "organization_id", None) or (getattr(target_branch, "organization_id", None) if target_branch else None),
            branch_id=target_branch.id if target_branch else None,
            branch_name=target_branch.branch_name if target_branch else None,
            department=department,
            doctor=doctor_name,
            doctor_id=doctor.id if doctor else None,
            room_number=doctor.room_number if doctor and doctor.room_number else None,
            token_number=next_token_number,
            appointment_date=appointment_date,
            platform=PLATFORM_NAME,
            booking_type="WALK_IN",
            token_fee=fee_to_charge,
            platform_fee=0,
            total_amount=fee_to_charge,
            payment_status=pay_status,
            commission_percentage=Decimal("0.00"),
            commission_amount=Decimal("0.00"),
            hospital_amount=Decimal("0.00"),
            status="waiting",
            notes=walkin_notes,
        )

        db.add(token)
        db.commit()
        db.refresh(token)
        token_payload = token_to_dict(token)
        tok_hosp_id = token.hospital_id
        tok_phone = token.patient_phone
        # Release request DB session before distributed WS persistence opens its own short session
        db.close()

        # Real-Time WebSocket broadcast (instant sync across website and mobile apps)
        try:
            broadcast_now(ws_manager.broadcast_token_event(
                event_type="token_booked",
                token_data=token_payload,
                hospital_id=tok_hosp_id,
                patient_phone=tok_phone,
            ))
        except Exception as ws_err:
            logging.warning("Walk-in token creation WS broadcast skipped: %s", ws_err)

        return {
            "success": True,
            "message": "Walk-in token created successfully",
            "token": token_payload,
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception as error:
        db.rollback()
        print("Walk-in token creation error:", str(error))
        raise HTTPException(
            status_code=500,
            detail="Unable to create walk-in token",
        )

@app.post("/next-patient")
def next_patient(
    hospital: Optional[str] = None,
    hospital_id: Optional[int] = None,
    branch_id: Optional[int] = None,
    department: Optional[str] = None,
    doctor: Optional[str] = None,
    doctor_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    authenticated_hospital_id = current_user["user_id"]

    hospital_object = (
        db.query(Hospital)
        .filter(Hospital.id == authenticated_hospital_id)
        .first()
    )

    if not hospital_object:
        raise HTTPException(
            status_code=401,
            detail="Hospital account not found",
        )

    if (
        hospital_id is not None
        and hospital_id != authenticated_hospital_id
    ):
        raise HTTPException(
            status_code=403,
            detail="You cannot access another hospital's queue",
        )

    if hospital and hospital != hospital_object.name:
        raise HTTPException(
            status_code=403,
            detail="Hospital does not match your account",
        )

    scoped_branch_id = resolve_hospital_branch_scope(db, current_user, branch_id)

    if not department or (not doctor and not doctor_id):
        raise HTTPException(
            status_code=400,
            detail="Department and doctor are required",
        )

    today = get_ist_today()

    cur_q = db.query(Token).filter(
        Token.hospital_id == authenticated_hospital_id,
        Token.department == department,
        Token.appointment_date == today,
        Token.status == "serving",
    )
    if scoped_branch_id is not None:
        cur_q = cur_q.filter(_branch_filter_clause(db, Token, scoped_branch_id))
    if doctor_id is not None:
        cur_q = cur_q.filter(Token.doctor_id == int(doctor_id))
    else:
        cur_q = cur_q.filter(Token.doctor == doctor)
    current = cur_q.first()

    if current:
        current.status = "completed"

    nxt_q = db.query(Token).filter(
        Token.hospital_id == authenticated_hospital_id,
        Token.department == department,
        Token.appointment_date == today,
        Token.status == "waiting",
    )
    if scoped_branch_id is not None:
        nxt_q = nxt_q.filter(_branch_filter_clause(db, Token, scoped_branch_id))
    if doctor_id is not None:
        nxt_q = nxt_q.filter(Token.doctor_id == int(doctor_id))
    else:
        nxt_q = nxt_q.filter(Token.doctor == doctor)
    next_token = nxt_q.order_by(Token.token_number.asc()).first()

    if not next_token:
        db.commit()
        raise HTTPException(
            status_code=404,
            detail="No waiting patients for today",
        )

    next_token.status = "serving"

    db.commit()
    db.refresh(next_token)

    return {
        "success": True,
        "message": (
            f"Token {next_token.token_number} "
            "is now being served"
        ),
        "token": {
            "id": next_token.id,
            "token_number": next_token.token_number,
            "patient_name": next_token.patient_name,
            "doctor": next_token.doctor,
            "department": next_token.department,
            "status": next_token.status,
            "booking_type": next_token.booking_type,
        },
    }


# ============================================================
# COMPLETE TOKEN - HOSPITAL AUTHENTICATION REQUIRED
# ============================================================
class UpdateTokenNumberRequest(BaseModel):
    token_number: int


@app.put("/tokens/{token_id}/number")
def update_token_number(
    token_id: int,
    data: UpdateTokenNumberRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    hospital_id = current_user["user_id"]

    if data.token_number <= 0:
        raise HTTPException(
            status_code=400,
            detail="Token number must be a positive integer",
        )

    token = (
        db.query(Token)
        .filter(
            Token.id == token_id,
            Token.hospital_id == hospital_id,
        )
        .first()
    )

    if not token:
        raise HTTPException(
            status_code=404,
            detail="Token not found",
        )

    resolve_hospital_branch_scope(db, current_user, getattr(token, "branch_id", None))

    if token.status not in ("waiting", "serving"):
        raise HTTPException(
            status_code=400,
            detail="Only waiting or serving tokens can be changed",
        )

    dup_q = db.query(Token).filter(
        Token.hospital_id == hospital_id,
        Token.appointment_date == token.appointment_date,
        Token.token_number == data.token_number,
        Token.id != token.id,
    )
    if getattr(token, "doctor_id", None):
        dup_q = dup_q.filter(Token.doctor_id == token.doctor_id)
    else:
        dup_q = dup_q.filter(Token.department == token.department, Token.doctor == token.doctor)
        if getattr(token, "branch_id", None) is not None:
            dup_q = dup_q.filter(Token.branch_id == token.branch_id)
    duplicate = dup_q.first()

    if duplicate:
        raise HTTPException(
            status_code=409,
            detail="This token number is already assigned for this doctor on this date",
        )

    token.token_number = data.token_number

    # Keep the shared online/offline token sequence updated (strictly branch-isolated).
    tok_bid = getattr(token, "branch_id", None)
    tok_did = getattr(token, "doctor_id", None)
    for_update_sql = "FOR UPDATE" if (db.bind and db.bind.dialect.name == "postgresql") else ""
    if tok_did:
        upd = db.execute(
            text(f"""
                SELECT last_token_number FROM token_sequences
                WHERE hospital_id = :h_id AND appointment_date = :dt
                  AND doctor_id = :d_id
                  AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id)
                LIMIT 1 {for_update_sql}
            """),
            {"h_id": hospital_id, "b_id": tok_bid, "d_id": tok_did, "dt": token.appointment_date},
        ).first()
        if upd:
            next_num = max(int(upd[0] or 0), int(data.token_number))
            db.execute(
                text("""
                    UPDATE token_sequences
                    SET last_token_number = :tok_num,
                        branch_id = COALESCE(branch_id, :b_id)
                    WHERE hospital_id = :h_id AND appointment_date = :dt
                      AND doctor_id = :d_id
                      AND (:b_id IS NULL OR branch_id IS NULL OR branch_id = :b_id)
                """),
                {"h_id": hospital_id, "b_id": tok_bid, "d_id": tok_did, "dt": token.appointment_date, "tok_num": next_num},
            )
        else:
            db.execute(
                text("""
                    INSERT INTO token_sequences (hospital_id, branch_id, doctor_id, department, doctor, appointment_date, last_token_number)
                    VALUES (:h_id, :b_id, :d_id, :dept, :doc, :dt, :tok_num)
                """),
                {"h_id": hospital_id, "b_id": tok_bid, "d_id": tok_did, "dept": token.department, "doc": token.doctor, "dt": token.appointment_date, "tok_num": data.token_number},
            )
    else:
        doc_norm = re.sub(r'^(dr\.|dr|mr\.|mr)\s*', '', (token.doctor or "").strip(), flags=re.I).strip() or (token.doctor or "").strip()
        upd = db.execute(
            text(f"""
                SELECT last_token_number FROM token_sequences
                WHERE hospital_id = :h_id AND appointment_date = :dt
                  AND doctor_id IS NULL
                  AND ((:b_id IS NOT NULL AND branch_id = :b_id) OR (:b_id IS NULL AND branch_id IS NULL))
                  AND (LOWER(TRIM(doctor)) = :d_norm OR LOWER(TRIM(doctor)) = :d_raw)
                LIMIT 1 {for_update_sql}
            """),
            {"h_id": hospital_id, "b_id": tok_bid, "dt": token.appointment_date, "d_norm": doc_norm.lower(), "d_raw": (token.doctor or "").strip().lower()},
        ).first()
        if upd:
            next_num = max(int(upd[0] or 0), int(data.token_number))
            db.execute(
                text("""
                    UPDATE token_sequences
                    SET last_token_number = :tok_num
                    WHERE hospital_id = :h_id AND appointment_date = :dt
                      AND doctor_id IS NULL
                      AND ((:b_id IS NOT NULL AND branch_id = :b_id) OR (:b_id IS NULL AND branch_id IS NULL))
                      AND (LOWER(TRIM(doctor)) = :d_norm OR LOWER(TRIM(doctor)) = :d_raw)
                """),
                {"h_id": hospital_id, "b_id": tok_bid, "dt": token.appointment_date, "d_norm": doc_norm.lower(), "d_raw": (token.doctor or "").strip().lower(), "tok_num": next_num},
            )
        else:
            db.execute(
                text("""
                    INSERT INTO token_sequences (hospital_id, branch_id, doctor_id, department, doctor, appointment_date, last_token_number)
                    VALUES (:h_id, :b_id, NULL, :dept, :doc, :dt, :tok_num)
                """),
                {"h_id": hospital_id, "b_id": tok_bid, "dept": token.department, "doc": doc_norm, "dt": token.appointment_date, "tok_num": data.token_number},
            )

    db.commit()
    db.refresh(token)

    return {
        "success": True,
        "message": "Token number updated successfully",
        "token": token_to_dict(token),
    }


class CompleteTokenRequest(BaseModel):
    diagnosis: Optional[str] = None
    prescription: Optional[str] = None
    notes: Optional[str] = None


def build_queue_status_cache(db: Session, tokens: list) -> dict:
    """Preloads hospitals, doctors, weekly schedules, and date exceptions in batch
    for sub-second queue status computation across all tokens."""
    if not tokens:
        return {"hospitals": {}, "doctors": {}, "exceptions": {}, "weekly": {}, "serving": {}, "waiting_tokens": {}}

    now_utc = datetime.utcnow()
    now_ist = now_utc + timedelta(hours=5, minutes=30)
    today_ist = now_ist.date()

    h_ids = {t.hospital_id for t in tokens if getattr(t, "hospital_id", None)}
    d_ids = {t.doctor_id for t in tokens if getattr(t, "doctor_id", None)}

    hosps = {h.id: h for h in db.query(Hospital).filter(Hospital.id.in_(h_ids)).all()} if h_ids else {}
    docs = {d.id: d for d in db.query(Doctor).filter(Doctor.id.in_(d_ids)).all()} if d_ids else {}

    weekly = {}
    for d_id in d_ids:
        for day in range(7):
            weekly[(d_id, day)] = None
    if d_ids:
        weekly_list = db.query(DoctorWeeklySchedule).filter(DoctorWeeklySchedule.doctor_id.in_(d_ids)).all()
        for ws in weekly_list:
            weekly[(ws.doctor_id, ws.weekday)] = ws

    exceptions = {}
    for t in tokens:
        if getattr(t, "doctor_id", None):
            exceptions[(t.doctor_id, t.appointment_date)] = None
    if d_ids:
        exc_list = db.query(DoctorScheduleException).filter(
            DoctorScheduleException.doctor_id.in_(d_ids),
            DoctorScheduleException.exception_date >= today_ist
        ).all()
        for e in exc_list:
            exceptions[(e.doctor_id, e.exception_date)] = e

    cache = {
        "hospitals": hosps,
        "doctors": {},
        "exceptions": exceptions,
        "weekly": weekly,
        "serving": {},
        "waiting_tokens": {},
    }
    for d in docs.values():
        cache["doctors"][(d.hospital_id, d.id, d.name)] = d
        cache["doctors"][(d.hospital_id, d.id, None)] = d
        cache["doctors"][(d.hospital_id, None, d.name)] = d

    return cache


def get_queue_status_for_token(db: Session, token: Token, cache: Optional[dict] = None) -> dict:
    """Calculates scheduled appointment time and real-time live ETA based on hospital opening hours,
    doctor consultation schedule, appointment date, token sequence number, and live queue status.
    Optimized with request-scoped memoization and fast-path indexing for sub-millisecond execution."""
    if not token or not getattr(token, "appointment_date", None) or not getattr(token, "hospital_id", None):
        return {}

    if cache is None:
        cache = {
            "hospitals": {},
            "doctors": {},
            "exceptions": {},
            "weekly": {},
            "serving": {},
            "waiting_tokens": {},
        }

    try:
        now_utc = datetime.utcnow()
        now_ist = now_utc + timedelta(hours=5, minutes=30)
        today_ist = now_ist.date()

        # 1. Hospital Operating Hours (Memoized)
        h_id = token.hospital_id
        if h_id not in cache["hospitals"]:
            cache["hospitals"][h_id] = db.query(Hospital).filter(Hospital.id == h_id).first()
        hospital = cache["hospitals"][h_id]
        hosp_open = (getattr(hospital, "opening_time", None) or "09:00").strip()
        hosp_close = (getattr(hospital, "closing_time", None) or "21:00").strip()
        hosp_hours_12h = f"{format_time_12h(hosp_open)} - {format_time_12h(hosp_close)}"

        # 2. Doctor Consultation Hours & Leave Status (Memoized)
        doc_key = (h_id, getattr(token, "doctor_id", None), token.doctor)
        if doc_key not in cache["doctors"]:
            doc = None
            if getattr(token, "doctor_id", None):
                doc = db.query(Doctor).filter(Doctor.id == token.doctor_id).first()
            if not doc and token.doctor and h_id:
                doc = db.query(Doctor).filter(Doctor.hospital_id == h_id, Doctor.name == token.doctor).first()
            cache["doctors"][doc_key] = doc
        doctor = cache["doctors"][doc_key]

        doc_start = None
        doc_end = None
        consultation_duration = 15  # standard minutes per patient
        is_doctor_on_leave = False
        leave_reason = None

        if doctor:
            # Check schedule exception for appointment_date (Memoized)
            exc_key = (doctor.id, token.appointment_date)
            if exc_key not in cache["exceptions"]:
                cache["exceptions"][exc_key] = db.query(DoctorScheduleException).filter(
                    DoctorScheduleException.doctor_id == doctor.id,
                    DoctorScheduleException.exception_date == token.appointment_date
                ).first()
            exc = cache["exceptions"][exc_key]
            if exc:
                if exc.is_closed:
                    is_doctor_on_leave = True
                    leave_reason = exc.reason
                if exc.start_time:
                    doc_start = exc.start_time
                if exc.end_time:
                    doc_end = exc.end_time
                if exc.consultation_minutes:
                    consultation_duration = exc.consultation_minutes

            # Check weekly schedule (Memoized)
            if not doc_start and getattr(token, "appointment_date", None):
                weekday = token.appointment_date.weekday()
                week_key = (doctor.id, weekday)
                if week_key not in cache["weekly"]:
                    cache["weekly"][week_key] = db.query(DoctorWeeklySchedule).filter(
                        DoctorWeeklySchedule.doctor_id == doctor.id,
                        DoctorWeeklySchedule.weekday == weekday
                    ).first()
                ws = cache["weekly"][week_key]
                if ws and ws.is_working and ws.start_time:
                    doc_start = ws.start_time
                    doc_end = ws.end_time
                    if ws.consultation_minutes:
                        consultation_duration = ws.consultation_minutes

            if not doc_start:
                doc_start = doctor.start_time
                doc_end = doctor.end_time

        effective_start = doc_start or hosp_open or "09:00"
        effective_end = doc_end or hosp_close or "21:00"
        doc_hours_12h = f"{format_time_12h(effective_start)} - {format_time_12h(effective_end)}"

        # 3. Base Scheduled Time: start_time + (token_number - 1) * consultation_duration
        token_num = max(1, token.token_number or 1)
        try:
            sh_parts = [int(p) for p in effective_start[:5].split(":")]
            start_h, start_m = sh_parts[0], sh_parts[1]
        except Exception:
            start_h, start_m = 9, 0

        sched_total_mins = start_h * 60 + start_m + (token_num - 1) * consultation_duration
        sched_h = (sched_total_mins // 60) % 24
        sched_m = sched_total_mins % 60
        scheduled_time_12h = datetime.strptime(f"{sched_h:02d}:{sched_m:02d}", "%H:%M").strftime("%I:%M %p").lstrip("0")

        # 4. Live Queue Status - Only active for today's consultations
        if token.appointment_date == today_ist:
            t_bid = getattr(token, "branch_id", None)
            queue_key = (token.hospital_id, t_bid, getattr(doctor, "id", None) or token.doctor or token.department, today_ist)
            if queue_key not in cache["serving"]:
                q = db.query(Token).filter(
                    Token.hospital_id == token.hospital_id,
                    Token.appointment_date == today_ist,
                )
                if t_bid is not None:
                    q = q.filter(Token.branch_id == t_bid)
                if doctor:
                    q = q.filter(Token.doctor_id == doctor.id)
                elif token.doctor:
                    q = q.filter(Token.doctor == token.doctor)
                elif token.department:
                    q = q.filter(Token.department == token.department)

                serving_tok = q.filter(Token.status == "serving").order_by(Token.token_number.desc()).first()
                cache["serving"][queue_key] = serving_tok.token_number if serving_tok else None

                waiting_numbers = [tn for (tn,) in q.filter(Token.status == "waiting").with_entities(Token.token_number).all()]
                cache["waiting_tokens"][queue_key] = sorted(waiting_numbers)

            serving_number = cache["serving"][queue_key]
            waiting_list = cache["waiting_tokens"].get(queue_key, [])
            tokens_ahead = sum(1 for tn in waiting_list if tn < token_num)

            wait_mins = tokens_ahead * consultation_duration
            curr_mins = now_ist.hour * 60 + now_ist.minute
            start_mins = start_h * 60 + start_m
            if curr_mins >= start_mins or serving_number:
                live_eta_dt = now_ist + timedelta(minutes=wait_mins + (5 if serving_number else 0))
                estimated_time_12h = live_eta_dt.strftime("%I:%M %p").lstrip("0")
            else:
                estimated_time_12h = scheduled_time_12h
        else:
            serving_number = None
            tokens_ahead = 0
            wait_mins = 0
            estimated_time_12h = scheduled_time_12h

        return {
            "currently_serving_token": serving_number,
            "tokens_ahead": tokens_ahead,
            "estimated_wait_minutes": wait_mins,
            "scheduled_time_12h": scheduled_time_12h,
            "estimated_time_12h": estimated_time_12h,
            "is_your_turn": token.status == "serving",
            "hospital_operating_hours": hosp_hours_12h,
            "doctor_consultation_hours": doc_hours_12h,
            "doctor_on_leave": is_doctor_on_leave,
            "leave_reason": leave_reason,
            "doctor_room_number": getattr(doctor, "room_number", None) if doctor else getattr(token, "room_number", None),
            "doctor_is_available": getattr(doctor, "is_available", True) if doctor else True,
        }
    except Exception as err:
        import logging
        logging.warning("Error calculating queue status: %s", err)
        return {
            "currently_serving_token": None,
            "tokens_ahead": 0,
            "estimated_wait_minutes": 0,
            "scheduled_time_12h": None,
            "estimated_time_12h": None,
            "is_your_turn": token.status == "serving",
            "hospital_operating_hours": "09:00 AM - 09:00 PM",
            "doctor_consultation_hours": "09:00 AM - 05:00 PM",
            "doctor_on_leave": False,
            "leave_reason": None,
        }


@app.put("/tokens/{token_id}/call")
def call_token(
    token_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    token = (
        db.query(Token)
        .filter(
            Token.id == token_id,
            Token.hospital_id == current_user["user_id"],
        )
        .first()
    )

    if not token:
        raise HTTPException(
            status_code=404,
            detail="Token not found",
        )

    resolve_hospital_branch_scope(db, current_user, getattr(token, "branch_id", None))

    # When calling/recalling this token, manage any existing serving token for the same doctor within the same branch
    other_q = db.query(Token).filter(
        Token.hospital_id == current_user["user_id"],
        Token.status == "serving",
        Token.id != token.id,
    )
    if getattr(token, "doctor_id", None):
        other_q = other_q.filter(Token.doctor_id == token.doctor_id)
    else:
        other_q = other_q.filter(Token.doctor == token.doctor)
        if getattr(token, "branch_id", None) is not None:
            other_q = other_q.filter(Token.branch_id == token.branch_id)
    other_serving = other_q.all()
    for other in other_serving:
        # If recalling an earlier token, revert higher token number to waiting so it is not lost
        other_num = other.token_number or 0
        curr_num = token.token_number or 0
        if other_num > curr_num:
            other.status = "waiting"
        else:
            other.status = "completed"
            if not other.completed_at:
                other.completed_at = datetime.utcnow()

    token.status = "serving"
    token.called_at = datetime.utcnow()

    db.commit()
    db.refresh(token)

    # Real-Time WebSocket broadcast (instant sync across website and mobile apps)
    try:
        broadcast_now(ws_manager.broadcast_token_event(
            event_type="token_called",
            token_data=token_to_dict(token),
            hospital_id=token.hospital_id,
            patient_phone=token.patient_phone,
        ))
    except Exception as ws_err:
        logging.warning("Token call WS broadcast skipped: %s", ws_err)

    return {
        "success": True,
        "message": f"Token #{token.token_number} called into consultation",
        "token": token_to_dict(token),
    }


def public_queue_token_dict(token: Token) -> dict:
    """Sanitized public DTO for queue display TV and kiosks - strictly excludes PII and clinical diagnosis."""
    return {
        "id": token.id,
        "token_number": token.token_number,
        "patient_name": mask_patient_name(token.patient_name),
        "hospital": token.hospital,
        "hospital_id": token.hospital_id,
        "department": token.department,
        "doctor": token.doctor,
        "room_number": getattr(token, "room_number", None),
        "doctor_room_number": getattr(token, "room_number", None),
        "status": token.status,
        "appointment_date": (
            str(token.appointment_date)
            if getattr(token, "appointment_date", None)
            else None
        ),
        "created_at": (
            token.created_at.isoformat()
            if token.created_at
            else None
        ),
        "called_at": (
            token.called_at.isoformat()
            if getattr(token, "called_at", None)
            else None
        ),
        "completed_at": (
            token.completed_at.isoformat()
            if getattr(token, "completed_at", None)
            else None
        ),
    }


def public_token_live_status(token: Token, db: Session) -> dict:
    """Returns safe, minimal status for live waiting tracking without exposing personal medical records."""
    d = public_queue_token_dict(token)
    if token.status in ("waiting", "serving"):
        d.update(get_queue_status_for_token(db, token))
    return d


@app.get("/tokens/{token_id}/live-status")
@app.get("/tokens/{token_id}")
def get_token_live_status(
    token_id: int,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
    token: Optional[str] = Query(None),
):
    token_record = db.query(Token).filter(Token.id == token_id).first()
    if not token_record:
        raise HTTPException(status_code=404, detail="Token not found")

    # Authorize caller for full private medical details
    is_authorized = False
    current_user = get_optional_auth_user(credentials, token, db=db)

    if current_user:
        role = current_user.get("role")
        user_id = current_user.get("user_id")
        if role == "admin":
            is_authorized = True
        elif role == "hospital":
            if token_record.hospital_id != user_id:
                raise HTTPException(status_code=403, detail="Unauthorized access to another hospital's token.")
            check_branch_entity_access(db, current_user, getattr(token_record, "branch_id", None), org_wide_owner_only=False)
            is_authorized = True
        elif role == "patient":
            if token_record.patient_id == user_id:
                is_authorized = True
            elif token_record.patient_id is None:
                pat = db.query(Patient).filter(Patient.id == user_id).first()
                if pat:
                    p_phone = normalize_phone_last10(pat.phone)
                    t_phone = normalize_phone_last10(token_record.patient_phone)
                    if p_phone and t_phone and p_phone == t_phone:
                        is_authorized = True
                    elif pat.email and token_record.patient_email and pat.email.strip().lower() == str(token_record.patient_email).strip().lower():
                        is_authorized = True

    if is_authorized:
        d = token_to_dict(token_record)
        if token_record.status in ("waiting", "serving"):
            d.update(get_queue_status_for_token(db, token_record))
        return d

    # For unauthenticated or public visitors, return strictly sanitized live queue status (Zero PII/Clinical leak)
    return public_token_live_status(token_record, db)


@app.get("/hospitals/{hospital_id}/live-queue")
def get_hospital_live_queue(
    hospital_id: int,
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    # Periodic 90-day retention cleanup
    purge_expired_hospital_tokens(db, hospital_id=hospital_id)

    # Local today's date in IST (+5:30)
    today = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    today_start = datetime(today.year, today.month, today.day, 0, 0, 0)
    today_end = datetime(today.year, today.month, today.day, 23, 59, 59)

    lq = db.query(Token).filter(
        Token.hospital_id == hospital_id,
        or_(
            Token.appointment_date == today,
            and_(Token.appointment_date.is_(None), Token.created_at >= today_start, Token.created_at <= today_end),
        ),
    )
    if branch_id is not None:
        lq = lq.filter(Token.branch_id == int(branch_id))
    today_tokens = lq.order_by(Token.token_number.asc()).all()

    # Fallback to recent tokens if date match is empty (avoids blank TV on boundary dates)
    if not today_tokens:
        fb_q = db.query(Token).filter(Token.hospital_id == hospital_id)
        if branch_id is not None:
            fb_q = fb_q.filter(Token.branch_id == int(branch_id))
        today_tokens = (
            fb_q.order_by(Token.id.desc())
            .limit(50)
            .all()
        )
        today_tokens = sorted(today_tokens, key=lambda t: t.token_number)

    serving_tokens = sorted(
        [public_queue_token_dict(t) for t in today_tokens if t.status == "serving"],
        key=lambda t: (t.get("called_at") or "", t.get("token_number") or 0),
        reverse=True,
    )
    waiting_tokens = [
        public_queue_token_dict(t) for t in today_tokens if t.status == "waiting"
    ]
    completed_tokens = sorted(
        [public_queue_token_dict(t) for t in today_tokens if t.status == "completed"],
        key=lambda t: (t.get("completed_at") or t.get("called_at") or t.get("created_at") or "", t.get("token_number") or 0),
        reverse=True,
    )

    branch_obj = None
    if branch_id is not None:
        branch_obj = db.query(HospitalBranch).filter(
            HospitalBranch.id == int(branch_id),
            HospitalBranch.hospital_id == hospital_id,
        ).first()

    return {
        "success": True,
        "hospital_id": hospital.id,
        "branch_id": branch_id,
        "branch_name": branch_obj.branch_name if branch_obj else None,
        "branch_city": branch_obj.city if branch_obj else None,
        "branch_address": branch_obj.address if branch_obj else None,
        "hospital_name": hospital.name,
        "hospital_city": branch_obj.city if branch_obj else hospital.city,
        "appointment_date": str(today),
        "stats": {
            "total_today": len(today_tokens),
            "completed": len(completed_tokens),
            "serving": len(serving_tokens),
            "waiting": len(waiting_tokens),
        },
        "currently_serving": serving_tokens,
        "upcoming_waiting": waiting_tokens[:20],
        "previous_patients": completed_tokens[:10],
        "recently_completed": completed_tokens[:10],
    }
@app.put("/tokens/{token_id}/complete")
def complete_token(
    token_id: int,
    data: Optional[CompleteTokenRequest] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    token = (
        db.query(Token)
        .filter(
            Token.id == token_id,
            Token.hospital_id == current_user["user_id"],
        )
        .first()
    )

    if not token:
        raise HTTPException(
            status_code=404,
            detail="Token not found",
        )

    resolve_hospital_branch_scope(db, current_user, getattr(token, "branch_id", None))

    token.status = "completed"
    token.completed_at = datetime.utcnow()

    if data:
        if data.diagnosis:
            token.diagnosis = data.diagnosis.strip()
        if data.prescription:
            token.prescription = data.prescription.strip()
        if data.notes:
            token.notes = data.notes.strip()

    db.commit()
    db.refresh(token)

    # Real-Time WebSocket broadcast (instant sync across website and mobile apps)
    try:
        broadcast_now(ws_manager.broadcast_token_event(
            event_type="token_completed",
            token_data=token_to_dict(token),
            hospital_id=token.hospital_id,
            patient_phone=token.patient_phone,
        ))
    except Exception as ws_err:
        logging.warning("Token complete WS broadcast skipped: %s", ws_err)

    return {
        "success": True,
        "message": "Token completed successfully",
        "token": token_to_dict(token),
    }


@app.put("/tokens/{token_id}/skip")
def skip_token(
    token_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    """Marks a patient token as skipped when they do not answer consultation call."""
    token = (
        db.query(Token)
        .filter(
            Token.id == token_id,
            Token.hospital_id == current_user["user_id"],
        )
        .first()
    )

    if not token:
        raise HTTPException(
            status_code=404,
            detail="Token not found",
        )

    resolve_hospital_branch_scope(db, current_user, getattr(token, "branch_id", None))

    token.status = "skipped"
    ist_time = (datetime.utcnow() + timedelta(hours=5, minutes=30)).strftime("%I:%M %p")
    token.notes = ((token.notes + " | ") if token.notes else "") + f"Skipped consultation at {ist_time}"

    db.commit()
    db.refresh(token)

    # Real-Time WebSocket broadcast (instant sync across website and mobile apps)
    try:
        broadcast_now(ws_manager.broadcast_token_event(
            event_type="token_skipped",
            token_data=token_to_dict(token),
            hospital_id=token.hospital_id,
            patient_phone=token.patient_phone,
        ))
    except Exception as ws_err:
        logging.warning("Token skip WS broadcast skipped: %s", ws_err)

    return {
        "success": True,
        "message": f"Token #{token.token_number} skipped successfully",
        "token": token_to_dict(token),
    }
# ============================================================
# PLATFORM CONTACT & SETTINGS
# ============================================================

class PlatformContactUpdateRequest(BaseModel):
    business_name: str | None = None
    platform_fee: int | None = None
    commission_percentage: Union[float, str, None] = None
    banner_ad_fee: float | None = None
    video_ad_fee: float | None = None
    ad_duration_days: int | None = None
    support_email: str | None = None
    support_phone: str | None = None
    operating_address: str | None = None
    grievance_officer: str | None = None
    grievance_email: str | None = None
    working_hours: str | None = None


def get_or_create_contact_settings(db: Session) -> PlatformContact:
    contact = db.query(PlatformContact).first()
    if not contact:
        contact = PlatformContact(
            business_name="Q-Arovia Healthcare Technologies",
            support_email="qaroviahealthcare@gmail.com",
            support_phone="+91 98765 43210",
            operating_address="Bhubaneswar / Cuttack, Odisha, India - 751024",
            grievance_officer="Rajesh Mangaraj",
            grievance_email="qaroviahealthcare@gmail.com",
            working_hours="Mon - Sat: 9:00 AM - 7:00 PM IST",
            platform_fee=PLATFORM_FEE,
            commission_percentage=10.00,
            banner_ad_fee=999.0,
            video_ad_fee=1999.0,
            ad_duration_days=30,
        )
        db.add(contact)
        db.commit()
        db.refresh(contact)
    return contact


@app.get("/platform/fee")
def get_platform_fee_public(db: Session = Depends(get_db)):
    fee = get_current_platform_fee(db)
    return {"success": True, "platform_fee": fee}


@app.get("/api/ad-pricing")
@app.get("/admin/ad-pricing")
def get_ad_pricing(db: Session = Depends(get_db)):
    """Public and admin endpoint returning dynamic fees for Banner Ads and Video Spotlight Ads."""
    contact = get_or_create_contact_settings(db)
    return {
        "success": True,
        "banner_ad_fee": float(getattr(contact, "banner_ad_fee", 999.0) or 999.0),
        "video_ad_fee": float(getattr(contact, "video_ad_fee", 1999.0) or 1999.0),
        "ad_duration_days": int(getattr(contact, "ad_duration_days", 30) or 30),
    }


class AdPricingUpdateRequest(BaseModel):
    banner_ad_fee: Optional[float] = None
    video_ad_fee: Optional[float] = None
    ad_duration_days: Optional[int] = None


@app.put("/admin/ad-pricing")
def update_ad_pricing(
    data: AdPricingUpdateRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Admin-only endpoint to update Banner and Video ad rates dynamically."""
    contact = get_or_create_contact_settings(db)
    changes = []
    if data.banner_ad_fee is not None and data.banner_ad_fee >= 0:
        contact.banner_ad_fee = float(data.banner_ad_fee)
        changes.append(f"Banner: ₹{contact.banner_ad_fee}")
    if data.video_ad_fee is not None and data.video_ad_fee >= 0:
        contact.video_ad_fee = float(data.video_ad_fee)
        changes.append(f"Video: ₹{contact.video_ad_fee}")
    if data.ad_duration_days is not None and data.ad_duration_days > 0:
        contact.ad_duration_days = int(data.ad_duration_days)
        changes.append(f"Duration: {contact.ad_duration_days} days")

    contact.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(contact)

    log_admin_action(
        db,
        current_user.get("email", "admin"),
        "UPDATE_AD_PRICING",
        target_type="SETTING",
        target_id="ad_pricing",
        details="; ".join(changes) if changes else "No changes applied"
    )

    return {
        "success": True,
        "message": "Advertisement pricing updated successfully.",
        "pricing": {
            "banner_ad_fee": contact.banner_ad_fee,
            "video_ad_fee": contact.video_ad_fee,
            "ad_duration_days": contact.ad_duration_days,
        }
    }


@app.get("/platform/contact")
@app.get("/admin/contact")
@app.get("/admin/contact-settings")
def get_platform_contact(db: Session = Depends(get_db)):
    contact = get_or_create_contact_settings(db)
    return {
        "success": True,
        "business_name": contact.business_name,
        "support_email": contact.support_email,
        "support_phone": contact.support_phone,
        "operating_address": contact.operating_address,
        "grievance_officer": contact.grievance_officer,
        "grievance_email": contact.grievance_email,
        "working_hours": contact.working_hours,
        "platform_fee": getattr(contact, "platform_fee", PLATFORM_FEE),
        "commission_percentage": float(getattr(contact, "commission_percentage", 10.0) or 10.0),
        "banner_ad_fee": float(getattr(contact, "banner_ad_fee", 999.0) or 999.0),
        "video_ad_fee": float(getattr(contact, "video_ad_fee", 1999.0) or 1999.0),
        "ad_duration_days": int(getattr(contact, "ad_duration_days", 30) or 30),
        "updated_at": contact.updated_at.isoformat() if contact.updated_at else None,
    }


@app.post("/admin/contact")
@app.put("/admin/contact")
@app.post("/admin/contact-settings")
@app.put("/admin/contact-settings")
def update_platform_contact(
    data: PlatformContactUpdateRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    contact = get_or_create_contact_settings(db)

    if data.business_name is not None:
        contact.business_name = data.business_name.strip()
    if data.support_email is not None:
        contact.support_email = data.support_email.strip()
    if data.support_phone is not None:
        contact.support_phone = data.support_phone.strip()
    if data.operating_address is not None:
        contact.operating_address = data.operating_address.strip()
    if data.grievance_officer is not None:
        contact.grievance_officer = data.grievance_officer.strip()
    if data.grievance_email is not None:
        contact.grievance_email = data.grievance_email.strip()
    if data.working_hours is not None:
        contact.working_hours = data.working_hours.strip()
    if data.platform_fee is not None:
        contact.platform_fee = int(data.platform_fee)
        log_admin_action(
            db,
            current_user.get("email", "admin"),
            "UPDATE_PLATFORM_FEE",
            target_type="SETTING",
            target_id="platform_fee",
            details=f"Platform convenience fee updated to ₹{contact.platform_fee}"
        )
    if data.banner_ad_fee is not None and data.banner_ad_fee >= 0:
        contact.banner_ad_fee = float(data.banner_ad_fee)
        log_admin_action(
            db,
            current_user.get("email", "admin"),
            "UPDATE_BANNER_AD_FEE",
            target_type="SETTING",
            target_id="banner_ad_fee",
            details=f"Banner ad fee updated to ₹{contact.banner_ad_fee}"
        )
    if data.video_ad_fee is not None and data.video_ad_fee >= 0:
        contact.video_ad_fee = float(data.video_ad_fee)
        log_admin_action(
            db,
            current_user.get("email", "admin"),
            "UPDATE_VIDEO_AD_FEE",
            target_type="SETTING",
            target_id="video_ad_fee",
            details=f"Video spotlight ad fee updated to ₹{contact.video_ad_fee}"
        )
    if data.ad_duration_days is not None and data.ad_duration_days > 0:
        contact.ad_duration_days = int(data.ad_duration_days)

    if data.commission_percentage is not None:
        try:
            c_dec = Decimal(str(data.commission_percentage).strip().rstrip("%"))
            if c_dec < Decimal("0.00") or c_dec > Decimal("100.00"):
                raise ValueError()
            c_rounded = c_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            prev_c = Decimal(str(getattr(contact, "commission_percentage", None) or "10.00")).quantize(Decimal("0.01"))
            contact.commission_percentage = c_rounded
            log_admin_action(
                db,
                current_user.get("email", "admin"),
                "UPDATE_COMMISSION",
                target_type="SETTING",
                target_id="commission_percentage",
                details=json.dumps({
                    "admin_id": current_user.get("user_id", 1),
                    "admin_email": current_user.get("email", "admin"),
                    "previous_percentage": str(prev_c),
                    "new_percentage": str(c_rounded),
                    "updated_at": datetime.utcnow().isoformat(),
                })
            )
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="Commission percentage must be a valid number between 0% and 100%."
            )

    contact.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(contact)

    return {
        "success": True,
        "message": "Platform contact and fee settings updated successfully.",
        "contact": {
            "business_name": contact.business_name,
            "support_email": contact.support_email,
            "support_phone": contact.support_phone,
            "operating_address": contact.operating_address,
            "grievance_officer": contact.grievance_officer,
            "grievance_email": contact.grievance_email,
            "working_hours": contact.working_hours,
            "platform_fee": getattr(contact, "platform_fee", PLATFORM_FEE),
            "commission_percentage": float(getattr(contact, "commission_percentage", 10.0) or 10.0),
            "banner_ad_fee": float(getattr(contact, "banner_ad_fee", 999.0) or 999.0),
            "video_ad_fee": float(getattr(contact, "video_ad_fee", 1999.0) or 1999.0),
            "ad_duration_days": int(getattr(contact, "ad_duration_days", 30) or 30),
            "updated_at": contact.updated_at.isoformat() if contact.updated_at else None,
        },
    }


# ============================================================
# Q-AROVIA COMMISSION ENGINE (RULES 1 - 7)
# ============================================================

class CommissionUpdateRequest(BaseModel):
    commission_percentage: Any
    confirmed: bool = False


@app.get("/admin/commission")
def get_commission_settings(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """
    Returns the active Q-Arovia platform commission percentage and audit tracking details.
    Restricted to Q-Arovia administrators only.
    """
    contact = get_or_create_contact_settings(db)
    current_pct = Decimal(str(getattr(contact, "commission_percentage", None) or "10.00")).quantize(Decimal("0.01"))

    last_log = (
        db.query(AdminAuditLog)
        .filter(
            AdminAuditLog.action == "UPDATE_COMMISSION",
            AdminAuditLog.target_id == "commission_percentage"
        )
        .order_by(AdminAuditLog.created_at.desc())
        .first()
    )

    last_update_details = None
    if last_log:
        try:
            parsed = json.loads(last_log.details) if last_log.details else {}
        except Exception:
            parsed = {}
        last_update_details = {
            "admin_email": last_log.admin_email,
            "admin_id": parsed.get("admin_id"),
            "previous_percentage": parsed.get("previous_percentage"),
            "new_percentage": parsed.get("new_percentage"),
            "updated_at": last_log.created_at.isoformat() if last_log.created_at else None,
        }

    return {
        "success": True,
        "commission_percentage": float(current_pct),
        "updated_at": contact.updated_at.isoformat() if contact.updated_at else None,
        "last_update": last_update_details,
    }


@app.put("/admin/commission")
@app.post("/admin/commission")
def update_commission_settings(
    data: CommissionUpdateRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    check_admin_perm(current_user, "finance")
    """
    Updates the Q-Arovia platform commission percentage.
    Validations:
    - Admin authorization required.
    - Explicit confirmation required before saving (confirmed=True).
    - Percentage must be numeric, >= 0.00% and <= 100.00%.
    - Rejects negative, >100%, empty, or non-numeric values.
    - Supports decimal percentages (e.g. 2.5%, 5.75%, 10.25%).
    - Records admin ID, email, previous percentage, new percentage, and timestamp in audit log.
    - DB transaction safe with rollback.
    """
    if not data.confirmed:
        raise HTTPException(
            status_code=400,
            detail="Admin confirmation is required to update the commission percentage. Please confirm before saving."
        )

    raw_val = data.commission_percentage
    if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
        raise HTTPException(
            status_code=400,
            detail="Commission percentage is required and cannot be empty."
        )

    try:
        cleaned_str = str(raw_val).strip().rstrip("%")
        pct_dec = Decimal(cleaned_str)
        if pct_dec.is_nan() or pct_dec.is_infinite():
            raise ValueError()
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="Invalid commission percentage. Value must be a valid number between 0% and 100%."
        )

    if pct_dec < Decimal("0.00"):
        raise HTTPException(
            status_code=400,
            detail="Commission percentage must be greater than or equal to 0%. Negative values are not permitted."
        )

    if pct_dec > Decimal("100.00"):
        raise HTTPException(
            status_code=400,
            detail="Commission percentage cannot exceed 100%. Values above 100% are not permitted."
        )

    pct_rounded = pct_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    contact = get_or_create_contact_settings(db)
    previous_pct = Decimal(str(getattr(contact, "commission_percentage", None) or "10.00")).quantize(Decimal("0.01"))

    admin_email = current_user.get("email") or current_user.get("sub") or f"admin_{current_user.get('user_id', 1)}"
    admin_id = current_user.get("user_id") or current_user.get("id") or 1

    try:
        contact.commission_percentage = pct_rounded
        contact.updated_at = datetime.utcnow()

        audit_details = json.dumps({
            "admin_id": admin_id,
            "admin_email": admin_email,
            "previous_percentage": str(previous_pct),
            "new_percentage": str(pct_rounded),
            "updated_at": datetime.utcnow().isoformat(),
        })

        log_admin_action(
            db=db,
            admin_email=admin_email,
            action="UPDATE_COMMISSION",
            target_type="SETTING",
            target_id="commission_percentage",
            details=audit_details,
        )

        db.commit()
        db.refresh(contact)

        return {
            "success": True,
            "message": f"Commission percentage updated successfully from {previous_pct}% to {pct_rounded}%.",
            "commission_percentage": float(pct_rounded),
            "previous_percentage": float(previous_pct),
            "updated_at": contact.updated_at.isoformat() if contact.updated_at else None,
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as err:
        db.rollback()
        logging.error("Failed to update commission settings: %s", err)
        raise HTTPException(
            status_code=500,
            detail="Unable to save commission percentage due to an unexpected database error."
        )


# ============================================================
# REAL-TIME ONLINE USERS & PRESENCE ENGINE
# ============================================================

class HeartbeatRequest(BaseModel):
    user_id: Optional[Union[int, str]] = None
    role: Optional[str] = None
    user_role: Optional[str] = None
    name: Optional[str] = None
    user_name: Optional[str] = None
    email: Optional[str] = None
    user_email: Optional[str] = None
    phone: Optional[str] = None
    user_phone: Optional[str] = None
    current_page: Optional[str] = None


@app.post("/api/heartbeat")
async def register_heartbeat(
    request: Request,
    data: Optional[HeartbeatRequest] = None,
    db: Session = Depends(get_db),
):
    """
    Real-time active presence heartbeat endpoint.
    Automatically captures active users from Patient App, Hospital Portal, and Admin Portal.
    """
    raw_uid = data.user_id if data else None
    user_id = None
    if raw_uid is not None:
        try:
            user_id = int(raw_uid)
        except (ValueError, TypeError):
            user_id = None

    role = ((data.user_role or data.role) if data and (data.user_role or data.role) else "visitor").lower()
    name = ((data.user_name or data.name) if data and (data.user_name or data.name) else "").strip() or None
    email = ((data.user_email or data.email) if data and (data.user_email or data.email) else "").strip() or None
    phone = ((data.user_phone or data.phone) if data and (data.user_phone or data.phone) else "").strip() or None
    page = (data.current_page.strip() if data and data.current_page else None)

    # Auto-decode Bearer JWT if provided with strict cryptographic verification
    auth_header = request.headers.get("Authorization")
    token_verified = False
    if auth_header and auth_header.startswith("Bearer "):
        try:
            token_str = auth_header.split(" ", 1)[1].strip()
            payload = verify_and_decode_jwt(token_str)
            actor = _verify_active_actor_and_session(payload, db=db)
            user_id = int(actor["user_id"])
            role = actor["role"]
            token_verified = True
        except Exception:
            pass

    if not token_verified:
        user_id = None
        role = "visitor"
        name = "Visitor"
        email = None
        phone = None

    name = name or ("Visitor" if role == "visitor" else f"{role.capitalize()} #{user_id or 1}")
    client_ip = request.client.host if request.client else None

    now = datetime.utcnow()
    presence = None
    if user_id and role != "visitor":
        presence = db.query(UserPresence).filter(
            UserPresence.user_id == user_id,
            UserPresence.user_role == role
        ).first()
    elif client_ip:
        presence = db.query(UserPresence).filter(
            UserPresence.ip_address == client_ip,
            UserPresence.user_role == role
        ).first()

    if presence:
        presence.user_name = name
        presence.user_email = email or presence.user_email
        presence.user_phone = phone or presence.user_phone
        presence.current_page = page or presence.current_page
        presence.last_seen_at = now
        presence.ip_address = client_ip or presence.ip_address
    else:
        presence = UserPresence(
            user_id=user_id,
            user_role=role,
            user_name=name,
            user_email=email,
            user_phone=phone,
            current_page=page,
            last_seen_at=now,
            ip_address=client_ip,
        )
        db.add(presence)

    try:
        db.commit()
    except Exception:
        db.rollback()

    return {"status": "ok", "online": True, "server_time": now.isoformat()}


@app.get("/admin/online-users")
def get_admin_online_users(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """
    Returns list of currently online users (active within the last 3 minutes).
    Includes breakdown of Patients vs Hospitals vs Admins.
    """
    now = datetime.utcnow()
    active_cutoff = now - timedelta(minutes=3)

    # Clean up stale records older than 2 hours to keep table lean
    try:
        db.query(UserPresence).filter(UserPresence.last_seen_at < (now - timedelta(hours=2))).delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()

    active_presences = (
        db.query(UserPresence)
        .filter(UserPresence.last_seen_at >= active_cutoff)
        .order_by(UserPresence.last_seen_at.desc())
        .all()
    )

    user_list = []
    patients_count = 0
    hospitals_count = 0
    admins_count = 0
    visitors_count = 0

    for u in active_presences:
        seconds_ago = int((now - u.last_seen_at).total_seconds())
        if u.user_role == "patient":
            patients_count += 1
        elif u.user_role == "hospital":
            hospitals_count += 1
        elif u.user_role == "admin":
            admins_count += 1
        else:
            visitors_count += 1

        user_list.append({
            "id": u.id,
            "user_id": u.user_id,
            "role": u.user_role,
            "name": u.user_name,
            "email": u.user_email or "—",
            "phone": u.user_phone or "—",
            "current_page": u.current_page or "Active",
            "last_seen_at": u.last_seen_at.isoformat(),
            "seconds_ago": seconds_ago,
            "time_ago_str": "Just now" if seconds_ago < 30 else f"{seconds_ago // 60}m ago",
        })

    total_registered_patients = db.query(func.count(Patient.id)).scalar() or 0
    total_registered_hospitals = db.query(func.count(Hospital.id)).scalar() or 0

    return {
        "success": True,
        "total_online": len(active_presences),
        "patients_online": patients_count,
        "hospitals_online": hospitals_count,
        "admins_online": admins_count,
        "visitors_online": visitors_count,
        "total_registered_patients": total_registered_patients,
        "total_registered_hospitals": total_registered_hospitals,
        "users": user_list,
    }


# ============================================================
# MASTER ADMIN - PATIENTS DIRECTORY & 360° DOSSIER
# ============================================================

@app.get("/admin/patients")
def get_admin_patients_directory(
    limit: int = 500,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """
    Returns patient records with demographics, contact details,
    account creation date, and total tokens booked. Supports limit & offset pagination.
    """
    patients = db.query(Patient).order_by(Patient.created_at.desc()).offset(offset).limit(limit).all()
    results = []

    # Batch token count calculations
    token_counts = dict(
        db.query(Token.patient_id, func.count(Token.id))
        .filter(Token.patient_id != None)
        .group_by(Token.patient_id)
        .all()
    )
    active_token_counts = dict(
        db.query(Token.patient_id, func.count(Token.id))
        .filter(Token.patient_id != None, Token.status.in_(["waiting", "serving"]))
        .group_by(Token.patient_id)
        .all()
    )

    for p in patients:
        pat_name = p.full_name or "Unknown Patient"
        results.append({
            "id": p.id,
            "name": pat_name,
            "full_name": pat_name,
            "patient_name": pat_name,
            "email": p.email,
            "phone": p.phone or "—",
            "age": p.age,
            "gender": p.gender or "—",
            "blood_group": p.blood_group or "—",
            "address": p.address or "—",
            "emergency_contact": p.emergency_contact or "—",
            "google_id": bool(p.google_id),
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "total_tokens": token_counts.get(p.id, 0),
            "active_tokens": active_token_counts.get(p.id, 0),
        })

    return {
        "success": True,
        "count": len(results),
        "patients": results,
    }


@app.get("/admin/patients/{patient_id}")
def get_admin_patient_dossier(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """
    Returns a patient's full details and medical booking dossier, including every token
    booked, which hospital they booked at, which doctor, department, and payment breakdown.
    """
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient record not found.")

    # Match tokens by patient_id, phone, or email
    filter_conds = [Token.patient_id == patient.id]
    if patient.phone:
        clean_p = patient.phone.strip().replace(" ", "").replace("-", "")
        filter_conds.append(Token.patient_phone == patient.phone)
        filter_conds.append(Token.patient_phone == clean_p)
    if patient.email:
        filter_conds.append(func.lower(Token.patient_email) == patient.email.strip().lower())

    tokens = (
        db.query(Token)
        .filter(or_(*filter_conds))
        .order_by(Token.appointment_date.desc(), Token.created_at.desc())
        .all()
    )

    token_history = []
    for t in tokens:
        hospital = None
        if t.hospital_id:
            hospital = db.query(Hospital).filter(Hospital.id == t.hospital_id).first()
        if not hospital and t.hospital:
            hospital = db.query(Hospital).filter(Hospital.name == t.hospital).first()

        token_history.append({
            "token_id": t.id,
            "token_number": t.token_number,
            "appointment_date": str(t.appointment_date) if t.appointment_date else "—",
            "status": t.status,
            "hospital_name": hospital.name if hospital else (t.hospital or "—"),
            "hospital_id": t.hospital_id,
            "hospital_phone": hospital.phone if hospital else "—",
            "hospital_city": hospital.city if hospital else "—",
            "hospital_address": hospital.address if hospital else "—",
            "department": t.department,
            "doctor": t.doctor,
            "doctor_room_number": getattr(t, "doctor_room_number", None) or t.room_number or "—",
            "booking_type": t.booking_type or "ONLINE",
            "token_fee": float(t.token_fee or 0),
            "platform_fee": float(t.platform_fee or 0),
            "total_amount": float(t.total_amount or 0),
            "payment_status": t.payment_status or "—",
            "cashfree_order_id": t.cashfree_order_id or "—",
            "cashfree_payment_id": t.cashfree_payment_id or "—",
            "notes": t.notes,
            "created_at": t.created_at.isoformat() if t.created_at else None,
        })

    pat_name = patient.full_name or "Unknown Patient"
    return {
        "success": True,
        "patient": {
            "id": patient.id,
            "name": pat_name,
            "full_name": pat_name,
            "patient_name": pat_name,
            "email": patient.email,
            "phone": patient.phone or "—",
            "age": patient.age,
            "gender": patient.gender or "—",
            "blood_group": patient.blood_group or "—",
            "address": patient.address or "—",
            "emergency_contact": patient.emergency_contact or "—",
            "google_id": bool(patient.google_id),
            "created_at": patient.created_at.isoformat() if patient.created_at else None,
            "total_tokens_booked": len(token_history),
        },
        "tokens": token_history,
    }


# ============================================================
# ADMIN LOGIN
# ============================================================


@app.post("/admin/login")
def admin_login(
    data: AdminLoginRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    check_login_rate_limit(request)
    email = data.email.strip().lower()

    admin = (
        db.query(Admin)
        .filter(Admin.email == email)
        .first()
    )

    if not admin:
        raise HTTPException(
            status_code=401,
            detail="Invalid admin credentials",
        )

    if not verify_password(
        data.password,
        admin.password or "",
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid admin credentials",
        )

    if not getattr(admin, "is_active", True):
        raise HTTPException(status_code=403, detail="Administrator account is deactivated.")

    a_role = getattr(admin, "role", "superadmin") or "superadmin"
    a_perms = (
        json.loads(admin.permissions_json)
        if getattr(admin, "permissions_json", None)
        else ADMIN_ROLE_DEFAULTS.get(a_role, ["*"])
    )
    admin.last_login_at = datetime.utcnow()

    access_token, refresh_token, session = create_user_session(
        db=db,
        user_id=admin.id,
        role="admin",
        request=request,
        extra_claims={"admin_role": a_role, "permissions": a_perms},
    )

    return {
        "success": True,
        "message": "Admin login successful",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "admin": {
            "id": admin.id,
            "name": admin.name,
            "email": admin.email,
            "role": a_role,
            "permissions": a_perms,
        },
    }

# ============================================================
# ADMIN - ALL HOSPITALS (CROSS-WORKER POSTGRESQL CACHE)
# ============================================================

_ADMIN_HOSPITALS_CACHE_TTL = 60.0

def get_cached_admin_hospitals(db: Optional[Session] = None):
    return dist_cache_get("admin_hospitals:all", db=db)

def set_cached_admin_hospitals(data, db: Optional[Session] = None):
    dist_cache_set("admin_hospitals:all", data, ttl_seconds=_ADMIN_HOSPITALS_CACHE_TTL, db=db)

def invalidate_admin_hospitals_cache(db: Optional[Session] = None):
    dist_cache_delete("admin_hospitals:all", db=db)

@app.get("/admin/hospitals")
def admin_get_hospitals(
    include_deleted: bool = False,
    response: Response = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    if not include_deleted:
        cached = get_cached_admin_hospitals(db=db)
        if cached is not None:
            if response:
                response.headers["Cache-Control"] = "private, max-age=60"
                response.headers["X-Cache"] = "HIT"
            return cached

    query = db.query(Hospital).options(
        defer(Hospital.certificate_base64),
        defer(Hospital.photo_base64),
    )
    if not include_deleted:
        query = query.filter(Hospital.is_deleted == False)

    hospitals = (
        query
        .order_by(Hospital.id.desc())
        .all()
    )

    if not hospitals:
        return []

    hospital_ids = [h.id for h in hospitals]

    # Batch counts across all hospitals in 3 simple GROUP BY queries:
    doctor_counts = dict(
        db.query(Doctor.hospital_id, func.count(Doctor.id))
        .filter(Doctor.hospital_id.in_(hospital_ids), Doctor.is_deleted == False if hasattr(Doctor, 'is_deleted') else True)
        .group_by(Doctor.hospital_id)
        .all()
    )

    token_counts = dict(
        db.query(Token.hospital_id, func.count(Token.id))
        .filter(Token.hospital_id.in_(hospital_ids))
        .group_by(Token.hospital_id)
        .all()
    )

    paid_counts = dict(
        db.query(Token.hospital_id, func.count(Token.id))
        .filter(Token.hospital_id.in_(hospital_ids), Token.payment_status == "paid")
        .group_by(Token.hospital_id)
        .all()
    )

    br_rows = db.query(HospitalBranch).filter(
        HospitalBranch.hospital_id.in_(hospital_ids),
        HospitalBranch.is_active == True,
    ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all()
    br_by_hosp = {}
    for b in br_rows:
        br_by_hosp.setdefault(b.hospital_id, []).append({
            "id": b.id,
            "branch_name": b.branch_name,
            "branch_code": b.branch_code,
            "city": b.city,
            "address": b.address,
            "phone": b.phone,
            "is_primary": bool(b.is_primary),
        })

    result = []
    for hospital in hospitals:
        hospital_data = hospital_to_dict(hospital)
        blist = br_by_hosp.get(hospital.id, [])
        hospital_data.update({
            "doctor_count": doctor_counts.get(hospital.id, 0),
            "token_count": token_counts.get(hospital.id, 0),
            "paid_token_count": paid_counts.get(hospital.id, 0),
            "branches_count": len(blist) if blist else 1,
            "branches": blist,
            "payment_account_name": hospital.payment_account_name,
            "payment_account_number": hospital.payment_account_number,
            "payment_ifsc": hospital.payment_ifsc,
            "payment_upi": hospital.payment_upi,
        })
        result.append(hospital_data)

    if not include_deleted:
        set_cached_admin_hospitals(result, db=db)
    if response:
        response.headers["Cache-Control"] = "private, max-age=60"
        response.headers["X-Cache"] = "MISS"

    return result

# ============================================================
# ADMIN - ONE HOSPITAL
# ============================================================

@app.get(
    "/admin/hospitals/{hospital_id}"
)
def admin_get_hospital(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):

    hospital = (
        db.query(Hospital)
        .options(
            defer(Hospital.certificate_base64),
        )
        .filter(
            Hospital.id ==
            hospital_id
        )
        .first()
    )

    if not hospital:

        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )


    doctor_count = (
        db.query(Doctor)
        .filter(
            Doctor.hospital_id ==
            hospital_id
        )
        .count()
    )


    token_count = (
        db.query(Token)
        .filter(
            Token.hospital_id ==
            hospital_id
        )
        .count()
    )


    result = hospital_to_dict(
        hospital
    )


    result.update({

        "doctor_count":
            doctor_count,

        "token_count":
            token_count,

        "payment_account_name":
            hospital.payment_account_name,

        "payment_account_number":
            hospital.payment_account_number,

        "payment_ifsc":
            hospital.payment_ifsc,

        "payment_upi":
            hospital.payment_upi,

        "photo_base64":
            hospital.photo_base64,
    })


    return result
# ============================================================
# ADMIN - VERIFY HOSPITAL CERTIFICATE
# ============================================================

@app.put("/admin/hospitals/{hospital_id}/certificate/verify")
def verify_hospital_certificate(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = (
        db.query(Hospital)
        .filter(Hospital.id == hospital_id)
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    if not hospital.license_certificate:
        raise HTTPException(
            status_code=400,
            detail="No certificate uploaded",
        )

    hospital.certificate_verification_status = "VERIFIED"

    db.commit()
    db.refresh(hospital)

    invalidate_admin_hospitals_cache(db=db)
    invalidate_hospital_cache(hospital.id, db=db)

    return {
        "success": True,
        "message": "Hospital certificate verified successfully",
        "hospital": hospital_to_dict(hospital),
    }
# ============================================================
# ADMIN - VERIFY HOSPITAL CERTIFICATE
# ============================================================
@app.put(
    "/admin/hospitals/{hospital_id}/certificate/reject"
)
def reject_hospital_certificate(
    hospital_id: int,
    data: AdminActionRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = (
        db.query(Hospital)
        .filter(Hospital.id == hospital_id)
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    hospital.certificate_verification_status = "REJECTED"
    hospital.rejection_reason = (data.reason or "Hospital certificate rejected by admin")

    db.commit()
    db.refresh(hospital)

    try:
        broadcast_now(ws_manager.broadcast_hospital_status_event(
            hospital.id, hospital.approval_status, bool(hospital.is_published)
        ))
    except Exception as ws_err:
        logging.warning("Hospital reject WS broadcast skipped: %s", ws_err)

    log_admin_action(
        db,
        current_user.get("email", "admin"),
        "REJECT_CERTIFICATE",
        target_type="HOSPITAL",
        target_id=str(hospital.id),
        details=f"Certificate rejection reason: {hospital.rejection_reason}"
    )

    invalidate_admin_hospitals_cache(db=db)
    invalidate_hospital_cache(hospital.id, db=db)

    if hospital.email:
        subj = f"Q-Arovia Notice: Certificate Rejected for {hospital.name}"
        body = f"""Dear {hospital.name} Administration,

Your uploaded hospital registration certificate has been reviewed and REJECTED.
Reason: {hospital.rejection_reason}

Please log in to your Hospital Command Center ({HOSPITAL_FRONTEND_URL}/profile.html) to re-upload a clear and valid document.

Regards,
Q-Arovia Verification Team
"""
        try:
            threading.Thread(
                target=send_qarovia_email,
                args=(hospital.email, subj),
                kwargs={"text": body},
                daemon=True,
            ).start()
        except Exception as err:
            logging.warning("Certificate rejection email error: %s", err)

    return {
        "success": True,
        "message": "Hospital certificate rejected",
        "reason": data.reason or "Certificate rejected by admin",
        "hospital": hospital_to_dict(hospital),
    }#============================================================
# ADMIN - VIEW HOSPITAL CERTIFICATE
# Supports PDF, JPG, JPEG, PNGF
# ============================================================
@app.get("/admin/hospitals/{hospital_id}/certificate")
@app.get("/hospitals/{hospital_id}/certificate")
def get_hospital_certificate(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    role = current_user.get("role")
    user_id = current_user.get("user_id")
    if role == "hospital":
        if user_id != hospital_id:
            raise HTTPException(status_code=403, detail="You cannot access another hospital's certificate.")
    elif role != "admin":
        raise HTTPException(status_code=403, detail="Access denied.")
    hospital = (
        db.query(Hospital)
        .filter(Hospital.id == hospital_id)
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    # 0. Try durable object storage
    if hospital.license_certificate:
        cert_key = f"certificates/{os.path.basename(hospital.license_certificate)}"
        fetched_cert = fetch_object(BUCKET_HOSPITAL_MEDIA, cert_key, db=db)
        if fetched_cert:
            cert_bytes, stored_ct, _ = fetched_cert
            media_type = hospital.certificate_content_type or stored_ct or "application/pdf"
            return Response(content=cert_bytes, media_type=media_type, headers={"Content-Disposition": "inline"})

    # 1. Try local disk and backfill durably
    if hospital.license_certificate:
        certificate_path = os.path.join(
            os.path.dirname(__file__),
            "uploads",
            "hospital_certificates",
            hospital.license_certificate,
        )
        if os.path.isfile(certificate_path):
            allowed_types = {
                ".pdf": "application/pdf",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
            }
            extension = os.path.splitext(certificate_path)[1].lower()
            media_type = allowed_types.get(extension, "application/pdf")
            try:
                with open(certificate_path, "rb") as rf:
                    disk_bytes = rf.read()
                if disk_bytes:
                    store_object(BUCKET_HOSPITAL_MEDIA, f"certificates/{os.path.basename(hospital.license_certificate)}", disk_bytes, media_type, db=db)
            except Exception:
                pass
            return FileResponse(
                path=certificate_path,
                media_type=media_type,
                content_disposition_type="inline",
            )

    # 2. Try certificate_base64 from PostgreSQL database
    if hospital.certificate_base64:
        try:
            cert_bytes = base64.b64decode(hospital.certificate_base64)
            if hospital.license_certificate:
                cert_path = os.path.join(
                    os.path.dirname(__file__),
                    "uploads",
                    "hospital_certificates",
                    hospital.license_certificate,
                )
                try:
                    with open(cert_path, "wb") as f:
                        f.write(cert_bytes)
                except Exception:
                    pass
            media_type = hospital.certificate_content_type or "application/pdf"
            return Response(
                content=cert_bytes,
                media_type=media_type,
                headers={"Content-Disposition": "inline"},
            )
        except Exception:
            pass

    # 3. Fallback: Official Government Registration Credential Card (SVG)
    reg_num = (hospital.registration_number or hospital.license_id or "Registered").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    authority = (hospital.issuing_authority or "State Health Authority").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    h_name = (hospital.name or "Q-Arovia Hospital").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    expiry = str(hospital.license_expiry_date or "Permanent / Valid").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    orig_name = (hospital.certificate_original_name or "Official_Registration_Certificate").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    cert_svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="800" height="520" viewBox="0 0 800 520">
  <defs>
    <linearGradient id="certBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#ffffff"/>
      <stop offset="100%" stop-color="#f8fafc"/>
    </linearGradient>
  </defs>
  <rect width="800" height="520" fill="url(#certBg)" stroke="#0284c7" stroke-width="6" rx="16"/>
  <rect x="20" y="20" width="760" height="480" fill="none" stroke="#cbd5e1" stroke-width="1.5" stroke-dasharray="6,4" rx="10"/>
  <circle cx="400" cy="70" r="30" fill="#e0f2fe"/>
  <path d="M392 70h16M400 62v16" stroke="#0284c7" stroke-width="4" stroke-linecap="round"/>
  <text x="400" y="130" font-family="system-ui, -apple-system, sans-serif" font-size="20" font-weight="800" fill="#0f172a" text-anchor="middle" letter-spacing="1">
    GOVERNMENT HEALTHCARE REGISTRATION CREDENTIAL
  </text>
  <text x="400" y="155" font-family="system-ui, -apple-system, sans-serif" font-size="13" fill="#64748b" text-anchor="middle">
    Q-Arovia Platform Verified Hospital License Record
  </text>
  <line x1="60" y1="175" x2="740" y2="175" stroke="#e2e8f0" stroke-width="1.5"/>
  <text x="100" y="215" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#475569">HOSPITAL NAME:</text>
  <text x="280" y="215" font-family="system-ui, sans-serif" font-size="15" font-weight="700" fill="#0f172a">{h_name}</text>
  <text x="100" y="255" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#475569">REGISTRATION / LICENSE NO:</text>
  <text x="320" y="255" font-family="system-ui, sans-serif" font-size="15" font-weight="800" fill="#0284c7">{reg_num}</text>
  <text x="100" y="295" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#475569">ISSUING AUTHORITY:</text>
  <text x="280" y="295" font-family="system-ui, sans-serif" font-size="14" fill="#1e293b">{authority}</text>
  <text x="100" y="335" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#475569">LICENSE VALID UNTIL:</text>
  <text x="280" y="335" font-family="system-ui, sans-serif" font-size="14" fill="#1e293b">{expiry}</text>
  <text x="100" y="375" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#475569">ORIGINAL SUBMISSION FILE:</text>
  <text x="320" y="375" font-family="system-ui, sans-serif" font-size="13" fill="#64748b">{orig_name}</text>
  <rect x="80" y="410" width="640" height="60" rx="8" fill="#f0fdf4" stroke="#bbf7d0" stroke-width="1"/>
  <text x="400" y="435" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#166534" text-anchor="middle">
    ✓ Registered in Database &amp; Ready for Admin Verification
  </text>
  <text x="400" y="455" font-family="system-ui, sans-serif" font-size="11" fill="#15803d" text-anchor="middle">
    Physical upload was archived during server deployment. Administrator may verify using Registration No. or upload fresh scan.
  </text>
</svg>"""
    return Response(
        content=cert_svg,
        media_type="image/svg+xml",
        headers={"Content-Disposition": "inline"},
    )

# ============================================================
# ADMIN - APPROVE HOSPITAL
#

@app.put("/admin/hospitals/{hospital_id}/approve")
def approve_hospital(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    # Find hospital
    hospital = (
        db.query(Hospital)
        .filter(Hospital.id == hospital_id)
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    # Require certificate verification first
    if hospital.certificate_verification_status != "VERIFIED":
        raise HTTPException(
            status_code=400,
            detail="Verify the hospital certificate before approval",
        )

    # Approve hospital
    hospital.approval_status = "APPROVED"
    hospital.rejection_reason = None

    db.commit()
    db.refresh(hospital)

    try:
        broadcast_now(ws_manager.broadcast_hospital_status_event(
            hospital.id, hospital.approval_status, bool(hospital.is_published)
        ))
    except Exception as ws_err:
        logging.warning("Hospital approve WS broadcast skipped: %s", ws_err)

    invalidate_admin_hospitals_cache(db=db)
    invalidate_hospital_cache(hospital.id, db=db)

    if hospital.email:
        subj = f"🎉 [Q-Arovia] Congratulations! {hospital.name} Has Been Verified & Approved"
        body = f"""Dear {hospital.name} Administration,

Congratulations! Your hospital registration credentials and clinical establishment license for {hospital.name} have been verified and APPROVED by the Q-Arovia Healthcare Compliance Team.

----------------------------------------
Hospital Name: {hospital.name}
Approval Status: APPROVED
Verification Status: VERIFIED
----------------------------------------

Your hospital is now ready for platform publishing. Please log in to your Q-Arovia Hospital Dashboard to configure doctors, consultation schedules, and room assignments:
{HOSPITAL_FRONTEND_URL}

Warm regards,
Q-Arovia Healthcare Administration Team
"""
        email_html = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family: Arial, sans-serif; background-color: #f1f5f9; padding: 20px; margin: 0;">
  <div style="max-width: 600px; margin: 0 auto; background: #ffffff; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 14px rgba(0,0,0,0.06); border: 1px solid #e2e8f0;">
    <div style="background: linear-gradient(135deg, #0284c7, #0369a1); padding: 24px 20px; text-align: center; color: white;">
      <img src="https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png" alt="Q-Arovia Logo" width="50" height="50" style="display: block; margin: 0 auto 12px; border-radius: 10px; border: 2px solid rgba(255,255,255,0.4);" />
      <h2 style="margin: 0; font-size: 22px; font-weight: 800; letter-spacing: -0.5px;">Hospital Approved</h2>
      <p style="margin: 6px 0 0; font-size: 14px; opacity: 0.95;">Official Verification & Compliance Clearance</p>
    </div>
    <div style="padding: 24px 22px;">
      <p style="font-size: 15px; color: #334155; line-height: 1.6; margin-top: 0;">
        Dear <strong>{hospital.name}</strong> Administration,
      </p>
      <p style="font-size: 15px; color: #334155; line-height: 1.6;">
        We are pleased to inform you that your registration documents and license for <strong>{hospital.name}</strong> have been reviewed and <strong style="color: #16a34a;">OFFICIALLY APPROVED</strong> by the Q-Arovia Compliance Team.
      </p>
      <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 8px; padding: 14px 16px; margin: 20px 0;">
        <div style="font-size: 12px; font-weight: 800; text-transform: uppercase; color: #166534; letter-spacing: 0.5px;">Verification Summary</div>
        <div style="font-size: 17px; font-weight: 800; color: #15803d; margin: 6px 0 2px;">{hospital.name}</div>
        <div style="font-size: 13px; color: #166534;">Registration Status: APPROVED • License: VERIFIED</div>
      </div>
      <p style="font-size: 14px; color: #475569; line-height: 1.6;">
        Your hospital profile is now cleared for publishing to the Patient App and Website. Please ensure your department doctors, consultation fees, and weekly timings are up to date.
      </p>
      <div style="text-align: center; margin: 26px 0 20px;">
        <a href="{HOSPITAL_FRONTEND_URL}" style="background: #0284c7; color: #ffffff; padding: 13px 28px; text-decoration: none; border-radius: 8px; font-weight: 700; font-size: 14px; display: inline-block;">
          🏥 Open Hospital Command Center
        </a>
      </div>
    </div>
    <div style="background: #f8fafc; border-top: 1px solid #e2e8f0; padding: 14px 20px; font-size: 11.5px; color: #94a3b8; text-align: center;">
      Q-Arovia Healthcare Technologies • Automated Official Notification
    </div>
  </div>
 </body>
</html>"""
        try:
            threading.Thread(
                target=send_qarovia_email,
                args=(hospital.email, subj),
                kwargs={"text": body, "html": email_html},
                daemon=True,
            ).start()
        except Exception as mail_err:
            logging.warning("Hospital approval email error: %s", mail_err)

    return {
        "success": True,
        "message": "Hospital approved successfully",
        "hospital": hospital_to_dict(hospital),
    }
# ============================================================
# ADMIN - REJECT HOSPITAL
# ============================================================

@app.put(
    "/admin/hospitals/{hospital_id}/reject"
)
def reject_hospital(
    hospital_id: int,
    data: AdminActionRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id == hospital_id
        )
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    hospital.approval_status = "REJECTED"
    hospital.is_published = False

    hospital.rejection_reason = (
        data.reason
        or "Hospital registration rejected by Q-Arovia Admin"
    )

    db.commit()
    db.refresh(hospital)

    try:
        broadcast_now(ws_manager.broadcast_hospital_status_event(
            hospital.id, hospital.approval_status, bool(hospital.is_published)
        ))
    except Exception as ws_err:
        logging.warning("Hospital reject WS broadcast skipped: %s", ws_err)

    log_admin_action(
        db,
        current_user.get("email", "admin"),
        "REJECT_HOSPITAL",
        target_type="HOSPITAL",
        target_id=str(hospital.id),
        details=f"Reason: {hospital.rejection_reason}"
    )

    invalidate_admin_hospitals_cache(db=db)
    invalidate_hospital_cache(hospital.id, db=db)

    if hospital.email:
        subj = f"Q-Arovia Action Required: Hospital Registration Status for {hospital.name}"
        body = f"""Dear {hospital.name} Administration,

Your Q-Arovia hospital registration review has been updated.
Status: REJECTED
Reason: {hospital.rejection_reason}

Please log in to your Hospital Command Center ({HOSPITAL_FRONTEND_URL}) to review your details and re-submit your registration.

Regards,
Q-Arovia Healthcare Compliance Team
"""
        try:
            threading.Thread(
                target=send_qarovia_email,
                args=(hospital.email, subj),
                kwargs={"text": body},
                daemon=True,
            ).start()
        except Exception as err:
            logging.warning("Rejection email error: %s", err)

    return {
        "success": True,
        "message": "Hospital rejected successfully",
        "hospital": hospital_to_dict(hospital),
    }
# ============================================================
# ADMIN - PUBLISH HOSPITAL
# ============================================================

@app.put(
    "/admin/hospitals/{hospital_id}/publish"
)
def publish_hospital(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id == hospital_id
        )
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    if hospital.approval_status != "APPROVED":
        raise HTTPException(
            status_code=400,
            detail="Approve hospital before publishing",
        )

    hospital.is_published = True

    db.commit()
    db.refresh(hospital)

    try:
        broadcast_now(ws_manager.broadcast_hospital_status_event(
            hospital.id, hospital.approval_status, bool(hospital.is_published)
        ))
    except Exception as ws_err:
        logging.warning("Hospital publish WS broadcast skipped: %s", ws_err)

    invalidate_admin_hospitals_cache(db=db)
    invalidate_hospital_cache(hospital.id, db=db)

    if hospital.email:
        subj = f"🚀 [Q-Arovia] Your Hospital {hospital.name} is Now Live & Published!"
        body = f"""Dear {hospital.name} Administration,

We are delighted to inform you that {hospital.name} is officially LIVE and PUBLISHED on the Q-Arovia Healthcare Network!

----------------------------------------
Hospital Name: {hospital.name}
Status: PUBLISHED & ACTIVE ON PATIENT APPS
----------------------------------------

Patients can now discover {hospital.name}, explore your departments and doctors, book OPD appointments, and track real-time queue tokens directly from the Q-Arovia Patient Mobile App and Website.

Hospital Command Center:
{HOSPITAL_FRONTEND_URL}

Next Recommended Steps:
1. Log in to your Hospital Command Center.
2. Confirm your doctor OPD consultation hours and room assignments.
3. Access your Live Token Queue desk.
4. Download and display your hospital's instant booking QR slip at your reception desk.

Warm regards,
Q-Arovia Healthcare Administration Team
"""
        email_html = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family: Arial, sans-serif; background-color: #f1f5f9; padding: 20px; margin: 0;">
  <div style="max-width: 600px; margin: 0 auto; background: #ffffff; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 14px rgba(0,0,0,0.06); border: 1px solid #e2e8f0;">
    <div style="background: linear-gradient(135deg, #0284c7, #0369a1); padding: 24px 20px; text-align: center; color: white;">
      <img src="https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png" alt="Q-Arovia Logo" width="50" height="50" style="display: block; margin: 0 auto 12px; border-radius: 10px; border: 2px solid rgba(255,255,255,0.4);" />
      <h2 style="margin: 0; font-size: 22px; font-weight: 800; letter-spacing: -0.5px;">Hospital Officially Published</h2>
      <p style="margin: 6px 0 0; font-size: 14px; opacity: 0.95;">Welcome to the Q-Arovia Healthcare Network</p>
    </div>
    <div style="padding: 24px 22px;">
      <p style="font-size: 15px; color: #334155; line-height: 1.6; margin-top: 0;">
        Dear <strong>{hospital.name}</strong> Administration,
      </p>
      <p style="font-size: 15px; color: #334155; line-height: 1.6;">
        We are pleased to inform you that your registration and verification have been completed, and <strong>{hospital.name}</strong> is now <strong style="color: #16a34a;">OFFICIALLY LIVE & PUBLISHED</strong> on Q-Arovia.
      </p>
      <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 8px; padding: 14px 16px; margin: 20px 0;">
        <div style="font-size: 12px; font-weight: 800; text-transform: uppercase; color: #166534; letter-spacing: 0.5px;">Hospital Status Overview</div>
        <div style="font-size: 17px; font-weight: 800; color: #15803d; margin: 6px 0 2px;">{hospital.name}</div>
        <div style="font-size: 13px; color: #166534;">Verified • Approved • Visible to Patients Worldwide</div>
      </div>
      <p style="font-size: 14px; color: #475569; line-height: 1.6;">
        Patients can now view your hospital profile, browse departments, view consulting doctors, book appointments, and monitor real-time queue tokens from our patient app and website.
      </p>
      <div style="text-align: center; margin: 28px 0 20px;">
        <a href="{HOSPITAL_FRONTEND_URL}" style="background: #0284c7; color: #ffffff; padding: 13px 28px; text-decoration: none; border-radius: 8px; font-weight: 700; font-size: 14px; display: inline-block;">
          🏥 Open Hospital Command Center
        </a>
      </div>
      <div style="background: #f8fafc; border-radius: 8px; padding: 14px 16px; border: 1px dashed #cbd5e1; font-size: 13px; color: #475569; line-height: 1.5;">
        <strong>Quick Launch Checklist:</strong>
        <ol style="margin: 8px 0 0; padding-left: 18px;">
          <li>Review and update doctor schedules & room numbers</li>
          <li>Set token pricing and daily consultation limits</li>
          <li>Test the live OPD queue counter at reception</li>
        </ol>
      </div>
    </div>
    <div style="background: #f8fafc; border-top: 1px solid #e2e8f0; padding: 14px 20px; font-size: 11.5px; color: #94a3b8; text-align: center;">
      Q-Arovia Healthcare Technologies • Automated Official Notification
    </div>
  </div>
</body>
</html>"""
        try:
            threading.Thread(
                target=send_qarovia_email,
                args=(hospital.email, subj),
                kwargs={"text": body, "html": email_html},
                daemon=True,
            ).start()
        except Exception as mail_err:
            logging.warning("Hospital publish notification email failed: %s", mail_err)

    return {
        "success": True,
        "message": "Hospital published to Patient App",
        "hospital": hospital_to_dict(hospital),
    }
# ============================================================
# ADMIN - UNPUBLISH HOSPITAL
# ============================================================

@app.put(
    "/admin/hospitals/{hospital_id}/unpublish"
)
def unpublish_hospital(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id == hospital_id
        )
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    hospital.is_published = False

    db.commit()
    db.refresh(hospital)

    try:
        broadcast_now(ws_manager.broadcast_hospital_status_event(
            hospital.id, hospital.approval_status, bool(hospital.is_published)
        ))
    except Exception as ws_err:
        logging.warning("Hospital unpublish WS broadcast skipped: %s", ws_err)

    invalidate_admin_hospitals_cache(db=db)
    invalidate_hospital_cache(hospital.id, db=db)

    return {
        "success": True,
        "message": "Hospital unpublished",
    }
# ============================================================
# ADMIN - DELETE HOSPITAL (SECURE ARCHIVAL & BACKUP)
# ============================================================

@app.delete("/admin/hospitals/{hospital_id}")
def delete_hospital(
    hospital_id: int,
    reason: Optional[str] = "Administrative decommission",
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    from backup_service import execute_secure_hospital_deletion
    admin_email = current_user.get("email") or "admin"
    result = execute_secure_hospital_deletion(db, hospital_id, admin_email, reason)
    if not result.get("success"):
        raise HTTPException(
            status_code=result.get("status_code", 400),
            detail=result.get("message")
        )

    # Invalidate all public and admin caches
    invalidate_doctor_cache()
    invalidate_hospital_cache()
    invalidate_public_hospitals_cache()
    invalidate_admin_hospitals_cache()

    return result


# ============================================================
# ADMIN - HOSPITAL BACKUP MANAGEMENT
# ============================================================

@app.get("/admin/hospital-backups")
def get_admin_hospital_backups(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """List all hospital backups with integrity status and record counts."""
    from models import HospitalBackup
    backups = db.query(HospitalBackup).order_by(HospitalBackup.created_at.desc()).all()
    results = []
    for b in backups:
        counts = {}
        try:
            counts = json.loads(b.record_counts) if b.record_counts else {}
        except Exception:
            pass
        results.append({
            "id": b.id,
            "backup_id": b.backup_id,
            "hospital_id": b.hospital_id,
            "hospital_name": b.hospital_name,
            "created_at": b.created_at.isoformat() if b.created_at else None,
            "created_by": b.created_by,
            "deletion_reason": b.deletion_reason or "Administrative archival",
            "status": b.status,
            "integrity_status": b.integrity_status,
            "record_counts": counts,
            "checksum_sha256": b.checksum_sha256,
            "backup_version": b.backup_version,
            "file_size_bytes": b.file_size_bytes,
            "restored_at": b.restored_at.isoformat() if b.restored_at else None,
            "is_purged": b.is_purged,
        })
    return results


@app.get("/admin/hospital-backups/{backup_id}")
def get_admin_hospital_backup_detail(
    backup_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Retrieve full manifest and entity breakdown for a single backup."""
    from models import HospitalBackup
    backup = db.query(HospitalBackup).filter(HospitalBackup.backup_id == backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Backup record not found.")

    counts = {}
    manifest = {}
    try:
        counts = json.loads(backup.record_counts) if backup.record_counts else {}
        manifest = json.loads(backup.manifest_data) if backup.manifest_data else {}
    except Exception:
        pass

    return {
        "id": backup.id,
        "backup_id": backup.backup_id,
        "hospital_id": backup.hospital_id,
        "hospital_name": backup.hospital_name,
        "created_at": backup.created_at.isoformat() if backup.created_at else None,
        "created_by": backup.created_by,
        "deletion_reason": backup.deletion_reason,
        "status": backup.status,
        "integrity_status": backup.integrity_status,
        "record_counts": counts,
        "manifest": manifest,
        "checksum_sha256": backup.checksum_sha256,
        "backup_version": backup.backup_version,
        "file_size_bytes": backup.file_size_bytes,
        "restored_at": backup.restored_at.isoformat() if backup.restored_at else None,
        "is_purged": backup.is_purged,
    }


def _load_backup_json(backup) -> dict:
    if backup.is_purged:
        raise HTTPException(status_code=400, detail="Backup archive has been purged.")
    from backup_service import load_backup_bytes
    with SessionLocal() as bkp_db:
        raw_bytes = load_backup_bytes(bkp_db, backup)
    if not raw_bytes:
        raise HTTPException(status_code=404, detail="Backup file not found in durable storage.")
    return json.loads(raw_bytes.decode("utf-8"))


@app.get("/admin/hospital-backups/{backup_id}/doctors")
def get_backup_doctors(
    backup_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """View doctors preserved in the backup snapshot."""
    from models import HospitalBackup
    backup = db.query(HospitalBackup).filter(HospitalBackup.backup_id == backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Backup not found.")
    data = _load_backup_json(backup)
    return {"backup_id": backup_id, "doctors": data.get("doctors", [])}


@app.get("/admin/hospital-backups/{backup_id}/ads")
def get_backup_advertisements(
    backup_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """View advertisements preserved in the backup snapshot."""
    from models import HospitalBackup
    backup = db.query(HospitalBackup).filter(HospitalBackup.backup_id == backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Backup not found.")
    data = _load_backup_json(backup)
    return {"backup_id": backup_id, "advertisements": data.get("advertisements", [])}


@app.get("/admin/hospital-backups/{backup_id}/tokens")
def get_backup_tokens(
    backup_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """View appointments and tokens preserved in the backup snapshot."""
    from models import HospitalBackup
    backup = db.query(HospitalBackup).filter(HospitalBackup.backup_id == backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Backup not found.")
    data = _load_backup_json(backup)
    return {"backup_id": backup_id, "tokens": data.get("tokens", [])}


@app.get("/admin/hospital-backups/{backup_id}/download")
def download_admin_hospital_backup(
    backup_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Download the verified JSON backup archive."""
    from models import HospitalBackup
    backup = db.query(HospitalBackup).filter(HospitalBackup.backup_id == backup_id).first()
    if not backup:
        raise HTTPException(status_code=404, detail="Backup record not found.")
    if backup.is_purged:
        raise HTTPException(status_code=400, detail="Cannot download: Backup archive was purged.")
    from backup_service import load_backup_bytes
    try:
        raw_bytes = load_backup_bytes(db, backup)
    except ValueError as integrity_err:
        raise HTTPException(status_code=500, detail=str(integrity_err))
    if not raw_bytes:
        raise HTTPException(status_code=404, detail="Backup file is missing from secure storage.")

    return Response(
        content=raw_bytes,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{backup.backup_id}.json"'},
    )


@app.post("/admin/hospital-backups/{backup_id}/restore")
def restore_admin_hospital_backup(
    backup_id: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Restores an archived hospital from its backup in unpublished status pending reapproval."""
    from backup_service import restore_hospital_from_backup
    admin_email = current_user.get("email") or "admin"
    result = restore_hospital_from_backup(db, backup_id, admin_email)
    if not result.get("success"):
        raise HTTPException(status_code=result.get("status_code", 400), detail=result.get("message"))
    invalidate_doctor_cache(db=db)
    invalidate_hospital_cache(db=db)
    invalidate_admin_hospitals_cache(db=db)
    return result


@app.delete("/admin/hospital-backups/{backup_id}/permanent")
def purge_admin_hospital_backup(
    backup_id: str,
    confirm: bool = False,
    reason: str = "Administrative purge",
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Permanently deletes the physical backup archive file after explicit admin confirmation."""
    if not confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation (confirm=true) is required for permanent deletion.")
    from backup_service import permanently_delete_backup
    admin_email = current_user.get("email") or "admin"
    result = permanently_delete_backup(db, backup_id, admin_email, reason)
    if not result.get("success"):
        raise HTTPException(status_code=result.get("status_code", 400), detail=result.get("message"))
    return result
# ============================================================
# ADD DOCTOR TO SPECIFIC HOSPITAL
# ============================================================

@app.post("/hospitals/{hospital_id}/doctors")
def add_hospital_doctor(
    hospital_id: int,
    data: HospitalDoctorCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    # Check hospital
    hospital = (
        db.query(Hospital)
        .filter(Hospital.id == hospital_id)
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )
    if hospital.id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot add doctors to another hospital.",
        )

    org, primary_branch = ensure_hospital_org_and_primary_branch(db, hospital)
    # Clean data
    name = data.name.strip()
    department = data.department.strip()

    specialization = (
        data.specialization.strip()
        if data.specialization
        else None
    )

    experience = (
        data.experience.strip()
        if data.experience
        else None
    )

    # Validate required fields
    if not name:
        raise HTTPException(
            status_code=400,
            detail="Doctor name is required",
        )

    if not department:
        raise HTTPException(
            status_code=400,
            detail="Department is required",
        )

    # Validate available days
    valid_days = {
        "Monday", "Tuesday", "Wednesday",
        "Thursday", "Friday", "Saturday", "Sunday"
    }

    available_days = []

    if data.available_days:
        available_days = [
            day.strip().capitalize()
            for day in data.available_days.split(",")
            if day.strip()
        ]

        invalid_days = [
            day for day in available_days
            if day not in valid_days
        ]

        if invalid_days:
            raise HTTPException(
                status_code=400,
                detail="Invalid availability day: "
                + ", ".join(invalid_days),
            )

        available_days = list(dict.fromkeys(available_days))

    # Validate consultation times
    from datetime import datetime

    start_time = (
        data.start_time.strip()
        if data.start_time
        else None
    )

    end_time = (
        data.end_time.strip()
        if data.end_time
        else None
    )

    if bool(start_time) != bool(end_time):
        raise HTTPException(
            status_code=400,
            detail="Enter both start time and end time.",
        )

    if start_time and end_time:
        try:
            start = datetime.strptime(start_time, "%H:%M")
            end = datetime.strptime(end_time, "%H:%M")
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Times must use HH:MM format, for example 09:00.",
            )

        if start >= end:
            raise HTTPException(
                status_code=400,
                detail="End time must be later than start time.",
            )

    fee_val = max(0, int(data.token_fee)) if getattr(data, "token_fee", None) is not None else int(hospital.token_fee or 50)
    prof = _get_or_create_org_doctor_profile(
        db=db,
        hospital=hospital,
        org=org,
        name=name,
        department=department,
        specialization=specialization,
        experience=experience,
        default_token_fee=fee_val,
        profile_id=getattr(data, "doctor_profile_id", None),
    )

    requested_branch_ids = getattr(data, "branch_ids", None)
    if requested_branch_ids:
        target_bids = []
        for raw_bid in requested_branch_ids:
            sb = resolve_hospital_branch_scope(db, current_user, int(raw_bid))
            if sb is not None and sb not in target_bids:
                target_bids.append(sb)
    else:
        scoped_bid = resolve_hospital_branch_scope(db, current_user, getattr(data, "branch_id", None))
        target_bids = [scoped_bid if scoped_bid is not None else primary_branch.id]

    assigned_dicts = []
    for t_bid in target_bids:
        target_branch = db.query(HospitalBranch).filter(HospitalBranch.id == t_bid).first()
        existing_doc = db.query(Doctor).filter(
            Doctor.hospital_id == hospital_id,
            Doctor.branch_id == t_bid,
            or_(
                Doctor.doctor_profile_id == prof.id,
                and_(
                    func.lower(Doctor.name) == func.lower(prof.name),
                    func.lower(Doctor.department) == func.lower(prof.department),
                ),
            ),
        ).first()
        if existing_doc:
            existing_doc.doctor_profile_id = prof.id
            existing_doc.is_available = bool(data.is_available)
            if specialization:
                existing_doc.specialization = specialization
            if experience:
                existing_doc.experience = experience
            if getattr(data, "room_number", None):
                existing_doc.room_number = data.room_number.strip()
            if getattr(data, "token_fee", None) is not None:
                existing_doc.token_fee = fee_val
            if available_days:
                existing_doc.available_days = ",".join(available_days)
            if start_time and end_time:
                existing_doc.start_time = start_time
                existing_doc.end_time = end_time
            if prof.image_url and not existing_doc.image_url:
                existing_doc.image_url = prof.image_url
            db.flush()
            assigned_dicts.append(doctor_to_dict(existing_doc, hospital, target_branch))
        else:
            doc = Doctor(
                hospital_id=hospital_id,
                organization_id=org.id,
                branch_id=t_bid,
                doctor_profile_id=prof.id,
                name=prof.name,
                department=prof.department,
                specialization=specialization or prof.specialization,
                experience=experience or prof.experience,
                image_url=prof.image_url,
                available_days=",".join(available_days) or None,
                start_time=start_time,
                end_time=end_time,
                is_available=data.is_available,
                room_number=data.room_number.strip() if getattr(data, "room_number", None) else None,
                token_fee=fee_val,
            )
            db.add(doc)
            db.flush()
            assigned_dicts.append(doctor_to_dict(doc, hospital, target_branch))

    db.commit()
    invalidate_doctor_cache(db=db)
    invalidate_hospital_cache(hospital_id, db=db)

    return {
        "success": True,
        "message": "Doctor added successfully",
        "doctor_profile_id": prof.id,
        "doctor": assigned_dicts[0],
        "doctors": assigned_dicts,
    }
# ============================================================
# ADMIN - APPROVE PAYMENT ACCOUNT
# ============================================================

#============================================================
# ADMIN - REVENUE (CACHED)
# ============================================================

_ADMIN_REVENUE_CACHE = {}
_ADMIN_REVENUE_CACHE_TTL = 30.0

def get_cached_admin_revenue():
    item = _ADMIN_REVENUE_CACHE.get("rev")
    if item:
        ts, data = item
        if (time.time() - ts) < _ADMIN_REVENUE_CACHE_TTL:
            return data
    return None

def set_cached_admin_revenue(data):
    _ADMIN_REVENUE_CACHE["rev"] = (time.time(), data)

def invalidate_admin_revenue_cache():
    _ADMIN_REVENUE_CACHE.clear()

@app.get("/admin/revenue")
def admin_revenue(
    response: Response = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    cached = get_cached_admin_revenue()
    if cached is not None:
        if response:
            response.headers["Cache-Control"] = "private, max-age=30"
            response.headers["X-Cache"] = "HIT"
        return cached

    # Use SQL aggregation instead of fetching all rows into Python memory
    token_agg = db.query(
        func.coalesce(func.sum(func.cast(Token.token_fee, Integer)), 0).label("hospital_revenue"),
        func.coalesce(func.sum(func.cast(Token.platform_fee, Integer)), 0).label("platform_revenue"),
        func.coalesce(func.sum(func.cast(Token.total_amount, Integer)), 0).label("total_collected"),
        func.count(Token.id).label("token_count"),
    ).filter(Token.payment_status == "paid", Token.status != "cancelled").one()

    hospital_revenue = int(token_agg.hospital_revenue or 0)
    platform_revenue = int(token_agg.platform_revenue or 0)
    total_collected_tokens = int(token_agg.total_collected or 0)
    token_count = int(token_agg.token_count or 0)

    # Ads aggregation with type split
    ads_agg = db.query(
        HospitalAdvertisement.ad_type,
        func.coalesce(func.sum(func.cast(HospitalAdvertisement.amount_paid, Integer)), 0).label("revenue"),
        func.count(HospitalAdvertisement.id).label("count"),
    ).filter(
        HospitalAdvertisement.payment_status == "paid"
    ).group_by(HospitalAdvertisement.ad_type).all()

    banner_ads_revenue = 0
    video_ads_revenue = 0
    banner_ads_count = 0
    video_ads_count = 0
    ads_count = 0
    for row in ads_agg:
        ads_count += int(row.count or 0)
        if (row.ad_type or "banner") == "video":
            video_ads_revenue += int(row.revenue or 0)
            video_ads_count += int(row.count or 0)
        else:
            banner_ads_revenue += int(row.revenue or 0)
            banner_ads_count += int(row.count or 0)
    ads_revenue = banner_ads_revenue + video_ads_revenue

    total_developer_revenue = platform_revenue + ads_revenue
    total_collected = total_collected_tokens + ads_revenue

    result = {
        "success": True,
        "hospital_revenue": hospital_revenue,
        "token_revenue": hospital_revenue,
        "platform_revenue": platform_revenue,
        "ads_revenue": ads_revenue,
        "banner_ads_revenue": banner_ads_revenue,
        "video_ads_revenue": video_ads_revenue,
        "ads_count": ads_count,
        "banner_ads_count": banner_ads_count,
        "video_ads_count": video_ads_count,
        "developer_total_revenue": total_developer_revenue,
        "total_revenue": total_developer_revenue,
        "total_collected": total_collected,
        "token_count": token_count,
        "total_tokens": token_count,
        "platform_fee_per_token": PLATFORM_FEE,
    }

    set_cached_admin_revenue(result)
    if response:
        response.headers["Cache-Control"] = "private, max-age=30"
        response.headers["X-Cache"] = "MISS"

    return result


# ============================================================
# ADMIN - PAYMENT LIST
# ============================================================

@app.get("/admin/payments")
def admin_payments(
    limit: int = 200,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    payments = (
        db.query(Token)
        .filter(Token.payment_status == "paid")
        .order_by(Token.created_at.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )

    return [token_to_dict(payment) for payment in payments]

# ADMIN - ALL TOKENS (ADMIN AUTHENTICATION REQUIRED)
# ============================================================

@app.get("/admin/tokens")
def admin_tokens(
    limit: Optional[int] = None,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """
    Returns all hospital tokens enriched with full patient details (demographics, contact)
    and complete hospital details for 360-degree admin visibility.
    """
    token_query = (
        db.query(Token)
        .order_by(
            Token.appointment_date.desc(),
            Token.created_at.desc()
        )
    )
    if limit is not None and limit > 0:
        tokens = token_query.offset(offset).limit(limit).all()
    else:
        tokens = token_query.all()

    # Pre-load hospitals and patients in batch maps for 0ms execution
    hospital_map = {h.id: h for h in db.query(Hospital).all()}
    patient_map = {p.id: p for p in db.query(Patient).all()}
    phone_patient_map = {p.phone.strip(): p for p in patient_map.values() if p.phone}
    email_patient_map = {p.email.strip().lower(): p for p in patient_map.values() if p.email}

    results = []
    for token in tokens:
        d = token_to_dict(token)
        patient = patient_map.get(token.patient_id)
        if not patient and token.patient_phone:
            patient = phone_patient_map.get(token.patient_phone.strip())
        if not patient and token.patient_email:
            patient = email_patient_map.get(token.patient_email.strip().lower())

        if patient:
            p_name = patient.full_name or "Unknown Patient"
            d["patient_full_details"] = {
                "id": patient.id,
                "name": p_name,
                "full_name": p_name,
                "patient_name": p_name,
                "email": patient.email,
                "phone": patient.phone or "—",
                "age": patient.age or "—",
                "gender": patient.gender or "—",
                "blood_group": patient.blood_group or "—",
                "address": patient.address or "—",
                "emergency_contact": patient.emergency_contact or "—",
                "created_at": patient.created_at.isoformat() if patient.created_at else None,
            }
        else:
            w_name = token.patient_name or "Walk-in Patient"
            d["patient_full_details"] = {
                "id": None,
                "name": w_name,
                "full_name": w_name,
                "patient_name": w_name,
                "email": token.patient_email or "—",
                "phone": token.patient_phone or "—",
                "age": token.patient_age or "—",
                "gender": token.patient_gender or "—",
                "blood_group": "—",
                "address": "Walk-in registration",
                "emergency_contact": "—",
                "created_at": token.created_at.isoformat() if token.created_at else None,
            }

        hosp = hospital_map.get(token.hospital_id)
        d["hospital_details"] = {
            "id": hosp.id if hosp else token.hospital_id,
            "name": hosp.name if hosp else (token.hospital or "—"),
            "city": hosp.city if hosp else "—",
            "phone": hosp.phone if hosp else "—",
            "address": hosp.address if hosp else "—",
            "operating_hours": getattr(hosp, "operating_hours_12h", "09:00 AM - 09:00 PM") if hosp else "09:00 AM - 09:00 PM",
        }
        results.append(d)

    return results

# ============================================================
# TOKEN COLLECTION HISTORY (PER DAY & PER MONTH)
# ============================================================

@app.get("/hospital/collection-summary")
@app.get("/hospitals/{hospital_id}/collection-summary")
def get_hospital_collection_summary(
    hospital_id: Optional[int] = None,
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """
    Returns Token Collection History breakdown:
    - Today's collection & token count
    - Current month's collection & token count
    - All-time collection & token count
    - Filterable collection records (date, patient name, token number, doctor, department, payment type, amount)
    - Daily history list (per day)
    - Monthly history list (per month)
    """
    user_role = current_user.get("role")
    if user_role == "hospital":
        acc_role = current_user.get("account_role") or _resolve_hospital_account_role(
            current_user.get("staff_id"), current_user.get("staff_role")
        )
        if acc_role == "hospital_staff" or (acc_role == "branch_manager" and not current_user.get("can_view_finance")):
            raise HTTPException(
                status_code=403,
                detail="Hospital Owner permission required to access financial collection history.",
            )
        check_hospital_perm(current_user, "finance")
    auth_user_id = current_user.get("user_id")

    if user_role == "hospital":
        target_hospital_id = int(auth_user_id) if auth_user_id is not None else None
    elif user_role == "admin":
        target_hospital_id = int(hospital_id or auth_user_id) if (hospital_id or auth_user_id) is not None else None
    else:
        raise HTTPException(status_code=403, detail="Unauthorized access to hospital collection history.")

    hospital = db.query(Hospital).filter(Hospital.id == target_hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found.")

    ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
    ist_today = ist_now.date()
    curr_month_str = ist_today.strftime("%Y-%m")

    scoped_branch_id = branch_id
    if user_role == "hospital":
        scoped_branch_id = resolve_hospital_branch_scope(db, current_user, branch_id)

    # Fetch all non-cancelled, non-refunded collection & completed tokens across full history
    status_norm = func.lower(func.coalesce(Token.status, ""))
    payment_norm = func.lower(func.coalesce(Token.payment_status, ""))
    tok_q = db.query(Token).filter(
        Token.hospital_id == target_hospital_id,
        status_norm != "cancelled",
        payment_norm != "refunded",
        or_(
            status_norm == "completed",
            Token.booking_type == "WALK_IN",
            and_(
                payment_norm.in_(["paid", "succeeded", "completed", "captured", "success"]),
                or_(
                    Token.token_fee > 0,
                    Token.total_amount > 0,
                )
            )
        )
    )
    if scoped_branch_id is not None:
        tok_q = tok_q.filter(_branch_filter_clause(db, Token, scoped_branch_id))
    valid_tokens = tok_q.order_by(Token.appointment_date.desc(), Token.id.desc()).all()

    today_collection = 0
    today_tokens_count = 0
    today_completed_count = 0
    month_collection = 0
    month_tokens_count = 0
    month_completed_count = 0
    all_time_collection = 0
    all_time_tokens_count = 0
    all_time_completed_count = 0

    detailed_records = []
    daily_map = {}
    monthly_map = {}

    days_short = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    for t in valid_tokens:
        d = t.appointment_date or (t.created_at.date() if t.created_at else ist_today)
        d_str = str(d)
        m_str = d.strftime("%Y-%m")
        m_name = d.strftime("%B %Y")
        day_name = days_short[d.weekday()]

        is_walkin = ((t.booking_type or "").upper() == "WALK_IN")
        is_completed = ((t.status or "").lower() == "completed")
        is_paid = ((t.payment_status or "").lower() in ("paid", "succeeded", "completed", "captured", "success"))
        raw_fee = int(t.token_fee or 0)
        fee = raw_fee if is_paid else 0
        booking_type_label = "Walk-in" if is_walkin else "Online"
        payment_type_label = ("Walk-in (Paid)" if (is_walkin and is_paid and fee > 0) else ("Walk-in (Counter)" if is_walkin else ("Online (Paid)" if is_paid else "Online")))

        all_time_collection += fee
        all_time_tokens_count += 1
        if is_completed:
            all_time_completed_count += 1

        is_today = (d == ist_today)
        is_this_month = (m_str == curr_month_str)

        if is_today:
            today_collection += fee
            today_tokens_count += 1
            if is_completed:
                today_completed_count += 1

        if is_this_month:
            month_collection += fee
            month_tokens_count += 1
            if is_completed:
                month_completed_count += 1

        rec = {
            "id": t.id,
            "date": d_str,
            "date_display": d.strftime("%d %b %Y"),
            "patient_name": t.patient_name,
            "patient_phone": t.patient_phone or "-",
            "token_number": t.token_number,
            "doctor": t.doctor,
            "department": t.department,
            "booking_type": booking_type_label,
            "payment_type": payment_type_label,
            "payment_status": t.payment_status,
            "amount": fee,
            "status": t.status,
            "is_today": is_today,
            "is_this_month": is_this_month,
        }
        detailed_records.append(rec)

        # Daily mapping
        if d_str not in daily_map:
            label = "Today" if is_today else ("Yesterday" if d == (ist_today - timedelta(days=1)) else day_name)
            daily_map[d_str] = {
                "date": d_str,
                "date_display": f"{d.strftime('%d %b %Y')} ({label})",
                "day_name": day_name,
                "total_tokens": 0,
                "online_tokens": 0,
                "walkin_tokens": 0,
                "completed_tokens": 0,
                "collection": 0,
            }

        daily_map[d_str]["total_tokens"] += 1
        if is_walkin:
            daily_map[d_str]["walkin_tokens"] += 1
        else:
            daily_map[d_str]["online_tokens"] += 1
        if is_completed:
            daily_map[d_str]["completed_tokens"] += 1
        daily_map[d_str]["collection"] += fee

        # Monthly mapping
        if m_str not in monthly_map:
            monthly_map[m_str] = {
                "month": m_str,
                "month_name": m_name,
                "is_current": is_this_month,
                "total_tokens": 0,
                "online_tokens": 0,
                "walkin_tokens": 0,
                "completed_tokens": 0,
                "collection": 0,
            }

        monthly_map[m_str]["total_tokens"] += 1
        if is_walkin:
            monthly_map[m_str]["walkin_tokens"] += 1
        else:
            monthly_map[m_str]["online_tokens"] += 1
        if is_completed:
            monthly_map[m_str]["completed_tokens"] += 1
        monthly_map[m_str]["collection"] += fee

    daily_history = [v for k, v in sorted(daily_map.items(), key=lambda x: x[0], reverse=True)]
    monthly_history = [v for k, v in sorted(monthly_map.items(), key=lambda x: x[0], reverse=True)]

    return {
        "success": True,
        "hospital_id": hospital.id,
        "branch_id": scoped_branch_id,
        "hospital_name": hospital.name,
        "hospital_fee": int(hospital.token_fee or 0),
        "today": {
            "date": str(ist_today),
            "date_display": ist_today.strftime("%d %b %Y"),
            "collection": today_collection,
            "total_tokens": today_tokens_count,
            "completed_tokens": today_completed_count,
        },
        "this_month": {
            "month": curr_month_str,
            "month_name": ist_today.strftime("%B %Y"),
            "collection": month_collection,
            "total_tokens": month_tokens_count,
            "completed_tokens": month_completed_count,
        },
        "all_time": {
            "total_collection": all_time_collection,
            "total_tokens": all_time_tokens_count,
            "completed_tokens": all_time_completed_count,
        },
        "records": detailed_records,
        "records_today": [r for r in detailed_records if r["is_today"]],
        "records_month": [r for r in detailed_records if r["is_this_month"]],
        "daily_history": daily_history,
        "monthly_history": monthly_history,
    }


@app.get("/admin/collection-summary")
def get_admin_collection_summary(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """
    Returns Platform-Wide Token Collection History:
    - Today's platform-wide collection
    - Monthly collection
    - Daily & Monthly collection breakdown across all hospitals
    """
    ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
    ist_today = ist_now.date()
    curr_month_str = ist_today.strftime("%Y-%m")

    tokens = (
        db.query(Token)
        .filter(
            Token.status != "cancelled",
            Token.payment_status != "refunded"
        )
        .order_by(Token.appointment_date.desc(), Token.id.desc())
        .all()
    )

    daily_map = {}
    monthly_map = {}

    today_summary = {
        "date": str(ist_today),
        "date_display": ist_today.strftime("%d %b %Y"),
        "total_tokens": 0,
        "online_tokens": 0,
        "walkin_tokens": 0,
        "completed_tokens": 0,
        "hospital_collection": 0,
        "platform_fee": 0,
        "total_gross": 0,
    }

    month_summary = {
        "month": curr_month_str,
        "month_name": ist_today.strftime("%B %Y"),
        "total_tokens": 0,
        "online_tokens": 0,
        "walkin_tokens": 0,
        "completed_tokens": 0,
        "hospital_collection": 0,
        "platform_fee": 0,
        "total_gross": 0,
    }

    days_short = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    for t in tokens:
        d = t.appointment_date
        if not d:
            continue
        d_str = str(d)
        m_str = d.strftime("%Y-%m")
        m_name = d.strftime("%B %Y")
        day_name = days_short[d.weekday()]

        is_walkin = (t.booking_type == "WALK_IN")
        fee = 0 if is_walkin else int(t.token_fee or 0)
        p_fee = 0 if is_walkin else int(t.platform_fee or 0)
        gross = 0 if is_walkin else int(t.total_amount or (fee + p_fee))
        is_completed = (t.status == "completed")

        # Daily mapping
        if d_str not in daily_map:
            label = "Today" if d == ist_today else ("Yesterday" if d == (ist_today - timedelta(days=1)) else day_name)
            daily_map[d_str] = {
                "date": d_str,
                "date_display": f"{d.strftime('%d %b %Y')} ({label})",
                "day_name": day_name,
                "total_tokens": 0,
                "online_tokens": 0,
                "walkin_tokens": 0,
                "completed_tokens": 0,
                "hospital_collection": 0,
                "platform_fee": 0,
                "total_gross": 0,
            }

        daily_map[d_str]["total_tokens"] += 1
        if is_walkin: daily_map[d_str]["walkin_tokens"] += 1
        else: daily_map[d_str]["online_tokens"] += 1
        if is_completed: daily_map[d_str]["completed_tokens"] += 1
        daily_map[d_str]["hospital_collection"] += fee
        daily_map[d_str]["platform_fee"] += p_fee
        daily_map[d_str]["total_gross"] += gross

        # Monthly mapping
        if m_str not in monthly_map:
            monthly_map[m_str] = {
                "month": m_str,
                "month_name": m_name,
                "is_current": (m_str == curr_month_str),
                "total_tokens": 0,
                "online_tokens": 0,
                "walkin_tokens": 0,
                "completed_tokens": 0,
                "hospital_collection": 0,
                "platform_fee": 0,
                "total_gross": 0,
            }

        monthly_map[m_str]["total_tokens"] += 1
        if is_walkin: monthly_map[m_str]["walkin_tokens"] += 1
        else: monthly_map[m_str]["online_tokens"] += 1
        if is_completed: monthly_map[m_str]["completed_tokens"] += 1
        monthly_map[m_str]["hospital_collection"] += fee
        monthly_map[m_str]["platform_fee"] += p_fee
        monthly_map[m_str]["total_gross"] += gross

        # Today
        if d == ist_today:
            today_summary["total_tokens"] += 1
            if is_walkin: today_summary["walkin_tokens"] += 1
            else: today_summary["online_tokens"] += 1
            if is_completed: today_summary["completed_tokens"] += 1
            today_summary["hospital_collection"] += fee
            today_summary["platform_fee"] += p_fee
            today_summary["total_gross"] += gross

        # Month
        if m_str == curr_month_str:
            month_summary["total_tokens"] += 1
            if is_walkin: month_summary["walkin_tokens"] += 1
            else: month_summary["online_tokens"] += 1
            if is_completed: month_summary["completed_tokens"] += 1
            month_summary["hospital_collection"] += fee
            month_summary["platform_fee"] += p_fee
            month_summary["total_gross"] += gross

    daily_history = [v for k, v in sorted(daily_map.items(), key=lambda x: x[0], reverse=True)]
    monthly_history = [v for k, v in sorted(monthly_map.items(), key=lambda x: x[0], reverse=True)]

    return {
        "success": True,
        "today": today_summary,
        "this_month": month_summary,
        "daily_history": daily_history,
        "monthly_history": monthly_history,
    }


@app.get("/hospitals/{hospital_id}/tokens")
def hospital_tokens(
    hospital_id: int,
    date: Optional[str] = None,
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    # Hospital can only access its own queue
    if hospital_id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot access another hospital's tokens."
        )

    scoped_branch_id = resolve_hospital_branch_scope(db, current_user, branch_id)

    # 1. Automatic 90-day retention purge
    purge_expired_hospital_tokens(db, hospital_id=hospital_id)

    query = db.query(Token).filter(Token.hospital_id == hospital_id)
    if scoped_branch_id is not None:
        query = query.filter(_branch_filter_clause(db, Token, scoped_branch_id))

    if date:
        try:
            parsed_date = datetime.strptime(date.strip(), "%Y-%m-%d").date()
            query = query.filter(Token.appointment_date == parsed_date)
        except ValueError:
            pass

    # Stored and returned as per appointment date (newest first) and token number (ascending)
    tokens = (
        query.order_by(
            Token.appointment_date.desc(),
            Token.token_number.asc(),
        )
        .all()
    )

    return [
        token_to_dict(token)
        for token in tokens
    ]


@app.post("/hospitals/{hospital_id}/tokens/purge-expired")
def hospital_purge_expired_tokens(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    """Hospital: Purge tokens older than 90 days for this hospital."""
    if hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="Unauthorized")

    deleted = purge_expired_hospital_tokens(db, hospital_id=hospital_id)
    ist_now = datetime.utcnow() + timedelta(hours=5, minutes=30)
    cutoff_date = (ist_now - timedelta(days=90)).date()

    return {
        "success": True,
        "deleted_count": deleted,
        "retention_days": 90,
        "cutoff_date": str(cutoff_date),
        "message": f"Successfully purged {deleted} token(s) older than 90 days (before {cutoff_date})."
    }
# ============================================================
# ADMIN - HOSPITAL REVENUE (ADMIN AUTHENTICATION REQUIRED)
# ============================================================

@app.get("/admin/hospitals/{hospital_id}/revenue")
def admin_hospital_revenue(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = (
        db.query(Hospital)
        .filter(
            Hospital.id == hospital_id
        )
        .first()
    )

    if not hospital:
        raise HTTPException(
            status_code=404,
            detail="Hospital not found",
        )

    # Use SQL aggregation instead of fetching all paid tokens into memory
    agg = db.query(
        func.count(Token.id).label("paid_count"),
        func.coalesce(func.sum(func.cast(Token.token_fee, Integer)), 0).label("hospital_revenue"),
        func.coalesce(func.sum(func.cast(Token.platform_fee, Integer)), 0).label("platform_revenue"),
        func.coalesce(func.sum(func.cast(Token.total_amount, Integer)), 0).label("total_collected"),
    ).filter(
        Token.hospital_id == hospital_id,
        Token.payment_status == "paid",
        Token.status != "cancelled",
    ).one()

    return {
        "success": True,
        "hospital_id": hospital.id,
        "hospital": hospital.name,
        "paid_tokens": int(agg.paid_count or 0),
        "hospital_revenue": int(agg.hospital_revenue or 0),
        "platform_revenue": int(agg.platform_revenue or 0),
        "total_collected": int(agg.total_collected or 0),
    }
# ============================================================
# STARTUP ROUTINE & 90-DAY RETENTION MAINTENANCE
# ============================================================

_MAIN_EVENT_LOOP = None

def broadcast_now(coro):
    global _MAIN_EVENT_LOOP
    try:
        if _MAIN_EVENT_LOOP is not None and _MAIN_EVENT_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(coro, _MAIN_EVENT_LOOP)
        else:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    asyncio.create_task(coro)
                else:
                    loop.run_until_complete(coro)
            except RuntimeError:
                asyncio.run(coro)
    except Exception as e:
        logging.warning("WebSocket broadcast_now warning: %s", e)

def _run_startup_maintenance_worker():
    """Background startup maintenance: purge expired tokens, inquiries, and distributed state."""
    db = SessionLocal()
    try:
        purged = purge_expired_hospital_tokens(db)
        if purged:
            logging.info("Startup Maintenance: Automatically deleted %d token(s) older than 90 days.", purged)
        purge_expired_patient_inquiries(db)
        dist_counts = prune_expired_distributed_state(db)
        logging.info("Startup Maintenance: Pruned distributed state: %s", dist_counts)
    except Exception as exc:
        logging.warning("Startup maintenance note: %s", exc)
    finally:
        db.close()


@app.on_event("startup")
def on_app_startup():
    global _MAIN_EVENT_LOOP
    try:
        _MAIN_EVENT_LOOP = asyncio.get_event_loop()
    except Exception:
        pass
    threading.Thread(
        target=_run_startup_maintenance_worker,
        name="startup-maintenance",
        daemon=True,
    ).start()

print()
print("================================================")
print("Q-Arovia FastAPI backend loaded")
print(f"Version: 11.1.0 (FastAPI {fastapi.__version__})")
print(
    f"Razorpay configured: "
    f"{bool(razorpay_client)}"
)
print(
    f"Google Client ID configured: "
    f"{bool(GOOGLE_CLIENT_ID)}"
)
print("Token Retention: 90 Days Auto-Prune Active")
print("================================================")


# ============================================================
# ADMIN - UPLOAD HOSPITAL CERTIFICATE
# ============================================================
@app.post("/admin/hospitals/{hospital_id}/certificate")
async def admin_upload_hospital_certificate(
    hospital_id: int,
    certificate: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    content_type = (certificate.content_type or "").lower()
    if content_type not in ALLOWED_CERTIFICATE_TYPES:
        raise HTTPException(status_code=400, detail="Only PDF, JPG, or PNG files are allowed.")

    content = await certificate.read()
    if not content:
        raise HTTPException(status_code=400, detail="Certificate file is empty.")
    if len(content) > MAX_CERTIFICATE_SIZE:
        raise HTTPException(status_code=400, detail="Certificate file must be 10 MB or smaller.")

    orig_name = certificate.filename or "certificate"
    ext = os.path.splitext(orig_name)[1].lower()
    unique_name = f"hospital_{secrets.token_hex(16)}{ext}"
    store_object(BUCKET_HOSPITAL_MEDIA, f"certificates/{unique_name}", content, content_type, db=db)
    cert_path = os.path.join(UPLOAD_DIR, unique_name)
    try:
        with open(cert_path, "wb") as f:
            f.write(content)
    except Exception as e:
        print("Certificate disk write error:", e)

    hospital.license_certificate = unique_name
    hospital.certificate_original_name = orig_name
    hospital.certificate_content_type = content_type
    hospital.certificate_uploaded_at = datetime.utcnow()
    hospital.certificate_base64 = base64.b64encode(content).decode("utf-8")
    db.commit()
    db.refresh(hospital)

    return {
        "success": True,
        "message": "Hospital certificate uploaded successfully.",
        "hospital": hospital_to_dict(hospital),
    }


# ============================================================
# ADMIN - UPLOAD HOSPITAL COVER PHOTO
# ============================================================
@app.post("/admin/hospitals/{hospital_id}/photo")
async def admin_upload_hospital_photo(
    hospital_id: int,
    photo: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    content_type = (photo.content_type or "").lower()
    if content_type not in ALLOWED_HOSPITAL_PHOTO_TYPES:
        raise HTTPException(status_code=400, detail="Please upload a JPG, PNG, or WEBP image.")

    content = await photo.read(MAX_HOSPITAL_PHOTO_SIZE + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The photo is empty.")
    if len(content) > MAX_HOSPITAL_PHOTO_SIZE:
        raise HTTPException(status_code=413, detail="Photo must be 5 MB or smaller.")

    ext = ALLOWED_HOSPITAL_PHOTO_TYPES[content_type]
    filename = f"hospital_{hospital_id}_{uuid.uuid4().hex}{ext}"
    store_object(BUCKET_HOSPITAL_MEDIA, f"photos/{filename}", content, content_type, db=db)
    destination = os.path.join(HOSPITAL_PHOTO_DIR, filename)
    try:
        with open(destination, "wb") as f:
            f.write(content)
    except Exception as e:
        print("Photo disk write error:", e)

    hospital.image_url = f"/hospital-photos/{filename}"
    hospital.photo_base64 = base64.b64encode(content).decode("utf-8")
    db.commit()
    db.refresh(hospital)

    invalidate_hospital_cache(hospital_id, db=db)
    invalidate_admin_hospitals_cache(db=db)

    return {
        "success": True,
        "message": "Hospital cover photo uploaded successfully.",
        "hospital": hospital_to_dict(hospital),
    }


# ============================================================
# HOSPITAL - RE-UPLOAD / UPDATE OWN CERTIFICATE
# ============================================================
@app.post("/hospitals/{hospital_id}/certificate")
async def hospital_upload_certificate(
    hospital_id: int,
    certificate: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")
    if hospital.id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="You cannot upload a certificate for another hospital")

    # Allow initial upload or re-upload after REJECTED verification status; lock during PENDING/VERIFIED
    cert_status = str(getattr(hospital, "certificate_verification_status", "") or "").upper()
    if cert_status != "REJECTED" and (hospital.license_certificate or hospital.certificate_uploaded_at or hospital.certificate_base64):
        raise HTTPException(
            status_code=400,
            detail="Your hospital certificate has already been submitted and is locked for verification. Re-uploading is not permitted."
        )

    content_type = (certificate.content_type or "").lower()
    if content_type not in ALLOWED_CERTIFICATE_TYPES:
        raise HTTPException(status_code=400, detail="Only PDF, JPG, or PNG files are allowed.")

    content = await certificate.read()
    if not content:
        raise HTTPException(status_code=400, detail="Certificate file is empty.")
    if len(content) > MAX_CERTIFICATE_SIZE:
        raise HTTPException(status_code=400, detail="Certificate file must be 10 MB or smaller.")

    orig_name = certificate.filename or "certificate"
    ext = os.path.splitext(orig_name)[1].lower()
    unique_name = f"hospital_{secrets.token_hex(16)}{ext}"
    store_object(BUCKET_HOSPITAL_MEDIA, f"certificates/{unique_name}", content, content_type, db=db)
    cert_path = os.path.join(UPLOAD_DIR, unique_name)
    try:
        with open(cert_path, "wb") as f:
            f.write(content)
    except Exception as e:
        print("Certificate disk write error:", e)

    hospital.license_certificate = unique_name
    hospital.certificate_original_name = orig_name
    hospital.certificate_content_type = content_type
    hospital.certificate_uploaded_at = datetime.utcnow()
    hospital.certificate_base64 = base64.b64encode(content).decode("utf-8")
    hospital.certificate_verification_status = "PENDING"
    db.commit()
    db.refresh(hospital)

    return {
        "success": True,
        "message": "Certificate uploaded successfully.",
        "hospital": hospital_to_dict(hospital),
    }


# ============================================================
# DOCTOR PHOTO UPLOAD & SERVING
# ============================================================

@app.post("/doctors/{doctor_id}/photo")
async def upload_doctor_photo(
    doctor_id: int,
    photo: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    """Upload a doctor photo for patient browsing cards."""
    doctor = db.query(Doctor).filter(Doctor.id == doctor_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")

    if doctor.hospital_id != current_user["user_id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot upload a photo for another hospital's doctor",
        )
    resolve_hospital_branch_scope(db, current_user, getattr(doctor, "branch_id", None))

    content_type = (photo.content_type or "").lower()
    if content_type not in ALLOWED_DOCTOR_PHOTO_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Please upload a JPG, PNG, or WEBP image.",
        )

    content = await photo.read(MAX_DOCTOR_PHOTO_SIZE + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The photo is empty.")
    if len(content) > MAX_DOCTOR_PHOTO_SIZE:
        raise HTTPException(status_code=413, detail="Photo must be 5 MB or smaller.")

    extension = ALLOWED_DOCTOR_PHOTO_TYPES[content_type]
    filename = f"doctor_{doctor_id}_{uuid.uuid4().hex}{extension}"
    destination = os.path.join(DOCTOR_PHOTO_DIR, filename)

    # Auto-frame and normalize uploaded doctor photo so it never zooms in or distorts in avatars
    processed_content = content
    try:
        from PIL import Image, ImageOps
        import io
        img = Image.open(io.BytesIO(content))
        img = ImageOps.exif_transpose(img)
        w, h = img.size

        # For portrait photos (h > w): crop balanced square centered on upper body / head
        if h > w:
            crop_size = w
            top = max(0, min(int((h - w) * 0.35), h - crop_size))
            img = img.crop((0, top, w, top + crop_size))
        elif w > h:
            crop_size = h
            left = (w - h) // 2
            img = img.crop((left, 0, left + crop_size, h))

        if img.width > 600:
            img = img.resize((600, 600), Image.Resampling.LANCZOS)

        out_buf = io.BytesIO()
        img.convert("RGB").save(out_buf, format="JPEG", quality=88, optimize=True)
        processed_content = out_buf.getvalue()
        filename = f"doctor_{doctor_id}_{uuid.uuid4().hex}.jpg"
        destination = os.path.join(DOCTOR_PHOTO_DIR, filename)
    except Exception:
        pass

    stored_ct = "image/jpeg" if filename.lower().endswith(".jpg") or filename.lower().endswith(".jpeg") else content_type
    store_object(BUCKET_DOCTOR_PHOTOS, filename, processed_content, stored_ct or "image/jpeg", db=db)

    try:
        with open(destination, "wb") as output_file:
            output_file.write(processed_content)
    except Exception:
        pass

    old_url = doctor.image_url
    new_doc_img_url = f"/doctor-photos/{filename}"
    doctor.image_url = new_doc_img_url
    doctor.photo_base64 = None  # Avoid duplicating binary images into Doctor table rows on new uploads
    if getattr(doctor, "doctor_profile_id", None):
        prof = db.query(OrganizationDoctorProfile).filter(
            OrganizationDoctorProfile.id == doctor.doctor_profile_id
        ).first()
        if prof:
            prof.image_url = new_doc_img_url
        db.query(Doctor).filter(
            Doctor.doctor_profile_id == doctor.doctor_profile_id,
            Doctor.hospital_id == doctor.hospital_id,
        ).update({"image_url": new_doc_img_url}, synchronize_session=False)
    db.commit()
    db.refresh(doctor)
    invalidate_doctor_cache()

    # Clean up old durable object + disk file if exists
    if old_url and old_url.startswith("/doctor-photos/"):
        old_name = os.path.basename(old_url)
        if old_name != filename:
            try:
                delete_object(BUCKET_DOCTOR_PHOTOS, old_name, db=db)
            except Exception:
                pass
            old_path = os.path.join(DOCTOR_PHOTO_DIR, old_name)
            if os.path.isfile(old_path):
                try:
                    os.remove(old_path)
                except OSError:
                    pass

    return {
        "success": True,
        "message": "Doctor photo uploaded successfully.",
        "doctor": doctor_to_dict(doctor),
    }


@app.get("/doctor-photos/{filename}")
def get_doctor_photo(filename: str, db: Session = Depends(get_db)):
    """Serve doctor photo from durable object storage with legacy fallback and SVG medical avatar."""
    safe_name = os.path.basename(filename)
    file_path = os.path.join(DOCTOR_PHOTO_DIR, safe_name)

    cache_headers = {
        "Cache-Control": "public, max-age=31536000, immutable",
        "Access-Control-Allow-Origin": "*",
    }

    # 1. Check durable object storage first
    fetched = fetch_object(BUCKET_DOCTOR_PHOTOS, safe_name, db=db)
    if fetched:
        photo_bytes, stored_ct, _ = fetched
        media_type = mimetypes.guess_type(safe_name)[0] or stored_ct or "image/jpeg"
        return Response(content=photo_bytes, media_type=media_type, headers=cache_headers)

    # 2. Check local disk (legacy / cached) and backfill durably if found
    if os.path.isfile(file_path):
        media_type = mimetypes.guess_type(file_path)[0] or "image/jpeg"
        try:
            with open(file_path, "rb") as rf:
                disk_bytes = rf.read()
            if disk_bytes:
                store_object(BUCKET_DOCTOR_PHOTOS, safe_name, disk_bytes, media_type, db=db)
        except Exception:
            pass
        return FileResponse(file_path, media_type=media_type, headers=cache_headers)

    # 2. Check persistent database photo_base64
    doctor = db.query(Doctor).filter(Doctor.image_url.like(f"%{safe_name}")).first()
    if not doctor and safe_name.startswith("doctor_"):
        parts = safe_name.split("_")
        if len(parts) >= 2 and parts[1].isdigit():
            doctor = db.query(Doctor).filter(Doctor.id == int(parts[1])).first()

    if doctor and doctor.photo_base64:
        try:
            raw_b64 = doctor.photo_base64
            if isinstance(raw_b64, str) and "," in raw_b64 and raw_b64.startswith("data:"):
                raw_b64 = raw_b64.split(",", 1)[1]
            photo_bytes = base64.b64decode(raw_b64)
            try:
                with open(file_path, "wb") as f:
                    f.write(photo_bytes)
            except Exception:
                pass
            media_type = mimetypes.guess_type(safe_name)[0] or "image/jpeg"
            return Response(content=photo_bytes, media_type=media_type, headers=cache_headers)
        except Exception:
            pass

    # 3. Clean SVG Doctor Avatar Placeholder (Never 404s!)
    d_name = (doctor.name if doctor else "Doctor").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">
  <defs>
    <linearGradient id="docBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#e0f2fe"/>
      <stop offset="100%" stop-color="#bae6fd"/>
    </linearGradient>
  </defs>
  <circle cx="150" cy="150" r="145" fill="url(#docBg)" stroke="#0284c7" stroke-width="6"/>
  <g fill="#0284c7">
    <circle cx="150" cy="110" r="45"/>
    <path d="M75 235 c0 -45 35 -75 75 -75 s75 30 75 75 z"/>
  </g>
  <circle cx="150" cy="150" r="14" fill="#ffffff"/>
  <path d="M145 150 h10 M150 145 v10" stroke="#0284c7" stroke-width="3" stroke-linecap="round"/>
</svg>"""
    return Response(content=svg, media_type="image/svg+xml")

# ============================================================
# HOSPITAL PLANNED CLOSURES (3 to 10 Days Advance Rule)
# ============================================================

@app.post("/hospitals/{hospital_id}/closures")
def schedule_hospital_closure(
    hospital_id: int,
    data: HospitalClosureRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    """Schedules a hospital/branch closure. Must be updated minimum 3 days and maximum 10 days before.
    Automatically cancels and refunds 100% of all active patient tokens for that hospital/branch on that date."""
    if current_user["user_id"] != hospital_id:
        raise HTTPException(status_code=403, detail="Unauthorized to schedule closures for another hospital.")

    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found.")

    org, _ = ensure_hospital_org_and_primary_branch(db, hospital)
    scoped_bid = resolve_hospital_branch_scope(db, current_user, getattr(data, "branch_id", None))

    try:
        closure_dt = date.fromisoformat(data.closure_date.strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid closure date format. Please use YYYY-MM-DD.")

    today_ist = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    days_in_advance = (closure_dt - today_ist).days

    if days_in_advance < 3:
        raise HTTPException(
            status_code=400,
            detail="Hospital closure must be updated at least 3 days in advance to notify booked patients."
        )
    if days_in_advance > 10:
        raise HTTPException(
            status_code=400,
            detail="Hospital closure can only be updated at most 10 days in advance (advance booking window)."
        )

    reason = (data.reason or "Scheduled Hospital Holiday / Maintenance").strip()

    # Create or update existing closure record scoped to branch_id (or org-wide if None by Owner)
    existing_q = db.query(HospitalClosure).filter(
        HospitalClosure.hospital_id == hospital_id,
        HospitalClosure.closure_date == closure_dt,
    )
    if scoped_bid is not None:
        existing_q = existing_q.filter(HospitalClosure.branch_id == scoped_bid)
    else:
        existing_q = existing_q.filter(HospitalClosure.branch_id.is_(None))
    existing = existing_q.first()

    if existing:
        existing.reason = reason
        closure_record = existing
    else:
        closure_record = HospitalClosure(
            hospital_id=hospital_id,
            organization_id=org.id,
            branch_id=scoped_bid,
            closure_date=closure_dt,
            reason=reason,
        )
        db.add(closure_record)

    # Cancel all active tokens on that date & branch (never touch other branches!) & refund 100%
    tok_q = db.query(Token).filter(
        Token.hospital_id == hospital_id,
        Token.appointment_date == closure_dt,
        Token.status.in_(["waiting", "serving"]),
    )
    if scoped_bid is not None:
        tok_q = tok_q.filter(Token.branch_id == scoped_bid)
    affected_tokens = tok_q.all()

    refund_count = 0
    for t in affected_tokens:
        t.status = "cancelled"
        execute_cashfree_refund(db, t, f"Hospital closed on {closure_dt} ({reason})")
        refund_count += 1
        try:
            if t.patient_id:
                pat = db.query(Patient).filter(Patient.id == t.patient_id).first()
                if pat and pat.email:
                    send_qarovia_email(
                        to_email=pat.email,
                        subject=f"Q-Arovia Refund Notice: {hospital.name} is closed on {closure_dt}",
                        text=f"Dear {pat.full_name}, {hospital.name} will be closed on {closure_dt} ({reason}). Your token #{t.token_number} has been cancelled and a 100% refund of ₹{t.total_amount:.2f} has been processed to your account.",
                        html=f"""<!DOCTYPE html><html><body style="font-family: sans-serif; padding: 20px;">
                        <h2 style="color: #0284c7; display: flex; align-items: center; gap: 8px;"><img src="https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png" alt="Q-Arovia" width="28" height="28" style="vertical-align: middle; border-radius: 6px;" /> Q-Arovia Appointment Cancellation & 100% Refund</h2>
                        <p>Dear <strong>{pat.full_name}</strong>,</p>
                        <p><strong>{hospital.name}</strong> has announced a scheduled closure on <strong>{closure_dt}</strong> ({reason}).</p>
                        <div style="background: #ecfdf5; border: 1px solid #a7f3d0; padding: 15px; border-radius: 8px; margin: 15px 0;">
                          <p style="margin: 0; color: #065f46; font-size: 16px;"><strong>Token #{t.token_number} Cancelled</strong></p>
                          <p style="margin: 5px 0 0; color: #047857;">A full 100% refund of <strong>₹{t.total_amount:.2f}</strong> has been initiated back to your payment account.</p>
                        </div>
                        <p>We apologize for the inconvenience and welcome you to book another date.</p>
                        <p>Q-Arovia Healthcare Team</p>
                        </body></html>"""
                    )
        except Exception:
            pass

    db.commit()
    db.refresh(closure_record)

    return {
        "success": True,
        "closure_id": closure_record.id,
        "hospital_id": hospital_id,
        "closure_date": str(closure_record.closure_date),
        "reason": closure_record.reason,
        "refunded_tokens": refund_count,
        "message": f"Hospital closure scheduled for {closure_dt}. {refund_count} active token(s) cancelled and refunded 100%."
    }


@app.get("/hospitals/{hospital_id}/closures")
def get_hospital_closures(
    hospital_id: int,
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """Returns upcoming closures for a hospital (optionally filtered by branch_id)."""
    today_ist = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    cq = db.query(HospitalClosure).filter(
        HospitalClosure.hospital_id == hospital_id,
        HospitalClosure.closure_date >= today_ist,
    )
    if branch_id is not None:
        cq = cq.filter(or_(HospitalClosure.branch_id == int(branch_id), HospitalClosure.branch_id.is_(None)))
    closures = cq.order_by(HospitalClosure.closure_date.asc()).all()
    return [
        {
            "id": c.id,
            "hospital_id": c.hospital_id,
            "branch_id": getattr(c, "branch_id", None),
            "closure_date": str(c.closure_date),
            "reason": c.reason,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in closures
    ]


@app.delete("/hospitals/{hospital_id}/closures/{closure_id}")
def delete_hospital_closure(
    hospital_id: int,
    closure_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    """Deletes/cancels a scheduled hospital or branch closure."""
    if current_user["user_id"] != hospital_id:
        raise HTTPException(status_code=403, detail="Unauthorized.")

    closure = (
        db.query(HospitalClosure)
        .filter(
            HospitalClosure.id == closure_id,
            HospitalClosure.hospital_id == hospital_id,
        )
        .first()
    )
    if not closure:
        raise HTTPException(status_code=404, detail="Closure not found.")
    check_branch_entity_access(db, current_user, getattr(closure, "branch_id", None), org_wide_owner_only=True)

    db.delete(closure)
    db.commit()
    return {"success": True, "message": "Hospital closure removed successfully."}


# ============================================================
# DOCTOR ON LEAVE & AUTOMATIC PATIENT REFUND
# ============================================================

@app.post("/hospitals/{hospital_id}/doctors/{doctor_id}/leave")
def mark_doctor_on_leave(
    hospital_id: int,
    doctor_id: int,
    data: DoctorLeaveRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    """Marks a doctor on leave for a given date. Automatically cancels all active tokens
    for this doctor on that date, updates payment status to 'refunded', and logs 100% refund."""
    if current_user["user_id"] != hospital_id:
        raise HTTPException(status_code=403, detail="Unauthorized.")

    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found.")

    doctor = db.query(Doctor).filter(Doctor.id == doctor_id, Doctor.hospital_id == hospital_id).first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found in this hospital.")
    check_branch_entity_access(db, current_user, getattr(doctor, "branch_id", None), org_wide_owner_only=False)

    try:
        leave_dt = date.fromisoformat(data.leave_date.strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid leave date format. Please use YYYY-MM-DD.")

    reason = (data.reason or "Doctor on Leave").strip()

    # Record or update in DoctorScheduleException
    exc = db.query(DoctorScheduleException).filter(
        DoctorScheduleException.doctor_id == doctor_id,
        DoctorScheduleException.exception_date == leave_dt,
    ).first()

    if exc:
        exc.is_closed = True
        exc.reason = reason
    else:
        exc = DoctorScheduleException(
            doctor_id=doctor_id,
            organization_id=getattr(doctor, "organization_id", None),
            branch_id=getattr(doctor, "branch_id", None),
            exception_date=leave_dt,
            is_closed=True,
            reason=reason,
        )
        db.add(exc)

    # Automatically cancel all active tokens for this doctor on that date & refund 100% (strictly scoped to doctor's branch)
    leave_tok_q = db.query(Token).filter(
        Token.hospital_id == hospital_id,
        or_(Token.doctor_id == doctor_id, Token.doctor == doctor.name),
        Token.appointment_date == leave_dt,
        Token.status.in_(["waiting", "serving"]),
    )
    if getattr(doctor, "branch_id", None) is not None:
        leave_tok_q = leave_tok_q.filter(_branch_filter_clause(db, Token, int(doctor.branch_id)))
    affected_tokens = leave_tok_q.all()

    refund_count = 0
    for t in affected_tokens:
        t.status = "cancelled"
        execute_cashfree_refund(db, t, f"Doctor on leave on {leave_dt} ({reason})")
        refund_count += 1
        try:
            if t.patient_id:
                pat = db.query(Patient).filter(Patient.id == t.patient_id).first()
                if pat and pat.email:
                    send_qarovia_email(
                        to_email=pat.email,
                        subject=f"Q-Arovia Refund Notice: Dr. {doctor.name} is on leave on {leave_dt}",
                        text=f"Dear {pat.full_name}, Dr. {doctor.name} is on leave on {leave_dt} ({reason}). Your token #{t.token_number} has been cancelled and a 100% refund of ₹{t.total_amount:.2f} has been processed to your account.",
                        html=f"""<!DOCTYPE html><html><body style="font-family: sans-serif; padding: 20px;">
                        <h2 style="color: #0284c7; display: flex; align-items: center; gap: 8px;"><img src="https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png" alt="Q-Arovia" width="28" height="28" style="vertical-align: middle; border-radius: 6px;" /> Q-Arovia Appointment Cancellation & 100% Refund</h2>
                        <p>Dear <strong>{pat.full_name}</strong>,</p>
                        <p><strong>Dr. {doctor.name}</strong> at {hospital.name} is on leave on <strong>{leave_dt}</strong> ({reason}).</p>
                        <div style="background: #ecfdf5; border: 1px solid #a7f3d0; padding: 15px; border-radius: 8px; margin: 15px 0;">
                          <p style="margin: 0; color: #065f46; font-size: 16px;"><strong>Token #{t.token_number} Cancelled</strong></p>
                          <p style="margin: 5px 0 0; color: #047857;">A full 100% refund of <strong>₹{t.total_amount:.2f}</strong> has been credited to your payment account.</p>
                        </div>
                        <p>We apologize for the inconvenience and welcome you to book another available date.</p>
                        <p>Q-Arovia Healthcare Team</p>
                        </body></html>"""
                    )
        except Exception:
            pass

    db.commit()

    return {
        "success": True,
        "doctor_id": doctor.id,
        "doctor_name": doctor.name,
        "leave_date": str(leave_dt),
        "reason": reason,
        "refunded_tokens": refund_count,
        "message": f"Dr. {doctor.name} marked on leave for {leave_dt}. {refund_count} token(s) auto-refunded 100% to patient accounts."
    }


@app.get("/hospitals/{hospital_id}/doctors/{doctor_id}/exceptions")
@app.get("/doctors/{doctor_id}/leave")
def get_doctor_leaves(
    doctor_id: int,
    hospital_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """Returns scheduled leaves/exceptions for a doctor."""
    today_ist = (datetime.utcnow() + timedelta(hours=5, minutes=30)).date()
    query = db.query(DoctorScheduleException).filter(
        DoctorScheduleException.doctor_id == doctor_id,
        DoctorScheduleException.exception_date >= today_ist,
        DoctorScheduleException.is_closed == True,
    ).order_by(DoctorScheduleException.exception_date.asc())

    exceptions = query.all()
    return [
        {
            "id": e.id,
            "doctor_id": e.doctor_id,
            "leave_date": str(e.exception_date),
            "is_closed": e.is_closed,
            "reason": e.reason,
        }
        for e in exceptions
    ]


@app.delete("/hospitals/{hospital_id}/doctors/{doctor_id}/leave/{leave_date}")
def cancel_doctor_leave(
    hospital_id: int,
    doctor_id: int,
    leave_date: str,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner_or_branch_manager),
):
    """Cancels a doctor's leave for a specific date if doctor resumes OPD."""
    if current_user["user_id"] != hospital_id:
        raise HTTPException(status_code=403, detail="Unauthorized.")

    doc = db.query(Doctor).filter(Doctor.id == doctor_id, Doctor.hospital_id == hospital_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Doctor not found.")
    resolve_hospital_branch_scope(db, current_user, getattr(doc, "branch_id", None))

    try:
        leave_dt = date.fromisoformat(leave_date.strip())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid leave date format.")

    exc = db.query(DoctorScheduleException).filter(
        DoctorScheduleException.doctor_id == doctor_id,
        DoctorScheduleException.exception_date == leave_dt,
    ).first()

    if not exc:
        raise HTTPException(status_code=404, detail="No leave found for this date.")

    db.delete(exc)
    db.commit()
    return {"success": True, "message": f"Doctor leave for {leave_date} cancelled successfully."}

# ============================================================
# HOSPITAL ADVERTISEMENTS (SELF-SERVE SPONSORED ADS - INR 999 / 30 DAYS)
# ============================================================

@app.get("/hospital-ads/{filename}")
def get_hospital_ad_image(filename: str, db: Session = Depends(get_db)):
    """Serve hospital advertisement banner image from durable object storage, disk cache, or database base64."""
    safe_name = os.path.basename(filename)
    local_path = os.path.join(HOSPITAL_AD_DIR, safe_name)

    fetched = fetch_object(BUCKET_HOSPITAL_MEDIA, f"ads/{safe_name}", db=db)
    if fetched:
        raw_bytes, stored_ct, _ = fetched
        guessed_type, _ = mimetypes.guess_type(safe_name)
        return Response(content=raw_bytes, media_type=guessed_type or stored_ct or "image/jpeg")

    if os.path.isfile(local_path):
        guessed_type, _ = mimetypes.guess_type(local_path)
        return FileResponse(local_path, media_type=guessed_type or "image/jpeg")

    # DB fallback if local disk cache reset
    ad = db.query(HospitalAdvertisement).filter(
        HospitalAdvertisement.image_url.contains(safe_name)
    ).first()

    if ad and ad.image_base64:
        try:
            img_bytes = base64.b64decode(ad.image_base64)
            store_object(BUCKET_HOSPITAL_MEDIA, f"ads/{safe_name}", img_bytes, "image/jpeg", db=db)
            try:
                with open(local_path, "wb") as f:
                    f.write(img_bytes)
            except Exception:
                pass
            return Response(content=img_bytes, media_type="image/jpeg")
        except Exception:
            pass

    raise HTTPException(status_code=404, detail="Advertisement banner not found")


@app.get("/hospital-ads/videos/{filename}")
def get_hospital_ad_video(filename: str, db: Session = Depends(get_db)):
    """Serve uploaded video advertisement with durable fallback and byte-range support."""
    safe_name = os.path.basename(filename)
    fetched = fetch_object(BUCKET_HOSPITAL_MEDIA, f"ads_videos/{safe_name}", db=db)
    if fetched:
        raw_bytes, stored_ct, _ = fetched
        guessed_type, _ = mimetypes.guess_type(safe_name)
        return Response(content=raw_bytes, media_type=guessed_type or stored_ct or "video/mp4", headers={"Accept-Ranges": "bytes"})

    local_path = os.path.join(HOSPITAL_AD_VIDEO_DIR, safe_name)
    if os.path.isfile(local_path):
        guessed_type, _ = mimetypes.guess_type(local_path)
        return FileResponse(
            local_path,
            media_type=guessed_type or "video/mp4",
            headers={"Accept-Ranges": "bytes"}
        )
    raise HTTPException(status_code=404, detail="Advertisement video not found")


class VerifyAdPaymentRequest(BaseModel):
    cashfree_order_id: str
    ad_id: Optional[int] = None


@app.post("/hospitals/{hospital_id}/ads/create-order")
async def create_hospital_ad_order(
    hospital_id: int,
    title: str = Form(...),
    description: str = Form(""),
    target_phone: str = Form(""),
    target_link: str = Form(""),
    ad_type: str = Form("banner"),  # 'banner' or 'video'
    video_url: str = Form(""),
    photo: UploadFile = File(None),
    video_file: UploadFile = File(None),
    custom_fee: Optional[float] = Form(None),
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    """Create an advertisement order with Cashfree payment session using dynamic Admin-configured fees."""
    try:
        if hospital_id != current_user["user_id"]:
            raise HTTPException(status_code=403, detail="Unauthorized to create ads for another hospital.")

        hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
        if not hospital:
            raise HTTPException(status_code=404, detail="Hospital not found.")

        if not title or len(title.strip()) < 3:
            raise HTTPException(status_code=400, detail="Please provide a valid campaign title.")

        ad_type_clean = (ad_type or "banner").strip().lower()
        if ad_type_clean not in ("banner", "video"):
            ad_type_clean = "banner"

        # Determine dynamic fee from platform settings
        contact = get_or_create_contact_settings(db)
        if ad_type_clean == "video":
            default_fee = getattr(contact, "video_ad_fee", 1999.0) or 1999.0
        else:
            default_fee = getattr(contact, "banner_ad_fee", 999.0) or 999.0

        # Server-authoritative ad fee from platform settings (ignore client custom_fee overrides)
        amount = float(default_fee)

        img_base64 = None
        img_url = None

        if photo and hasattr(photo, "read"):
            content = await photo.read(MAX_HOSPITAL_PHOTO_SIZE + 1)
            if content:
                if len(content) > MAX_HOSPITAL_PHOTO_SIZE:
                    raise HTTPException(status_code=413, detail="Banner/thumbnail photo must be 5 MB or smaller.")
                content_type = (photo.content_type or "").lower()
                ext = ALLOWED_HOSPITAL_PHOTO_TYPES.get(content_type, ".jpg")
                filename = f"ad_{hospital_id}_{uuid.uuid4().hex[:12]}{ext}"
                store_object(BUCKET_HOSPITAL_MEDIA, f"ads/{filename}", content, content_type or "image/jpeg", db=db)
                try:
                    os.makedirs(HOSPITAL_AD_DIR, exist_ok=True)
                    local_path = os.path.join(HOSPITAL_AD_DIR, filename)
                    with open(local_path, "wb") as f:
                        f.write(content)
                except Exception as write_err:
                    logging.warning("Could not cache ad image to disk: %s", write_err)

                img_base64 = base64.b64encode(content).decode("utf-8")
                img_url = f"/hospital-ads/{filename}"

        # Handle video file upload or video URL
        final_video_url = None
        if video_file and hasattr(video_file, "read"):
            vcontent = await video_file.read(MAX_AD_VIDEO_SIZE + 1)
            if vcontent:
                if len(vcontent) > MAX_AD_VIDEO_SIZE:
                    raise HTTPException(status_code=413, detail="Promotional video must be 30 MB or smaller.")
                vcontent_type = (video_file.content_type or "").lower()
                vext = ALLOWED_AD_VIDEO_TYPES.get(vcontent_type)
                if not vext:
                    orig_ext = os.path.splitext(video_file.filename or "")[1].lower()
                    vext = orig_ext if orig_ext in (".mp4", ".webm", ".mov", ".ogv", ".mkv") else ".mp4"
                vfilename = f"video_{hospital_id}_{uuid.uuid4().hex[:12]}{vext}"
                try:
                    store_object(BUCKET_HOSPITAL_MEDIA, f"ads_videos/{vfilename}", vcontent, vcontent_type or "video/mp4", db=db)
                    os.makedirs(HOSPITAL_AD_VIDEO_DIR, exist_ok=True)
                    vlocal_path = os.path.join(HOSPITAL_AD_VIDEO_DIR, vfilename)
                    with open(vlocal_path, "wb") as vf:
                        vf.write(vcontent)
                    final_video_url = f"/hospital-ads/videos/{vfilename}"
                except Exception as v_err:
                    logging.warning("Could not save ad video durably: %s", v_err)

        if not final_video_url and video_url and video_url.strip():
            final_video_url = video_url.strip()

        if ad_type_clean == "video" and not final_video_url:
            raise HTTPException(status_code=400, detail="Please upload a promotional video file or provide a video URL.")
        elif ad_type_clean == "banner" and not img_url:
            raise HTTPException(status_code=400, detail="Please upload a promotional banner photo.")

        order_id = f"ad_{hospital_id}_{secrets.token_hex(6)}"

        # Clean phone for Cashfree payload (needs 10 digits)
        raw_digits = "".join([c for c in str(target_phone or hospital.phone or "9999999999") if c.isdigit()])
        clean_cust_phone = raw_digits[-10:] if len(raw_digits) >= 10 else "9999999999"

        # Create pending ad record
        ad = HospitalAdvertisement(
            hospital_id=hospital_id,
            title=title.strip(),
            description=description.strip() if description else None,
            image_url=img_url,
            image_base64=img_base64,
            ad_type=ad_type_clean,
            video_url=final_video_url,
            target_phone=target_phone.strip() if target_phone else (hospital.phone or ""),
            target_link=target_link.strip() if target_link else "",
            amount_paid=amount,
            fee_charged=amount,
            payment_status="pending",
            cashfree_order_id=order_id,
            is_active=False,
        )
        db.add(ad)
        db.commit()
        db.refresh(ad)

        if not CASHFREE_CLIENT_ID or not CASHFREE_CLIENT_SECRET:
            raise HTTPException(
                status_code=500,
                detail="Cashfree payment gateway credentials are not configured on server.",
            )

        # Cashfree Order creation (100% of Advertisement revenue goes to the app developer's merchant account)
        payload = {
            "order_id": order_id,
            "order_amount": amount,
            "order_currency": "INR",
            "customer_details": {
                "customer_id": f"hospital_{hospital_id}",
                "customer_name": hospital.name[:50],
                "customer_email": hospital.email or "hospital@q-arovia.in",
                "customer_phone": clean_cust_phone,
            },
            "order_meta": {
                "return_url": "https://hospital-ten.vercel.app/ads.html?ad_order_id={order_id}"
            },
            "order_note": f"Q-Arovia {ad_type_clean.capitalize()} Campaign for {hospital.name[:40]}",
            "order_tags": {
                "campaign_type": f"hospital_{ad_type_clean}_ad",
                "hospital_id": str(hospital_id),
                "revenue_type": "app_developer_direct_income",
                "amount": str(amount),
            },
        }

        headers = {
            "Content-Type": "application/json",
            "x-client-id": CASHFREE_CLIENT_ID,
            "x-client-secret": CASHFREE_CLIENT_SECRET,
            "x-api-version": CASHFREE_API_VERSION,
            "x-idempotency-key": str(uuid.uuid4()),
        }

        cf_res = requests.post(
            f"{CASHFREE_BASE_URL}/orders",
            json=payload,
            headers=headers,
            timeout=20,
        )
        if cf_res.status_code not in (200, 201):
            logging.error("Cashfree ad order error: %s %s", cf_res.status_code, cf_res.text)
            err_msg = cf_res.text[:200]
            try:
                cf_json = cf_res.json()
                if "message" in cf_json:
                    err_msg = cf_json["message"]
            except Exception:
                pass
            raise HTTPException(
                status_code=502,
                detail=f"Cashfree Payment Gateway: {err_msg}"
            )

        order_data = cf_res.json()
        return {
            "success": True,
            "ad_id": ad.id,
            "order_id": order_data.get("order_id", order_id),
            "payment_session_id": order_data.get("payment_session_id"),
            "amount": amount,
            "cashfree_mode": CASHFREE_ENV,
        }

    except HTTPException:
        raise
    except Exception as exc:
        logging.exception("Unhandled error in create_hospital_ad_order: %s", exc)
        raise HTTPException(
            status_code=500,
            detail=f"Server error creating ad order: {str(exc)}"
        )


@app.post("/hospitals/{hospital_id}/ads/verify-payment")
def verify_hospital_ad_payment(
    hospital_id: int,
    data: VerifyAdPaymentRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    """Verify Cashfree payment and activate the advertisement for 30 days."""
    if hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="Unauthorized")

    order_id = data.cashfree_order_id.strip()
    ad = None
    if data.ad_id and data.ad_id > 0:
        ad = db.query(HospitalAdvertisement).filter(
            HospitalAdvertisement.id == data.ad_id,
            HospitalAdvertisement.hospital_id == hospital_id,
        ).first()
    if not ad and order_id:
        ad = db.query(HospitalAdvertisement).filter(
            HospitalAdvertisement.cashfree_order_id == order_id,
            HospitalAdvertisement.hospital_id == hospital_id,
        ).first()

    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement record not found.")

    if ad.cashfree_order_id and ad.cashfree_order_id != order_id:
        raise HTTPException(status_code=400, detail="Order ID does not match advertisement order.")

    if ad.is_active and ad.payment_status == "paid":
        return {
            "success": True,
            "message": "Advertisement is already active.",
            "expires_at": ad.expires_at.isoformat() if ad.expires_at else "",
        }

    if not CASHFREE_CLIENT_ID or not CASHFREE_CLIENT_SECRET:
        raise HTTPException(status_code=500, detail="Cashfree credentials not configured.")

    # Verify directly with Cashfree
    headers = {
        "x-client-id": CASHFREE_CLIENT_ID,
        "x-client-secret": CASHFREE_CLIENT_SECRET,
        "x-api-version": CASHFREE_API_VERSION,
        "Content-Type": "application/json",
    }

    try:
        payments_res = requests.get(
            f"{CASHFREE_BASE_URL}/orders/{order_id}/payments",
            headers=headers,
            timeout=20,
        )
        if payments_res.status_code != 200:
            raise HTTPException(status_code=400, detail="Unable to verify ad payment with Cashfree.")

        payments = payments_res.json()
        if not isinstance(payments, list):
            raise HTTPException(status_code=400, detail="Unexpected Cashfree payment response.")

        successful_payment = next(
            (p for p in payments if p.get("payment_status") == "SUCCESS"),
            None,
        )
        if not successful_payment:
            raise HTTPException(status_code=400, detail="No successful payment confirmed by Cashfree.")

        paid_amt = successful_payment.get("payment_amount")
        expected_amt = float(ad.amount_paid or 0)
        if paid_amt is not None and float(paid_amt) + 0.01 < expected_amt:
            raise HTTPException(status_code=400, detail="Verified Cashfree payment amount is less than required advertisement fee.")

        payment_id = str(successful_payment.get("cf_payment_id") or "")

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Cashfree verification error: {exc}")

    # Activate for 30 days
    now = datetime.utcnow()
    ad.payment_status = "paid"
    ad.cashfree_payment_id = payment_id
    ad.is_active = True
    ad.activated_at = now
    ad.expires_at = now + timedelta(days=30)

    db.commit()
    db.refresh(ad)

    return {
        "success": True,
        "message": "Advertisement campaign successfully activated for 30 days!",
        "ad_id": ad.id,
        "expires_at": ad.expires_at.isoformat(),
        "days_remaining": 30,
    }


@app.get("/hospitals/{hospital_id}/ads")
def get_hospital_ads(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """List all ads created by this hospital with remaining validity days."""
    role = current_user.get("role")
    user_id = current_user.get("user_id")
    if role == "hospital":
        if current_user.get("staff_id") is not None:
            raise HTTPException(status_code=403, detail="Hospital Owner permission required to access advertisements.")
        if user_id != hospital_id:
            raise HTTPException(status_code=403, detail="Unauthorized")
    elif role != "admin":
        raise HTTPException(status_code=403, detail="Unauthorized")

    ads = db.query(HospitalAdvertisement).filter(
        HospitalAdvertisement.hospital_id == hospital_id
    ).order_by(HospitalAdvertisement.created_at.desc()).all()

    now = datetime.utcnow()
    results = []
    for a in ads:
        days_left = max(0, (a.expires_at - now).days) if (a.expires_at and a.expires_at > now) else 0
        status = "ACTIVE" if (a.is_active and a.payment_status == "paid" and a.expires_at and a.expires_at > now) else ("EXPIRED" if a.payment_status == "paid" else "PENDING_PAYMENT")
        results.append({
            "id": a.id,
            "title": a.title,
            "description": a.description,
            "ad_type": getattr(a, "ad_type", "banner") or "banner",
            "image_url": a.image_url,
            "video_url": a.video_url or "",
            "target_phone": a.target_phone,
            "target_link": a.target_link,
            "amount_paid": float(a.fee_charged or a.amount_paid or 0),
            "fee_charged": float(a.fee_charged or a.amount_paid or 0),
            "payment_status": a.payment_status,
            "is_active": a.is_active,
            "status": status,
            "days_remaining": days_left,
            "activated_at": a.activated_at.isoformat() if a.activated_at else None,
            "expires_at": a.expires_at.isoformat() if a.expires_at else None,
            "created_at": a.created_at.isoformat(),
        })

    return results


@app.get("/ads/active")
def get_active_ads(response: Response, db: Session = Depends(get_db)):
    """Public endpoint for Patient app: returns currently active sponsored ads rotated dynamically."""
    import random

    # Prevent stale browser & WebView response caching
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"

    now = datetime.utcnow()
    rows = (
        db.query(HospitalAdvertisement, Hospital)
        .join(Hospital, Hospital.id == HospitalAdvertisement.hospital_id)
        .options(
            defer(Hospital.certificate_base64),
            defer(Hospital.photo_base64),
            defer(HospitalAdvertisement.image_base64),
        )
        .filter(
            Hospital.is_published == True,
            Hospital.approval_status == "APPROVED",
            or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
            HospitalAdvertisement.is_active == True,
            HospitalAdvertisement.payment_status.in_(["paid", "active", "success", "confirmed", "completed"]),
            or_(
                HospitalAdvertisement.approval_status == "APPROVED",
                HospitalAdvertisement.approval_status == None,
            ),
        )
        .order_by(HospitalAdvertisement.id.desc())
        .all()
    )

    expired_ad_ids = []
    ads_list = []
    for ad, hospital in rows:
        if ad.expires_at is not None and ad.expires_at <= now:
            expired_ad_ids.append(ad.id)
            continue

        hosp_name = hospital.name if hospital else "Featured Healthcare Partner"
        hosp_city = (hospital.city or "") if hospital else ""
        hosp_img = (hospital.image_url or "") if hospital else ""
        hosp_phone = (hospital.phone or "") if hospital else ""
        hosp_id = hospital.id if hospital else (ad.hospital_id or 0)

        # Asset fallback: ad image -> deferred base64 only when image_url missing -> hospital image
        ad_img = ad.image_url or (getattr(ad, "image_base64", None) if not ad.image_url else None) or hosp_img or ""

        ads_list.append({
            "id": ad.id,
            "hospital_id": hosp_id,
            "hospital_name": hosp_name,
            "hospital_city": hosp_city,
            "hospital_image": hosp_img,
            "title": ad.title,
            "description": ad.description or "",
            "ad_type": getattr(ad, "ad_type", "banner") or "banner",
            "image_url": ad_img,
            "video_url": ad.video_url or "",
            "target_phone": ad.target_phone or hosp_phone,
            "target_link": ad.target_link or "",
            "fee_charged": float(ad.fee_charged or ad.amount_paid or 0),
            "days_remaining": max(0, (ad.expires_at - now).days) if ad.expires_at else 30,
            "expires_at": ad.expires_at.strftime("%b %d, %Y") if ad.expires_at else "Active",
            "activated_at": ad.activated_at.strftime("%b %d, %Y") if ad.activated_at else "",
        })

    if expired_ad_ids:
        try:
            db.query(HospitalAdvertisement).filter(
                HospitalAdvertisement.id.in_(expired_ad_ids)
            ).update({"is_active": False}, synchronize_session=False)
            db.commit()
        except Exception:
            db.rollback()

    # Shuffle so view is dynamic and rotating (not fixed to one hospital)
    random.shuffle(ads_list)
    return ads_list



# ============================================================
# SYSTEM BROADCASTS & EMERGENCY NOTIFICATION BANNERS
# ============================================================

class CreateBroadcastRequest(BaseModel):
    title: str
    message: str
    banner_type: str = "warning"  # critical, warning, info, success
    target_audience: str = "all"  # all, patient, hospital
    is_dismissible: bool = True
    action_link: Optional[str] = None
    action_label: Optional[str] = None
    expires_in_hours: Optional[int] = None


class EmailBroadcastRequest(BaseModel):
    target: str = "all"  # "all", "patients", "hospitals"
    subject: str
    headline: str = "Q-Arovia Healthcare System Notification"
    message_body: str
    action_button_label: Optional[str] = None
    action_button_url: Optional[str] = None
    test_email: Optional[str] = None
    send_all_to: Optional[str] = None
    is_preview: bool = False


@app.get("/broadcasts/active")
def get_active_broadcasts(
    audience: Optional[str] = "all",
    db: Session = Depends(get_db),
):
    """Fetch currently active emergency banners and platform announcements."""
    now = datetime.utcnow()
    query = db.query(SystemBroadcast).filter(
        SystemBroadcast.is_active == True,
        or_(
            SystemBroadcast.expires_at == None,
            SystemBroadcast.expires_at > now,
        ),
    )

    clean_aud = (audience or "all").lower().strip()
    if clean_aud != "all":
        query = query.filter(
            SystemBroadcast.target_audience.in_(["all", clean_aud])
        )

    broadcasts = query.order_by(SystemBroadcast.id.desc()).all()

    return {
        "success": True,
        "broadcasts": [
            {
                "id": b.id,
                "title": b.title,
                "message": b.message,
                "banner_type": b.banner_type,
                "target_audience": b.target_audience,
                "is_dismissible": b.is_dismissible,
                "action_link": b.action_link,
                "action_label": b.action_label,
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in broadcasts
        ],
    }


@app.get("/admin/broadcasts")
def admin_get_broadcasts(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """List all system broadcasts (active and past)."""
    broadcasts = db.query(SystemBroadcast).order_by(SystemBroadcast.id.desc()).all()
    now = datetime.utcnow()
    return {
        "success": True,
        "broadcasts": [
            {
                "id": b.id,
                "title": b.title,
                "message": b.message,
                "banner_type": b.banner_type,
                "target_audience": b.target_audience,
                "is_active": b.is_active and (b.expires_at is None or b.expires_at > now),
                "is_dismissible": b.is_dismissible,
                "action_link": b.action_link,
                "action_label": b.action_label,
                "created_at": b.created_at.isoformat() if b.created_at else None,
                "expires_at": b.expires_at.isoformat() if b.expires_at else None,
            }
            for b in broadcasts
        ],
    }


@app.post("/admin/broadcasts")
def admin_create_broadcast(
    data: CreateBroadcastRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Publish a new system emergency broadcast / alert banner."""
    title = (data.title or "").strip()
    message = (data.message or "").strip()

    if not title:
        raise HTTPException(status_code=400, detail="Broadcast title cannot be empty.")
    if not message:
        raise HTTPException(status_code=400, detail="Broadcast message cannot be empty.")

    b_type = data.banner_type.lower().strip()
    if b_type not in ("critical", "warning", "info", "success"):
        b_type = "warning"

    audience = data.target_audience.lower().strip()
    if audience not in ("all", "patient", "hospital"):
        audience = "all"

    expires_at = None
    if data.expires_in_hours and data.expires_in_hours > 0:
        expires_at = datetime.utcnow() + timedelta(hours=data.expires_in_hours)

    broadcast = SystemBroadcast(
        title=title,
        message=message,
        banner_type=b_type,
        target_audience=audience,
        is_active=True,
        is_dismissible=bool(data.is_dismissible),
        action_link=(data.action_link or "").strip() or None,
        action_label=(data.action_label or "").strip() or None,
        created_at=datetime.utcnow(),
        expires_at=expires_at,
    )
    db.add(broadcast)
    db.commit()
    db.refresh(broadcast)

    # Real-Time WebSocket broadcast (instant sync across website and mobile apps)
    try:
        broadcast_now(ws_manager.broadcast_emergency_announcement({
            "id": broadcast.id,
            "title": broadcast.title,
            "message": broadcast.message,
            "banner_type": broadcast.banner_type,
            "target_audience": broadcast.target_audience,
            "is_dismissible": broadcast.is_dismissible,
            "action_link": broadcast.action_link,
            "action_label": broadcast.action_label,
            "created_at": broadcast.created_at.isoformat() if broadcast.created_at else None,
        }))
    except Exception as ws_err:
        logging.warning("Emergency broadcast WS dispatch skipped: %s", ws_err)

    return {
        "success": True,
        "message": "Emergency broadcast published successfully.",
        "broadcast": {
            "id": broadcast.id,
            "title": broadcast.title,
            "message": broadcast.message,
            "banner_type": broadcast.banner_type,
            "target_audience": broadcast.target_audience,
            "is_active": broadcast.is_active,
        },
    }


@app.put("/admin/broadcasts/{broadcast_id}/toggle")
def admin_toggle_broadcast(
    broadcast_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Activate or deactivate a system broadcast."""
    broadcast = db.query(SystemBroadcast).filter(SystemBroadcast.id == broadcast_id).first()
    if not broadcast:
        raise HTTPException(status_code=404, detail="Broadcast not found.")

    broadcast.is_active = not broadcast.is_active
    db.commit()
    db.refresh(broadcast)

    try:
        broadcast_now(ws_manager.broadcast_emergency_announcement({
            "id": broadcast.id,
            "title": broadcast.title,
            "message": broadcast.message,
            "banner_type": broadcast.banner_type,
            "target_audience": broadcast.target_audience,
            "is_active": broadcast.is_active,
            "action": "toggled",
        }))
    except Exception as ws_err:
        logging.warning("Emergency broadcast toggle WS dispatch skipped: %s", ws_err)

    return {
        "success": True,
        "message": f"Broadcast {'activated' if broadcast.is_active else 'deactivated'} successfully.",
        "is_active": broadcast.is_active,
    }


@app.delete("/admin/broadcasts/{broadcast_id}")
def admin_delete_broadcast(
    broadcast_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Delete a system broadcast."""
    broadcast = db.query(SystemBroadcast).filter(SystemBroadcast.id == broadcast_id).first()
    if not broadcast:
        raise HTTPException(status_code=404, detail="Broadcast not found.")

    db.delete(broadcast)
    db.commit()

    return {
        "success": True,
        "message": "Broadcast deleted successfully.",
    }


# ============================================================
# PERSONALIZED EMAIL NOTIFICATIONS TO REGISTERED USERS
# ============================================================

def extract_recipient_context(record, role: str) -> dict:
    """Extracts personalized metadata tags for a patient or hospital record."""
    if role == "patient":
        full_name = getattr(record, "full_name", "") or "Valued Patient"
        return {
            "name": full_name,
            "first_name": full_name.split()[0] if full_name else "Patient",
            "email": getattr(record, "email", "") or "",
            "phone": getattr(record, "phone", "") or "Not registered",
            "role": "Patient",
            "account_id": f"P-{record.id}",
            "id": str(record.id),
            "age": str(getattr(record, "age", "")) if getattr(record, "age", None) else "N/A",
            "gender": getattr(record, "gender", "") or "N/A",
            "blood_group": getattr(record, "blood_group", "") or "N/A",
            "city": getattr(record, "address", "") or "N/A",
            "registration_date": record.created_at.strftime("%d %b %Y") if getattr(record, "created_at", None) else "Registered Patient",
            "portal_url": "https://carepath-patient-mx5v.vercel.app",
        }
    else:
        hosp_name = getattr(record, "name", "") or "Hospital Partner"
        reg_num = getattr(record, "registration_number", None) or getattr(record, "license_id", None) or "Verified Partner"
        fee = getattr(record, "token_fee", 0)
        authority = getattr(record, "issuing_authority", "") or ""
        return {
            "name": hosp_name,
            "first_name": hosp_name.split()[0] if hosp_name else "Partner",
            "hospital_name": hosp_name,
            "email": getattr(record, "email", "") or "",
            "phone": getattr(record, "phone", "") or "Not registered",
            "role": "Hospital Partner",
            "account_id": f"H-{record.id}",
            "id": str(record.id),
            "city": getattr(record, "city", "") or "N/A",
            "address": getattr(record, "address", "") or "N/A",
            "registration_number": reg_num,
            "issuing_authority": authority,
            "token_fee": f"₹{fee}" if fee else "N/A",
            "approval_status": getattr(record, "approval_status", "") or "APPROVED",
            "registration_date": "Hospital Partner",
            "portal_url": "https://carepath-hospital.vercel.app",
        }


def render_personalized_text(template: str, context: dict) -> str:
    """Replaces {{key}} variables with recipient-specific details."""
    if not template:
        return ""
    result = template
    for key, val in context.items():
        result = result.replace(f"{{{{{key}}}}}", str(val if val is not None else ""))
    return result


def render_personalized_email_html(
    headline: str,
    body_text_or_html: str,
    context: dict,
    action_button_label: Optional[str] = None,
    action_button_url: Optional[str] = None,
) -> str:
    """Generates an accessible, branded, mobile-responsive HTML email for personalized announcements."""
    rendered_headline = render_personalized_text(headline, context)
    rendered_body = render_personalized_text(body_text_or_html, context)

    # Convert plain-text paragraphs to semantic HTML if HTML tags are absent
    if "<p>" not in rendered_body and "<div" not in rendered_body:
        paragraphs = [
            f"<p style='margin: 0 0 16px; font-size: 15px; line-height: 1.6; color: #334155;'>{p.strip()}</p>"
            for p in rendered_body.split("\n\n")
            if p.strip()
        ]
        body_content = "".join(paragraphs) if paragraphs else f"<p style='margin: 0 0 16px; font-size: 15px; line-height: 1.6; color: #334155;'>{rendered_body}</p>"
    else:
        body_content = rendered_body

    # Call to action button
    button_html = ""
    if action_button_label and action_button_url:
        rendered_btn_url = render_personalized_text(action_button_url, context)
        button_html = f"""
        <table role="presentation" border="0" cellpadding="0" cellspacing="0" style="margin: 20px 0 8px;">
          <tr>
            <td align="left" style="border-radius: 6px; background: #0284c7;">
              <a href="{rendered_btn_url}" target="_blank" style="display: inline-block; padding: 11px 22px; font-size: 14px; font-weight: 700; color: #ffffff; text-decoration: none; border-radius: 6px; background-color: #0284c7;">
                {action_button_label}
              </a>
            </td>
          </tr>
        </table>
        <div style="font-size: 12px; color: #64748b; margin-bottom: 16px;">Direct link: <a href="{rendered_btn_url}" style="color: #0284c7; text-decoration: underline;">{rendered_btn_url}</a></div>
        """

    # Recipient profile details card
    details_rows = [
        f"<tr><td style='padding: 4px 0; color: #64748b; width: 35%;'>Recipient Name:</td><td style='padding: 4px 0; font-weight: 600; color: #0f172a;'>{context.get('name', 'N/A')}</td></tr>",
        f"<tr><td style='padding: 4px 0; color: #64748b;'>Account ID:</td><td style='padding: 4px 0; font-family: monospace; font-weight: 700; color: #0284c7;'>{context.get('account_id', 'N/A')}</td></tr>",
        f"<tr><td style='padding: 4px 0; color: #64748b;'>Account Type:</td><td style='padding: 4px 0; color: #0f172a;'>{context.get('role', 'N/A')}</td></tr>",
        f"<tr><td style='padding: 4px 0; color: #64748b;'>Registered Email:</td><td style='padding: 4px 0; color: #0f172a;'>{context.get('email', 'N/A')}</td></tr>",
    ]
    if context.get("phone") and context.get("phone") != "Not registered":
        details_rows.append(f"<tr><td style='padding: 4px 0; color: #64748b;'>Phone Number:</td><td style='padding: 4px 0; color: #0f172a;'>{context.get('phone')}</td></tr>")
    if context.get("registration_number") and context.get("role") == "Hospital Partner":
        details_rows.append(f"<tr><td style='padding: 4px 0; color: #64748b;'>Hospital Reg / License:</td><td style='padding: 4px 0; font-weight: 600; color: #0f172a;'>{context.get('registration_number')}</td></tr>")
    if context.get("city") and context.get("city") != "N/A":
        details_rows.append(f"<tr><td style='padding: 4px 0; color: #64748b;'>City / Location:</td><td style='padding: 4px 0; color: #0f172a;'>{context.get('city')}</td></tr>")
    if context.get("issuing_authority") and context.get("role") == "Hospital Partner":
        details_rows.append(f"<tr><td style='padding: 4px 0; color: #64748b;'>Issuing Authority:</td><td style='padding: 4px 0; color: #0f172a;'>{context.get('issuing_authority')}</td></tr>")
    if context.get("token_fee") and context.get("token_fee") != "N/A" and context.get("role") == "Hospital Partner":
        details_rows.append(f"<tr><td style='padding: 4px 0; color: #64748b;'>OPD Token Fee:</td><td style='padding: 4px 0; font-weight: 600; color: #0284c7;'>{context.get('token_fee')}</td></tr>")

    rendered_details_table = "".join(details_rows)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="X-UA-Compatible" content="IE=edge">
  <title>{rendered_headline}</title>
  <style>
    body, table, td, p, a, li, blockquote {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
    table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; }}
    img {{ -ms-interpolation-mode: bicubic; border: 0; outline: none; text-decoration: none; }}
  </style>
</head>
<body style="margin: 0; padding: 0; background-color: #f8fafc; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased; color: #1e293b;">
  <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="background-color: #f8fafc; padding: 36px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width: 580px; background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px; overflow: hidden;">
          
          <!-- Brand Header with Logo -->
          <tr>
            <td style="padding: 24px 32px; border-bottom: 1px solid #e2e8f0; background: #ffffff;">
              <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%">
                <tr>
                  <td style="vertical-align: middle; width: 44px; padding-right: 12px;">
                    <img src="cid:qarovia_logo" alt="Q-Arovia" width="40" height="40" style="display: block; width: 40px; height: 40px; border-radius: 8px;" />
                  </td>
                  <td style="vertical-align: middle; text-align: left;">
                    <span style="font-size: 20px; font-weight: 800; color: #0284c7; letter-spacing: -0.3px; line-height: 1.1; display: block;">Q-Arovia</span>
                    <span style="font-size: 11px; font-weight: 600; color: #64748b; letter-spacing: 0.5px; text-transform: uppercase;">Healthcare Platform</span>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- Content Body -->
          <tr>
            <td style="padding: 28px 32px 20px;">
              <h1 style="margin: 0 0 16px; font-size: 19px; font-weight: 700; color: #0f172a; line-height: 1.35;">
                {rendered_headline}
              </h1>
              
              <p style="margin: 0 0 16px; font-size: 15px; color: #334155; line-height: 1.5;">
                Dear {context.get('name', 'Valued Member')},
              </p>

              {body_content}

              <!-- Personalized Profile Badge -->
              <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 14px 18px; margin: 20px 0; font-size: 13px; color: #475569;">
                <div style="font-weight: 700; color: #0f172a; margin-bottom: 8px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.5px;">Registered Account Details:</div>
                <table style="width: 100%; border-collapse: collapse; font-size: 13px;">
                  {rendered_details_table}
                </table>
              </div>

              {button_html}

              <p style="margin: 24px 0 0; font-size: 14px; line-height: 1.6; color: #475569;">
                Best regards,<br>
                <strong style="color: #0f172a;">Q-Arovia Support Team</strong><br>
                <span style="font-size: 12px; color: #64748b;">Healthcare Operations</span>
              </p>
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="padding: 20px 32px; background-color: #f8fafc; border-top: 1px solid #e2e8f0; text-align: center;">
              <p style="margin: 0 0 6px; font-size: 13px; color: #64748b;">
                Need help or have questions? Contact <a href="mailto:qaroviahealthcare@gmail.com" style="color: #0284c7; text-decoration: none; font-weight: 600;">qaroviahealthcare@gmail.com</a>
              </p>
              <p style="margin: 0; font-size: 11px; color: #94a3b8; line-height: 1.4;">
                &copy; 2026 Q-Arovia Healthcare Technologies. Delivered to {context.get('email', 'your registered email')}.
              </p>
            </td>
          </tr>

        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_personalized_email_text(
    headline: str,
    body_text: str,
    context: dict,
    action_button_label: Optional[str] = None,
    action_button_url: Optional[str] = None,
) -> str:
    """Generates a structured plain-text fallback with personalized recipient details."""
    rendered_headline = render_personalized_text(headline, context)
    rendered_body = render_personalized_text(body_text, context)
    action_str = f"\nAction: {action_button_label} ({render_personalized_text(action_button_url, context)})\n" if action_button_label and action_button_url else ""

    return f"""Q-Arovia Healthcare Platform
{rendered_headline.upper()}

Hello {context.get('name', 'Valued Member')},

{rendered_body}

REGISTERED ACCOUNT DETAILS:
- Recipient: {context.get('name')}
- Account ID: {context.get('account_id')}
- Role: {context.get('role')}
- Registered Email: {context.get('email')}
- Phone: {context.get('phone')}
{f"- Registration Number: {context.get('registration_number')}" if context.get('role') == 'Hospital Partner' else ""}
{action_str}
Thank you for being part of the Q-Arovia healthcare network.
Need help? Contact qaroviahealthcare@gmail.com

Best regards,
Q-Arovia Support Team
"""


def is_deliverable_email(email: str) -> bool:
    """Validates that an email address has proper syntax and is not a synthetic test domain."""
    if not email or "@" not in email:
        return False
    clean = email.strip().lower()
    parts = clean.split("@")
    if len(parts) != 2:
        return False
    user, domain = parts
    if not user or not domain or "." not in domain:
        return False
    # Exclude internal synthetic test domains and non-routable fixtures
    fake_domains = (
        ".test",
        "test.com",
        "carepath.test",
        "carepath.io",
        "qarovia.test",
        "example.com",
        "example.org",
        "example.net",
    )
    for fd in fake_domains:
        if domain == fd or domain.endswith("." + fd):
            return False
    if user.startswith("walkin.") or user.startswith("ws_"):
        return False
    if domain in ("localhost", "none", "null"):
        return False
    return True


def run_bulk_email_broadcast(
    recipients_data: list,
    subject_template: str,
    headline_template: str,
    body_template: str,
    action_button_label: Optional[str] = None,
    action_button_url: Optional[str] = None,
    admin_email: str = "qaroviahealthcare@gmail.com",
    send_all_to: Optional[str] = None,
):
    """Executes asynchronous rate-limited delivery across all registered recipients."""
    import time
    success_count = 0
    fail_count = 0

    logging.info("Starting personalized bulk email broadcast to %d recipients (send_all_to=%s)", len(recipients_data), send_all_to)

    for item in recipients_data:
        ctx = item["context"]
        registered_email = ctx.get("email", "").strip()
        if not registered_email or "@" not in registered_email or not is_deliverable_email(registered_email):
            continue

        effective_to = send_all_to.strip() if send_all_to else registered_email
        base_subj = render_personalized_text(subject_template, ctx)
        subj = f"[{ctx.get('name', 'User')}] {base_subj}" if send_all_to else base_subj
        html = render_personalized_email_html(headline_template, body_template, ctx, action_button_label, action_button_url)
        text = render_personalized_email_text(headline_template, body_template, ctx, action_button_label, action_button_url)

        try:
            ok = send_qarovia_email(
                to_email=effective_to,
                subject=subj,
                text=text,
                html=html,
                from_name="Q-Arovia Healthcare",
            )
            if ok:
                success_count += 1
            else:
                fail_count += 1
        except Exception as exc:
            logging.error("Failed to send personalized broadcast to %s: %s", effective_to, exc)
            fail_count += 1

        # Smooth pacing to respect SMTP concurrency, avoid burst filters & provider limits (2.0s delay)
        time.sleep(2.0)

    logging.info(
        "Bulk personalized broadcast completed: %d succeeded, %d failed out of %d total (Initiated by %s)",
        success_count,
        fail_count,
        len(recipients_data),
        admin_email,
    )


@app.get("/admin/notifications/email-stats")
def admin_get_email_stats(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Returns verified deliverable counts of registered patients and hospitals with active email addresses."""
    patient_records = db.query(Patient.email).filter(Patient.email.isnot(None), Patient.email != "").all()
    patient_count = sum(1 for p in patient_records if is_deliverable_email(p[0]))
    hospital_records = db.query(Hospital.email).filter(
        Hospital.email.isnot(None),
        Hospital.email != "",
        Hospital.is_deleted == False,
    ).all()
    hospital_count = sum(1 for h in hospital_records if is_deliverable_email(h[0]))

    return {
        "success": True,
        "patients": patient_count,
        "hospitals": hospital_count,
        "total": patient_count + hospital_count,
    }


@app.get("/admin/notifications/email-recipients")
def admin_get_email_recipients(
    target: str = "all",
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Returns the verified deliverable recipient list with names, emails, roles, IDs, and cities."""
    target = target.lower().strip()
    recipients = []
    seen_patient_emails = set()
    seen_hospital_emails = set()

    if target in ("all", "patients"):
        patients = db.query(Patient).filter(Patient.email.isnot(None), Patient.email != "").all()
        for p in patients:
            clean_e = p.email.strip().lower()
            if clean_e and clean_e not in seen_patient_emails and "@" in clean_e and is_deliverable_email(clean_e):
                seen_patient_emails.add(clean_e)
                ctx = extract_recipient_context(p, "patient")
                recipients.append({
                    "id": p.id,
                    "name": p.full_name or "Registered Patient",
                    "email": clean_e,
                    "phone": p.phone or "N/A",
                    "role": "Patient",
                    "account_id": f"P-{p.id}",
                    "city": ctx.get("city") or "N/A",
                })

    if target in ("all", "hospitals"):
        hospitals = db.query(Hospital).filter(
            Hospital.email.isnot(None),
            Hospital.email != "",
            Hospital.is_deleted == False,
        ).all()
        for h in hospitals:
            clean_e = h.email.strip().lower()
            if clean_e and clean_e not in seen_hospital_emails and "@" in clean_e and is_deliverable_email(clean_e):
                seen_hospital_emails.add(clean_e)
                ctx = extract_recipient_context(h, "hospital")
                recipients.append({
                    "id": h.id,
                    "name": h.name or "Partner Hospital",
                    "email": clean_e,
                    "phone": h.phone or "N/A",
                    "role": "Hospital Partner",
                    "account_id": f"H-{h.id}",
                    "city": ctx.get("city") or "N/A",
                })

    return {
        "success": True,
        "target": target,
        "count": len(recipients),
        "recipients": recipients,
    }


@app.post("/admin/notifications/email-preview")
def admin_preview_email_broadcast(
    data: EmailBroadcastRequest,
    current_user: dict = Depends(require_role("admin")),
):
    """Generates sample personalized HTML & plain-text previews for Patient and Hospital personas."""
    sample_patient = {
        "name": "Ananya Senapati",
        "first_name": "Ananya",
        "email": "ananya.senapati@example.com",
        "phone": "+91 98765 43210",
        "role": "Patient",
        "account_id": "P-104",
        "id": "104",
        "age": "28",
        "gender": "Female",
        "blood_group": "B+",
        "city": "Bhubaneswar",
        "registration_date": "15 Oct 2026",
        "portal_url": "https://carepath-patient-mx5v.vercel.app",
    }
    sample_hospital = {
        "name": "Apollo City Care Hospital",
        "first_name": "Apollo",
        "hospital_name": "Apollo City Care Hospital",
        "email": "contact@apollocare.org",
        "phone": "+91 91234 56789",
        "role": "Hospital Partner",
        "account_id": "H-58",
        "id": "58",
        "city": "Cuttack",
        "address": "Ring Road Sector 4, Cuttack",
        "registration_number": "REG-HOSP-2026-9812",
        "approval_status": "APPROVED",
        "registration_date": "Hospital Partner",
        "portal_url": "https://carepath-hospital.vercel.app",
    }

    patient_subj = render_personalized_text(data.subject, sample_patient)
    patient_html = render_personalized_email_html(
        data.headline, data.message_body, sample_patient, data.action_button_label, data.action_button_url
    )
    patient_text = render_personalized_email_text(
        data.headline, data.message_body, sample_patient, data.action_button_label, data.action_button_url
    )

    hospital_subj = render_personalized_text(data.subject, sample_hospital)
    hospital_html = render_personalized_email_html(
        data.headline, data.message_body, sample_hospital, data.action_button_label, data.action_button_url
    )
    hospital_text = render_personalized_email_text(
        data.headline, data.message_body, sample_hospital, data.action_button_label, data.action_button_url
    )

    return {
        "success": True,
        "previews": {
            "patient": {
                "subject": patient_subj,
                "html": patient_html,
                "text": patient_text,
                "context": sample_patient,
            },
            "hospital": {
                "subject": hospital_subj,
                "html": hospital_html,
                "text": hospital_text,
                "context": sample_hospital,
            },
        },
    }


@app.post("/admin/notifications/email-broadcast")
def admin_send_email_broadcast(
    data: EmailBroadcastRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """
    Broadcasts personalized notifications to registered emails.
    Supports dry-run test emails, recipient filtering (all, patients, hospitals), and background throttled dispatch.
    """
    subject = data.subject.strip()
    headline = data.headline.strip()
    message_body = data.message_body.strip()

    if not subject:
        raise HTTPException(status_code=400, detail="Subject line is required.")
    if not message_body:
        raise HTTPException(status_code=400, detail="Message body cannot be empty.")

    target = data.target.lower().strip()
    if target not in ("all", "patients", "hospitals"):
        target = "all"

    # --- Mode 1: Single Test Email Preview ---
    if data.test_email:
        test_email = data.test_email.strip()
        sample_ctx = {
            "name": "Dr. Rajesh Admin (Test Preview)",
            "first_name": "Rajesh",
            "email": test_email,
            "phone": "+91 98765 00000",
            "role": "Administrator (Preview)",
            "account_id": "PREVIEW-001",
            "id": "1",
            "city": "Bhubaneswar",
            "registration_number": "TEST-REG-2026",
            "approval_status": "APPROVED",
            "registration_date": datetime.utcnow().strftime("%d %b %Y"),
            "portal_url": "https://carepath-patient-mx5v.vercel.app",
        }
        subj = render_personalized_text(f"[TEST PREVIEW] {subject}", sample_ctx)
        html = render_personalized_email_html(headline, message_body, sample_ctx, data.action_button_label, data.action_button_url)
        text = render_personalized_email_text(headline, message_body, sample_ctx, data.action_button_label, data.action_button_url)

        ok = send_qarovia_email(
            to_email=test_email,
            subject=subj,
            text=text,
            html=html,
            from_name="Q-Arovia",
        )
        if not ok:
            raise HTTPException(status_code=500, detail="Failed to send test preview email. Please verify SMTP settings.")

        return {
            "success": True,
            "message": f"Test preview email sent successfully to {test_email}.",
            "test_email": test_email,
        }

    # --- Mode 2: Bulk Personalized Broadcast ---
    recipients = []
    seen_patient_emails = set()
    seen_hospital_emails = set()

    if target in ("all", "patients"):
        patients = db.query(Patient).filter(Patient.email.isnot(None), Patient.email != "").all()
        for p in patients:
            clean_e = p.email.strip().lower()
            if clean_e and clean_e not in seen_patient_emails and "@" in clean_e and is_deliverable_email(clean_e):
                seen_patient_emails.add(clean_e)
                recipients.append({"role": "patient", "context": extract_recipient_context(p, "patient")})

    if target in ("all", "hospitals"):
        hospitals = db.query(Hospital).filter(
            Hospital.email.isnot(None),
            Hospital.email != "",
            Hospital.is_deleted == False,
        ).all()
        for h in hospitals:
            clean_e = h.email.strip().lower()
            if clean_e and clean_e not in seen_hospital_emails and "@" in clean_e and is_deliverable_email(clean_e):
                seen_hospital_emails.add(clean_e)
                recipients.append({"role": "hospital", "context": extract_recipient_context(h, "hospital")})

    if not recipients:
        raise HTTPException(status_code=400, detail="No registered users found for the selected target.")

    # Record Audit Log
    admin_email = current_user.get("email", "qaroviahealthcare@gmail.com")
    try:
        audit_log = AdminAuditLog(
            admin_email=admin_email,
            action="EMAIL_BROADCAST",
            target_type=target,
            target_id=f"count_{len(recipients)}",
            details=f"Subject: {subject} | Headline: {headline} | Recipients: {len(recipients)}",
            created_at=datetime.utcnow(),
        )
        db.add(audit_log)
        db.commit()
    except Exception as audit_err:
        logging.warning("Could not record email broadcast audit log: %s", audit_err)

    # Schedule background dispatch
    background_tasks.add_task(
        run_bulk_email_broadcast,
        recipients_data=recipients,
        subject_template=subject,
        headline_template=headline,
        body_template=message_body,
        action_button_label=data.action_button_label,
        action_button_url=data.action_button_url,
        admin_email=admin_email,
        send_all_to=data.send_all_to,
    )

    estimated_seconds = int(len(recipients) * 0.35)
    routing_msg = f" (Auditing to {data.send_all_to})" if data.send_all_to else ""
    return {
        "success": True,
        "message": f"Personalized email broadcast initiated for {len(recipients)} registered recipients{routing_msg}.",
        "recipient_count": len(recipients),
        "target": target,
        "send_all_to": data.send_all_to,
        "estimated_duration_seconds": estimated_seconds,
    }


@app.get("/admin/notifications/email-broadcast-history")
def admin_get_broadcast_history(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Fetches recent email broadcast audit logs."""
    logs = (
        db.query(AdminAuditLog)
        .filter(AdminAuditLog.action == "EMAIL_BROADCAST")
        .order_by(AdminAuditLog.id.desc())
        .limit(20)
        .all()
    )
    return {
        "success": True,
        "history": [
            {
                "id": log.id,
                "admin_email": log.admin_email,
                "target": log.target_type,
                "details": log.details,
                "created_at": log.created_at.isoformat() if log.created_at else None,
            }
            for log in logs
        ],
    }



# ============================================================
# REAL-TIME WEBSOCKET MESSAGING (PATIENTS <-> HOSPITALS <-> ADMIN)
# ============================================================

class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[WebSocket, dict] = {}
        self.hospital_connections: Dict[int, Set[WebSocket]] = {}
        self.visitor_connections: Dict[int, Set[WebSocket]] = {}
        self.patient_connections: Dict[str, Set[WebSocket]] = {}
        self.admin_connections: Set[WebSocket] = set()

    async def connect(self, websocket: WebSocket, client_info: dict):
        await websocket.accept()
        self.active_connections[websocket] = client_info

        role = client_info.get("role")
        hosp_id = client_info.get("hospital_id")
        phone = client_info.get("phone")

        if role == "admin":
            self.admin_connections.add(websocket)
        elif role == "hospital" and hosp_id:
            try:
                h_int = int(hosp_id)
                if h_int not in self.hospital_connections:
                    self.hospital_connections[h_int] = set()
                self.hospital_connections[h_int].add(websocket)
            except Exception:
                pass
        elif role == "visitor" and hosp_id:
            try:
                h_int = int(hosp_id)
                if h_int not in self.visitor_connections:
                    self.visitor_connections[h_int] = set()
                self.visitor_connections[h_int].add(websocket)
            except Exception:
                pass

        if phone:
            clean_phone = "".join(filter(str.isdigit, str(phone)))[-10:]
            if clean_phone:
                if clean_phone not in self.patient_connections:
                    self.patient_connections[clean_phone] = set()
                self.patient_connections[clean_phone].add(websocket)

        logging.info("WebSocket connected: role=%s, hosp=%s, phone=%s (Total: %d)",
                     role, hosp_id, phone, len(self.active_connections))

    def disconnect(self, websocket: WebSocket):
        info = self.active_connections.pop(websocket, None)
        if not info:
            return

        role = info.get("role")
        hosp_id = info.get("hospital_id")
        phone = info.get("phone")

        if websocket in self.admin_connections:
            self.admin_connections.discard(websocket)

        if hosp_id:
            try:
                h_int = int(hosp_id)
                if h_int in self.hospital_connections:
                    self.hospital_connections[h_int].discard(websocket)
                    if not self.hospital_connections[h_int]:
                        del self.hospital_connections[h_int]
                if h_int in self.visitor_connections:
                    self.visitor_connections[h_int].discard(websocket)
                    if not self.visitor_connections[h_int]:
                        del self.visitor_connections[h_int]
            except Exception:
                pass

        if phone:
            clean_phone = "".join(filter(str.isdigit, str(phone)))[-10:]
            if clean_phone and clean_phone in self.patient_connections:
                self.patient_connections[clean_phone].discard(websocket)
                if not self.patient_connections[clean_phone]:
                    del self.patient_connections[clean_phone]

        logging.info("WebSocket disconnected: %s (Remaining: %d)", info, len(self.active_connections))

    async def send_personal_message(self, message: dict, websocket: WebSocket):
        try:
            await websocket.send_json(message)
        except Exception:
            self.disconnect(websocket)

    def persist_distributed_event(self, channel_type: str, target_id: Optional[str], payload: dict):
        """Persists real-time events to ws_distributed_events table for multi-instance synchronization (QA-ARCH-001)."""
        try:
            with SessionLocal() as db:
                event = DistributedWSEvent(
                    channel_type=channel_type,
                    target_id=str(target_id) if target_id is not None else None,
                    payload=json.dumps(payload),
                    created_at=datetime.utcnow(),
                )
                db.add(event)
                db.commit()
                db.refresh(event)
                if isinstance(payload, dict):
                    payload["event_id"] = event.id
                return event.id
        except Exception as e:
            logging.warning("Failed to persist distributed WS event: %s", e)
            return None

    @staticmethod
    def _extract_event_branch_id(message: Optional[dict]) -> Optional[int]:
        if not isinstance(message, dict):
            return None
        bid = message.get("branch_id")
        if bid is not None:
            try:
                return int(bid)
            except Exception:
                pass
        for nested_key in ("token", "inquiry", "reply", "doctor", "payment", "message", "data"):
            sub = message.get(nested_key)
            if isinstance(sub, dict) and sub.get("branch_id") is not None:
                try:
                    return int(sub.get("branch_id"))
                except Exception:
                    pass
        return None

    async def broadcast_to_hospital(self, hospital_id: int, message: dict, branch_id: Optional[int] = None):
        ev_type = message.get("type") if isinstance(message, dict) else None
        ev_bid = branch_id if branch_id is not None else self._extract_event_branch_id(message)
        if ev_type == "document_update" and ev_bid is None:
            logging.warning("Rejected unscoped document_update broadcast for hospital_id=%s", hospital_id)
            return

        await asyncio.to_thread(self.persist_distributed_event, "hospital", str(hospital_id), message)
        strict_branch_types = {
            "document_update",
            "token_update",
            "payment_update",
            "doctor_availability_update",
            "new_patient_inquiry",
            "hospital_inquiry_reply",
        }
        try:
            h_int = int(hospital_id)
            sockets = list(self.hospital_connections.get(h_int, set()))
            for ws in sockets:
                ws_info = self.active_connections.get(ws, {})
                ws_bid = ws_info.get("branch_id")
                ws_acc_role = ws_info.get("account_role")
                if ev_bid is None and ev_type in strict_branch_types:
                    if ws_bid is not None or (ws_acc_role and ws_acc_role != "hospital_owner"):
                        continue
                if ws_bid is not None and ev_bid is not None and int(ws_bid) != int(ev_bid):
                    continue
                try:
                    await ws.send_json(message)
                except Exception:
                    self.disconnect(ws)
        except Exception as e:
            logging.warning("broadcast_to_hospital error: %s", e)

    async def broadcast_to_patient(self, phone: str, message: dict):
        if not phone:
            return
        clean_phone = "".join(filter(str.isdigit, str(phone)))[-10:]
        await asyncio.to_thread(self.persist_distributed_event, "patient", clean_phone, message)
        sockets = list(self.patient_connections.get(clean_phone, set()))
        for ws in sockets:
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect(ws)

    async def broadcast_to_admins(self, message: dict):
        await asyncio.to_thread(self.persist_distributed_event, "admin", None, message)
        sockets = list(self.admin_connections)
        for ws in sockets:
            try:
                await ws.send_json(message)
            except Exception:
                self.disconnect(ws)

    async def broadcast_inquiry(self, inquiry_dict: dict):
        payload = {
            "type": "new_patient_inquiry",
            "event": "NOTIFICATION_CREATED",
            "inquiry": inquiry_dict,
            "timestamp": datetime.utcnow().isoformat(),
        }
        hosp_id = inquiry_dict.get("hospital_id")
        phone = inquiry_dict.get("patient_phone")
        if hosp_id:
            await self.broadcast_to_hospital(hosp_id, payload)
        if phone:
            await self.broadcast_to_patient(phone, payload)
        await self.broadcast_to_admins(payload)

    async def broadcast_reply(self, reply_dict: dict):
        payload = {
            "type": "hospital_inquiry_reply",
            "event": "NOTIFICATION_CREATED",
            "reply": reply_dict,
            "timestamp": datetime.utcnow().isoformat(),
        }
        hosp_id = reply_dict.get("hospital_id")
        phone = reply_dict.get("patient_phone")
        if phone:
            await self.broadcast_to_patient(phone, payload)
        if hosp_id:
            await self.broadcast_to_hospital(hosp_id, payload)
        await self.broadcast_to_admins(payload)

    async def broadcast_admin_message(self, message_dict: dict):
        payload = {
            "type": "admin_direct_message",
            "event": "NOTIFICATION_CREATED",
            "message": message_dict,
            "timestamp": datetime.utcnow().isoformat(),
        }
        hosp_id = message_dict.get("hospital_id")
        if hosp_id:
            await self.broadcast_to_hospital(hosp_id, payload)
        await self.broadcast_to_admins(payload)

    async def broadcast_token_event(
        self,
        event_type: str,
        token_data: dict,
        hospital_id: Optional[int] = None,
        patient_phone: Optional[str] = None,
    ):
        event_name_map = {
            "created": "TOKEN_BOOKED",
            "token_created": "TOKEN_BOOKED",
            "token_booked": "TOKEN_BOOKED",
            "walk_in_created": "TOKEN_BOOKED",
            "number_updated": "TOKEN_UPDATED",
            "reassigned": "TOKEN_UPDATED",
            "cancelled": "TOKEN_CANCELLED",
            "token_cancelled": "TOKEN_CANCELLED",
            "called": "CONSULTATION_STARTED",
            "token_called": "CONSULTATION_STARTED",
            "completed": "CONSULTATION_COMPLETED",
            "token_completed": "CONSULTATION_COMPLETED",
            "skipped": "TOKEN_UPDATED",
            "token_skipped": "TOKEN_UPDATED",
        }
        event_name = event_name_map.get(event_type, "TOKEN_UPDATED")
        payload = {
            "type": "token_update",
            "event": event_name,
            "action": event_type,
            "token": token_data,
            "hospital_id": hospital_id,
            "patient_phone": patient_phone,
            "timestamp": datetime.utcnow().isoformat(),
        }
        if hospital_id:
            await self.broadcast_to_hospital(hospital_id, payload)
            ev_bid = self._extract_event_branch_id(payload)
            try:
                h_int = int(hospital_id)
                v_sockets = list(self.visitor_connections.get(h_int, set()))
                if v_sockets:
                    pub_tok = {
                        k: token_data.get(k)
                        for k in (
                            "id", "hospital_id", "organization_id", "branch_id", "branch_name",
                            "token_number", "doctor_id", "doctor", "department", "status",
                            "called_at", "completed_at", "appointment_date", "patient_name",
                        )
                        if isinstance(token_data, dict) and k in token_data
                    }
                    visitor_payload = {
                        "type": "token_update",
                        "event": event_name,
                        "action": event_type,
                        "token": pub_tok,
                        "hospital_id": hospital_id,
                        "branch_id": ev_bid,
                        "timestamp": payload["timestamp"],
                    }
                    for v_ws in v_sockets:
                        v_info = self.active_connections.get(v_ws, {})
                        v_bid = v_info.get("branch_id")
                        if v_bid is not None and (ev_bid is None or int(v_bid) != int(ev_bid)):
                            continue
                        try:
                            await v_ws.send_json(visitor_payload)
                        except Exception:
                            self.disconnect(v_ws)
            except Exception as v_err:
                logging.warning("visitor display broadcast error: %s", v_err)
        if patient_phone:
            await self.broadcast_to_patient(patient_phone, payload)
        await self.broadcast_to_admins(payload)

    async def broadcast_document_event(
        self,
        event_type: str,
        token_id: int,
        hospital_id: Optional[int] = None,
        patient_phone: Optional[str] = None,
        documents: Optional[list] = None,
        document_id: Optional[int] = None,
        organization_id: Optional[int] = None,
        branch_id: Optional[int] = None,
    ):
        event_name_map = {
            "uploaded": "MEDICAL_DOCUMENT_UPLOADED",
            "document_uploaded": "MEDICAL_DOCUMENT_UPLOADED",
            "batch_uploaded": "MEDICAL_DOCUMENT_UPLOADED",
            "deleted": "MEDICAL_DOCUMENT_DELETED",
            "document_deleted": "MEDICAL_DOCUMENT_DELETED",
        }
        event_name = event_name_map.get(event_type, "MEDICAL_DOCUMENT_UPLOADED")

        # Resolve and strictly validate tenant context (hospital_id, organization_id, branch_id)
        with SessionLocal() as db_ctx:
            tok_row = db_ctx.query(Token).filter(Token.id == int(token_id)).first() if token_id else None
            doc_row = db_ctx.query(MedicalDocument).filter(MedicalDocument.id == int(document_id)).first() if document_id else None

            if hospital_id is None:
                hospital_id = (
                    (tok_row.hospital_id if tok_row else None)
                    or (doc_row.hospital_id if doc_row else None)
                )
            if hospital_id is None:
                raise ValueError("Missing hospital_id for document broadcast.")

            if tok_row and tok_row.hospital_id is not None and int(tok_row.hospital_id) != int(hospital_id):
                raise ValueError("Document token does not belong to specified hospital_id.")
            if doc_row and doc_row.hospital_id is not None and int(doc_row.hospital_id) != int(hospital_id):
                raise ValueError("Medical document does not belong to specified hospital_id.")
            if doc_row and tok_row and doc_row.token_id is not None and int(doc_row.token_id) != int(tok_row.id):
                raise ValueError("Medical document does not belong to specified token_id.")

            expected_org_id = (
                (getattr(doc_row, "organization_id", None) if doc_row else None)
                or (getattr(tok_row, "organization_id", None) if tok_row else None)
            )
            expected_branch_id = (
                (getattr(doc_row, "branch_id", None) if doc_row else None)
                or (getattr(tok_row, "branch_id", None) if tok_row else None)
            )

            if organization_id is not None and expected_org_id is not None and int(organization_id) != int(expected_org_id):
                raise ValueError("Document event organization_id mismatch.")
            if branch_id is not None and expected_branch_id is not None and int(branch_id) != int(expected_branch_id):
                raise ValueError("Document event branch_id mismatch.")

            eff_org_id = organization_id if organization_id is not None else expected_org_id
            eff_branch_id = branch_id if branch_id is not None else expected_branch_id

            if eff_branch_id is None or eff_org_id is None:
                raise ValueError("Missing organization_id or branch_id context for document event.")

            branch_rec = db_ctx.query(HospitalBranch).filter(
                HospitalBranch.id == int(eff_branch_id),
                HospitalBranch.hospital_id == int(hospital_id),
                HospitalBranch.is_active == True,
            ).first()
            if not branch_rec:
                raise ValueError("Document branch_id does not belong to specified hospital.")
            if branch_rec.organization_id is not None and int(branch_rec.organization_id) != int(eff_org_id):
                raise ValueError("Document branch does not belong to specified organization_id.")

            eff_phone = patient_phone or (tok_row.patient_phone if tok_row else None)

        payload = {
            "type": "document_update",
            "event": event_name,
            "action": event_type,
            "token_id": token_id,
            "documents": documents or [],
            "document_id": document_id,
            "hospital_id": int(hospital_id),
            "organization_id": int(eff_org_id),
            "branch_id": int(eff_branch_id),
            "patient_phone": eff_phone,
            "timestamp": datetime.utcnow().isoformat(),
        }
        await self.broadcast_to_hospital(int(hospital_id), payload, branch_id=int(eff_branch_id))
        if eff_phone:
            await self.broadcast_to_patient(eff_phone, payload)
        await self.broadcast_to_admins(payload)

    async def broadcast_doctor_availability_event(
        self,
        doctor_dict: dict,
        hospital_id: int,
    ):
        payload = {
            "type": "doctor_availability_update",
            "event": "DOCTOR_AVAILABILITY_UPDATED",
            "action": "availability_changed",
            "doctor": doctor_dict,
            "hospital_id": hospital_id,
            "timestamp": datetime.utcnow().isoformat(),
        }
        await self.broadcast_to_hospital(hospital_id, payload)
        for ws, info in list(self.active_connections.items()):
            if info.get("role") in ("patient", "visitor"):
                ws_hosp = info.get("hospital_id")
                ws_bid = info.get("branch_id")
                ev_bid = self._extract_event_branch_id(payload)
                if info.get("role") == "visitor":
                    if ws_hosp and int(ws_hosp) != int(hospital_id):
                        continue
                    if ws_bid is not None and ev_bid is not None and int(ws_bid) != int(ev_bid):
                        continue
                try:
                    await ws.send_json(payload)
                except Exception:
                    pass
        await self.broadcast_to_admins(payload)

    async def broadcast_payment_event(
        self,
        event_type: str,
        payment_data: dict,
        hospital_id: Optional[int] = None,
        patient_phone: Optional[str] = None,
    ):
        payload = {
            "type": "payment_update",
            "event": event_type,
            "action": event_type.lower(),
            "payment": payment_data,
            "hospital_id": hospital_id,
            "patient_phone": patient_phone,
            "timestamp": datetime.utcnow().isoformat(),
        }
        if hospital_id:
            await self.broadcast_to_hospital(hospital_id, payload)
        if patient_phone:
            await self.broadcast_to_patient(patient_phone, payload)
        await self.broadcast_to_admins(payload)

    async def broadcast_hospital_status_event(
        self,
        hospital_id: int,
        status: str,
        is_published: bool,
    ):
        payload = {
            "type": "hospital_status_update",
            "event": "HOSPITAL_STATUS_UPDATED",
            "hospital_id": hospital_id,
            "status": status,
            "is_published": is_published,
            "timestamp": datetime.utcnow().isoformat(),
        }
        await self.broadcast_to_hospital(hospital_id, payload)
        await self.broadcast_to_admins(payload)

    async def broadcast_emergency_announcement(self, broadcast_dict: dict):
        payload = {
            "type": "emergency_broadcast",
            "event": "NOTIFICATION_CREATED",
            "broadcast": broadcast_dict,
            "timestamp": datetime.utcnow().isoformat(),
        }
        for ws in list(self.active_connections):
            try:
                await ws.send_json(payload)
            except Exception:
                self.disconnect(ws)

    async def broadcast_sync_signal(
        self,
        module: str,
        action: str,
        data: Optional[dict] = None,
        hospital_id: Optional[int] = None,
        patient_phone: Optional[str] = None,
    ):
        payload = {
            "type": "data_sync",
            "module": module,
            "action": action,
            "data": data or {},
            "timestamp": datetime.utcnow().isoformat(),
        }
        if hospital_id:
            await self.broadcast_to_hospital(hospital_id, payload)
        if patient_phone:
            await self.broadcast_to_patient(patient_phone, payload)
        await self.broadcast_to_admins(payload)

ws_manager = ConnectionManager()


@app.get("/ws/events/sync")
def sync_ws_events(
    channel_type: Optional[str] = Query("all"),
    target_id: Optional[str] = Query(None),
    branch_id: Optional[int] = Query(None),
    since_id: int = Query(0),
    limit: int = Query(50),
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_optional_auth_user),
):
    """
    Distributed WebSocket event synchronization endpoint (QA-ARCH-001).
    Enforces strict role, tenant, and branch authorization on event catchup.
    """
    public_display_mode = False
    req_channel = (channel_type or "all").strip().lower()

    if not current_user:
        # Unauthenticated catchup allowed ONLY for public waiting-room TV displays of approved/published hospitals
        if req_channel != "hospital" or not target_id or not str(target_id).isdigit():
            raise HTTPException(status_code=401, detail="Authentication required for WebSocket event sync.")
        pub_hosp = db.query(Hospital).filter(
            Hospital.id == int(target_id),
            Hospital.approval_status == "APPROVED",
            Hospital.is_published == True,
            or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
        ).first()
        if not pub_hosp:
            raise HTTPException(status_code=404, detail="Published hospital display not found.")
        public_display_mode = True
    else:
        auth_role = current_user.get("role")
        if auth_role == "hospital":
            if req_channel != "hospital" or str(target_id or "") != str(current_user["user_id"]):
                raise HTTPException(status_code=403, detail="Hospitals may only sync their own hospital event channel.")
        elif auth_role == "patient":
            pat = db.query(Patient).filter(Patient.id == current_user["user_id"]).first()
            pat_phone10 = normalize_phone_last10(pat.phone) if pat and pat.phone else ""
            if req_channel == "patient":
                if not pat_phone10 or normalize_phone_last10(target_id or "") != pat_phone10:
                    raise HTTPException(status_code=403, detail="Patients may only sync their own event channel.")
            elif req_channel == "hospital" and target_id and str(target_id).isdigit():
                public_display_mode = True
            else:
                raise HTTPException(status_code=403, detail="Unauthorized event sync channel for patient role.")
        elif auth_role != "admin":
            raise HTTPException(status_code=403, detail="Unauthorized role for event sync.")

    query = db.query(DistributedWSEvent).filter(DistributedWSEvent.id > since_id)
    if req_channel and req_channel != "all":
        query = query.filter(DistributedWSEvent.channel_type == req_channel)
    if target_id:
        query = query.filter(DistributedWSEvent.target_id == str(target_id))

    events = query.order_by(DistributedWSEvent.id.asc()).limit(min(limit, 100)).all()

    scoped_sync_bid = None
    if current_user and current_user.get("role") == "hospital":
        if get_hospital_account_role(current_user) != "hospital_owner" or branch_id is not None:
            scoped_sync_bid = resolve_hospital_branch_scope(db, current_user, branch_id)
    elif branch_id is not None:
        scoped_sync_bid = int(branch_id)

    result = []
    for e in events:
        try:
            p = json.loads(e.payload) if e.payload else {}
        except Exception:
            p = {"raw": e.payload}
        if e.channel_type == "hospital":
            ev_bid = ConnectionManager._extract_event_branch_id(p)
            ev_type = p.get("type")
            if public_display_mode:
                if ev_type not in ("token_update", "doctor_availability_update"):
                    continue
                if scoped_sync_bid is not None and (ev_bid is None or int(ev_bid) != int(scoped_sync_bid)):
                    continue
                if isinstance(p, dict):
                    p = dict(p)
                    for pii_k in ("patient_phone", "patient_email", "notes", "diagnosis"):
                        p.pop(pii_k, None)
                    if isinstance(p.get("token"), dict):
                        p["token"] = {k: v for k, v in p["token"].items() if k not in ("patient_phone", "patient_email", "notes", "diagnosis")}
            else:
                if ev_type == "document_update" and ev_bid is None:
                    continue
                if scoped_sync_bid is not None:
                    strict_types = {
                        "document_update",
                        "token_update",
                        "payment_update",
                        "doctor_availability_update",
                        "new_patient_inquiry",
                        "hospital_inquiry_reply",
                    }
                    if (ev_bid is None and ev_type in strict_types) or (ev_bid is not None and int(ev_bid) != int(scoped_sync_bid)):
                        continue
        result.append({
            "id": e.id,
            "channel_type": e.channel_type,
            "target_id": e.target_id,
            "payload": p,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        })
    return {
        "success": True,
        "events": result,
        "latest_id": events[-1].id if events else since_id,
    }


# ============================================================
# WEBSOCKET SECURE TICKET MANAGER (CROSS-WORKER POSTGRESQL)
# ============================================================

@app.post("/ws/ticket")
def create_ws_ticket(
    branch_id: Optional[int] = Query(None),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Issues a short-lived (90s), single-use cryptographic ticket for authenticating WebSockets.
    Persisted cleanly in PostgreSQL (`distributed_ws_tickets`) so multi-worker setups work reliably.
    """
    user_id = current_user.get("user_id")
    role = current_user.get("role")

    phone = None
    hospital_id = None
    scoped_branch_id = None

    if role == "patient":
        pat = db.query(Patient).filter(Patient.id == user_id).first()
        if not pat:
            raise HTTPException(status_code=404, detail="Patient account not found.")
        phone = normalize_phone_last10(pat.phone)
    elif role == "hospital":
        hosp = db.query(Hospital).filter(Hospital.id == user_id).first()
        if not hosp or getattr(hosp, "is_deleted", False):
            raise HTTPException(status_code=404, detail="Hospital account not found or deactivated.")
        hospital_id = hosp.id
        scoped_branch_id = resolve_hospital_branch_scope(db, current_user, branch_id)
    elif role == "admin":
        adm = db.query(Admin).filter(Admin.id == user_id).first()
        if not adm:
            raise HTTPException(status_code=404, detail="Admin account not found.")
    else:
        raise HTTPException(status_code=403, detail="Invalid role for WebSocket access.")

    ticket_id = f"wst_{secrets.token_urlsafe(32)}"
    issue_ws_ticket(
        ticket_id=ticket_id,
        user_id=user_id,
        role=role,
        phone=phone,
        hospital_id=hospital_id,
        branch_id=scoped_branch_id,
        ttl_seconds=90,
        db=db,
    )

    return {
        "success": True,
        "ticket": ticket_id,
        "expires_in": 60,
        "role": role,
        "user_id": user_id,
        "hospital_id": hospital_id,
        "branch_id": scoped_branch_id,
    }


@app.websocket("/ws/messages")
async def websocket_messages_endpoint(
    websocket: WebSocket,
    ticket: Optional[str] = Query(None),
    token: Optional[str] = Query(None),
    role: Optional[str] = Query(None),
    phone: Optional[str] = Query(None),
    hospital_id: Optional[int] = Query(None),
    branch_id: Optional[int] = Query(None),
):
    """
    Q-Arovia Real-Time Multi-Party WebSocket Channel (Production Hardened)
    Connects Authenticated Patients, Hospitals, and Admins for instant, zero-delay messaging.
    Supports secure single-use ticket authentication, direct JWT verification, and session self-healing.
    Strictly verifies account existence, ownership, branch scope, and role authorization in PostgreSQL.
    """
    authenticated_role = None
    user_id = None
    clean_phone = None
    authenticated_hospital_id = None
    scoped_branch_id = None
    actor_claims = None

    close_code = None
    close_reason = None

    with SessionLocal() as db_ws:
        # ---------------------------------------------------------
        # STEP 1: RESOLVE AUTHENTICATION (TICKET -> JWT -> VISITOR)
        # ---------------------------------------------------------
        if ticket:
            ticket_data = consume_ws_ticket(ticket, db=db_ws)
            if ticket_data:
                user_id = ticket_data["user_id"]
                authenticated_role = ticket_data["role"]
                clean_phone = ticket_data["phone"]
                authenticated_hospital_id = ticket_data["hospital_id"]
                ticket_bid = ticket_data.get("branch_id")
                if ticket_bid is not None and branch_id is not None and int(branch_id) != int(ticket_bid):
                    close_code = 4403
                    close_reason = "Unauthorized branch scope mismatch"
                else:
                    scoped_branch_id = ticket_bid if ticket_bid is not None else branch_id
            else:
                logging.warning("WebSocket ticket rejected or expired: %s", (ticket[:10] if ticket else ""))
                close_code = 4403
                close_reason = "Invalid or expired WebSocket ticket"

        elif token:
            token_str = token.strip()
            try:
                payload = verify_and_decode_jwt(token_str)
                actor = _verify_active_actor_and_session(payload, db=db_ws)
                actor_claims = actor
                user_id = actor["user_id"]
                authenticated_role = actor["role"]
                if authenticated_role == "hospital":
                    authenticated_hospital_id = user_id
                    if get_hospital_account_role(actor) != "hospital_owner":
                        assigned_bid = actor.get("branch_id")
                        if branch_id is not None and assigned_bid is not None and int(branch_id) != int(assigned_bid):
                            close_code = 4403
                            close_reason = "Branch staff/managers can only subscribe to their assigned branch"
                        else:
                            scoped_branch_id = assigned_bid
                    else:
                        scoped_branch_id = branch_id
            except HTTPException as exc:
                logging.warning("WebSocket JWT verification rejected: %s", exc.detail)
                close_code = 4403
                close_reason = str(exc.detail)[:120]
            except Exception as e:
                logging.warning("WebSocket JWT verification failed: %s", e)
                close_code = 4403
                close_reason = "Invalid or expired authentication token"

            if close_code is None and (not user_id or not authenticated_role):
                logging.warning("WebSocket JWT verification rejected")
                close_code = 4403
                close_reason = "Invalid or expired authentication token"

        elif role in ("public_display", "visitor", "display", "hospital") and hospital_id:
            hosp = db_ws.query(Hospital).filter(
                Hospital.id == hospital_id,
                Hospital.approval_status == "APPROVED",
                Hospital.is_published == True,
                or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
            ).first()
            if not hosp:
                logging.warning("Public display WebSocket rejected: hospital %s not found or unpublished", hospital_id)
                close_code = 4404
                close_reason = "Hospital display not found or unpublished"
            else:
                if branch_id is not None:
                    br = db_ws.query(HospitalBranch).filter(
                        HospitalBranch.id == int(branch_id),
                        HospitalBranch.hospital_id == hosp.id,
                        HospitalBranch.is_active == True,
                    ).first()
                    if not br:
                        close_code = 4403
                        close_reason = "Branch does not belong to hospital display"
                    else:
                        scoped_branch_id = br.id
                authenticated_role = "visitor"
                authenticated_hospital_id = hosp.id
                user_id = None
                clean_phone = None

        else:
            logging.warning("WebSocket connection attempt missing credentials (role=%s, phone=%s, hosp=%s)", role, phone, hospital_id)
            close_code = 4403
            close_reason = "Authentication token or ticket required"

        # ---------------------------------------------------------
        # STEP 2: STRICT DATABASE VERIFICATION & OWNERSHIP CHECKS
        # ---------------------------------------------------------
        if close_code is None:
            if authenticated_role == "patient":
                pat = db_ws.query(Patient).filter(Patient.id == user_id).first()
                if not pat or getattr(pat, "is_deleted", False) or str(getattr(pat, "account_status", "") or "").upper() in ("SUSPENDED", "ARCHIVED", "DEACTIVATED"):
                    logging.warning("WebSocket rejected: patient ID %s not found or deactivated", user_id)
                    close_code = 4404
                    close_reason = "Patient account not found or deactivated"
                else:
                    patient_phone = normalize_phone_last10(pat.phone)
                    if phone:
                        requested_phone = normalize_phone_last10(phone)
                        if requested_phone and requested_phone != patient_phone:
                            logging.warning("WebSocket phone mismatch rejected: authed=%s, requested=%s", patient_phone, requested_phone)
                            close_code = 4403
                            close_reason = "Unauthorized phone identity mismatch"
                    if close_code is None:
                        clean_phone = patient_phone

            elif authenticated_role == "hospital":
                hosp = db_ws.query(Hospital).filter(
                    Hospital.id == user_id,
                    or_(Hospital.is_deleted == False, Hospital.is_deleted.is_(None)),
                ).first()
                if not hosp or str(getattr(hosp, "account_status", "ACTIVE") or "").upper() in ("SUSPENDED", "DEACTIVATED") or str(getattr(hosp, "approval_status", "") or "").upper() in ("SUSPENDED", "REJECTED"):
                    logging.warning("WebSocket rejected: hospital ID %s not found or deleted/suspended", user_id)
                    close_code = 4404
                    close_reason = "Hospital account not found or deactivated"
                elif hospital_id and int(hospital_id) != hosp.id:
                    logging.warning("WebSocket hospital ownership mismatch: authed=%s, requested=%s", hosp.id, hospital_id)
                    close_code = 4403
                    close_reason = "Unauthorized hospital ID mismatch"
                else:
                    authenticated_hospital_id = hosp.id
                    if scoped_branch_id is not None:
                        br_chk = db_ws.query(HospitalBranch).filter(
                            HospitalBranch.id == int(scoped_branch_id),
                            HospitalBranch.hospital_id == hosp.id,
                            HospitalBranch.is_active == True,
                        ).first()
                        if not br_chk:
                            close_code = 4403
                            close_reason = "Branch does not belong to this hospital"

            elif authenticated_role == "admin":
                adm = db_ws.query(Admin).filter(Admin.id == user_id).first()
                if not adm or getattr(adm, "is_deleted", False) or not getattr(adm, "is_active", True):
                    logging.warning("WebSocket rejected: admin ID %s not found or inactive", user_id)
                    close_code = 4404
                    close_reason = "Admin account not found or inactive"

    if close_code is not None:
        await websocket.close(code=close_code, reason=close_reason)
        return

    client_info = {
        "role": authenticated_role,
        "user_id": user_id,
        "hospital_id": authenticated_hospital_id,
        "branch_id": scoped_branch_id,
        "account_role": (
            get_hospital_account_role(actor_claims)
            if (authenticated_role == "hospital" and actor_claims)
            else ("hospital_owner" if (authenticated_role == "hospital" and scoped_branch_id is None) else ("branch_scoped" if authenticated_role == "hospital" else None))
        ),
        "phone": clean_phone,
    }

    await ws_manager.connect(websocket, client_info)

    await ws_manager.send_personal_message({
        "type": "connection_ack",
        "status": "connected",
        "client": client_info,
        "server_time": datetime.utcnow().isoformat(),
    }, websocket)

    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type", "")

            # Heartbeat ping
            if msg_type == "ping":
                await websocket.send_json({"type": "pong", "timestamp": datetime.utcnow().isoformat()})
                continue

            # Patient inquiry sent via WebSocket
            if msg_type == "patient_inquiry":
                if authenticated_role not in ("patient", "hospital", "admin"):
                    await websocket.send_json({"type": "error", "message": "Authentication required to send patient inquiries."})
                    continue
                h_id = data.get("hospital_id") or authenticated_hospital_id
                pat_name = (data.get("patient_name") or "Patient").strip()
                pat_phone = clean_phone if (authenticated_role == "patient" and clean_phone) else (data.get("patient_phone") or "").strip()
                msg_body = (data.get("message") or "").strip()
                subj = (data.get("subject") or "General Inquiry").strip()

                if not h_id or not pat_phone or not msg_body:
                    await websocket.send_json({"type": "error", "message": "hospital_id, patient_phone, and message required."})
                    continue

                db_ws = SessionLocal()
                try:
                    hosp = db_ws.query(Hospital).filter(Hospital.id == h_id).first()
                    if not hosp:
                        await websocket.send_json({"type": "error", "message": "Hospital not found."})
                        continue

                    org_inq, pbr_inq = ensure_hospital_org_and_primary_branch(db_ws, hosp)
                    req_bid = data.get("branch_id")
                    target_bid = pbr_inq.id
                    if req_bid is not None:
                        br_inq = db_ws.query(HospitalBranch).filter(
                            HospitalBranch.id == int(req_bid),
                            HospitalBranch.hospital_id == h_id,
                            HospitalBranch.is_active == True,
                        ).first()
                        if br_inq:
                            target_bid = br_inq.id
                    inq = HospitalDirectMessage(
                        hospital_id=h_id,
                        organization_id=org_inq.id,
                        branch_id=target_bid,
                        sender_role="patient",
                        sender_name=pat_name,
                        patient_phone=pat_phone,
                        patient_id=user_id if authenticated_role == "patient" else None,
                        subject=subj,
                        message=msg_body,
                        priority=data.get("priority", "normal"),
                        is_read=False,
                    )
                    db_ws.add(inq)
                    db_ws.commit()
                    db_ws.refresh(inq)

                    inquiry_payload = {
                        "id": inq.id,
                        "hospital_id": inq.hospital_id,
                        "organization_id": inq.organization_id,
                        "branch_id": inq.branch_id,
                        "hospital_name": hosp.name,
                        "hospital_city": hosp.city,
                        "sender_role": inq.sender_role,
                        "sender_name": inq.sender_name,
                        "patient_phone": inq.patient_phone,
                        "patient_id": inq.patient_id,
                        "subject": inq.subject,
                        "message": inq.message,
                        "priority": inq.priority,
                        "is_read": inq.is_read,
                        "created_at": inq.created_at.isoformat() if inq.created_at else datetime.utcnow().isoformat(),
                    }
                    await ws_manager.broadcast_inquiry(inquiry_payload)
                finally:
                    db_ws.close()

            # Hospital reply sent via WebSocket
            elif msg_type == "hospital_reply":
                if authenticated_role not in ("hospital", "admin"):
                    await websocket.send_json({"type": "error", "message": "Only hospital staff or admin can reply."})
                    continue

                h_id = authenticated_hospital_id or hospital_id or data.get("hospital_id")
                inq_id = data.get("inquiry_id")
                reply_body = (data.get("reply_message") or data.get("message") or "").strip()
                target_phone = (data.get("patient_phone") or "").strip()

                if not inq_id or not reply_body:
                    await websocket.send_json({"type": "error", "message": "inquiry_id and reply_message required."})
                    continue

                db_ws = SessionLocal()
                try:
                    orig_inq = db_ws.query(HospitalDirectMessage).filter(HospitalDirectMessage.id == inq_id).first()
                    if not orig_inq:
                        await websocket.send_json({"type": "error", "message": "Original inquiry not found."})
                        continue

                    if authenticated_role == "hospital" and orig_inq.hospital_id != authenticated_hospital_id:
                        await websocket.send_json({"type": "error", "message": "You cannot reply to an inquiry directed to another hospital."})
                        continue
                    if (
                        authenticated_role == "hospital"
                        and scoped_branch_id is not None
                        and getattr(orig_inq, "branch_id", None) is not None
                        and int(orig_inq.branch_id) != int(scoped_branch_id)
                    ):
                        await websocket.send_json({"type": "error", "message": "Access denied: inquiry belongs to another branch."})
                        continue

                    if not target_phone and orig_inq.patient_phone:
                        target_phone = orig_inq.patient_phone

                    hosp = db_ws.query(Hospital).filter(Hospital.id == orig_inq.hospital_id).first()
                    orig_inq.is_read = True

                    reply_msg = HospitalDirectMessage(
                        hospital_id=orig_inq.hospital_id,
                        organization_id=getattr(orig_inq, "organization_id", None),
                        branch_id=getattr(orig_inq, "branch_id", None),
                        sender_role="hospital",
                        sender_name=f"{hosp.name if hosp else 'Hospital'} Helpdesk",
                        patient_phone=target_phone,
                        patient_id=orig_inq.patient_id,
                        reply_to_id=orig_inq.id,
                        subject=f"Re: {orig_inq.subject or 'Inquiry'}",
                        message=reply_body,
                        priority="normal",
                        is_read=False,
                    )
                    db_ws.add(reply_msg)
                    db_ws.commit()
                    db_ws.refresh(reply_msg)

                    reply_payload = {
                        "id": reply_msg.id,
                        "hospital_id": reply_msg.hospital_id,
                        "organization_id": reply_msg.organization_id,
                        "branch_id": reply_msg.branch_id,
                        "hospital_name": hosp.name if hosp else "Hospital Helpdesk",
                        "hospital_city": hosp.city if hosp else "",
                        "sender_role": reply_msg.sender_role,
                        "sender_name": reply_msg.sender_name,
                        "patient_phone": reply_msg.patient_phone,
                        "patient_id": reply_msg.patient_id,
                        "reply_to_id": reply_msg.reply_to_id,
                        "subject": reply_msg.subject,
                        "message": reply_msg.message,
                        "is_read": reply_msg.is_read,
                        "created_at": reply_msg.created_at.isoformat() if reply_msg.created_at else datetime.utcnow().isoformat(),
                    }
                    await ws_manager.broadcast_reply(reply_payload)
                finally:
                    db_ws.close()

            # Admin message sent via WebSocket
            elif msg_type == "admin_message":
                if authenticated_role != "admin":
                    await websocket.send_json({"type": "error", "message": "Only admins can send official notices."})
                    continue

                h_id = data.get("hospital_id")
                msg_body = (data.get("message") or "").strip()
                subj = (data.get("subject") or "Notice from Platform Admin").strip()
                prio = data.get("priority", "normal")

                if not h_id or not msg_body:
                    await websocket.send_json({"type": "error", "message": "hospital_id and message required."})
                    continue

                db_ws = SessionLocal()
                try:
                    hosp = db_ws.query(Hospital).filter(Hospital.id == h_id).first()
                    if not hosp:
                        await websocket.send_json({"type": "error", "message": "Hospital not found."})
                        continue

                    admin_msg = HospitalDirectMessage(
                        hospital_id=h_id,
                        sender_role="admin",
                        sender_name="Platform Admin",
                        subject=subj,
                        message=msg_body,
                        priority=prio,
                        is_read=False,
                    )
                    db_ws.add(admin_msg)
                    db_ws.commit()
                    db_ws.refresh(admin_msg)

                    admin_payload = {
                        "id": admin_msg.id,
                        "hospital_id": admin_msg.hospital_id,
                        "hospital_name": hosp.name,
                        "sender_role": admin_msg.sender_role,
                        "sender_name": admin_msg.sender_name,
                        "subject": admin_msg.subject,
                        "message": admin_msg.message,
                        "priority": admin_msg.priority,
                        "is_read": admin_msg.is_read,
                        "created_at": admin_msg.created_at.isoformat() if admin_msg.created_at else datetime.utcnow().isoformat(),
                    }
                    await ws_manager.broadcast_admin_message(admin_payload)
                finally:
                    db_ws.close()

    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception as e:
        logging.warning("WebSocket loop exception: %s", e)
        ws_manager.disconnect(websocket)


# ============================================================
# DIRECT COMMUNICATION: ADMIN <-> HOSPITAL
# ============================================================

class AdminSendMessageRequest(BaseModel):
    subject: Optional[str] = None
    message: str
    priority: str = "normal"  # normal, urgent, compliance
    send_email: bool = True


class HospitalReplyMessageRequest(BaseModel):
    subject: Optional[str] = None
    message: str


@app.get("/admin/hospitals/{hospital_id}/messages")
def admin_get_hospital_messages(
    hospital_id: int,
    limit: Optional[int] = None,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Admin: Retrieve full direct message history with a hospital."""
    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    msg_query = (
        db.query(HospitalDirectMessage)
        .filter(HospitalDirectMessage.hospital_id == hospital_id)
        .order_by(HospitalDirectMessage.created_at.asc())
    )
    if limit is not None and limit > 0:
        messages = msg_query.offset(offset).limit(limit).all()
    else:
        messages = msg_query.all()

    # Mark hospital replies as read by admin
    for m in messages:
        if m.sender_role == "hospital" and not m.is_read:
            m.is_read = True
    db.commit()

    return {
        "success": True,
        "hospital": {
            "id": hospital.id,
            "name": hospital.name,
            "email": hospital.email,
            "phone": hospital.phone,
            "city": hospital.city,
        },
        "messages": [
            {
                "id": m.id,
                "sender_role": m.sender_role,
                "sender_name": m.sender_name,
                "subject": m.subject,
                "message": m.message,
                "priority": m.priority,
                "is_read": m.is_read,
                "sent_via_email": m.sent_via_email,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in messages
        ],
    }


@app.post("/admin/hospitals/{hospital_id}/messages")
def admin_send_hospital_message(
    hospital_id: int,
    data: AdminSendMessageRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Admin: Send a direct message/official notice to a hospital."""
    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    subject = (data.subject or "Notice from Platform Admin").strip()
    msg_text = (data.message or "").strip()
    if not subject:
        subject = "Notice from Platform Admin"
    if not msg_text:
        raise HTTPException(status_code=400, detail="Message content cannot be empty.")

    priority = (data.priority or "normal").lower().strip()
    if priority not in ("normal", "urgent", "compliance"):
        priority = "normal"

    sent_email_ok = False
    if data.send_email and hospital.email:
        email_subj = f"[Q-Arovia Notice - {hospital.name}] {subject}"
        email_body = (
            f"Dear {hospital.name} Administration,\n\n"
            f"You have received an official notice from Q-Arovia Platform Admin for {hospital.name}:\n\n"
            f"----------------------------------------\n"
            f"Hospital: {hospital.name}\n"
            f"Priority: {priority.upper()}\n"
            f"Subject: {subject}\n"
            f"----------------------------------------\n\n"
            f"{msg_text}\n\n"
            f"Please log in to your Q-Arovia Hospital Command Center to view and reply directly:\n"
            f"{HOSPITAL_FRONTEND_URL}/\n\n"
            f"Warm regards,\n"
            f"Q-Arovia Platform Administration Team"
        )
        email_html = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px; border: 1px solid #e2e8f0; border-radius: 12px; background: #ffffff;">
            <div style="background: linear-gradient(135deg, #1976d2, #0d47a1); padding: 18px 20px; border-radius: 8px; color: white; margin-bottom: 20px; text-align: center;">
                <img src="https://carepath-patient-mx5v.vercel.app/qarovia-ai-small.png" alt="Q-Arovia Logo" width="46" height="46" style="display: block; margin: 0 auto 10px; border-radius: 8px; border: 2px solid rgba(255,255,255,0.4);" />
                <h2 style="margin: 0; font-size: 20px;">🏥 Official Platform Notice</h2>
                <p style="margin: 4px 0 0; opacity: 0.95; font-size: 13px;">Direct Communication to <strong>{hospital.name}</strong></p>
            </div>
            <div style="background: #f8fafc; border-left: 4px solid {'#dc2626' if priority == 'urgent' else ('#ea580c' if priority == 'compliance' else '#2563eb')}; padding: 12px 16px; margin-bottom: 20px; border-radius: 4px;">
                <div style="font-size: 11px; font-weight: bold; text-transform: uppercase; color: #64748b;">Hospital: {hospital.name} • Priority: {priority.upper()}</div>
                <div style="font-size: 16px; font-weight: bold; color: #1e293b; margin-top: 4px;">{subject}</div>
            </div>
            <div style="font-size: 14.5px; line-height: 1.6; color: #334155; margin-bottom: 24px; white-space: pre-line;">
                {msg_text}
            </div>
            <div style="text-align: center; margin: 25px 0;">
                <a href="{HOSPITAL_FRONTEND_URL}/" style="background: #1976d2; color: white; padding: 12px 24px; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 14px; display: inline-block;">Open Hospital Dashboard & Reply</a>
            </div>
            <div style="border-top: 1px solid #e2e8f0; padding-top: 14px; font-size: 12px; color: #94a3b8; text-align: center;">
                Q-Arovia Healthcare Technologies • Automated Official Communication System
            </div>
        </div>
        """
        try:
            sent_email_ok = send_qarovia_email(
                to_email=hospital.email,
                subject=email_subj,
                text=email_body,
                html=email_html
            )
        except Exception as err:
            logging.warning("Could not dispatch direct message email to hospital: %s", err)

    msg = HospitalDirectMessage(
        hospital_id=hospital_id,
        sender_role="admin",
        sender_name="Q-Arovia Platform Admin",
        subject=subject,
        message=msg_text,
        priority=priority,
        is_read=False,
        sent_via_email=sent_email_ok,
        created_at=datetime.utcnow(),
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)

    # Real-Time WebSocket broadcast
    try:
        broadcast_now(ws_manager.broadcast_admin_message({
            "id": msg.id,
            "hospital_id": msg.hospital_id,
            "hospital_name": hospital.name,
            "sender_role": msg.sender_role,
            "sender_name": msg.sender_name,
            "subject": msg.subject,
            "message": msg.message,
            "priority": msg.priority,
            "is_read": msg.is_read,
            "created_at": msg.created_at.isoformat() if msg.created_at else datetime.utcnow().isoformat(),
        }))
    except Exception as ws_err:
        logging.warning("Admin WS broadcast skipped: %s", ws_err)



    return {
        "success": True,
        "message": "Message delivered to hospital successfully.",
        "email_dispatched": sent_email_ok,
        "direct_message": {
            "id": msg.id,
            "subject": msg.subject,
            "message": msg.message,
            "priority": msg.priority,
            "sent_via_email": msg.sent_via_email,
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
        },
    }


def purge_expired_patient_inquiries(db: Session, hospital_id: Optional[int] = None):
    """Automatically delete patient direct inquiries and hospital direct replies older than 24 hours."""
    try:
        cutoff = datetime.utcnow() - timedelta(hours=24)
        query = db.query(HospitalDirectMessage).filter(
            or_(
                HospitalDirectMessage.sender_role == "patient",
                HospitalDirectMessage.reply_to_id.isnot(None),
                HospitalDirectMessage.patient_phone.isnot(None),
            ),
            HospitalDirectMessage.created_at < cutoff,
        )
        if hospital_id is not None:
            query = query.filter(HospitalDirectMessage.hospital_id == hospital_id)
        deleted = query.delete(synchronize_session=False)
        if deleted > 0:
            db.commit()
            logging.info("Auto-deleted %d expired patient inquiry message(s) older than 24 hours", deleted)
    except Exception as e:
        db.rollback()
        logging.warning("Error auto-deleting expired patient inquiries: %s", e)


@app.get("/hospitals/{hospital_id}/messages")
def hospital_get_direct_messages(
    hospital_id: int,
    mark_read: bool = False,
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    """Hospital: Retrieve conversation history with Admin and Patients (patient inquiries auto-delete after 24h)."""
    if hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="Access denied")

    scoped_bid = resolve_hospital_branch_scope(db, current_user, branch_id)

    # Automatically purge patient inquiries older than 24 hours
    purge_expired_patient_inquiries(db, hospital_id=hospital_id)

    cutoff_24h = datetime.utcnow() - timedelta(hours=24)
    q = (
        db.query(HospitalDirectMessage)
        .filter(
            HospitalDirectMessage.hospital_id == hospital_id,
            or_(
                HospitalDirectMessage.sender_role != "patient",
                HospitalDirectMessage.created_at >= cutoff_24h,
            ),
        )
    )
    if scoped_bid is not None:
        q = q.filter(
            or_(
                HospitalDirectMessage.branch_id == scoped_bid,
                and_(
                    HospitalDirectMessage.sender_role == "admin",
                    HospitalDirectMessage.branch_id.is_(None),
                ),
            )
        )
    messages = q.order_by(HospitalDirectMessage.created_at.asc()).all()

    br_ids = {m.branch_id for m in messages if getattr(m, "branch_id", None) is not None}
    br_map = {
        b.id: b.branch_name
        for b in db.query(HospitalBranch).filter(HospitalBranch.id.in_(br_ids)).all()
    } if br_ids else {}

    # Mark incoming admin and patient messages as read when requested
    if mark_read:
        for m in messages:
            if m.sender_role in ["admin", "patient"] and not m.is_read:
                m.is_read = True
        db.commit()

    result_messages = []
    for m in messages:
        sender_phone = getattr(m, "patient_phone", None)
        if not sender_phone and m.sender_name:
            phone_match = re.search(r'\(([^)]+)\)', m.sender_name)
            if phone_match:
                sender_phone = phone_match.group(1).strip()

        result_messages.append({
            "id": m.id,
            "branch_id": getattr(m, "branch_id", None),
            "branch_name": br_map.get(getattr(m, "branch_id", None)),
            "sender_role": m.sender_role,
            "sender_name": m.sender_name,
            "sender_phone": sender_phone,
            "patient_phone": getattr(m, "patient_phone", None) or sender_phone,
            "patient_id": getattr(m, "patient_id", None),
            "reply_to_id": getattr(m, "reply_to_id", None),
            "subject": m.subject,
            "message": m.message,
            "priority": m.priority,
            "is_read": m.is_read,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        })

    return {
        "success": True,
        "messages": result_messages,
    }


@app.get("/hospitals/{hospital_id}/messages/unread-count")
def hospital_get_unread_message_count(
    hospital_id: int,
    branch_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    """Hospital: Get count of unread messages from Admin and Patients (patient inquiries auto-delete after 24h)."""
    if hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="Access denied")

    scoped_bid = resolve_hospital_branch_scope(db, current_user, branch_id)

    # Automatically purge patient inquiries older than 24 hours
    purge_expired_patient_inquiries(db, hospital_id=hospital_id)

    cutoff_24h = datetime.utcnow() - timedelta(hours=24)
    unread_q = (
        db.query(HospitalDirectMessage)
        .filter(
            HospitalDirectMessage.hospital_id == hospital_id,
            HospitalDirectMessage.sender_role.in_(["admin", "patient"]),
            HospitalDirectMessage.is_read == False,
            or_(
                HospitalDirectMessage.sender_role != "patient",
                HospitalDirectMessage.created_at >= cutoff_24h,
            ),
        )
    )
    if scoped_bid is not None:
        unread_q = unread_q.filter(
            or_(
                HospitalDirectMessage.branch_id == scoped_bid,
                and_(
                    HospitalDirectMessage.sender_role == "admin",
                    HospitalDirectMessage.branch_id.is_(None),
                ),
            )
        )
    unread_count = unread_q.count()

    return {"success": True, "unread_count": unread_count}


@app.post("/hospitals/{hospital_id}/messages/reply")
def hospital_reply_to_admin(
    hospital_id: int,
    data: HospitalReplyMessageRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_hospital_owner),
):
    """Hospital: Send reply back to Admin."""
    if hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="Access denied")

    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    reply_text = (data.message or "").strip()
    if not reply_text:
        raise HTTPException(status_code=400, detail="Reply message cannot be empty")

    subject = (data.subject or f"Reply from {hospital.name}").strip()

    msg = HospitalDirectMessage(
        hospital_id=hospital_id,
        sender_role="hospital",
        sender_name=hospital.name,
        subject=subject,
        message=reply_text,
        priority="normal",
        is_read=False,
        sent_via_email=False,
        created_at=datetime.utcnow(),
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)

    return {
        "success": True,
        "message": "Reply sent to Admin successfully.",
        "reply": {
            "id": msg.id,
            "subject": msg.subject,
            "message": msg.message,
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
        },
    }


# ============================================================
# PATIENT DIRECT INQUIRY TO HOSPITAL
# ============================================================

class PatientInquiryRequest(BaseModel):
    patient_name: str
    patient_phone: Optional[str] = None
    patient_id: Optional[int] = None
    patient_email: Optional[str] = None
    branch_id: Optional[int] = None
    subject: Optional[str] = "Patient Inquiry"
    message: str


class HospitalPatientReplyRequest(BaseModel):
    inquiry_id: int
    reply_message: str
    patient_phone: Optional[str] = None
    patient_name: Optional[str] = None


class PatientMarkReadRequest(BaseModel):
    phone: Optional[str] = None
    message_ids: Optional[List[int]] = None


@app.post("/hospitals/{hospital_id}/patient-inquiry")
def submit_patient_inquiry(
    hospital_id: int,
    data: PatientInquiryRequest,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """Patient: Directly send inquiry to a hospital helpdesk (auto-deleted after 24 hours)."""
    # Clean up expired inquiries first
    purge_expired_patient_inquiries(db, hospital_id=hospital_id)

    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    message_text = (data.message or "").strip()
    if not message_text:
        raise HTTPException(status_code=400, detail="Inquiry message cannot be empty")

    verified_patient_id = None
    if current_user and current_user.get("role") == "patient":
        verified_patient_id = current_user.get("user_id")

    patient_name = (data.patient_name or "Q-Arovia Patient").strip()
    clean_phone = (data.patient_phone or "").strip()
    if verified_patient_id and not clean_phone:
        pat = db.query(Patient).filter(Patient.id == verified_patient_id).first()
        if pat and pat.phone:
            clean_phone = pat.phone.strip()
        if pat and pat.full_name and not data.patient_name:
            patient_name = pat.full_name.strip()

    sender_info = patient_name
    if clean_phone:
        sender_info += f" ({clean_phone})"

    subj = (data.subject or f"Patient Inquiry from {patient_name}").strip()

    inq_branch_id = getattr(data, "branch_id", None)
    if inq_branch_id is not None:
        br_chk = db.query(HospitalBranch.id).filter(
            HospitalBranch.id == int(inq_branch_id),
            HospitalBranch.hospital_id == hospital_id,
            HospitalBranch.is_active == True,
        ).first()
        inq_branch_id = br_chk[0] if br_chk else None
    if inq_branch_id is None:
        _, pbr = ensure_hospital_org_and_primary_branch(db, hospital)
        inq_branch_id = pbr.id if pbr else None

    msg = HospitalDirectMessage(
        hospital_id=hospital_id,
        organization_id=getattr(hospital, "organization_id", None),
        branch_id=inq_branch_id,
        sender_role="patient",
        sender_name=sender_info,
        patient_phone=clean_phone if clean_phone else None,
        patient_id=verified_patient_id,
        subject=subj,
        message=message_text,
        priority="normal",
        is_read=False,
        sent_via_email=False,
        created_at=datetime.utcnow(),
    )

    # Optional email dispatch to hospital
    if hospital.email:
        email_body = f"""New Patient Inquiry on Q-Arovia:

From: {sender_info}
Email: {data.patient_email or 'Not provided'}
Subject: {subj}

Message:
{message_text}

---
You can view and reply to this inquiry directly on your Q-Arovia Hospital Dashboard.
"""
        try:
            send_qarovia_email(
                to_email=hospital.email,
                subject=f"Q-Arovia Patient Inquiry: {subj}",
                body=email_body,
            )
            msg.sent_via_email = True
        except Exception as e:
            logging.warning("Patient inquiry email delivery skipped: %s", e)

    db.add(msg)
    db.commit()
    db.refresh(msg)

    # Real-Time WebSocket broadcast
    try:
        broadcast_now(ws_manager.broadcast_inquiry({
            "id": msg.id,
            "hospital_id": msg.hospital_id,
            "organization_id": msg.organization_id,
            "branch_id": msg.branch_id,
            "hospital_name": hospital.name,
            "hospital_city": hospital.city,
            "sender_role": msg.sender_role,
            "sender_name": msg.sender_name,
            "patient_phone": msg.patient_phone,
            "patient_id": msg.patient_id,
            "subject": msg.subject,
            "message": msg.message,
            "priority": msg.priority,
            "is_read": msg.is_read,
            "created_at": msg.created_at.isoformat() if msg.created_at else datetime.utcnow().isoformat(),
        }))
    except Exception as ws_err:
        logging.warning("Inquiry WS broadcast skipped: %s", ws_err)

    return {
        "success": True,
        "message": "Inquiry submitted to hospital helpdesk successfully.",
        "inquiry": {
            "id": msg.id,
            "subject": msg.subject,
            "message": msg.message,
            "created_at": msg.created_at.isoformat() if msg.created_at else None,
        },
    }


@app.post("/hospitals/{hospital_id}/patient-inquiry/reply")
def hospital_reply_to_patient_inquiry(
    hospital_id: int,
    data: HospitalPatientReplyRequest,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("hospital")),
):
    """Hospital: Send direct in-app reply to a patient inquiry."""
    if hospital_id != current_user["user_id"]:
        raise HTTPException(status_code=403, detail="Access denied")

    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")

    reply_text = (data.reply_message or "").strip()
    if not reply_text:
        raise HTTPException(status_code=400, detail="Reply message cannot be empty")

    inquiry = (
        db.query(HospitalDirectMessage)
        .filter(
            HospitalDirectMessage.id == data.inquiry_id,
            HospitalDirectMessage.hospital_id == hospital_id,
        )
        .first()
    )
    if not inquiry:
        raise HTTPException(status_code=404, detail="Inquiry not found")
    check_branch_entity_access(db, current_user, getattr(inquiry, "branch_id", None), org_wide_owner_only=False)

    # Extract target patient phone
    target_phone = (data.patient_phone or inquiry.patient_phone or "").strip()
    if not target_phone and inquiry.sender_name:
        pm = re.search(r'\(([^)]+)\)', inquiry.sender_name)
        if pm:
            target_phone = pm.group(1).strip()

    reply_msg = HospitalDirectMessage(
        hospital_id=hospital_id,
        organization_id=getattr(inquiry, "organization_id", None),
        branch_id=getattr(inquiry, "branch_id", None),
        sender_role="hospital",
        sender_name=hospital.name,
        patient_phone=target_phone if target_phone else None,
        patient_id=inquiry.patient_id,
        reply_to_id=inquiry.id,
        subject=f"Reply: {inquiry.subject}",
        message=reply_text,
        priority="normal",
        is_read=False,  # Unread for the patient
        sent_via_email=False,
        created_at=datetime.utcnow(),
    )
    # Mark the original inquiry as resolved/read by hospital
    inquiry.is_read = True

    db.add(reply_msg)
    db.commit()
    db.refresh(reply_msg)

    # Real-Time WebSocket broadcast
    try:
        broadcast_now(ws_manager.broadcast_reply({
            "id": reply_msg.id,
            "hospital_id": reply_msg.hospital_id,
            "organization_id": reply_msg.organization_id,
            "branch_id": reply_msg.branch_id,
            "hospital_name": hospital.name,
            "hospital_city": hospital.city,
            "sender_role": reply_msg.sender_role,
            "sender_name": reply_msg.sender_name,
            "patient_phone": reply_msg.patient_phone,
            "patient_id": reply_msg.patient_id,
            "reply_to_id": reply_msg.reply_to_id,
            "subject": reply_msg.subject,
            "message": reply_msg.message,
            "is_read": reply_msg.is_read,
            "created_at": reply_msg.created_at.isoformat() if reply_msg.created_at else datetime.utcnow().isoformat(),
        }))
    except Exception as ws_err:
        logging.warning("Reply WS broadcast skipped: %s", ws_err)

    return {
        "success": True,
        "message": "Reply sent to patient successfully.",
        "reply": {
            "id": reply_msg.id,
            "reply_to_id": reply_msg.reply_to_id,
            "hospital_name": hospital.name,
            "message": reply_msg.message,
            "created_at": reply_msg.created_at.isoformat() if reply_msg.created_at else None,
        },
    }


@app.get("/patients/messages")
def get_patient_messages(
    phone: Optional[str] = None,
    patient_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """Patient: Fetch inquiries and hospital direct replies from the last 24 hours with verified authorization."""
    purge_expired_patient_inquiries(db)

    if not current_user:
        return {"success": True, "messages": [], "unread_count": 0}

    role = current_user.get("role")
    auth_user_id = current_user.get("user_id")

    cutoff_24h = datetime.utcnow() - timedelta(hours=24)
    query = (
        db.query(
            HospitalDirectMessage,
            Hospital.name.label("hospital_name"),
            Hospital.city.label("hospital_city"),
        )
        .outerjoin(Hospital, Hospital.id == HospitalDirectMessage.hospital_id)
        .filter(HospitalDirectMessage.created_at >= cutoff_24h)
    )

    if role == "patient":
        patient = db.query(Patient).filter(Patient.id == auth_user_id).first()
        conds = [HospitalDirectMessage.patient_id == auth_user_id]
        if patient and patient.phone:
            clean_phone = patient.phone.strip().replace(" ", "").replace("-", "")
            conds.append(HospitalDirectMessage.patient_phone == patient.phone)
            conds.append(HospitalDirectMessage.patient_phone == clean_phone)
        query = query.filter(or_(*conds))
    elif role == "hospital":
        scoped_bid = resolve_hospital_branch_scope(db, current_user, None)
        query = query.filter(HospitalDirectMessage.hospital_id == auth_user_id)
        if scoped_bid is not None:
            query = query.filter(HospitalDirectMessage.branch_id == scoped_bid)
    elif role == "admin":
        if patient_id:
            query = query.filter(HospitalDirectMessage.patient_id == patient_id)
    else:
        return {"success": True, "messages": [], "unread_count": 0}

    raw_msgs = query.order_by(HospitalDirectMessage.created_at.asc()).all()

    messages_list = []
    unread_count = 0
    for hdm, h_name, h_city in raw_msgs:
        is_from_hospital = (hdm.sender_role or "").lower() == "hospital"
        if is_from_hospital and not hdm.is_read:
            unread_count += 1
        messages_list.append({
            "id": hdm.id,
            "hospital_id": hdm.hospital_id,
            "hospital_name": h_name or "Hospital Helpdesk",
            "hospital_city": h_city or "",
            "sender_role": hdm.sender_role,
            "sender_name": hdm.sender_name,
            "patient_phone": hdm.patient_phone,
            "subject": hdm.subject,
            "message": hdm.message,
            "reply_to_id": hdm.reply_to_id,
            "is_read": hdm.is_read,
            "created_at": hdm.created_at.isoformat() if hdm.created_at else None,
        })

    return {
        "success": True,
        "unread_count": unread_count,
        "messages": messages_list,
    }


@app.post("/patients/messages/mark-read")
def patient_mark_messages_read(
    data: PatientMarkReadRequest,
    db: Session = Depends(get_db),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """Patient: Mark hospital reply messages as read with ownership validation."""
    if not data.message_ids and not data.phone:
        return {"success": True, "message": "No messages specified"}

    # If caller is an authenticated patient, bind to their verified record
    verified_patient_id = None
    verified_phone = None
    if current_user and current_user.get("role") == "patient":
        verified_patient_id = current_user.get("user_id")
        pat = db.query(Patient).filter(Patient.id == verified_patient_id).first()
        if pat and pat.phone:
            verified_phone = pat.phone.strip()

    if data.message_ids:
        # Marking arbitrary message IDs requires authentication and ownership validation
        if not current_user or current_user.get("role") != "patient":
            raise HTTPException(status_code=401, detail="Authentication required to mark specific messages as read.")

        query = db.query(HospitalDirectMessage).filter(
            HospitalDirectMessage.id.in_(data.message_ids),
            HospitalDirectMessage.sender_role == "hospital",
        )
        conds = [HospitalDirectMessage.patient_id == verified_patient_id]
        if verified_phone:
            clean_vp = verified_phone.replace(" ", "").replace("-", "")
            conds.append(HospitalDirectMessage.patient_phone == verified_phone)
            conds.append(HospitalDirectMessage.patient_phone == clean_vp)
        query = query.filter(or_(*conds))
        query.update({HospitalDirectMessage.is_read: True}, synchronize_session=False)
        db.commit()
    elif data.phone:
        if not current_user or current_user.get("role") != "patient":
            raise HTTPException(status_code=401, detail="Authentication required to mark messages as read.")
        clean_phone = data.phone.strip()
        # If authenticated, ensure patient cannot mark another phone's messages
        if verified_phone and clean_phone != verified_phone:
            digits_vp = "".join(filter(str.isdigit, verified_phone))
            digits_cp = "".join(filter(str.isdigit, clean_phone))
            if digits_vp[-10:] != digits_cp[-10:]:
                raise HTTPException(status_code=403, detail="Cannot mark messages for another phone number.")

        digits = "".join(filter(str.isdigit, clean_phone))
        last10 = digits[-10:] if len(digits) >= 10 else digits
        query = db.query(HospitalDirectMessage).filter(
            HospitalDirectMessage.sender_role == "hospital",
            HospitalDirectMessage.is_read == False,
        )
        if last10:
            query = query.filter(
                or_(
                    HospitalDirectMessage.patient_phone == clean_phone,
                    HospitalDirectMessage.patient_phone.like(f"%{last10}%"),
                )
            )
        if verified_patient_id:
            query = query.filter(or_(
                HospitalDirectMessage.patient_id == verified_patient_id,
                HospitalDirectMessage.patient_id.is_(None)
            ))
        query.update({HospitalDirectMessage.is_read: True}, synchronize_session=False)
        db.commit()

    return {"success": True, "message": "Messages marked as read"}


# ============================================================
# ADMIN - HOSPITAL FINANCIAL LEDGER
# ============================================================

@app.get("/admin/ledger")
def get_admin_hospital_ledger(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospitals = db.query(Hospital).order_by(Hospital.name.asc()).all()
    ledger = []

    for hosp in hospitals:
        # Never calculate commission on cancelled, failed, refunded, or unpaid bookings
        paid_tokens = db.query(Token).filter(
            Token.hospital_id == hosp.id,
            Token.payment_status == "paid",
            Token.status != "cancelled",
        ).all()

        total_opd = Decimal("0.00")
        platform_comm = Decimal("0.00")
        total_collected = Decimal("0.00")
        net_payable = Decimal("0.00")

        for t in paid_tokens:
            opd_fee = Decimal(str(t.token_fee or 0)).quantize(Decimal("0.01"))
            plat_fee = Decimal(str(t.platform_fee or 0)).quantize(Decimal("0.01"))
            tot_amt = Decimal(str(t.total_amount or (opd_fee + plat_fee))).quantize(Decimal("0.01"))

            # Historical transaction protection (Rule 5):
            # Save the commission percentage and final rounded commission amount against each transaction.
            # Updating the admin commission percentage must affect only new eligible bookings.
            # Never recalculate historical commissions using the latest percentage.
            if getattr(t, "commission_amount", None) is not None and getattr(t, "hospital_amount", None) is not None:
                t_comm = Decimal(str(t.commission_amount)).quantize(Decimal("0.01"))
                t_hosp = Decimal(str(t.hospital_amount)).quantize(Decimal("0.01"))
            else:
                comm_pct = Decimal(str(getattr(t, "commission_percentage", None) or 0))
                calc_split = calculate_commission(
                    eligible_booking_amount=opd_fee,
                    commission_percentage=comm_pct,
                    is_eligible=True,
                )
                t_comm = calc_split["commission_amount"]
                t_hosp = calc_split["hospital_amount"]

            total_opd += opd_fee
            platform_comm += t_comm
            total_collected += tot_amt
            net_payable += t_hosp

        settlements = db.query(HospitalSettlement).filter(
            HospitalSettlement.hospital_id == hosp.id
        ).all()
        already_settled = sum(Decimal(str(s.amount or 0)).quantize(Decimal("0.01")) for s in settlements)
        pending_balance = max(Decimal("0.00"), net_payable - already_settled)

        ledger.append({
            "hospital_id": hosp.id,
            "hospital_name": hosp.name,
            "city": hosp.city,
            "approval_status": hosp.approval_status,
            "payment_account_status": hosp.payment_account_status,
            "payment_account_name": hosp.payment_account_name,
            "payment_account_number": hosp.payment_account_number,
            "payment_ifsc": hosp.payment_ifsc,
            "payment_upi": hosp.payment_upi,
            "paid_tokens_count": len(paid_tokens),
            "total_opd_collected": float(total_opd),
            "platform_commission": float(platform_comm),
            "total_collected": float(total_collected),
            "net_payable_to_hospital": float(net_payable),
            "already_settled": float(already_settled),
            "pending_balance": float(pending_balance),
            "settlements_count": len(settlements),
        })

    total_pending = sum(Decimal(str(item["pending_balance"])) for item in ledger)
    total_settled = sum(Decimal(str(item["already_settled"])) for item in ledger)
    total_commission = sum(Decimal(str(item["platform_commission"])) for item in ledger)

    return {
        "success": True,
        "ledger": ledger,
        "total_hospitals": len(ledger),
        "total_platform_commission": float(total_commission),
        "total_pending_payouts": float(total_pending),
        "total_settled_payouts": float(total_settled),
    }


# ============================================================
# ADMIN - HOSPITAL SETTLEMENTS & PAYOUTS
# ============================================================

class HospitalSettlementCreate(BaseModel):
    amount: float
    utr_reference: str
    bank_name: Optional[str] = None
    account_number: Optional[str] = None
    settlement_date: Optional[date] = None
    notes: Optional[str] = None


@app.post("/admin/hospitals/{hospital_id}/settle")
def create_hospital_settlement(
    hospital_id: int,
    data: HospitalSettlementCreate,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    hospital = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not hospital:
        raise HTTPException(status_code=404, detail="Hospital not found")
    if data.amount <= 0:
        raise HTTPException(status_code=400, detail="Settlement amount must be greater than zero.")
    if not data.utr_reference or not data.utr_reference.strip():
        raise HTTPException(status_code=400, detail="UTR / Bank Reference Number is required.")

    settlement = HospitalSettlement(
        hospital_id=hospital_id,
        amount=round(float(data.amount), 2),
        utr_reference=data.utr_reference.strip(),
        bank_name=(data.bank_name or hospital.payment_account_name or "Hospital Bank Account").strip(),
        account_number=(data.account_number or hospital.payment_account_number or "—").strip(),
        settlement_date=data.settlement_date or date.today(),
        notes=data.notes.strip() if data.notes else None,
        created_by=current_user.get("email", "admin"),
    )
    db.add(settlement)
    db.commit()
    db.refresh(settlement)

    log_admin_action(
        db,
        current_user.get("email", "admin"),
        "SETTLE_PAYOUT",
        target_type="HOSPITAL",
        target_id=str(hospital_id),
        details=f"Settled ₹{settlement.amount} with UTR {settlement.utr_reference} to {hospital.name}"
    )

    return {
        "success": True,
        "message": f"Settlement of ₹{settlement.amount} recorded successfully for {hospital.name}.",
        "settlement": {
            "id": settlement.id,
            "hospital_id": settlement.hospital_id,
            "amount": settlement.amount,
            "utr_reference": settlement.utr_reference,
            "settlement_date": str(settlement.settlement_date),
            "bank_name": settlement.bank_name,
            "notes": settlement.notes,
            "created_at": settlement.created_at.isoformat() if settlement.created_at else None,
        }
    }


@app.get("/admin/settlements")
def list_all_settlements(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    settlements = db.query(HospitalSettlement).order_by(HospitalSettlement.settlement_date.desc(), HospitalSettlement.created_at.desc()).all()
    results = []
    for s in settlements:
        hosp = db.query(Hospital).filter(Hospital.id == s.hospital_id).first()
        results.append({
            "id": s.id,
            "hospital_id": s.hospital_id,
            "hospital_name": hosp.name if hosp else "Unknown Hospital",
            "amount": s.amount,
            "utr_reference": s.utr_reference,
            "bank_name": s.bank_name,
            "account_number": s.account_number,
            "settlement_date": str(s.settlement_date),
            "notes": s.notes,
            "created_by": s.created_by,
            "created_at": s.created_at.isoformat() if s.created_at else None,
        })
    return {"success": True, "settlements": results}


@app.get("/admin/hospitals/{hospital_id}/settlements")
def list_hospital_settlements(
    hospital_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    settlements = db.query(HospitalSettlement).filter(
        HospitalSettlement.hospital_id == hospital_id
    ).order_by(HospitalSettlement.settlement_date.desc()).all()
    return [{
        "id": s.id,
        "amount": s.amount,
        "utr_reference": s.utr_reference,
        "bank_name": s.bank_name,
        "account_number": s.account_number,
        "settlement_date": str(s.settlement_date),
        "notes": s.notes,
        "created_by": s.created_by,
        "created_at": s.created_at.isoformat() if s.created_at else None,
    } for s in settlements]


# ============================================================
# ADMIN - FAILED REFUNDS & RETRY
# ============================================================

@app.get("/admin/failed-refunds")
def list_failed_refunds(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    tokens = db.query(Token).filter(
        or_(
            Token.payment_status.in_(["refund_failed", "failed", "refund_pending"]),
            and_(Token.status == "cancelled", Token.payment_status == "paid")
        )
    ).order_by(Token.created_at.desc()).all()

    return [{
        "id": t.id,
        "token_number": t.token_number,
        "patient_name": t.patient_name,
        "hospital": t.hospital,
        "hospital_id": t.hospital_id,
        "total_amount": t.total_amount,
        "payment_status": t.payment_status,
        "status": t.status,
        "cashfree_order_id": t.cashfree_order_id,
        "cashfree_payment_id": t.cashfree_payment_id,
        "notes": t.notes,
        "appointment_date": str(t.appointment_date) if t.appointment_date else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    } for t in tokens]


@app.post("/admin/refunds/{token_id}/retry")
def retry_refund_endpoint(
    token_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    token = db.query(Token).filter(Token.id == token_id).first()
    if not token:
        raise HTTPException(status_code=404, detail="Token not found")

    token.status = "cancelled"
    refund_res = execute_cashfree_refund(db, token, "Admin manual retry refund")
    db.refresh(token)

    if not refund_res or not refund_res.get("success"):
        log_admin_action(
            db,
            current_user.get("email") or "admin",
            "RETRY_REFUND_FAILED",
            target_type="TOKEN",
            target_id=str(token_id),
            details=f"Refund retry failed for Token #{token.token_number} ({refund_res.get('status') if refund_res else 'error'}): {str((refund_res or {}).get('error') or '')[:180]}",
        )
        raise HTTPException(
            status_code=502,
            detail=f"Cashfree refund gateway failed ({(refund_res or {}).get('status', 'refund_failed')}). Payment status remains '{token.payment_status}'.",
        )

    log_admin_action(
        db,
        current_user.get("email") or "admin",
        "RETRY_REFUND",
        target_type="TOKEN",
        target_id=str(token_id),
        details=f"Refund resolved for Token #{token.token_number} (Patient: {token.patient_name}, Amount: ₹{token.total_amount}, Status: {token.payment_status})"
    )

    return {
        "success": True,
        "status": token.payment_status,
        "message": f"Refund for Token #{token.token_number} processed with status '{token.payment_status.upper()}'.",
        "token": token_to_dict(token)
    }


# ============================================================
# ADMIN - PLATFORM ANALYTICS (PEAK HOURS, DEPARTMENTS, QUEUE)
# ============================================================

_ANALYTICS_CACHE_TTL = 60.0  # 60-second cross-worker cache


@app.get("/admin/analytics")
def get_admin_analytics(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    # 60-second cross-worker PostgreSQL cache to avoid repeated full-table scans
    cached = dist_cache_get("admin_analytics:summary")
    if cached is not None:
        return cached

    today = date.today()
    fourteen_days_ago = today - timedelta(days=13)

    # 1. Hourly Distribution via SQL GROUP BY (IST offset +330 minutes)
    # PostgreSQL: extract(hour from (created_at + interval '5 hours 30 minutes'))
    hourly_counts = {h: 0 for h in range(24)}
    try:
        hourly_rows = db.execute(
            text(
                "SELECT EXTRACT(HOUR FROM (created_at + INTERVAL '5 hours 30 minutes'))::int AS ist_hour,"
                " COUNT(*) AS cnt FROM tokens WHERE created_at IS NOT NULL GROUP BY ist_hour"
            )
        ).fetchall()
        for row in hourly_rows:
            h = int(row[0])
            if 0 <= h <= 23:
                hourly_counts[h] = int(row[1])
    except Exception:
        # Fallback: limited row scan (only recent 10k rows for speed)
        recent_tokens = db.query(Token.created_at).filter(Token.created_at.isnot(None)).limit(10000).all()
        for (created_at,) in recent_tokens:
            ist_hour = (created_at + timedelta(hours=5, minutes=30)).hour
            hourly_counts[ist_hour] += 1

    max_hourly = max(hourly_counts.values()) if any(hourly_counts.values()) else 1
    hourly_distribution = []
    for h in range(24):
        dt_sample = datetime(2026, 1, 1, h, 0)
        label = dt_sample.strftime("%I:%M %p").lstrip("0")
        hourly_distribution.append({
            "hour": h,
            "label": label,
            "count": hourly_counts[h],
            "is_peak": hourly_counts[h] >= (max_hourly * 0.7 if max_hourly > 0 else 1),
        })

    # 2. Daily Trends (last 14 days) via SQL GROUP BY
    daily_rows = db.query(
        Token.appointment_date,
        func.count(Token.id).label("total"),
        func.sum(
            case((Token.payment_status == "paid", func.cast(Token.total_amount, Integer)), else_=0)
        ).label("revenue"),
        func.sum(
            case((Token.payment_status == "paid", func.cast(Token.platform_fee, Integer)), else_=0)
        ).label("platform_revenue"),
    ).filter(
        Token.appointment_date >= fourteen_days_ago,
        Token.appointment_date <= today,
    ).group_by(Token.appointment_date).all()

    daily_map = {row.appointment_date: row for row in daily_rows}
    daily_trends = []
    for day_offset in range(13, -1, -1):
        target_date = today - timedelta(days=day_offset)
        row = daily_map.get(target_date)
        daily_trends.append({
            "date": target_date.strftime("%b %d"),
            "full_date": str(target_date),
            "tokens": int(row.total) if row else 0,
            "revenue": int(row.revenue or 0) if row else 0,
            "platform_revenue": int(row.platform_revenue or 0) if row else 0,
        })

    # 3. Department Breakdown via SQL GROUP BY
    dept_rows = db.query(
        Token.department,
        func.count(Token.id).label("cnt"),
    ).group_by(Token.department).order_by(func.count(Token.id).desc()).limit(8).all()

    total_tokens_count = db.query(func.count(Token.id)).scalar() or 1
    department_breakdown = []
    for row in dept_rows:
        dept = (row.department or "General").strip().title()
        cnt = int(row.cnt)
        department_breakdown.append({
            "department": dept,
            "count": cnt,
            "percentage": round((cnt / total_tokens_count) * 100, 1),
        })

    # 4. Queue Health via SQL COUNT GROUP BY status
    status_rows = db.query(
        Token.status,
        func.count(Token.id).label("cnt"),
    ).group_by(Token.status).all()
    status_map = {row.status: int(row.cnt) for row in status_rows}
    waiting_count = status_map.get("waiting", 0)
    serving_count = status_map.get("serving", 0)
    completed_count = status_map.get("completed", 0)
    cancelled_count = status_map.get("cancelled", 0)

    # 5. Doctors and Hospitals via SQL COUNT (no full table loads)
    total_doctors = db.query(func.count(Doctor.id)).scalar() or 0
    on_duty_doctors = db.query(func.count(Doctor.id)).filter(Doctor.is_available == True).scalar() or 0
    off_duty_doctors = total_doctors - on_duty_doctors
    total_hospitals = db.query(func.count(Hospital.id)).scalar() or 0

    # License expiry check — only load license_expiry_date column
    license_rows = db.query(Hospital.license_expiry_date).filter(
        Hospital.license_expiry_date.isnot(None)
    ).all()
    expiring_licenses = 0
    expired_licenses = 0
    for (exp_date,) in license_rows:
        diff = (exp_date - today).days
        if diff < 0:
            expired_licenses += 1
        elif diff <= 30:
            expiring_licenses += 1

    result = {
        "success": True,
        "hourly_distribution": hourly_distribution,
        "daily_trends": daily_trends,
        "department_breakdown": department_breakdown,
        "queue_health": {
            "total_tokens": total_tokens_count,
            "waiting": waiting_count,
            "serving": serving_count,
            "completed": completed_count,
            "cancelled": cancelled_count,
            "estimated_avg_wait_minutes": 15,
            "on_duty_doctors": on_duty_doctors,
            "off_duty_doctors": off_duty_doctors,
            "total_doctors": total_doctors,
            "total_hospitals": total_hospitals,
            "expiring_licenses_30d": expiring_licenses,
            "expired_licenses": expired_licenses,
        }
    }

    dist_cache_set("admin_analytics:summary", result, ttl_seconds=_ANALYTICS_CACHE_TTL)
    return result


# ============================================================
# ADMIN - AUDIT LOGS
# ============================================================

@app.get("/admin/audit-logs")
def get_admin_audit_logs(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    logs = db.query(AdminAuditLog).order_by(AdminAuditLog.created_at.desc()).limit(100).all()
    return [{
        "id": l.id,
        "admin_email": l.admin_email,
        "action": l.action,
        "target_type": l.target_type,
        "target_id": l.target_id,
        "details": l.details,
        "ip_address": l.ip_address,
        "created_at": l.created_at.isoformat() if l.created_at else None,
    } for l in logs]


# ============================================================
# HOSPITAL ADVERTISEMENTS - DELETE ENDPOINTS
# ============================================================

@app.delete("/hospitals/{hospital_id}/ads/{ad_id}")
def delete_hospital_ad(
    hospital_id: int,
    ad_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    role = current_user.get("role")
    user_id = current_user.get("user_id")
    if role == "hospital":
        if current_user.get("staff_id") is not None:
            raise HTTPException(status_code=403, detail="Hospital Owner permission required to delete advertisements.")
        if user_id != hospital_id:
            raise HTTPException(status_code=403, detail="You cannot delete another hospital's ad.")
    elif role != "admin":
        raise HTTPException(status_code=403, detail="Unauthorized")
    ad = db.query(HospitalAdvertisement).filter(
        HospitalAdvertisement.id == ad_id,
        HospitalAdvertisement.hospital_id == hospital_id
    ).first()
    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement campaign not found.")
    db.delete(ad)
    db.commit()
    return {"success": True, "message": "Advertisement deleted successfully."}


@app.delete("/admin/ads/{ad_id}")
def admin_delete_ad(
    ad_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    ad = db.query(HospitalAdvertisement).filter(HospitalAdvertisement.id == ad_id).first()
    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement not found.")
    db.delete(ad)
    db.commit()
    log_admin_action(
        db,
        current_user.get("email", "admin"),
        "DELETE_AD",
        target_type="AD",
        target_id=str(ad_id),
        details=f"Deleted ad '{ad.title}' for hospital ID {ad.hospital_id}"
    )
    return {"success": True, "message": "Advertisement deleted by admin."}


@app.get("/admin/ads")
def get_admin_ads(
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Admin endpoint: lists all advertisements across all hospitals for review and approval."""
    rows = (
        db.query(HospitalAdvertisement, Hospital)
        .outerjoin(Hospital, Hospital.id == HospitalAdvertisement.hospital_id)
        .order_by(HospitalAdvertisement.created_at.desc())
        .all()
    )
    now = datetime.utcnow()
    results = []
    for ad, hospital in rows:
        results.append({
            "id": ad.id,
            "hospital_id": ad.hospital_id,
            "hospital_name": hospital.name if hospital else f"Hospital #{ad.hospital_id}",
            "hospital_city": getattr(hospital, "city", "") or "",
            "title": ad.title,
            "description": ad.description or "",
            "ad_type": getattr(ad, "ad_type", "banner") or "banner",
            "image_url": ad.image_url or "",
            "video_url": ad.video_url or "",
            "target_phone": ad.target_phone or (hospital.phone if hospital else ""),
            "target_link": ad.target_link or "",
            "payment_status": ad.payment_status,
            "is_active": ad.is_active,
            "approval_status": getattr(ad, "approval_status", "APPROVED") or "APPROVED",
            "fee_charged": float(ad.fee_charged or ad.amount_paid or 0),
            "created_at": ad.created_at.isoformat() if ad.created_at else None,
            "activated_at": ad.activated_at.isoformat() if ad.activated_at else None,
            "expires_at": ad.expires_at.isoformat() if ad.expires_at else None,
            "is_expired": bool(ad.expires_at and ad.expires_at <= now),
        })
    return results


@app.post("/admin/ads/{ad_id}/approve")
def approve_admin_ad(
    ad_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Admin endpoint: approves and activates an advertisement campaign for 30 days."""
    ad = db.query(HospitalAdvertisement).filter(HospitalAdvertisement.id == ad_id).first()
    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement not found.")
    now = datetime.utcnow()
    ad.is_active = True
    ad.payment_status = "paid"
    ad.approval_status = "APPROVED"
    ad.activated_at = now
    ad.expires_at = now + timedelta(days=30)
    db.commit()
    db.refresh(ad)
    log_admin_action(
        db,
        current_user.get("email", "admin"),
        "APPROVE_AD",
        target_type="AD",
        target_id=str(ad_id),
        details=f"Admin approved ad '{ad.title}' for hospital ID {ad.hospital_id} for 30 days"
    )
    return {
        "success": True,
        "message": f"Advertisement '{ad.title}' approved and activated successfully for 30 days.",
        "expires_at": ad.expires_at.isoformat()
    }


@app.post("/admin/ads/{ad_id}/reject")
def reject_admin_ad(
    ad_id: int,
    db: Session = Depends(get_db),
    current_user: dict = Depends(require_role("admin")),
):
    """Admin endpoint: rejects an advertisement campaign."""
    ad = db.query(HospitalAdvertisement).filter(HospitalAdvertisement.id == ad_id).first()
    if not ad:
        raise HTTPException(status_code=404, detail="Advertisement not found.")
    ad.is_active = False
    ad.approval_status = "REJECTED"
    db.commit()
    log_admin_action(
        db,
        current_user.get("email", "admin"),
        "REJECT_AD",
        target_type="AD",
        target_id=str(ad_id),
        details=f"Admin rejected ad '{ad.title}' for hospital ID {ad.hospital_id}"
    )
    return {"success": True, "message": f"Advertisement '{ad.title}' has been rejected."}


app.include_router(
    build_offer_router(
        get_db=get_db,
        require_role=require_role,
        optional_security=optional_security,
        decode_access_token=decode_access_token,
        get_current_platform_fee=get_current_platform_fee,
        get_current_commission_percentage=get_current_commission_percentage,
        log_admin_action=log_admin_action,
        send_qarovia_email=send_qarovia_email,
    )
)

app.include_router(
    build_account_center_router(
        get_db=get_db,
        require_role=require_role,
        hash_password=hash_password,
        verify_password=verify_password,
        validate_file_magic_bytes=validate_file_magic_bytes,
        MEDICAL_DOCUMENTS_DIR=MEDICAL_DOCUMENTS_DIR,
        ALLOWED_DOCUMENT_EXTENSIONS=ALLOWED_DOCUMENT_EXTENSIONS,
        MAX_DOCUMENT_SIZE=MAX_DOCUMENT_SIZE,
        allocate_token_number=allocate_token_number,
        token_to_dict=token_to_dict,
        send_qarovia_email=send_qarovia_email,
    )
)

app.include_router(
    build_unified_centers_router(
        get_db=get_db,
        require_role=require_role,
        hash_password=hash_password,
        verify_password=verify_password,
        create_user_session=create_user_session,
        check_login_rate_limit=check_login_rate_limit,
        log_admin_action=log_admin_action,
        hospital_to_dict=hospital_to_dict,
        token_to_dict=token_to_dict,
        store_object=store_object,
        delete_object=delete_object,
        invalidate_hospital_cache=invalidate_hospital_cache,
        invalidate_doctor_cache=invalidate_doctor_cache,
        HOSPITAL_PHOTO_DIR=HOSPITAL_PHOTO_DIR,
        BUCKET_HOSPITAL_MEDIA=BUCKET_HOSPITAL_MEDIA,
    )
)


# ============================================================
# STATIC FILES SERVING (Render Direct Full-Stack Deployment)
# Note: Root mount ("/") must ALWAYS be mounted AFTER all API routes
# ============================================================
from fastapi.staticfiles import StaticFiles

if os.path.exists(ADMIN_STATIC_DIR):
    app.mount("/admin-portal", StaticFiles(directory=ADMIN_STATIC_DIR, html=True), name="admin_portal")

    @app.get("/online-users.html", include_in_schema=False)
    def serve_root_online_users():
        path = os.path.join(ADMIN_STATIC_DIR, "online-users.html")
        if os.path.exists(path):
            return FileResponse(path)
        return RedirectResponse(url="/admin-portal/online-users.html", status_code=302)

if os.path.exists(HOSPITAL_STATIC_DIR):
    app.mount("/hospital", StaticFiles(directory=HOSPITAL_STATIC_DIR, html=True), name="hospital")

if os.path.exists(PATIENT_STATIC_DIR):
    @app.get("/dashboard.html", include_in_schema=False)
    def serve_root_dashboard():
        return FileResponse(os.path.join(PATIENT_STATIC_DIR, "dashboard.html"))

    @app.get("/patient/dashboard.html", include_in_schema=False)
    def serve_sub_dashboard():
        return FileResponse(os.path.join(PATIENT_STATIC_DIR, "dashboard.html"))

    app.mount("/patient", StaticFiles(directory=PATIENT_STATIC_DIR, html=True), name="patient")
    app.mount("/", StaticFiles(directory=PATIENT_STATIC_DIR, html=True), name="patient_root")

