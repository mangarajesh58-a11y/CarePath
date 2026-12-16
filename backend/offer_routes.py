"""
Q-Arovia Offers & Discounts FastAPI Router (Admin, Hospital & Patient APIs).
All routes are Swagger/OpenAPI documented, role-protected, rate-limited, and transaction-safe.
"""

import csv
import io
import time
from datetime import datetime
from decimal import Decimal
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, and_
from sqlalchemy.orm import Session

from models import (
    Offer,
    OfferCampaign,
    OfferFunding,
    OfferRedemption,
    OfferUsageLimit,
    DiscountLedger,
    OfferApprovalHistory,
    SponsorshipRecord,
    OfferNotification,
    Token,
    Hospital,
    HospitalBranch,
    Doctor,
    Patient,
)
from offer_service import (
    ZERO,
    HUNDRED,
    TWOPLACES,
    HIGH_VALUE_THRESHOLD,
    q_dec,
    ist_now_dt,
    expire_stale_reservations,
    compute_offer_financial_breakdown,
    validate_offer_eligibility,
    release_offer_redemption,
    log_offer_approval_history,
    create_offer_notification,
    offer_to_dict,
)

# Rate limit coupon validation/apply attempts to prevent brute-force coupon guessing
_COUPON_RATE_LIMITS: Dict[str, List[float]] = {}
_COUPON_MAX_PER_MIN = 25


def check_coupon_rate_limit(request: Request, suffix: str = ""):
    client_ip = request.client.host if (request and request.client) else "unknown"
    key = f"{client_ip}:{suffix}"
    now = time.time()
    hits = _COUPON_RATE_LIMITS.setdefault(key, [])
    hits = [t for t in hits if now - t < 60.0]
    if len(hits) >= _COUPON_MAX_PER_MIN:
        _COUPON_RATE_LIMITS[key] = hits
        raise HTTPException(
            status_code=429,
            detail="Too many coupon validation requests. Please wait a minute before trying again.",
        )
    hits.append(now)
    _COUPON_RATE_LIMITS[key] = hits


# ============================================================
# REQUEST SCHEMAS (Validated via Pydantic)
# ============================================================


class OfferCreateRequest(BaseModel):
    code: str = Field(..., min_length=3, max_length=64)
    title: str = Field(..., min_length=2, max_length=255)
    description: Optional[str] = ""
    campaign_name: Optional[str] = None
    campaign_type: Optional[str] = "promotional"  # promotional, festival, new_patient, first_booking, referral, flash, hospital, joint, bank_sponsored
    discount_type: str = "fixed"  # fixed | percentage
    discount_value: float = Field(..., ge=0)
    max_discount_amount: Optional[float] = Field(default=None, ge=0)
    min_consultation_amount: float = Field(default=0, ge=0)

    funding_model: str = "platform"  # platform | hospital | joint | bank
    hospital_share_pct: float = Field(default=0, ge=0, le=100)
    platform_share_pct: float = Field(default=100, ge=0, le=100)
    bank_share_pct: float = Field(default=0, ge=0, le=100)
    hospital_fixed_cap: Optional[float] = Field(default=None, ge=0)
    platform_fixed_cap: Optional[float] = Field(default=None, ge=0)
    bank_fixed_cap: Optional[float] = Field(default=None, ge=0)

    target_hospital_id: Optional[int] = None
    target_branch_id: Optional[int] = None
    target_doctor_id: Optional[int] = None
    new_patient_only: bool = False
    first_booking_only: bool = False
    per_patient_limit: int = Field(default=1, ge=1, le=100)
    total_redemption_limit: Optional[int] = Field(default=None, ge=1)
    budget_limit: float = Field(default=0, ge=0)
    referral_owner_patient_id: Optional[int] = None

    allowed_days: Optional[str] = None
    allowed_start_hour: Optional[str] = None
    allowed_end_hour: Optional[str] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None

    bank_name: Optional[str] = None
    external_campaign_id: Optional[str] = None
    promised_sponsorship_amount: Optional[float] = Field(default=None, ge=0)
    confirm_high_value: bool = False


class OfferUpdateRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    discount_type: Optional[str] = None
    discount_value: Optional[float] = Field(default=None, ge=0)
    max_discount_amount: Optional[float] = Field(default=None, ge=0)
    min_consultation_amount: Optional[float] = Field(default=None, ge=0)
    target_hospital_id: Optional[int] = None
    target_branch_id: Optional[int] = None
    target_doctor_id: Optional[int] = None
    new_patient_only: Optional[bool] = None
    first_booking_only: Optional[bool] = None
    per_patient_limit: Optional[int] = Field(default=None, ge=1, le=100)
    total_redemption_limit: Optional[int] = Field(default=None, ge=1)
    budget_limit: Optional[float] = Field(default=None, ge=0)
    allowed_days: Optional[str] = None
    allowed_start_hour: Optional[str] = None
    allowed_end_hour: Optional[str] = None
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    hospital_share_pct: Optional[float] = Field(default=None, ge=0, le=100)
    platform_share_pct: Optional[float] = Field(default=None, ge=0, le=100)
    bank_share_pct: Optional[float] = Field(default=None, ge=0, le=100)
    is_active: Optional[bool] = None
    confirm_high_value: bool = False


class FundingUpdateRequest(BaseModel):
    funding_model: str
    hospital_contribution_pct: float = Field(..., ge=0, le=100)
    platform_contribution_pct: float = Field(..., ge=0, le=100)
    bank_contribution_pct: float = Field(default=0, ge=0, le=100)
    hospital_fixed_cap: Optional[float] = Field(default=None, ge=0)
    platform_fixed_cap: Optional[float] = Field(default=None, ge=0)
    bank_fixed_cap: Optional[float] = Field(default=None, ge=0)
    budget_limit: Optional[float] = Field(default=None, ge=0)
    agreement_notes: Optional[str] = None
    confirm_high_value: bool = False


class OfferApprovalActionRequest(BaseModel):
    remarks: Optional[str] = ""
    platform_share_pct: Optional[float] = Field(default=None, ge=0, le=100)
    hospital_share_pct: Optional[float] = Field(default=None, ge=0, le=100)
    bank_share_pct: Optional[float] = Field(default=None, ge=0, le=100)
    confirm_high_value: bool = False


class OfferStatusRequest(BaseModel):
    status: str  # active | paused | expired | draft
    is_active: Optional[bool] = None


class BankSponsorshipCreateRequest(BaseModel):
    offer_id: Optional[int] = None
    campaign_id: Optional[int] = None
    bank_name: str = Field(..., min_length=2, max_length=255)
    external_campaign_id: Optional[str] = None
    promised_amount: float = Field(..., ge=0)
    notes: Optional[str] = None


class BankSponsorshipVerifyRequest(BaseModel):
    verified_amount: float = Field(..., ge=0)
    reconciled_amount: Optional[float] = Field(default=None, ge=0)
    verification_status: str = "VERIFIED"  # VERIFIED | RECONCILED | DISPUTED
    settlement_reference: Optional[str] = None
    notes: Optional[str] = None


class CouponValidateRequest(BaseModel):
    coupon_code: str = Field(..., min_length=1, max_length=64)
    hospital_id: Optional[int] = None
    branch_id: Optional[int] = None
    doctor_id: Optional[int] = None
    consultation_amount: Optional[float] = Field(default=None, ge=0)


class CouponRemoveRequest(BaseModel):
    cashfree_order_id: Optional[str] = None
    redemption_id: Optional[int] = None


def build_offer_router(
    get_db,
    require_role,
    optional_security,
    decode_access_token,
    get_current_platform_fee,
    get_current_commission_percentage,
    log_admin_action,
    send_qarovia_email,
) -> APIRouter:
    router = APIRouter()

    def _serialize_offers_batch(db: Session, offers: List[Offer]) -> List[Dict[str, Any]]:
        if not offers:
            return []
        camp_ids = {o.campaign_id for o in offers if o.campaign_id}
        hosp_ids = {o.target_hospital_id for o in offers if o.target_hospital_id}
        branch_ids = {getattr(o, "target_branch_id", None) for o in offers if getattr(o, "target_branch_id", None)}
        doc_ids = {o.target_doctor_id for o in offers if o.target_doctor_id}

        camps = {c.id: c for c in db.query(OfferCampaign).filter(OfferCampaign.id.in_(camp_ids)).all()} if camp_ids else {}
        hosps = {h.id: h.name for h in db.query(Hospital).filter(Hospital.id.in_(hosp_ids)).all()} if hosp_ids else {}
        brs = {b.id: b.branch_name for b in db.query(HospitalBranch).filter(HospitalBranch.id.in_(branch_ids)).all()} if branch_ids else {}
        docs = {d.id: d.name for d in db.query(Doctor).filter(Doctor.id.in_(doc_ids)).all()} if doc_ids else {}

        return [
            offer_to_dict(
                o,
                campaign=camps.get(o.campaign_id),
                hospital_name=hosps.get(o.target_hospital_id),
                doctor_name=docs.get(o.target_doctor_id),
                branch_name=brs.get(getattr(o, "target_branch_id", None)),
            )
            for o in offers
        ]

    def _resolve_offer_lifecycle_status(starts_at: Optional[datetime], ends_at: Optional[datetime], default_active: bool = True) -> Tuple[str, bool]:
        now = ist_now_dt()
        if ends_at and ends_at < now:
            return "expired", False
        if starts_at and starts_at > now:
            return "scheduled", True
        if default_active:
            return "active", True
        return "paused", False

    def _validate_funding_splits(h_pct: Decimal, p_pct: Decimal, b_pct: Decimal):
        total = h_pct + p_pct + b_pct
        if abs(total - HUNDRED) > Decimal("0.01"):
            raise HTTPException(
                status_code=400,
                detail=f"Funding percentages must sum to 100.00% (currently {total}%).",
            )

    # ============================================================
    # 1. ADMIN ENDPOINTS (14 DASHBOARD SECTIONS SUPPORT)
    # ============================================================

    @router.get("/admin/offers/overview", tags=["Offers & Discounts - Admin"])
    def admin_offers_overview(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        now = ist_now_dt()
        expire_stale_reservations(db)
        db.commit()

        offers = db.query(Offer).all()
        active_cnt = 0
        scheduled_cnt = 0
        expired_cnt = 0
        pending_cnt = 0
        joint_cnt = 0
        bank_cnt = 0

        for o in offers:
            if o.approval_status == "PENDING":
                pending_cnt += 1
            elif not o.is_active and o.status in ("expired", "exhausted"):
                expired_cnt += 1
            elif o.ends_at and o.ends_at < now:
                expired_cnt += 1
            elif o.starts_at and o.starts_at > now and o.approval_status == "APPROVED":
                scheduled_cnt += 1
            elif o.is_active and o.approval_status == "APPROVED" and o.status == "active":
                active_cnt += 1
            if o.funding_model == "joint":
                joint_cnt += 1
            if o.funding_model == "bank":
                bank_cnt += 1

        # Aggregated financial totals from confirmed redemptions & ledger
        confirmed_agg = db.query(
            func.count(OfferRedemption.id).label("cnt"),
            func.coalesce(func.sum(OfferRedemption.total_discount), 0).label("patient_savings"),
            func.coalesce(func.sum(OfferRedemption.platform_discount), 0).label("platform_spend"),
            func.coalesce(func.sum(OfferRedemption.hospital_discount), 0).label("hospital_spend"),
            func.coalesce(func.sum(OfferRedemption.bank_discount), 0).label("bank_spend"),
            func.coalesce(func.sum(OfferRedemption.final_payable_amount), 0).label("confirmed_payments"),
        ).filter(OfferRedemption.status == "CONFIRMED").one()

        reserved_amt = db.query(
            func.coalesce(func.sum(OfferRedemption.total_discount), 0)
        ).filter(OfferRedemption.status == "RESERVED").scalar() or 0

        bank_rec = db.query(
            func.coalesce(func.sum(SponsorshipRecord.receivable_amount), 0),
            func.coalesce(func.sum(SponsorshipRecord.verified_amount), 0),
        ).one()

        camps = db.query(OfferCampaign).all()
        total_budget = sum(q_dec(c.budget_limit) for c in camps if q_dec(c.budget_limit) > ZERO)
        total_spent = sum(q_dec(c.budget_spent) for c in camps)
        total_reserved = sum(q_dec(c.budget_reserved) for c in camps)
        unused_budget = max(ZERO, total_budget - total_spent - total_reserved)

        recent_notifs = (
            db.query(OfferNotification)
            .filter(OfferNotification.recipient_role == "admin")
            .order_by(OfferNotification.id.desc())
            .limit(10)
            .all()
        )

        return {
            "success": True,
            "counts": {
                "total_offers": len(offers),
                "active_offers": active_cnt,
                "scheduled_offers": scheduled_cnt,
                "expired_offers": expired_cnt,
                "pending_hospital_campaigns": pending_cnt,
                "joint_campaigns": joint_cnt,
                "bank_campaigns": bank_cnt,
            },
            "financials": {
                "total_coupons_redeemed": int(confirmed_agg.cnt or 0),
                "total_patient_savings": float(q_dec(confirmed_agg.patient_savings)),
                "platform_promotional_expense": float(q_dec(confirmed_agg.platform_spend)),
                "hospital_promotional_expense": float(q_dec(confirmed_agg.hospital_spend)),
                "bank_sponsored_contribution": float(q_dec(confirmed_agg.bank_spend)),
                "confirmed_payments_collected": float(q_dec(confirmed_agg.confirmed_payments)),
                "committed_funding_reserved": float(q_dec(reserved_amt)),
                "outstanding_bank_receivables": float(q_dec(bank_rec[0])),
                "verified_bank_funding": float(q_dec(bank_rec[1])),
                "total_campaign_budget": float(total_budget),
                "unused_campaign_budget": float(unused_budget),
            },
            "notifications": [
                {
                    "id": n.id,
                    "event_type": n.event_type,
                    "title": n.title,
                    "message": n.message,
                    "created_at": n.created_at.isoformat() if n.created_at else None,
                }
                for n in recent_notifs
            ],
        }

    @router.get("/admin/offers", tags=["Offers & Discounts - Admin"])
    def admin_list_offers(
        status: Optional[str] = "all",
        funding_model: Optional[str] = None,
        hospital_id: Optional[int] = None,
        search: Optional[str] = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=50, ge=1, le=200),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        now = ist_now_dt()
        q = db.query(Offer)
        if funding_model and funding_model != "all":
            q = q.filter(Offer.funding_model == funding_model)
        if hospital_id is not None:
            q = q.filter(Offer.target_hospital_id == hospital_id)
        if search:
            term = f"%{search.strip()}%"
            q = q.filter(or_(Offer.code.ilike(term), Offer.title.ilike(term)))

        st = (status or "all").lower()
        if st == "active":
            q = q.filter(
                Offer.is_active == True,
                Offer.approval_status == "APPROVED",
                Offer.status == "active",
                or_(Offer.starts_at == None, Offer.starts_at <= now),
                or_(Offer.ends_at == None, Offer.ends_at >= now),
            )
        elif st == "scheduled":
            q = q.filter(Offer.approval_status == "APPROVED", Offer.starts_at != None, Offer.starts_at > now)
        elif st == "expired":
            q = q.filter(or_(Offer.status.in_(["expired", "exhausted"]), and_(Offer.ends_at != None, Offer.ends_at < now)))
        elif st == "pending_approval":
            q = q.filter(Offer.approval_status == "PENDING")
        elif st == "paused":
            q = q.filter(Offer.status == "paused")
        elif st == "rejected":
            q = q.filter(Offer.approval_status == "REJECTED")
        elif st == "joint":
            q = q.filter(Offer.funding_model == "joint")
        elif st == "bank":
            q = q.filter(Offer.funding_model == "bank")

        total = q.count()
        items = q.order_by(Offer.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        return {
            "success": True,
            "total": total,
            "page": page,
            "page_size": page_size,
            "offers": _serialize_offers_batch(db, items),
        }

    @router.post("/admin/offers", tags=["Offers & Discounts - Admin"])
    def admin_create_offer(
        data: OfferCreateRequest,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        code_clean = data.code.strip().upper().replace(" ", "")
        if db.query(Offer).filter(func.upper(Offer.code) == code_clean).first():
            raise HTTPException(status_code=400, detail=f"Coupon code '{code_clean}' already exists.")

        if data.discount_type not in ("fixed", "percentage"):
            raise HTTPException(status_code=400, detail="discount_type must be 'fixed' or 'percentage'.")
        if data.discount_type == "percentage" and data.discount_value > 100:
            raise HTTPException(status_code=400, detail="Percentage discount cannot exceed 100%.")
        if data.starts_at and data.ends_at and data.starts_at >= data.ends_at:
            raise HTTPException(status_code=400, detail="End date/time must be later than start date/time.")

        f_model = data.funding_model.strip().lower()
        if f_model not in ("platform", "hospital", "joint", "bank"):
            raise HTTPException(status_code=400, detail="Invalid funding_model.")

        h_pct, p_pct, b_pct = q_dec(data.hospital_share_pct), q_dec(data.platform_share_pct), q_dec(data.bank_share_pct)
        if f_model == "platform" and (h_pct + p_pct + b_pct) == ZERO:
            p_pct = HUNDRED
        elif f_model == "hospital" and (h_pct + p_pct + b_pct) == ZERO:
            h_pct = HUNDRED
        elif f_model == "bank" and (h_pct + p_pct + b_pct) == ZERO:
            b_pct = HUNDRED
        _validate_funding_splits(h_pct, p_pct, b_pct)

        budget_dec = q_dec(data.budget_limit)
        is_high_value = (
            budget_dec >= HIGH_VALUE_THRESHOLD
            or (data.max_discount_amount is not None and q_dec(data.max_discount_amount) >= Decimal("1000.00"))
            or (data.discount_type == "fixed" and q_dec(data.discount_value) >= Decimal("500.00"))
        )
        if is_high_value and not data.confirm_high_value:
            raise HTTPException(
                status_code=400,
                detail="High-value funding commitment requires explicit confirmation (set confirm_high_value=true).",
            )

        if data.target_hospital_id is not None:
            hosp = db.query(Hospital).filter(Hospital.id == data.target_hospital_id).first()
            if not hosp:
                raise HTTPException(status_code=404, detail="Target hospital not found.")
        if data.target_doctor_id is not None:
            doc = db.query(Doctor).filter(Doctor.id == data.target_doctor_id).first()
            if not doc:
                raise HTTPException(status_code=404, detail="Target doctor not found.")
            if data.target_hospital_id is not None and int(doc.hospital_id) != int(data.target_hospital_id):
                raise HTTPException(status_code=400, detail="Selected doctor does not belong to the target hospital.")

        lifecycle_status, is_act = _resolve_offer_lifecycle_status(data.starts_at, data.ends_at, True)

        camp = OfferCampaign(
            name=(data.campaign_name or data.title).strip(),
            description=data.description,
            campaign_type=data.campaign_type or "promotional",
            funding_model=f_model,
            owner_role="admin",
            owner_hospital_id=data.target_hospital_id,
            status=lifecycle_status if lifecycle_status != "scheduled" else "active",
            budget_limit=budget_dec,
            starts_at=data.starts_at,
            ends_at=data.ends_at,
            created_by=current_user.get("email", "admin"),
            approved_by=current_user.get("email", "admin"),
            approved_at=datetime.utcnow(),
        )
        db.add(camp)
        db.flush()

        offer = Offer(
            campaign_id=camp.id,
            code=code_clean,
            title=data.title.strip(),
            description=data.description,
            discount_type=data.discount_type,
            discount_value=q_dec(data.discount_value),
            max_discount_amount=q_dec(data.max_discount_amount) if data.max_discount_amount is not None else None,
            min_consultation_amount=q_dec(data.min_consultation_amount),
            funding_model=f_model,
            hospital_share_pct=h_pct,
            platform_share_pct=p_pct,
            bank_share_pct=b_pct,
            target_hospital_id=data.target_hospital_id,
            target_doctor_id=data.target_doctor_id,
            new_patient_only=data.new_patient_only,
            first_booking_only=data.first_booking_only,
            per_patient_limit=data.per_patient_limit,
            total_redemption_limit=data.total_redemption_limit,
            referral_owner_patient_id=data.referral_owner_patient_id,
            allowed_days=data.allowed_days,
            allowed_start_hour=data.allowed_start_hour,
            allowed_end_hour=data.allowed_end_hour,
            starts_at=data.starts_at,
            ends_at=data.ends_at,
            status=lifecycle_status,
            is_active=is_act,
            approval_status="APPROVED",
            requires_admin_confirmation=is_high_value,
            created_by_role="admin",
            created_by_id=current_user.get("user_id"),
        )
        db.add(offer)
        db.flush()

        funding = OfferFunding(
            offer_id=offer.id,
            funding_model=f_model,
            hospital_contribution_pct=h_pct,
            platform_contribution_pct=p_pct,
            bank_contribution_pct=b_pct,
            hospital_fixed_cap=q_dec(data.hospital_fixed_cap) if data.hospital_fixed_cap is not None else None,
            platform_fixed_cap=q_dec(data.platform_fixed_cap) if data.platform_fixed_cap is not None else None,
            bank_fixed_cap=q_dec(data.bank_fixed_cap) if data.bank_fixed_cap is not None else None,
            admin_approved_by=current_user.get("email", "admin"),
            admin_approved_at=datetime.utcnow(),
            high_value_confirmed=data.confirm_high_value,
        )
        db.add(funding)

        if f_model == "bank" or b_pct > ZERO or data.bank_name:
            db.add(
                SponsorshipRecord(
                    campaign_id=camp.id,
                    offer_id=offer.id,
                    bank_name=(data.bank_name or "Partner Bank").strip(),
                    external_campaign_id=data.external_campaign_id,
                    promised_amount=q_dec(data.promised_sponsorship_amount or data.budget_limit),
                    verified_amount=ZERO,
                    receivable_amount=ZERO,
                    reconciled_amount=ZERO,
                    verification_status="UNVERIFIED",
                    notes="Created alongside bank-sponsored offer; awaiting sponsorship funding verification.",
                )
            )

        log_offer_approval_history(
            db=db,
            action="ADMIN_CREATED_OFFER",
            actor_role="admin",
            actor_id=current_user.get("user_id"),
            actor_email=current_user.get("email"),
            offer_id=offer.id,
            campaign_id=camp.id,
            previous_status=None,
            new_status=lifecycle_status,
            remarks=f"Funding={f_model} (H:{h_pct}%/P:{p_pct}%/B:{b_pct}%)",
        )
        create_offer_notification(
            db=db,
            recipient_role="patient",
            recipient_id=None,
            event_type="new_offer",
            title=f"New Offer: Use code {offer.code}",
            message=f"{offer.title} - Save with coupon {offer.code} on Q-Arovia OPD bookings.",
            offer_id=offer.id,
            campaign_id=camp.id,
        )
        db.commit()
        log_admin_action(
            db,
            current_user.get("email", "admin"),
            "CREATE_OFFER",
            target_type="OFFER",
            target_id=str(offer.id),
            details=f"Created coupon {offer.code} ({f_model}, budget ₹{budget_dec})",
        )
        return {"success": True, "message": f"Offer '{offer.code}' created cleanly.", "offer": _serialize_offers_batch(db, [offer])[0]}

    @router.put("/admin/offers/{offer_id}", tags=["Offers & Discounts - Admin"])
    def admin_update_offer(
        offer_id: int,
        data: OfferUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        offer = db.query(Offer).filter(Offer.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Offer not found.")

        camp = db.query(OfferCampaign).filter(OfferCampaign.id == offer.campaign_id).first() if offer.campaign_id else None
        prev_status = offer.status

        if data.title is not None:
            offer.title = data.title.strip()
        if data.description is not None:
            offer.description = data.description
        if data.discount_type is not None:
            if data.discount_type not in ("fixed", "percentage"):
                raise HTTPException(status_code=400, detail="Invalid discount_type.")
            offer.discount_type = data.discount_type
        if data.discount_value is not None:
            offer.discount_value = q_dec(data.discount_value)
        if data.max_discount_amount is not None:
            offer.max_discount_amount = q_dec(data.max_discount_amount)
        if data.min_consultation_amount is not None:
            offer.min_consultation_amount = q_dec(data.min_consultation_amount)
        if data.target_hospital_id is not None:
            offer.target_hospital_id = data.target_hospital_id
        if data.target_doctor_id is not None:
            offer.target_doctor_id = data.target_doctor_id
        if data.new_patient_only is not None:
            offer.new_patient_only = data.new_patient_only
        if data.first_booking_only is not None:
            offer.first_booking_only = data.first_booking_only
        if data.per_patient_limit is not None:
            offer.per_patient_limit = data.per_patient_limit
        if data.total_redemption_limit is not None:
            offer.total_redemption_limit = data.total_redemption_limit
        if data.allowed_days is not None:
            offer.allowed_days = data.allowed_days
        if data.allowed_start_hour is not None:
            offer.allowed_start_hour = data.allowed_start_hour
        if data.allowed_end_hour is not None:
            offer.allowed_end_hour = data.allowed_end_hour
        if data.starts_at is not None:
            offer.starts_at = data.starts_at
            if camp:
                camp.starts_at = data.starts_at
        if data.ends_at is not None:
            offer.ends_at = data.ends_at
            if camp:
                camp.ends_at = data.ends_at
        if data.budget_limit is not None and camp:
            b_dec = q_dec(data.budget_limit)
            if b_dec >= HIGH_VALUE_THRESHOLD and not data.confirm_high_value:
                raise HTTPException(status_code=400, detail="High-value budget update requires confirm_high_value=true.")
            camp.budget_limit = b_dec

        if data.hospital_share_pct is not None or data.platform_share_pct is not None or data.bank_share_pct is not None:
            h_pct = q_dec(data.hospital_share_pct if data.hospital_share_pct is not None else offer.hospital_share_pct)
            p_pct = q_dec(data.platform_share_pct if data.platform_share_pct is not None else offer.platform_share_pct)
            b_pct = q_dec(data.bank_share_pct if data.bank_share_pct is not None else offer.bank_share_pct)
            _validate_funding_splits(h_pct, p_pct, b_pct)
            offer.hospital_share_pct, offer.platform_share_pct, offer.bank_share_pct = h_pct, p_pct, b_pct
            f_row = db.query(OfferFunding).filter(OfferFunding.offer_id == offer.id).first()
            if f_row:
                f_row.hospital_contribution_pct = h_pct
                f_row.platform_contribution_pct = p_pct
                f_row.bank_contribution_pct = b_pct

        if data.is_active is not None:
            offer.is_active = data.is_active
            offer.status = "active" if data.is_active else "paused"

        log_offer_approval_history(
            db, "ADMIN_UPDATED_OFFER", "admin",
            actor_id=current_user.get("user_id"), actor_email=current_user.get("email"),
            offer_id=offer.id, campaign_id=offer.campaign_id,
            previous_status=prev_status, new_status=offer.status,
            remarks="Admin updated offer parameters.",
        )
        db.commit()
        return {"success": True, "message": "Offer updated successfully.", "offer": _serialize_offers_batch(db, [offer])[0]}

    @router.patch("/admin/offers/{offer_id}/status", tags=["Offers & Discounts - Admin"])
    def admin_toggle_offer_status(
        offer_id: int,
        data: OfferStatusRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        offer = db.query(Offer).filter(Offer.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Offer not found.")
        prev = offer.status
        new_st = data.status.strip().lower()
        if new_st not in ("active", "paused", "expired", "draft", "scheduled"):
            raise HTTPException(status_code=400, detail="Invalid status.")
        offer.status = new_st
        offer.is_active = bool(data.is_active) if data.is_active is not None else (new_st in ("active", "scheduled"))
        if offer.campaign_id:
            camp = db.query(OfferCampaign).filter(OfferCampaign.id == offer.campaign_id).first()
            if camp:
                camp.status = new_st
        log_offer_approval_history(
            db, f"ADMIN_STATUS_{new_st.upper()}", "admin",
            actor_id=current_user.get("user_id"), actor_email=current_user.get("email"),
            offer_id=offer.id, campaign_id=offer.campaign_id, previous_status=prev, new_status=new_st,
        )
        db.commit()
        return {"success": True, "status": offer.status, "is_active": offer.is_active}

    @router.post("/admin/offers/{offer_id}/approve", tags=["Offers & Discounts - Admin"])
    def admin_approve_hospital_offer(
        offer_id: int,
        data: OfferApprovalActionRequest,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        offer = db.query(Offer).filter(Offer.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Offer not found.")
        camp = db.query(OfferCampaign).filter(OfferCampaign.id == offer.campaign_id).first() if offer.campaign_id else None

        if data.platform_share_pct is not None or data.hospital_share_pct is not None or data.bank_share_pct is not None:
            h_pct = q_dec(data.hospital_share_pct if data.hospital_share_pct is not None else offer.hospital_share_pct)
            p_pct = q_dec(data.platform_share_pct if data.platform_share_pct is not None else offer.platform_share_pct)
            b_pct = q_dec(data.bank_share_pct if data.bank_share_pct is not None else offer.bank_share_pct)
            _validate_funding_splits(h_pct, p_pct, b_pct)
            offer.hospital_share_pct, offer.platform_share_pct, offer.bank_share_pct = h_pct, p_pct, b_pct

        budget_val = q_dec(camp.budget_limit) if camp else ZERO
        if offer.funding_model in ("joint", "platform") and budget_val >= HIGH_VALUE_THRESHOLD and not data.confirm_high_value:
            raise HTTPException(status_code=400, detail="Approving high-value joint/platform campaign requires confirm_high_value=true.")

        prev = offer.approval_status
        lifecycle_status, is_act = _resolve_offer_lifecycle_status(offer.starts_at, offer.ends_at, True)
        offer.approval_status = "APPROVED"
        offer.status = lifecycle_status
        offer.is_active = is_act

        if camp:
            camp.status = lifecycle_status if lifecycle_status != "scheduled" else "approved"
            camp.approved_by = current_user.get("email", "admin")
            camp.approved_at = datetime.utcnow()

        f_row = db.query(OfferFunding).filter(OfferFunding.offer_id == offer.id).first()
        if f_row:
            f_row.admin_approved_by = current_user.get("email", "admin")
            f_row.admin_approved_at = datetime.utcnow()
            f_row.platform_contribution_pct = offer.platform_share_pct
            f_row.hospital_contribution_pct = offer.hospital_share_pct
            f_row.bank_contribution_pct = offer.bank_share_pct
            f_row.high_value_confirmed = bool(data.confirm_high_value)

        log_offer_approval_history(
            db, "ADMIN_APPROVED_CAMPAIGN", "admin",
            actor_id=current_user.get("user_id"), actor_email=current_user.get("email"),
            offer_id=offer.id, campaign_id=offer.campaign_id, previous_status=prev, new_status="APPROVED",
            remarks=data.remarks,
        )
        target_hosp_id = offer.target_hospital_id or (camp.owner_hospital_id if camp else None)
        if target_hosp_id:
            ev = "joint_campaign_approved" if offer.funding_model == "joint" else "hospital_campaign_approved"
            create_offer_notification(
                db, "hospital", target_hosp_id, ev,
                f"Campaign Approved: {offer.code}",
                f"Your {offer.funding_model}-funded offer '{offer.title}' ({offer.code}) is now approved!",
                offer_id=offer.id, campaign_id=offer.campaign_id,
            )
            hosp = db.query(Hospital).filter(Hospital.id == target_hosp_id).first()
            if hosp and hosp.email:
                background_tasks.add_task(
                    send_qarovia_email,
                    to_email=hosp.email,
                    subject=f"Q-Arovia Offers: Campaign {offer.code} Approved",
                    html=f"<h3>Campaign Approved</h3><p>Your offer <b>{offer.code}</b> ({offer.title}) has been approved by Q-Arovia Admin.</p>",
                    text=f"Your offer {offer.code} ({offer.title}) has been approved by Q-Arovia Admin.",
                )
        db.commit()
        log_admin_action(db, current_user.get("email", "admin"), "APPROVE_OFFER", "OFFER", str(offer.id), f"Approved {offer.code}")
        return {"success": True, "message": f"Offer '{offer.code}' approved.", "offer": _serialize_offers_batch(db, [offer])[0]}

    @router.post("/admin/offers/{offer_id}/reject", tags=["Offers & Discounts - Admin"])
    def admin_reject_hospital_offer(
        offer_id: int,
        data: OfferApprovalActionRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        offer = db.query(Offer).filter(Offer.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Offer not found.")
        camp = db.query(OfferCampaign).filter(OfferCampaign.id == offer.campaign_id).first() if offer.campaign_id else None
        prev = offer.approval_status
        offer.approval_status = "REJECTED"
        offer.status = "rejected"
        offer.is_active = False
        if camp:
            camp.status = "rejected"
            camp.rejection_reason = data.remarks or "Rejected by Admin"

        log_offer_approval_history(
            db, "ADMIN_REJECTED_CAMPAIGN", "admin",
            actor_id=current_user.get("user_id"), actor_email=current_user.get("email"),
            offer_id=offer.id, campaign_id=offer.campaign_id, previous_status=prev, new_status="REJECTED",
            remarks=data.remarks,
        )
        target_hosp_id = offer.target_hospital_id or (camp.owner_hospital_id if camp else None)
        if target_hosp_id:
            create_offer_notification(
                db, "hospital", target_hosp_id, "hospital_campaign_rejected",
                f"Campaign Rejected: {offer.code}",
                f"Campaign '{offer.title}' ({offer.code}) was rejected. Reason: {data.remarks or 'Policy review'}",
                offer_id=offer.id, campaign_id=offer.campaign_id,
            )
        db.commit()
        log_admin_action(db, current_user.get("email", "admin"), "REJECT_OFFER", "OFFER", str(offer.id), data.remarks or "Rejected")
        return {"success": True, "message": f"Offer '{offer.code}' rejected."}

    @router.put("/admin/offers/{offer_id}/funding", tags=["Offers & Discounts - Admin"])
    def admin_configure_funding(
        offer_id: int,
        data: FundingUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        offer = db.query(Offer).filter(Offer.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Offer not found.")
        h_pct = q_dec(data.hospital_contribution_pct)
        p_pct = q_dec(data.platform_contribution_pct)
        b_pct = q_dec(data.bank_contribution_pct)
        _validate_funding_splits(h_pct, p_pct, b_pct)

        b_lim = q_dec(data.budget_limit) if data.budget_limit is not None else ZERO
        is_high = b_lim >= HIGH_VALUE_THRESHOLD or (data.platform_fixed_cap is not None and q_dec(data.platform_fixed_cap) >= HIGH_VALUE_THRESHOLD)
        if is_high and not data.confirm_high_value:
            raise HTTPException(status_code=400, detail="High-value funding agreement requires confirm_high_value=true.")

        offer.funding_model = data.funding_model.strip().lower()
        offer.hospital_share_pct = h_pct
        offer.platform_share_pct = p_pct
        offer.bank_share_pct = b_pct

        camp = db.query(OfferCampaign).filter(OfferCampaign.id == offer.campaign_id).first() if offer.campaign_id else None
        if camp:
            camp.funding_model = offer.funding_model
            if data.budget_limit is not None:
                camp.budget_limit = b_lim

        f_row = db.query(OfferFunding).filter(OfferFunding.offer_id == offer.id).first()
        if not f_row:
            f_row = OfferFunding(offer_id=offer.id)
            db.add(f_row)
        f_row.funding_model = offer.funding_model
        f_row.hospital_contribution_pct = h_pct
        f_row.platform_contribution_pct = p_pct
        f_row.bank_contribution_pct = b_pct
        f_row.hospital_fixed_cap = q_dec(data.hospital_fixed_cap) if data.hospital_fixed_cap is not None else None
        f_row.platform_fixed_cap = q_dec(data.platform_fixed_cap) if data.platform_fixed_cap is not None else None
        f_row.bank_fixed_cap = q_dec(data.bank_fixed_cap) if data.bank_fixed_cap is not None else None
        f_row.admin_approved_by = current_user.get("email", "admin")
        f_row.admin_approved_at = datetime.utcnow()
        f_row.high_value_confirmed = data.confirm_high_value
        f_row.agreement_notes = data.agreement_notes

        log_offer_approval_history(
            db, "FUNDING_CONFIGURED", "admin",
            actor_id=current_user.get("user_id"), actor_email=current_user.get("email"),
            offer_id=offer.id, campaign_id=offer.campaign_id,
            remarks=f"Model={offer.funding_model}, H={h_pct}%, P={p_pct}%, B={b_pct}%, Budget=₹{b_lim}",
        )
        db.commit()
        return {"success": True, "message": "Funding rules updated cleanly.", "offer": _serialize_offers_batch(db, [offer])[0]}

    @router.get("/admin/offers/bank-sponsorships", tags=["Offers & Discounts - Admin"])
    def admin_list_bank_sponsorships(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        rows = db.query(SponsorshipRecord).order_by(SponsorshipRecord.id.desc()).all()
        return {
            "success": True,
            "sponsorships": [
                {
                    "id": r.id,
                    "campaign_id": r.campaign_id,
                    "offer_id": r.offer_id,
                    "bank_name": r.bank_name,
                    "external_campaign_id": r.external_campaign_id,
                    "promised_amount": float(r.promised_amount or 0),
                    "verified_amount": float(r.verified_amount or 0),
                    "receivable_amount": float(r.receivable_amount or 0),
                    "reconciled_amount": float(r.reconciled_amount or 0),
                    "verification_status": r.verification_status,
                    "verified_by": r.verified_by,
                    "verified_at": r.verified_at.isoformat() if r.verified_at else None,
                    "settlement_reference": r.settlement_reference,
                    "notes": r.notes,
                }
                for r in rows
            ],
        }

    @router.post("/admin/offers/bank-sponsorships", tags=["Offers & Discounts - Admin"])
    def admin_create_bank_sponsorship(
        data: BankSponsorshipCreateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        rec = SponsorshipRecord(
            campaign_id=data.campaign_id,
            offer_id=data.offer_id,
            bank_name=data.bank_name.strip(),
            external_campaign_id=data.external_campaign_id,
            promised_amount=q_dec(data.promised_amount),
            verified_amount=ZERO,
            receivable_amount=ZERO,
            reconciled_amount=ZERO,
            verification_status="UNVERIFIED",
            notes=data.notes,
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return {"success": True, "sponsorship_id": rec.id, "verification_status": rec.verification_status}

    @router.post("/admin/offers/bank-sponsorships/{record_id}/verify", tags=["Offers & Discounts - Admin"])
    def admin_verify_bank_sponsorship(
        record_id: int,
        data: BankSponsorshipVerifyRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        rec = db.query(SponsorshipRecord).filter(SponsorshipRecord.id == record_id).first()
        if not rec:
            raise HTTPException(status_code=404, detail="Sponsorship record not found.")
        st = data.verification_status.strip().upper()
        if st not in ("VERIFIED", "RECONCILED", "DISPUTED"):
            raise HTTPException(status_code=400, detail="verification_status must be VERIFIED, RECONCILED, or DISPUTED.")
        rec.verified_amount = q_dec(data.verified_amount)
        if data.reconciled_amount is not None:
            rec.reconciled_amount = q_dec(data.reconciled_amount)
            rec.receivable_amount = max(ZERO, q_dec(rec.receivable_amount) - q_dec(data.reconciled_amount))
        rec.verification_status = st
        rec.verified_by = current_user.get("email", "admin")
        rec.verified_at = datetime.utcnow()
        rec.settlement_reference = data.settlement_reference
        if data.notes:
            rec.notes = data.notes
        if st in ("VERIFIED", "RECONCILED"):
            db.add(
                DiscountLedger(
                    entry_type="BANK_SPONSORED",
                    funding_source="bank",
                    debit_amount=ZERO,
                    credit_amount=q_dec(data.verified_amount),
                    offer_id=rec.offer_id,
                    campaign_id=rec.campaign_id,
                    description=f"Bank sponsorship {st}: {rec.bank_name} ref={data.settlement_reference or 'N/A'}",
                    created_by=current_user.get("email", "admin"),
                )
            )
        db.commit()
        return {"success": True, "message": f"Sponsorship marked {st}.", "verification_status": rec.verification_status}

    @router.get("/admin/offers/redemptions", tags=["Offers & Discounts - Admin"])
    def admin_offer_redemptions(
        status: Optional[str] = None,
        hospital_id: Optional[int] = None,
        offer_id: Optional[int] = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=50, ge=1, le=200),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        q = db.query(OfferRedemption)
        if status and status != "all":
            q = q.filter(OfferRedemption.status == status.upper())
        if hospital_id is not None:
            q = q.filter(OfferRedemption.hospital_id == hospital_id)
        if offer_id is not None:
            q = q.filter(OfferRedemption.offer_id == offer_id)
        total = q.count()
        rows = q.order_by(OfferRedemption.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        hosp_map = {h.id: h.name for h in db.query(Hospital).all()}
        return {
            "success": True,
            "total": total,
            "page": page,
            "page_size": page_size,
            "redemptions": [
                {
                    "id": r.id,
                    "offer_id": r.offer_id,
                    "coupon_code": r.coupon_code,
                    "patient_ref": f"PAT-{r.patient_id}",
                    "hospital_id": r.hospital_id,
                    "hospital_name": hosp_map.get(r.hospital_id, f"Hospital #{r.hospital_id}"),
                    "doctor_id": r.doctor_id,
                    "token_id": r.token_id,
                    "cashfree_order_id": r.cashfree_order_id,
                    "status": r.status,
                    "original_consultation": float(r.original_consultation_amount or 0),
                    "hospital_discount": float(r.hospital_discount or 0),
                    "platform_discount": float(r.platform_discount or 0),
                    "bank_discount": float(r.bank_discount or 0),
                    "total_discount": float(r.total_discount or 0),
                    "final_payable": float(r.final_payable_amount or 0),
                    "commission_basis": r.commission_basis,
                    "commission_amount": float(r.commission_amount or 0),
                    "hospital_settlement": float(r.hospital_settlement_amount or 0),
                    "refund_amount": float(r.refund_amount or 0),
                    "reserved_at": r.reserved_at.isoformat() if r.reserved_at else None,
                    "confirmed_at": r.confirmed_at.isoformat() if r.confirmed_at else None,
                }
                for r in rows
            ],
        }

    @router.get("/admin/offers/ledger", tags=["Offers & Discounts - Admin"])
    def admin_discount_ledger(
        funding_source: Optional[str] = None,
        entry_type: Optional[str] = None,
        hospital_id: Optional[int] = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=50, ge=1, le=200),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        q = db.query(DiscountLedger)
        if funding_source and funding_source != "all":
            q = q.filter(DiscountLedger.funding_source == funding_source)
        if entry_type and entry_type != "all":
            q = q.filter(DiscountLedger.entry_type == entry_type)
        if hospital_id is not None:
            q = q.filter(DiscountLedger.hospital_id == hospital_id)
        total = q.count()
        rows = q.order_by(DiscountLedger.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        return {
            "success": True,
            "total": total,
            "entries": [
                {
                    "id": e.id,
                    "entry_type": e.entry_type,
                    "funding_source": e.funding_source,
                    "debit_amount": float(e.debit_amount or 0),
                    "credit_amount": float(e.credit_amount or 0),
                    "offer_id": e.offer_id,
                    "redemption_id": e.redemption_id,
                    "token_id": e.token_id,
                    "hospital_id": e.hospital_id,
                    "cashfree_order_id": e.cashfree_order_id,
                    "is_reversal": bool(e.is_reversal),
                    "description": e.description,
                    "created_by": e.created_by,
                    "created_at": e.created_at.isoformat() if e.created_at else None,
                }
                for e in rows
            ],
        }

    @router.get("/admin/offers/analytics", tags=["Offers & Discounts - Admin"])
    def admin_offers_analytics(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        offers = db.query(Offer).all()
        camps = {c.id: c for c in db.query(OfferCampaign).all()}

        # Per-offer stats without N+1 queries
        red_stats = db.query(
            OfferRedemption.offer_id,
            OfferRedemption.status,
            func.count(OfferRedemption.id).label("cnt"),
            func.coalesce(func.sum(OfferRedemption.total_discount), 0).label("disc"),
            func.coalesce(func.sum(OfferRedemption.platform_discount), 0).label("p_disc"),
            func.coalesce(func.sum(OfferRedemption.hospital_discount), 0).label("h_disc"),
            func.coalesce(func.sum(OfferRedemption.bank_discount), 0).label("b_disc"),
            func.coalesce(func.sum(OfferRedemption.final_payable_amount), 0).label("paid"),
        ).group_by(OfferRedemption.offer_id, OfferRedemption.status).all()

        by_offer: Dict[int, Dict[str, Any]] = {}
        for row in red_stats:
            entry = by_offer.setdefault(row.offer_id, {
                "reserved": 0, "confirmed": 0, "released": 0, "refunded": 0, "expired": 0,
                "patient_savings": 0.0, "platform_spend": 0.0, "hospital_spend": 0.0, "bank_spend": 0.0, "confirmed_revenue": 0.0,
            })
            st_l = (row.status or "").lower()
            entry[st_l] = int(row.cnt or 0)
            if st_l == "confirmed":
                entry["patient_savings"] = float(q_dec(row.disc))
                entry["platform_spend"] = float(q_dec(row.p_disc))
                entry["hospital_spend"] = float(q_dec(row.h_disc))
                entry["bank_spend"] = float(q_dec(row.b_disc))
                entry["confirmed_revenue"] = float(q_dec(row.paid))

        campaign_metrics = []
        new_acq = 0
        repeat_bookings = 0
        for o in offers:
            st = by_offer.get(o.id, {})
            attempts = st.get("confirmed", 0) + st.get("reserved", 0) + st.get("released", 0) + st.get("expired", 0)
            conv_rate = round((st.get("confirmed", 0) / attempts * 100.0), 1) if attempts > 0 else 0.0
            camp = camps.get(o.campaign_id)
            b_lim = float(q_dec(camp.budget_limit)) if camp else 0.0
            b_spent = float(q_dec(camp.budget_spent)) if camp else 0.0
            if o.new_patient_only or o.first_booking_only:
                new_acq += st.get("confirmed", 0)
            else:
                repeat_bookings += st.get("confirmed", 0)
            campaign_metrics.append({
                "offer_id": o.id,
                "code": o.code,
                "title": o.title,
                "funding_model": o.funding_model,
                "status": o.status,
                "confirmed_redemptions": st.get("confirmed", 0),
                "conversion_rate_pct": conv_rate,
                "patient_savings": st.get("patient_savings", 0.0),
                "platform_spend": st.get("platform_spend", 0.0),
                "hospital_spend": st.get("hospital_spend", 0.0),
                "bank_spend": st.get("bank_spend", 0.0),
                "confirmed_revenue": st.get("confirmed_revenue", 0.0),
                "budget_limit": b_lim,
                "unused_budget": max(0.0, b_lim - b_spent) if b_lim > 0 else 0.0,
            })

        return {
            "success": True,
            "new_patient_acquisitions": new_acq,
            "repeat_offer_bookings": repeat_bookings,
            "campaigns": campaign_metrics,
        }

    @router.get("/admin/offers/hospital-reports", tags=["Offers & Discounts - Admin"])
    def admin_hospital_offer_reports(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        hosps = {h.id: h.name for h in db.query(Hospital).all()}
        agg = db.query(
            OfferRedemption.hospital_id,
            func.count(OfferRedemption.id).label("redemptions"),
            func.coalesce(func.sum(OfferRedemption.original_consultation_amount), 0).label("gross_orig"),
            func.coalesce(func.sum(OfferRedemption.hospital_discount), 0).label("hosp_disc"),
            func.coalesce(func.sum(OfferRedemption.platform_discount), 0).label("plat_disc"),
            func.coalesce(func.sum(OfferRedemption.bank_discount), 0).label("bank_disc"),
            func.coalesce(func.sum(OfferRedemption.total_discount), 0).label("total_disc"),
            func.coalesce(func.sum(OfferRedemption.commission_amount), 0).label("comm"),
            func.coalesce(func.sum(OfferRedemption.hospital_settlement_amount), 0).label("settlement"),
        ).filter(OfferRedemption.status == "CONFIRMED").group_by(OfferRedemption.hospital_id).all()

        return {
            "success": True,
            "reports": [
                {
                    "hospital_id": r.hospital_id,
                    "hospital_name": hosps.get(r.hospital_id, f"Hospital #{r.hospital_id}"),
                    "redemptions_count": int(r.redemptions or 0),
                    "gross_original_consultation": float(q_dec(r.gross_orig)),
                    "hospital_funded_discount": float(q_dec(r.hosp_disc)),
                    "platform_funded_discount": float(q_dec(r.plat_disc)),
                    "bank_funded_discount": float(q_dec(r.bank_disc)),
                    "total_patient_savings": float(q_dec(r.total_disc)),
                    "platform_commission": float(q_dec(r.comm)),
                    "net_hospital_settlement": float(q_dec(r.settlement)),
                }
                for r in agg
            ],
        }

    @router.get("/admin/offers/export-csv", tags=["Offers & Discounts - Admin"])
    def admin_export_offers_csv(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("admin")),
    ):
        rows = db.query(OfferRedemption).order_by(OfferRedemption.id.desc()).all()
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "Redemption ID", "Order ID", "Token ID", "Hospital ID", "Doctor ID", "Coupon", "Status",
            "Original Consultation", "Hospital Discount", "Platform Discount", "Bank Discount", "Total Discount",
            "Final Paid", "Commission Basis", "Commission Amount", "Hospital Settlement", "Refund Amount", "Confirmed At"
        ])
        for r in rows:
            writer.writerow([
                r.id, r.cashfree_order_id, r.token_id, r.hospital_id, r.doctor_id, r.coupon_code, r.status,
                r.original_consultation_amount, r.hospital_discount, r.platform_discount, r.bank_discount, r.total_discount,
                r.final_payable_amount, r.commission_basis, r.commission_amount, r.hospital_settlement_amount, r.refund_amount,
                r.confirmed_at.isoformat() if r.confirmed_at else "",
            ])
        output.seek(0)
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=qarovia_offers_financial_report.csv"},
        )

    # ============================================================
    # 2. HOSPITAL ENDPOINTS (OWNER + BRANCH MANAGER ISOLATION)
    # ============================================================

    def _resolve_offer_actor(db: Session, current_user: dict, requested_branch_id: Optional[int] = None) -> Tuple[str, int, Optional[int]]:
        """
        Resolves (account_role, hospital_id, scoped_branch_id) for Hospital Offers.
        - hospital_owner: scoped_branch_id = requested_branch_id (validated to own hospital) or None (all branches).
        - branch_manager: strictly locked to assigned branch_id; passing any other branch_id raises HTTP 403.
        - hospital_staff: blocked with HTTP 403.
        """
        hosp_id = int(current_user["user_id"])
        staff_id = current_user.get("staff_id")
        if staff_id is None:
            acc_role = "hospital_owner"
        else:
            explicit = str(current_user.get("account_role") or "").strip().lower()
            staff_role = str(current_user.get("staff_role") or "").strip().lower()
            if explicit == "branch_manager" or staff_role == "branch_manager":
                acc_role = "branch_manager"
            else:
                raise HTTPException(status_code=403, detail="Only Hospital Owner or Branch Manager can manage promotional offers.")

        if acc_role == "hospital_owner":
            if requested_branch_id is None:
                return acc_role, hosp_id, None
            br = db.query(HospitalBranch).filter(
                HospitalBranch.id == int(requested_branch_id),
                HospitalBranch.is_active == True,
            ).first()
            if not br or int(br.hospital_id) != hosp_id:
                raise HTTPException(status_code=403, detail="Target branch does not belong to your hospital.")
            return acc_role, hosp_id, int(br.id)

        own_bid = current_user.get("branch_id")
        if own_bid is None:
            prim = db.query(HospitalBranch).filter(
                HospitalBranch.hospital_id == hosp_id,
                HospitalBranch.is_active == True,
            ).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).first()
            own_bid = prim.id if prim else None
        if requested_branch_id is not None and own_bid is not None and int(requested_branch_id) != int(own_bid):
            raise HTTPException(status_code=403, detail="Branch Managers can only manage offers for their assigned branch.")
        if own_bid is None:
            raise HTTPException(status_code=403, detail="No branch assigned to this manager account.")
        return acc_role, hosp_id, int(own_bid)

    @router.get("/hospital/offers/overview", tags=["Offers & Discounts - Hospital"])
    def hospital_offers_overview(
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role, hosp_id, scoped_bid = _resolve_offer_actor(db, current_user, branch_id)
        oq = db.query(Offer).filter(
            or_(Offer.target_hospital_id == hosp_id, and_(Offer.created_by_role == "hospital", Offer.created_by_id == hosp_id))
        )
        if scoped_bid is not None:
            if acc_role == "branch_manager":
                oq = oq.filter(Offer.target_branch_id == scoped_bid)
            else:
                oq = oq.filter(or_(Offer.target_branch_id == scoped_bid, Offer.target_branch_id.is_(None)))
        offers = oq.all()

        agg_q = db.query(
            func.count(OfferRedemption.id),
            func.coalesce(func.sum(OfferRedemption.hospital_discount), 0),
            func.coalesce(func.sum(OfferRedemption.platform_discount), 0),
            func.coalesce(func.sum(OfferRedemption.total_discount), 0),
            func.coalesce(func.sum(OfferRedemption.hospital_settlement_amount), 0),
        ).filter(OfferRedemption.hospital_id == hosp_id, OfferRedemption.status == "CONFIRMED")
        if scoped_bid is not None:
            agg_q = agg_q.filter(OfferRedemption.branch_id == scoped_bid)
        agg = agg_q.one()

        notifs = (
            db.query(OfferNotification)
            .filter(OfferNotification.recipient_role == "hospital", OfferNotification.recipient_id == hosp_id)
            .order_by(OfferNotification.id.desc())
            .limit(10)
            .all()
        )

        return {
            "success": True,
            "branch_id": scoped_bid,
            "counts": {
                "total_campaigns": len(offers),
                "approved": sum(1 for o in offers if o.approval_status == "APPROVED"),
                "pending": sum(1 for o in offers if o.approval_status == "PENDING"),
                "active": sum(1 for o in offers if o.is_active and o.status == "active" and o.approval_status == "APPROVED"),
            },
            "financials": {
                "total_redemptions": int(agg[0] or 0),
                "hospital_discount_expense": float(q_dec(agg[1])),
                "platform_co_funded": float(q_dec(agg[2])),
                "patient_savings": float(q_dec(agg[3])),
                "net_hospital_settlement": float(q_dec(agg[4])),
            },
            "notifications": [
                {"id": n.id, "title": n.title, "message": n.message, "created_at": n.created_at.isoformat() if n.created_at else None}
                for n in notifs
            ],
        }

    @router.get("/hospital/offers", tags=["Offers & Discounts - Hospital"])
    def hospital_list_offers(
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role, hosp_id, scoped_bid = _resolve_offer_actor(db, current_user, branch_id)
        q = db.query(Offer).filter(
            or_(Offer.target_hospital_id == hosp_id, and_(Offer.created_by_role == "hospital", Offer.created_by_id == hosp_id))
        )
        if scoped_bid is not None:
            if acc_role == "branch_manager":
                q = q.filter(Offer.target_branch_id == scoped_bid)
            else:
                q = q.filter(or_(Offer.target_branch_id == scoped_bid, Offer.target_branch_id.is_(None)))
        offers = q.order_by(Offer.id.desc()).all()
        return {"success": True, "branch_id": scoped_bid, "offers": _serialize_offers_batch(db, offers)}

    @router.post("/hospital/offers", tags=["Offers & Discounts - Hospital"])
    def hospital_create_offer(
        data: OfferCreateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role, hosp_id, scoped_bid = _resolve_offer_actor(db, current_user, getattr(data, "target_branch_id", None))
        code_clean = data.code.strip().upper().replace(" ", "")
        if db.query(Offer).filter(func.upper(Offer.code) == code_clean).first():
            raise HTTPException(status_code=400, detail=f"Coupon code '{code_clean}' is already taken.")

        f_model = data.funding_model.strip().lower()
        if f_model not in ("hospital", "joint"):
            raise HTTPException(status_code=403, detail="Hospitals can only create hospital-funded or joint-funded campaign requests.")

        if f_model == "hospital":
            h_pct, p_pct, b_pct = HUNDRED, ZERO, ZERO
        else:
            h_pct = q_dec(data.hospital_share_pct or 50)
            p_pct = q_dec(data.platform_share_pct if data.platform_share_pct is not None else (HUNDRED - h_pct))
            b_pct = ZERO
            _validate_funding_splits(h_pct, p_pct, b_pct)

        if data.target_doctor_id is not None:
            doc = db.query(Doctor).filter(Doctor.id == data.target_doctor_id, Doctor.hospital_id == hosp_id).first()
            if not doc:
                raise HTTPException(status_code=403, detail="You can only target doctors registered at your own hospital.")
            if scoped_bid is not None and getattr(doc, "branch_id", None) is not None and int(doc.branch_id) != int(scoped_bid):
                raise HTTPException(status_code=403, detail="Selected doctor does not belong to the selected branch.")

        budget_dec = q_dec(data.budget_limit)
        camp = OfferCampaign(
            name=(data.campaign_name or data.title).strip(),
            description=data.description,
            campaign_type="joint" if f_model == "joint" else "hospital",
            funding_model=f_model,
            owner_role="hospital",
            owner_hospital_id=hosp_id,
            owner_branch_id=scoped_bid,
            status="pending_approval",
            budget_limit=budget_dec,
            starts_at=data.starts_at,
            ends_at=data.ends_at,
            created_by=f"hospital:{hosp_id}",
        )
        db.add(camp)
        db.flush()

        offer = Offer(
            campaign_id=camp.id,
            code=code_clean,
            title=data.title.strip(),
            description=data.description,
            discount_type=data.discount_type if data.discount_type in ("fixed", "percentage") else "fixed",
            discount_value=q_dec(data.discount_value),
            max_discount_amount=q_dec(data.max_discount_amount) if data.max_discount_amount is not None else None,
            min_consultation_amount=q_dec(data.min_consultation_amount),
            funding_model=f_model,
            hospital_share_pct=h_pct,
            platform_share_pct=p_pct,
            bank_share_pct=ZERO,
            target_hospital_id=hosp_id,
            target_branch_id=scoped_bid,
            target_doctor_id=data.target_doctor_id,
            new_patient_only=data.new_patient_only,
            first_booking_only=data.first_booking_only,
            per_patient_limit=data.per_patient_limit,
            total_redemption_limit=data.total_redemption_limit,
            allowed_days=data.allowed_days,
            allowed_start_hour=data.allowed_start_hour,
            allowed_end_hour=data.allowed_end_hour,
            starts_at=data.starts_at,
            ends_at=data.ends_at,
            status="pending_approval",
            is_active=False,
            approval_status="PENDING",
            created_by_role="hospital",
            created_by_id=hosp_id,
        )
        db.add(offer)
        db.flush()

        db.add(
            OfferFunding(
                offer_id=offer.id,
                funding_model=f_model,
                hospital_contribution_pct=h_pct,
                platform_contribution_pct=p_pct,
                bank_contribution_pct=ZERO,
                hospital_fixed_cap=q_dec(data.hospital_fixed_cap) if data.hospital_fixed_cap is not None else None,
                hospital_authorized_by=f"hospital:{hosp_id}",
                hospital_authorized_at=datetime.utcnow(),
                agreement_notes="Submitted by hospital awaiting Admin approval",
            )
        )
        log_offer_approval_history(
            db, "HOSPITAL_SUBMITTED_CAMPAIGN", "hospital",
            actor_id=hosp_id, actor_email=current_user.get("email"),
            offer_id=offer.id, campaign_id=camp.id, previous_status=None, new_status="PENDING",
            remarks=f"Model={f_model} H={h_pct}% P={p_pct}% Branch={scoped_bid} Budget=₹{budget_dec}",
        )
        create_offer_notification(
            db, "admin", None, "pending_hospital_campaign",
            f"Pending Hospital Campaign: {offer.code}",
            f"Hospital #{hosp_id} submitted {f_model} offer '{offer.title}' ({offer.code}) for approval.",
            offer_id=offer.id, campaign_id=camp.id,
        )
        db.commit()
        return {"success": True, "message": "Campaign submitted and awaiting Admin approval.", "offer": _serialize_offers_batch(db, [offer])[0]}

    @router.put("/hospital/offers/{offer_id}", tags=["Offers & Discounts - Hospital"])
    def hospital_update_offer(
        offer_id: int,
        data: OfferUpdateRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role, hosp_id, scoped_bid = _resolve_offer_actor(db, current_user, getattr(data, "target_branch_id", None))
        offer = db.query(Offer).filter(Offer.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Offer not found.")
        if offer.created_by_role != "hospital" or int(offer.created_by_id or 0) != hosp_id:
            raise HTTPException(status_code=403, detail="Unauthorized to modify this offer.")
        if acc_role == "branch_manager" and int(getattr(offer, "target_branch_id", None) or 0) != int(scoped_bid):
            raise HTTPException(status_code=403, detail="Branch Managers can only modify offers belonging to their own branch.")

        if data.platform_share_pct is not None and q_dec(data.platform_share_pct) != q_dec(offer.platform_share_pct):
            raise HTTPException(status_code=403, detail="Hospital users cannot modify Q-Arovia platform funding contribution.")
        if data.bank_share_pct is not None and q_dec(data.bank_share_pct) != q_dec(offer.bank_share_pct):
            raise HTTPException(status_code=403, detail="Hospital users cannot modify bank sponsorship share.")

        if data.title is not None:
            offer.title = data.title.strip()
        if data.description is not None:
            offer.description = data.description
        if data.min_consultation_amount is not None:
            offer.min_consultation_amount = q_dec(data.min_consultation_amount)
        if getattr(data, "target_branch_id", None) is not None and acc_role == "hospital_owner":
            offer.target_branch_id = scoped_bid
        if data.target_doctor_id is not None:
            doc = db.query(Doctor).filter(Doctor.id == data.target_doctor_id, Doctor.hospital_id == hosp_id).first()
            if not doc:
                raise HTTPException(status_code=403, detail="Doctor does not belong to your hospital.")
            if scoped_bid is not None and getattr(doc, "branch_id", None) is not None and int(doc.branch_id) != int(scoped_bid):
                raise HTTPException(status_code=403, detail="Doctor does not belong to this branch.")
            offer.target_doctor_id = data.target_doctor_id
        if data.is_active is not None and offer.approval_status == "APPROVED":
            offer.is_active = data.is_active
            offer.status = "active" if data.is_active else "paused"
        db.commit()
        return {"success": True, "offer": _serialize_offers_batch(db, [offer])[0]}

    @router.patch("/hospital/offers/{offer_id}/toggle", tags=["Offers & Discounts - Hospital"])
    def hospital_toggle_offer(
        offer_id: int,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role, hosp_id, scoped_bid = _resolve_offer_actor(db, current_user, None)
        offer = db.query(Offer).filter(Offer.id == offer_id).first()
        if not offer:
            raise HTTPException(status_code=404, detail="Offer not found.")
        if int(offer.target_hospital_id or 0) != hosp_id and int(offer.created_by_id or 0) != hosp_id:
            raise HTTPException(status_code=403, detail="Unauthorized to toggle another hospital's offer.")
        if acc_role == "branch_manager" and int(getattr(offer, "target_branch_id", None) or 0) != int(scoped_bid):
            raise HTTPException(status_code=403, detail="Branch Managers can only toggle offers belonging to their own branch.")
        if offer.approval_status != "APPROVED":
            raise HTTPException(status_code=400, detail="Only approved offers can be activated/paused.")
        offer.is_active = not bool(offer.is_active)
        offer.status = "active" if offer.is_active else "paused"
        db.commit()
        return {"success": True, "is_active": offer.is_active, "status": offer.status}

    @router.get("/hospital/offers/redemptions", tags=["Offers & Discounts - Hospital"])
    def hospital_offer_redemptions(
        branch_id: Optional[int] = Query(default=None),
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("hospital")),
    ):
        acc_role, hosp_id, scoped_bid = _resolve_offer_actor(db, current_user, branch_id)
        rq = db.query(OfferRedemption).filter(OfferRedemption.hospital_id == hosp_id)
        if scoped_bid is not None:
            rq = rq.filter(OfferRedemption.branch_id == scoped_bid)
        rows = rq.order_by(OfferRedemption.id.desc()).limit(200).all()
        return {
            "success": True,
            "branch_id": scoped_bid,
            "redemptions": [
                {
                    "id": r.id,
                    "coupon_code": r.coupon_code,
                    "branch_id": getattr(r, "branch_id", None),
                    "doctor_id": r.doctor_id,
                    "token_id": r.token_id,
                    "status": r.status,
                    "original_consultation": float(r.original_consultation_amount or 0),
                    "hospital_discount": float(r.hospital_discount or 0),
                    "platform_discount": float(r.platform_discount or 0),
                    "total_discount": float(r.total_discount or 0),
                    "final_payable": float(r.final_payable_amount or 0),
                    "hospital_settlement": float(r.hospital_settlement_amount or 0),
                    "confirmed_at": r.confirmed_at.isoformat() if r.confirmed_at else None,
                }
                for r in rows
            ],
        }

    # ============================================================
    # 3. PATIENT & PUBLIC ENDPOINTS
    # ============================================================

    @router.get("/offers/available", tags=["Offers & Discounts - Patient"])
    def list_available_offers(
        hospital_id: Optional[int] = None,
        branch_id: Optional[int] = None,
        doctor_id: Optional[int] = None,
        consultation_amount: Optional[float] = None,
        request: Request = None,
        db: Session = Depends(get_db),
    ):
        now = ist_now_dt()
        patient_id = None
        if request:
            auth_h = request.headers.get("Authorization") or ""
            if auth_h.lower().startswith("bearer "):
                try:
                    payload = decode_access_token(auth_h.split(" ", 1)[1].strip())
                    if payload and payload.get("role") == "patient":
                        patient_id = payload.get("user_id")
                except Exception:
                    pass

        q = db.query(Offer).filter(
            Offer.is_active == True,
            Offer.approval_status == "APPROVED",
            Offer.status == "active",
            or_(Offer.starts_at == None, Offer.starts_at <= now),
            or_(Offer.ends_at == None, Offer.ends_at >= now),
        )
        if hospital_id is not None:
            q = q.filter(or_(Offer.target_hospital_id == None, Offer.target_hospital_id == hospital_id))
        if branch_id is not None:
            q = q.filter(or_(Offer.target_branch_id == None, Offer.target_branch_id == branch_id))
        if doctor_id is not None:
            q = q.filter(or_(Offer.target_doctor_id == None, Offer.target_doctor_id == doctor_id))

        offers = q.order_by(Offer.id.desc()).all()
        serialized = _serialize_offers_batch(db, offers)
        consult_dec = q_dec(consultation_amount) if consultation_amount is not None else ZERO

        for item, o_obj in zip(serialized, offers):
            if consultation_amount is not None:
                ok, reason = validate_offer_eligibility(db, o_obj, patient_id, hospital_id, doctor_id, consult_dec, now, branch_id=branch_id)
                item["is_eligible_for_me"] = ok
                item["ineligible_reason"] = None if ok else reason
                fin = compute_offer_financial_breakdown(db, consult_dec, o_obj, ZERO, ZERO)
                item["estimated_discount"] = float(fin["total_discount"])
            else:
                item["is_eligible_for_me"] = True
                item["ineligible_reason"] = None
            # Strip internal funding split/budget figures from public patient response
            item.pop("hospital_share_pct", None)
            item.pop("platform_share_pct", None)
            item.pop("bank_share_pct", None)
            item.pop("budget_limit", None)
            item.pop("budget_spent", None)
            item.pop("budget_reserved", None)

        return {"success": True, "offers": serialized}

    @router.get("/patient/offers/account", tags=["Offers & Discounts - Patient"])
    def patient_offers_account(
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        patient_id = int(current_user["user_id"])
        now = ist_now_dt()

        active_offers = (
            db.query(Offer)
            .filter(
                Offer.is_active == True,
                Offer.approval_status == "APPROVED",
                Offer.status == "active",
                or_(Offer.starts_at == None, Offer.starts_at <= now),
                or_(Offer.ends_at == None, Offer.ends_at >= now),
            )
            .order_by(Offer.id.desc())
            .all()
        )
        expired_offers = (
            db.query(Offer)
            .filter(
                Offer.approval_status == "APPROVED",
                or_(Offer.status.in_(["expired", "exhausted"]), and_(Offer.ends_at != None, Offer.ends_at < now)),
            )
            .order_by(Offer.id.desc())
            .limit(30)
            .all()
        )
        redemptions = (
            db.query(OfferRedemption)
            .filter(OfferRedemption.patient_id == patient_id)
            .order_by(OfferRedemption.id.desc())
            .all()
        )
        confirmed = [r for r in redemptions if r.status == "CONFIRMED"]
        total_saved = sum(q_dec(r.total_discount) for r in confirmed)

        avail_ser = _serialize_offers_batch(db, active_offers)
        for item, o_obj in zip(avail_ser, active_offers):
            ok, reason = validate_offer_eligibility(db, o_obj, patient_id, o_obj.target_hospital_id, o_obj.target_doctor_id, q_dec(o_obj.min_consultation_amount), now)
            item["is_eligible_for_me"] = ok
            item["ineligible_reason"] = None if ok else reason
            for k in ("hospital_share_pct", "platform_share_pct", "bank_share_pct", "budget_limit", "budget_spent", "budget_reserved"):
                item.pop(k, None)

        exp_ser = _serialize_offers_batch(db, expired_offers)
        for item in exp_ser:
            for k in ("hospital_share_pct", "platform_share_pct", "bank_share_pct", "budget_limit", "budget_spent", "budget_reserved"):
                item.pop(k, None)

        hosp_map = {h.id: h.name for h in db.query(Hospital).all()}
        notifs = (
            db.query(OfferNotification)
            .filter(
                OfferNotification.recipient_role == "patient",
                or_(OfferNotification.recipient_id == None, OfferNotification.recipient_id == patient_id),
            )
            .order_by(OfferNotification.id.desc())
            .limit(10)
            .all()
        )

        return {
            "success": True,
            "total_saved": float(total_saved),
            "used_count": len(confirmed),
            "available_offers": avail_ser,
            "expired_offers": exp_ser,
            "used_coupons": [
                {
                    "id": r.id,
                    "coupon_code": r.coupon_code,
                    "hospital_name": hosp_map.get(r.hospital_id, f"Hospital #{r.hospital_id}"),
                    "token_id": r.token_id,
                    "status": r.status,
                    "original_consultation": float(r.original_consultation_amount or 0),
                    "total_discount": float(r.total_discount or 0),
                    "final_payable": float(r.final_payable_amount or 0),
                    "confirmed_at": r.confirmed_at.isoformat() if r.confirmed_at else None,
                }
                for r in redemptions
            ],
            "notifications": [
                {"id": n.id, "title": n.title, "message": n.message, "created_at": n.created_at.isoformat() if n.created_at else None}
                for n in notifs
            ],
        }

    def _validate_coupon_core(
        data: CouponValidateRequest,
        request: Request,
        db: Session,
        patient_id: Optional[int],
    ) -> Dict[str, Any]:
        check_coupon_rate_limit(request, str(patient_id or "anon"))
        expire_stale_reservations(db)
        db.commit()

        code_clean = data.coupon_code.strip().upper()
        offer = db.query(Offer).filter(func.upper(Offer.code) == code_clean).first()
        if not offer:
            raise HTTPException(status_code=404, detail=f"Coupon '{code_clean}' is invalid.")

        # Resolve authoritative consultation amount on server when doctor_id provided
        consult_amt = q_dec(data.consultation_amount) if data.consultation_amount is not None else ZERO
        hosp_id = data.hospital_id
        branch_id = getattr(data, "branch_id", None)
        doc_id = data.doctor_id
        if doc_id is not None:
            doc = db.query(Doctor).filter(Doctor.id == doc_id).first()
            if doc:
                if hosp_id is None:
                    hosp_id = doc.hospital_id
                if branch_id is None:
                    branch_id = getattr(doc, "branch_id", None)
                if doc.token_fee is not None:
                    consult_amt = q_dec(doc.token_fee)
                else:
                    from models import HospitalBranch
                    br_fee = None
                    if branch_id is not None:
                        br_obj = db.query(HospitalBranch.token_fee).filter(HospitalBranch.id == int(branch_id)).first()
                        br_fee = br_obj[0] if br_obj else None
                    if br_fee is not None:
                        consult_amt = q_dec(br_fee)
                    else:
                        h_obj = db.query(Hospital.token_fee).filter(Hospital.id == hosp_id).first() if hosp_id else None
                        consult_amt = q_dec(h_obj[0] if (h_obj and h_obj[0] is not None) else 0)

        ok, reason = validate_offer_eligibility(db, offer, patient_id, hosp_id, doc_id, consult_amt, branch_id=branch_id)
        if not ok:
            raise HTTPException(status_code=400, detail=reason)

        plat_fee = q_dec(get_current_platform_fee(db))
        if patient_id is not None:
            from models import PatientMembership, MembershipPlan
            active_mem = (
                db.query(PatientMembership, MembershipPlan)
                .join(MembershipPlan, MembershipPlan.id == PatientMembership.plan_id)
                .filter(
                    PatientMembership.patient_id == int(patient_id),
                    PatientMembership.status == "ACTIVE",
                    or_(PatientMembership.expires_at == None, PatientMembership.expires_at > datetime.utcnow()),
                    MembershipPlan.free_platform_fee == True,
                )
                .first()
            )
            if active_mem:
                plat_fee = ZERO
        comm_pct = q_dec(get_current_commission_percentage(db))
        fin = compute_offer_financial_breakdown(db, consult_amt, offer, plat_fee, comm_pct)

        return {
            "success": True,
            "valid": True,
            "offer_id": offer.id,
            "coupon_code": offer.code,
            "title": offer.title,
            "discount_type": offer.discount_type,
            "discount_value": float(offer.discount_value or 0),
            "breakdown": {
                "original_consultation_amount": float(fin["original_consultation_amount"]),
                "hospital_discount": float(fin["hospital_discount"]),
                "platform_discount": float(fin["platform_discount"]),
                "bank_discount": float(fin["bank_discount"]),
                "total_discount": float(fin["total_discount"]),
                "payable_consultation_amount": float(fin["payable_consultation_amount"]),
                "platform_fee": float(fin["platform_fee"]),
                "final_payable_amount": float(fin["final_payable_amount"]),
                "sponsorship_mode": fin["sponsorship_mode"],
            },
        }

    @router.post("/patient/offers/validate", tags=["Offers & Discounts - Patient"])
    @router.post("/patient/offers/apply", tags=["Offers & Discounts - Patient"])
    def patient_validate_or_apply_coupon(
        data: CouponValidateRequest,
        request: Request,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        return _validate_coupon_core(data, request, db, int(current_user["user_id"]))

    @router.post("/patient/offers/remove", tags=["Offers & Discounts - Patient"])
    def patient_remove_coupon(
        data: CouponRemoveRequest,
        db: Session = Depends(get_db),
        current_user: dict = Depends(require_role("patient")),
    ):
        patient_id = int(current_user["user_id"])
        q = db.query(OfferRedemption).filter(OfferRedemption.patient_id == patient_id, OfferRedemption.status == "RESERVED")
        if data.redemption_id is not None:
            q = q.filter(OfferRedemption.id == data.redemption_id)
        elif data.cashfree_order_id:
            q = q.filter(OfferRedemption.cashfree_order_id == data.cashfree_order_id)
        else:
            return {"success": True, "message": "Coupon removed from checkout."}

        red = q.first()
        if red:
            release_offer_redemption(db, redemption_id=red.id, reason="Removed by patient at checkout")
            db.commit()
        return {"success": True, "message": "Coupon reservation released cleanly."}

    return router
