"""
Q-Arovia Centralized Offers, Coupons, Funding Split & Financial Ledger Service.
Enforces strict Decimal arithmetic (ROUND_HALF_UP), transactional concurrency locks,
immutable double-entry discount ledger tracking, and multi-party settlement guarantees.
"""

from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Dict, Any, Tuple, List
import logging

from sqlalchemy import text, func, or_, and_
from sqlalchemy.exc import IntegrityError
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

TWOPLACES = Decimal("0.01")
ZERO = Decimal("0.00")
HUNDRED = Decimal("100.00")
HIGH_VALUE_THRESHOLD = Decimal("10000.00")
RESERVATION_TTL_MINUTES = 20

logger = logging.getLogger(__name__)


def q_dec(val: Any, default: str = "0.00") -> Decimal:
    """Converts any numeric input into a 2-decimal Decimal cleanly."""
    if val is None or val == "":
        return Decimal(default).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    try:
        s = str(val).strip().replace("₹", "").replace(",", "")
        return Decimal(s).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    except Exception:
        return Decimal(default).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def ist_now_dt() -> datetime:
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def log_offer_approval_history(
    db: Session,
    action: str,
    actor_role: str,
    actor_id: Optional[int] = None,
    actor_email: Optional[str] = None,
    offer_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    previous_status: Optional[str] = None,
    new_status: Optional[str] = None,
    remarks: Optional[str] = None,
):
    entry = OfferApprovalHistory(
        offer_id=offer_id,
        campaign_id=campaign_id,
        action=action,
        actor_role=actor_role,
        actor_id=actor_id,
        actor_email=actor_email,
        previous_status=previous_status,
        new_status=new_status,
        remarks=remarks,
    )
    db.add(entry)
    return entry


def create_offer_notification(
    db: Session,
    recipient_role: str,
    recipient_id: Optional[int],
    event_type: str,
    title: str,
    message: str,
    offer_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
):
    notif = OfferNotification(
        recipient_role=recipient_role,
        recipient_id=recipient_id,
        event_type=event_type,
        title=title[:255],
        message=message,
        offer_id=offer_id,
        campaign_id=campaign_id,
    )
    db.add(notif)
    return notif


def expire_stale_reservations(db: Session, offer_id: Optional[int] = None) -> int:
    """
    Releases expired RESERVED redemptions whose payment window has elapsed,
    restoring reserved budget and per-patient reserved usage counts.
    """
    now = datetime.utcnow()
    query = db.query(OfferRedemption).filter(
        OfferRedemption.status == "RESERVED",
        OfferRedemption.expires_at != None,
        OfferRedemption.expires_at < now,
    )
    if offer_id is not None:
        query = query.filter(OfferRedemption.offer_id == offer_id)

    expired_rows = query.all()
    if not expired_rows:
        return 0

    count = 0
    for red in expired_rows:
        red.status = "EXPIRED"
        red.released_at = now
        off = db.query(Offer).filter(Offer.id == red.offer_id).first()
        if off and (off.total_reserved_count or 0) > 0:
            off.total_reserved_count = max(0, int(off.total_reserved_count) - 1)
        if red.campaign_id:
            camp = db.query(OfferCampaign).filter(OfferCampaign.id == red.campaign_id).first()
            if camp:
                camp.budget_reserved = max(
                    ZERO, q_dec(camp.budget_reserved) - q_dec(red.total_discount)
                )
        usage = (
            db.query(OfferUsageLimit)
            .filter(
                OfferUsageLimit.offer_id == red.offer_id,
                OfferUsageLimit.patient_id == red.patient_id,
            )
            .first()
        )
        if usage and (usage.reserved_count or 0) > 0:
            usage.reserved_count = max(0, int(usage.reserved_count) - 1)

        db.add(
            DiscountLedger(
                entry_type="DISCOUNT_RESERVATION",
                funding_source="platform",
                debit_amount=ZERO,
                credit_amount=q_dec(red.total_discount),
                offer_id=red.offer_id,
                campaign_id=red.campaign_id,
                redemption_id=red.id,
                hospital_id=red.hospital_id,
                patient_id=red.patient_id,
                cashfree_order_id=red.cashfree_order_id,
                is_reversal=True,
                description=f"Expired checkout reservation released automatically for coupon {red.coupon_code}",
                created_by="system_ttl",
            )
        )
        count += 1
    return count


def compute_offer_financial_breakdown(
    db: Optional[Session],
    original_consultation: Decimal,
    offer: Optional[Offer],
    platform_fee: Decimal,
    commission_percentage: Decimal,
    gateway_fee_amount: Decimal = ZERO,
    gst_amount: Decimal = ZERO,
) -> Dict[str, Any]:
    """
    Centralized server-side Decimal calculation engine.
    Enforces:
    1. Platform-funded and bank-sponsored discounts never silently reduce hospital settlement.
    2. Hospital-funded discounts require authorized hospital share on the offer/funding record.
    3. Commission basis is explicitly net_after_hospital_discount = max(0, original - hospital_discount).
    4. Zero negative payable amounts and zero-leak conservation across contributions.
    """
    orig = max(ZERO, q_dec(original_consultation))
    plat_fee = max(ZERO, q_dec(platform_fee))
    comm_pct = max(ZERO, min(HUNDRED, q_dec(commission_percentage)))
    gw_fee = max(ZERO, q_dec(gateway_fee_amount))
    gst = max(ZERO, q_dec(gst_amount))

    hosp_disc = ZERO
    plat_disc = ZERO
    bank_disc = ZERO
    total_disc = ZERO
    bank_verified = False
    sponsorship_record = None
    funding_model = "none"

    if offer is not None:
        funding_model = str(offer.funding_model or "platform")
        disc_val = max(ZERO, q_dec(offer.discount_value))
        if (offer.discount_type or "fixed") == "percentage":
            raw_disc = (orig * disc_val / HUNDRED).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        else:
            raw_disc = disc_val

        if offer.max_discount_amount is not None and q_dec(offer.max_discount_amount) > ZERO:
            raw_disc = min(raw_disc, q_dec(offer.max_discount_amount))

        # Never exceed original consultation fee or create negative payable amounts
        total_disc = max(ZERO, min(orig, raw_disc)).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

        h_pct = max(ZERO, q_dec(offer.hospital_share_pct))
        p_pct = max(ZERO, q_dec(offer.platform_share_pct))
        b_pct = max(ZERO, q_dec(offer.bank_share_pct))
        pct_sum = h_pct + p_pct + b_pct
        if pct_sum <= ZERO:
            # Default conservatively based on funding_model
            if funding_model == "hospital":
                h_pct, p_pct, b_pct = HUNDRED, ZERO, ZERO
            elif funding_model == "bank":
                h_pct, p_pct, b_pct = ZERO, ZERO, HUNDRED
            else:
                h_pct, p_pct, b_pct = ZERO, HUNDRED, ZERO
            pct_sum = HUNDRED

        hosp_disc = (total_disc * h_pct / pct_sum).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        plat_disc = (total_disc * p_pct / pct_sum).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        bank_disc = (total_disc - hosp_disc - plat_disc).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        if bank_disc < ZERO:
            plat_disc = max(ZERO, plat_disc + bank_disc)
            bank_disc = ZERO

        # Enforce optional OfferFunding per-party caps if configured
        funding_row = (
            db.query(OfferFunding).filter(OfferFunding.offer_id == offer.id).first()
            if db is not None
            else None
        )
        if funding_row:
            if funding_row.hospital_fixed_cap is not None and hosp_disc > q_dec(funding_row.hospital_fixed_cap):
                hosp_disc = q_dec(funding_row.hospital_fixed_cap)
            if funding_row.platform_fixed_cap is not None and plat_disc > q_dec(funding_row.platform_fixed_cap):
                plat_disc = q_dec(funding_row.platform_fixed_cap)
            if funding_row.bank_fixed_cap is not None and bank_disc > q_dec(funding_row.bank_fixed_cap):
                bank_disc = q_dec(funding_row.bank_fixed_cap)
            total_disc = min(orig, hosp_disc + plat_disc + bank_disc).quantize(TWOPLACES, rounding=ROUND_HALF_UP)

        if bank_disc > ZERO and db is not None:
            sponsorship_record = (
                db.query(SponsorshipRecord)
                .filter(
                    or_(
                        SponsorshipRecord.offer_id == offer.id,
                        SponsorshipRecord.campaign_id == offer.campaign_id,
                    )
                )
                .order_by(SponsorshipRecord.id.desc())
                .first()
            )
            if sponsorship_record and str(sponsorship_record.verification_status).upper() in ("VERIFIED", "RECONCILED"):
                if q_dec(sponsorship_record.verified_amount) >= bank_disc:
                    bank_verified = True

    payable_consultation = max(ZERO, (orig - total_disc).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
    final_payable = max(ZERO, (payable_consultation + plat_fee + gw_fee + gst).quantize(TWOPLACES, rounding=ROUND_HALF_UP))

    # Explicit & auditable commission basis: net consultation amount after authorized hospital discount.
    # Platform & Bank discounts NEVER erode hospital earnings or reduce hospital settlement.
    commission_basis_amount = max(ZERO, (orig - hosp_disc).quantize(TWOPLACES, rounding=ROUND_HALF_UP))
    commission_amount = (commission_basis_amount * comm_pct / HUNDRED).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    hospital_settlement = max(ZERO, (commission_basis_amount - commission_amount).quantize(TWOPLACES, rounding=ROUND_HALF_UP))

    return {
        "funding_model": funding_model,
        "original_consultation_amount": orig,
        "hospital_discount": hosp_disc,
        "platform_discount": plat_disc,
        "bank_discount": bank_disc,
        "total_discount": total_disc,
        "payable_consultation_amount": payable_consultation,
        "platform_fee": plat_fee,
        "gst_amount": gst,
        "gateway_fee_amount": gw_fee,
        "final_payable_amount": final_payable,
        "commission_basis": "net_after_hospital_discount",
        "commission_basis_amount": commission_basis_amount,
        "commission_percentage": comm_pct,
        "commission_amount": commission_amount,
        "hospital_settlement_amount": hospital_settlement,
        "bank_sponsorship_verified": bank_verified,
        "sponsorship_record_id": sponsorship_record.id if sponsorship_record else None,
        "sponsorship_mode": "verified" if (bank_disc > ZERO and bank_verified) else ("receivable" if bank_disc > ZERO else "none"),
    }


def validate_offer_eligibility(
    db: Session,
    offer: Offer,
    patient_id: Optional[int],
    hospital_id: Optional[int],
    doctor_id: Optional[int],
    original_consultation: Decimal,
    now_ist: Optional[datetime] = None,
    branch_id: Optional[int] = None,
) -> Tuple[bool, str]:
    """Validates all business, security, budget, time, and anti-abuse rules for an Offer."""
    now = now_ist or ist_now_dt()

    if not offer.is_active or str(offer.status).lower() not in ("active",):
        return False, f"Coupon {offer.code} is currently not active."
    if str(offer.approval_status).upper() != "APPROVED":
        return False, f"Coupon {offer.code} has not been approved yet."

    campaign = None
    if offer.campaign_id:
        campaign = db.query(OfferCampaign).filter(OfferCampaign.id == offer.campaign_id).first()
        if not campaign or str(campaign.status).lower() not in ("active", "approved"):
            return False, "This promotional campaign is currently paused or inactive."
        if campaign.starts_at and now < campaign.starts_at:
            return False, "This campaign has not started yet."
        if campaign.ends_at and now > campaign.ends_at:
            return False, "This campaign has expired."

    if offer.starts_at and now < offer.starts_at:
        return False, f"Coupon {offer.code} is not valid until {offer.starts_at.strftime('%d %b %Y %I:%M %p')}."
    if offer.ends_at and now > offer.ends_at:
        return False, f"Coupon {offer.code} has expired."

    # Day & time-of-day window restrictions
    if offer.allowed_days:
        days_map = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
        today_short = days_map[now.weekday()]
        allowed_norm = [d.strip().lower()[:3] for d in offer.allowed_days.split(",") if d.strip()]
        if allowed_norm and today_short not in allowed_norm:
            return False, f"Coupon {offer.code} is valid only on {offer.allowed_days}."

    if offer.allowed_start_hour and offer.allowed_end_hour:
        hhmm = now.strftime("%H:%M")
        if hhmm < offer.allowed_start_hour.strip() or hhmm > offer.allowed_end_hour.strip():
            return False, f"Coupon {offer.code} is valid only between {offer.allowed_start_hour} and {offer.allowed_end_hour}."

    if offer.target_hospital_id is not None and hospital_id is not None:
        if int(offer.target_hospital_id) != int(hospital_id):
            return False, f"Coupon {offer.code} is valid only at its designated partner hospital."
    elif offer.target_hospital_id is not None and hospital_id is None:
        return False, f"Coupon {offer.code} requires selecting its participating hospital."

    target_bid = getattr(offer, "target_branch_id", None)
    if target_bid is not None:
        eff_branch_id = branch_id
        matched_via_assignment = False
        if eff_branch_id is None and doctor_id is not None:
            doc_obj = db.query(Doctor.branch_id).filter(Doctor.id == int(doctor_id)).first()
            if doc_obj and doc_obj[0] is not None and int(doc_obj[0]) == int(target_bid):
                eff_branch_id = doc_obj[0]
            else:
                from models import DoctorBranchAssignment
                assign_row = db.query(DoctorBranchAssignment.branch_id).filter(
                    DoctorBranchAssignment.doctor_id == int(doctor_id),
                    DoctorBranchAssignment.branch_id == int(target_bid),
                    DoctorBranchAssignment.is_active == True,
                ).first()
                if assign_row:
                    eff_branch_id = assign_row[0]
                    matched_via_assignment = True
                elif doc_obj:
                    eff_branch_id = doc_obj[0]
        if eff_branch_id is None:
            return False, f"Coupon {offer.code} requires selecting its participating branch."
        if not matched_via_assignment and int(target_bid) != int(eff_branch_id):
            return False, f"Coupon {offer.code} is valid only at its designated hospital branch."

    if offer.target_doctor_id is not None and doctor_id is not None:
        if int(offer.target_doctor_id) != int(doctor_id):
            return False, f"Coupon {offer.code} is valid only for the designated specialist doctor."
    elif offer.target_doctor_id is not None and doctor_id is None:
        return False, f"Coupon {offer.code} requires selecting the participating doctor."

    min_amt = q_dec(offer.min_consultation_amount)
    if original_consultation < min_amt:
        return False, f"Minimum consultation amount of ₹{min_amt} required to apply {offer.code}."

    if offer.total_redemption_limit is not None:
        total_used = int(offer.total_redeemed_count or 0) + int(offer.total_reserved_count or 0)
        if total_used >= int(offer.total_redemption_limit):
            return False, f"Coupon {offer.code} has reached its total redemption limit."

    # Patient-level checks (anti-abuse: new-patient, first-booking, self-referral, per-patient limit)
    if patient_id is not None:
        if offer.referral_owner_patient_id is not None and int(offer.referral_owner_patient_id) == int(patient_id):
            return False, "Self-referral coupon usage is not allowed."

        if offer.new_patient_only or offer.first_booking_only:
            prior_tokens = (
                db.query(func.count(Token.id))
                .filter(
                    Token.patient_id == patient_id,
                    func.lower(func.coalesce(Token.status, "")) != "cancelled",
                    func.lower(func.coalesce(Token.payment_status, "")) != "refunded",
                )
                .scalar()
                or 0
            )
            if prior_tokens > 0:
                return False, f"Coupon {offer.code} is valid only on a patient's first booking."

        if offer.first_booking_only:
            prior_first_redemptions = (
                db.query(func.count(OfferRedemption.id))
                .join(Offer, Offer.id == OfferRedemption.offer_id)
                .filter(
                    OfferRedemption.patient_id == patient_id,
                    Offer.first_booking_only == True,
                    OfferRedemption.status.in_(["RESERVED", "CONFIRMED"]),
                )
                .scalar()
                or 0
            )
            if prior_first_redemptions > 0:
                return False, "First-booking offer has already been used for your account."

        usage = (
            db.query(OfferUsageLimit)
            .filter(
                OfferUsageLimit.offer_id == offer.id,
                OfferUsageLimit.patient_id == patient_id,
            )
            .first()
        )
        used_by_patient = (int(usage.confirmed_count or 0) + int(usage.reserved_count or 0)) if usage else 0
        if used_by_patient >= int(offer.per_patient_limit or 1):
            return False, f"You have already reached the usage limit ({offer.per_patient_limit}) for coupon {offer.code}."

    # Campaign budget validation
    if campaign and q_dec(campaign.budget_limit) > ZERO:
        calc_preview = compute_offer_financial_breakdown(db, original_consultation, offer, ZERO, ZERO)
        projected = q_dec(campaign.budget_spent) + q_dec(campaign.budget_reserved) + calc_preview["total_discount"]
        if projected > q_dec(campaign.budget_limit):
            return False, f"Campaign budget for {offer.code} has been exhausted."

    return True, "Eligible"


def reserve_offer_redemption(
    db: Session,
    coupon_code: str,
    patient_id: int,
    hospital_id: int,
    doctor_id: Optional[int],
    original_consultation: Decimal,
    platform_fee: Decimal,
    commission_percentage: Decimal,
    cashfree_order_id: str,
    idempotency_key: Optional[str] = None,
    branch_id: Optional[int] = None,
) -> Tuple[Optional[OfferRedemption], Dict[str, Any]]:
    """
    Transaction-safe coupon reservation with PostgreSQL row locking (FOR UPDATE).
    Prevents concurrent over-redemption, budget overruns, and duplicate bookings.
    """
    code_norm = (coupon_code or "").strip().upper()
    if not code_norm:
        raise ValueError("Coupon code cannot be empty.")

    if idempotency_key:
        existing_idem = db.query(OfferRedemption).filter(OfferRedemption.idempotency_key == idempotency_key).first()
        if existing_idem and existing_idem.status in ("RESERVED", "CONFIRMED"):
            off = db.query(Offer).filter(Offer.id == existing_idem.offer_id).first()
            fin = compute_offer_financial_breakdown(db, original_consultation, off, platform_fee, commission_percentage)
            return existing_idem, fin

    # Release any stale expired reservations first
    expire_stale_reservations(db)

    # SQLite ignores SELECT ... FOR UPDATE; acquire an immediate write lock before reading offer counters
    if getattr(getattr(db.bind, "dialect", None), "name", "") == "sqlite":
        db.execute(
            text("UPDATE offers SET total_reserved_count = COALESCE(total_reserved_count, 0) WHERE UPPER(code) = :c"),
            {"c": code_norm},
        )
        db.expire_all()

    # Lock Offer row FOR UPDATE
    offer = (
        db.query(Offer)
        .filter(func.upper(Offer.code) == code_norm)
        .with_for_update()
        .first()
    )
    if not offer:
        raise ValueError(f"Coupon '{code_norm}' does not exist.")

    if offer.campaign_id:
        db.query(OfferCampaign).filter(OfferCampaign.id == offer.campaign_id).with_for_update().first()

    # Lock or initialize OfferUsageLimit row cleanly
    usage = (
        db.query(OfferUsageLimit)
        .filter(
            OfferUsageLimit.offer_id == offer.id,
            OfferUsageLimit.patient_id == patient_id,
        )
        .with_for_update()
        .first()
    )
    if not usage:
        try:
            sp = db.begin_nested()
            usage = OfferUsageLimit(
                offer_id=offer.id,
                patient_id=patient_id,
                reserved_count=0,
                confirmed_count=0,
            )
            db.add(usage)
            db.flush()
            sp.commit()
        except IntegrityError:
            sp.rollback()
            usage = (
                db.query(OfferUsageLimit)
                .filter(
                    OfferUsageLimit.offer_id == offer.id,
                    OfferUsageLimit.patient_id == patient_id,
                )
                .with_for_update()
                .first()
            )

    resolved_branch_id = branch_id
    if resolved_branch_id is None and doctor_id is not None:
        target_bid = getattr(offer, "target_branch_id", None)
        if target_bid is not None:
            from models import DoctorBranchAssignment
            assign_row = db.query(DoctorBranchAssignment.branch_id).filter(
                DoctorBranchAssignment.doctor_id == int(doctor_id),
                DoctorBranchAssignment.branch_id == int(target_bid),
                DoctorBranchAssignment.is_active == True,
            ).first()
            if assign_row:
                resolved_branch_id = assign_row[0]
        if resolved_branch_id is None:
            doc_row = db.query(Doctor.branch_id).filter(Doctor.id == int(doctor_id)).first()
            if doc_row:
                resolved_branch_id = doc_row[0]

    ok, reason = validate_offer_eligibility(
        db=db,
        offer=offer,
        patient_id=patient_id,
        hospital_id=hospital_id,
        doctor_id=doctor_id,
        original_consultation=original_consultation,
        branch_id=resolved_branch_id,
    )
    if not ok:
        raise ValueError(reason)

    fin = compute_offer_financial_breakdown(
        db=db,
        original_consultation=original_consultation,
        offer=offer,
        platform_fee=platform_fee,
        commission_percentage=commission_percentage,
    )

    now = datetime.utcnow()
    red = OfferRedemption(
        offer_id=offer.id,
        campaign_id=offer.campaign_id,
        coupon_code=offer.code,
        patient_id=patient_id,
        hospital_id=hospital_id,
        branch_id=resolved_branch_id,
        doctor_id=doctor_id,
        cashfree_order_id=cashfree_order_id,
        idempotency_key=idempotency_key or f"ord_{cashfree_order_id}_{offer.code}",
        status="RESERVED",
        original_consultation_amount=fin["original_consultation_amount"],
        hospital_discount=fin["hospital_discount"],
        platform_discount=fin["platform_discount"],
        bank_discount=fin["bank_discount"],
        total_discount=fin["total_discount"],
        payable_consultation_amount=fin["payable_consultation_amount"],
        platform_fee=fin["platform_fee"],
        gst_amount=fin["gst_amount"],
        gateway_fee_amount=fin["gateway_fee_amount"],
        final_payable_amount=fin["final_payable_amount"],
        commission_basis=fin["commission_basis"],
        commission_basis_amount=fin["commission_basis_amount"],
        commission_percentage=fin["commission_percentage"],
        commission_amount=fin["commission_amount"],
        hospital_settlement_amount=fin["hospital_settlement_amount"],
        reserved_at=now,
        expires_at=now + timedelta(minutes=RESERVATION_TTL_MINUTES),
    )
    db.add(red)
    db.flush()

    offer.total_reserved_count = int(offer.total_reserved_count or 0) + 1
    if usage:
        usage.reserved_count = int(usage.reserved_count or 0) + 1
        usage.last_used_at = now
    if offer.campaign_id:
        camp = db.query(OfferCampaign).filter(OfferCampaign.id == offer.campaign_id).first()
        if camp:
            camp.budget_reserved = q_dec(camp.budget_reserved) + fin["total_discount"]

    db.add(
        DiscountLedger(
            entry_type="DISCOUNT_RESERVATION",
            funding_source=fin["funding_model"] if fin["funding_model"] in ("platform", "hospital", "bank") else "platform",
            debit_amount=fin["total_discount"],
            credit_amount=ZERO,
                offer_id=offer.id,
                campaign_id=offer.campaign_id,
                redemption_id=red.id,
                hospital_id=hospital_id,
                branch_id=resolved_branch_id,
                patient_id=patient_id,
            cashfree_order_id=cashfree_order_id,
            description=f"Reserved coupon {offer.code} (₹{fin['total_discount']}) for order {cashfree_order_id}",
            created_by=f"patient:{patient_id}",
        )
    )
    db.flush()
    return red, fin


def confirm_offer_redemption(
    db: Session,
    cashfree_order_id: str,
    token: Token,
) -> Optional[OfferRedemption]:
    """
    Confirms a RESERVED offer redemption upon server-verified payment,
    writes immutable funding-split DiscountLedger entries, and notifies if budget exhausts.
    """
    red = (
        db.query(OfferRedemption)
        .filter(OfferRedemption.cashfree_order_id == cashfree_order_id)
        .with_for_update()
        .first()
    )
    if not red:
        return None
    if red.status == "CONFIRMED":
        if not red.token_id:
            red.token_id = token.id
        return red

    now = datetime.utcnow()
    red.status = "CONFIRMED"
    red.token_id = token.id
    red.confirmed_at = now

    offer = db.query(Offer).filter(Offer.id == red.offer_id).with_for_update().first()
    if offer:
        offer.total_reserved_count = max(0, int(offer.total_reserved_count or 0) - 1)
        offer.total_redeemed_count = int(offer.total_redeemed_count or 0) + 1
        if offer.total_redemption_limit and offer.total_redeemed_count >= offer.total_redemption_limit:
            offer.status = "exhausted"
            offer.is_active = False

    usage = (
        db.query(OfferUsageLimit)
        .filter(
            OfferUsageLimit.offer_id == red.offer_id,
            OfferUsageLimit.patient_id == red.patient_id,
        )
        .with_for_update()
        .first()
    )
    if usage:
        usage.reserved_count = max(0, int(usage.reserved_count or 0) - 1)
        usage.confirmed_count = int(usage.confirmed_count or 0) + 1
        usage.last_used_at = now

    if red.campaign_id:
        camp = db.query(OfferCampaign).filter(OfferCampaign.id == red.campaign_id).with_for_update().first()
        if camp:
            camp.budget_reserved = max(ZERO, q_dec(camp.budget_reserved) - q_dec(red.total_discount))
            camp.budget_spent = q_dec(camp.budget_spent) + q_dec(red.total_discount)
            if q_dec(camp.budget_limit) > ZERO and camp.budget_spent >= q_dec(camp.budget_limit):
                camp.status = "expired"
                create_offer_notification(
                    db=db,
                    recipient_role="admin",
                    recipient_id=None,
                    event_type="budget_exhausted",
                    title=f"Campaign Budget Exhausted: {camp.name}",
                    message=f"Campaign '{camp.name}' reached its budget limit of ₹{camp.budget_limit}.",
                    campaign_id=camp.id,
                    offer_id=red.offer_id,
                )
                if camp.owner_hospital_id:
                    create_offer_notification(
                        db=db,
                        recipient_role="hospital",
                        recipient_id=camp.owner_hospital_id,
                        event_type="budget_exhausted",
                        title=f"Campaign Budget Exhausted: {camp.name}",
                        message=f"Your campaign '{camp.name}' has used 100% of its ₹{camp.budget_limit} budget.",
                        campaign_id=camp.id,
                        offer_id=red.offer_id,
                    )

    # Populate Token snapshot columns cleanly
    token.offer_id = red.offer_id
    token.coupon_code = red.coupon_code
    token.original_consultation_fee = red.original_consultation_amount
    token.hospital_discount = red.hospital_discount
    token.platform_discount = red.platform_discount
    token.bank_discount = red.bank_discount
    token.total_discount = red.total_discount
    token.commission_basis = red.commission_basis
    token.commission_percentage = red.commission_percentage
    token.commission_amount = red.commission_amount
    token.hospital_amount = red.hospital_settlement_amount

    # Write immutable funding entries
    if q_dec(red.platform_discount) > ZERO:
        db.add(
            DiscountLedger(
                entry_type="PLATFORM_EXPENSE",
                funding_source="platform",
                debit_amount=q_dec(red.platform_discount),
                credit_amount=ZERO,
                offer_id=red.offer_id,
                campaign_id=red.campaign_id,
                redemption_id=red.id,
                token_id=token.id,
                hospital_id=red.hospital_id,
                patient_id=red.patient_id,
                cashfree_order_id=cashfree_order_id,
                description=f"Platform-funded discount for {red.coupon_code} (Token #{token.token_number})",
                created_by="payment_verify",
            )
        )
    if q_dec(red.hospital_discount) > ZERO:
        db.add(
            DiscountLedger(
                entry_type="HOSPITAL_CONTRIBUTION",
                funding_source="hospital",
                debit_amount=q_dec(red.hospital_discount),
                credit_amount=ZERO,
                offer_id=red.offer_id,
                campaign_id=red.campaign_id,
                redemption_id=red.id,
                token_id=token.id,
                hospital_id=red.hospital_id,
                patient_id=red.patient_id,
                cashfree_order_id=cashfree_order_id,
                description=f"Hospital-funded discount for {red.coupon_code} (Token #{token.token_number})",
                created_by="payment_verify",
            )
        )
    if q_dec(red.bank_discount) > ZERO:
        spon = (
            db.query(SponsorshipRecord)
            .filter(or_(SponsorshipRecord.offer_id == red.offer_id, SponsorshipRecord.campaign_id == red.campaign_id))
            .first()
        )
        is_verified = bool(spon and str(spon.verification_status).upper() in ("VERIFIED", "RECONCILED"))
        if spon and not is_verified:
            spon.receivable_amount = q_dec(spon.receivable_amount) + q_dec(red.bank_discount)
        db.add(
            DiscountLedger(
                entry_type="BANK_SPONSORED" if is_verified else "BANK_RECEIVABLE",
                funding_source="bank",
                debit_amount=q_dec(red.bank_discount),
                credit_amount=ZERO,
                offer_id=red.offer_id,
                campaign_id=red.campaign_id,
                redemption_id=red.id,
                token_id=token.id,
                hospital_id=red.hospital_id,
                patient_id=red.patient_id,
                cashfree_order_id=cashfree_order_id,
                description=(
                    f"Bank-sponsored verified discount ({red.coupon_code})"
                    if is_verified
                    else f"Bank sponsorship receivable accrued ({red.coupon_code}) - awaiting verification"
                ),
                created_by="payment_verify",
            )
        )

    create_offer_notification(
        db=db,
        recipient_role="patient",
        recipient_id=red.patient_id,
        event_type="coupon_redeemed",
        title=f"Saved ₹{red.total_discount} with {red.coupon_code}!",
        message=f"Coupon {red.coupon_code} confirmed for Token #{token.token_number}. Payable: ₹{red.final_payable_amount}.",
        offer_id=red.offer_id,
        campaign_id=red.campaign_id,
    )
    return red


def release_offer_redemption(
    db: Session,
    cashfree_order_id: Optional[str] = None,
    redemption_id: Optional[int] = None,
    reason: str = "Released by checkout",
) -> Optional[OfferRedemption]:
    """Releases an active RESERVED coupon back to pool & budget without mutating CONFIRMED rows."""
    q = db.query(OfferRedemption)
    if redemption_id is not None:
        q = q.filter(OfferRedemption.id == redemption_id)
    elif cashfree_order_id:
        q = q.filter(OfferRedemption.cashfree_order_id == cashfree_order_id)
    else:
        return None

    red = q.with_for_update().first()
    if not red or red.status != "RESERVED":
        return red

    now = datetime.utcnow()
    red.status = "RELEASED"
    red.released_at = now

    offer = db.query(Offer).filter(Offer.id == red.offer_id).with_for_update().first()
    if offer and (offer.total_reserved_count or 0) > 0:
        offer.total_reserved_count = max(0, int(offer.total_reserved_count) - 1)

    usage = (
        db.query(OfferUsageLimit)
        .filter(
            OfferUsageLimit.offer_id == red.offer_id,
            OfferUsageLimit.patient_id == red.patient_id,
        )
        .with_for_update()
        .first()
    )
    if usage and (usage.reserved_count or 0) > 0:
        usage.reserved_count = max(0, int(usage.reserved_count) - 1)

    if red.campaign_id:
        camp = db.query(OfferCampaign).filter(OfferCampaign.id == red.campaign_id).with_for_update().first()
        if camp:
            camp.budget_reserved = max(ZERO, q_dec(camp.budget_reserved) - q_dec(red.total_discount))

    db.add(
        DiscountLedger(
            entry_type="DISCOUNT_RESERVATION",
            funding_source="platform",
            debit_amount=ZERO,
            credit_amount=q_dec(red.total_discount),
            offer_id=red.offer_id,
            campaign_id=red.campaign_id,
            redemption_id=red.id,
            hospital_id=red.hospital_id,
            patient_id=red.patient_id,
            cashfree_order_id=red.cashfree_order_id,
            is_reversal=True,
            description=f"Reservation released: {reason}",
            created_by="checkout_release",
        )
    )
    return red


def refund_offer_redemption(
    db: Session,
    token: Token,
    refund_amount: Decimal,
    reason: str = "Booking cancelled / refunded",
) -> Optional[OfferRedemption]:
    """
    Appends immutable REFUND_REVERSAL compensating entries to DiscountLedger
    when a booking with a confirmed coupon is refunded.
    """
    red = (
        db.query(OfferRedemption)
        .filter(
            or_(
                OfferRedemption.token_id == token.id,
                OfferRedemption.cashfree_order_id == token.cashfree_order_id,
            )
        )
        .with_for_update()
        .first()
    )
    if not red:
        return None
    if red.status == "REFUNDED":
        return red
    if red.status == "RESERVED":
        return release_offer_redemption(db, redemption_id=red.id, reason=reason)

    now = datetime.utcnow()
    red.status = "REFUNDED"
    red.refund_amount = min(q_dec(refund_amount), q_dec(red.final_payable_amount))
    red.refunded_at = now

    if red.campaign_id:
        camp = db.query(OfferCampaign).filter(OfferCampaign.id == red.campaign_id).with_for_update().first()
        if camp:
            camp.budget_spent = max(ZERO, q_dec(camp.budget_spent) - q_dec(red.total_discount))

    for src, amt in (
        ("platform", q_dec(red.platform_discount)),
        ("hospital", q_dec(red.hospital_discount)),
        ("bank", q_dec(red.bank_discount)),
    ):
        if amt > ZERO:
            db.add(
                DiscountLedger(
                    entry_type="REFUND_REVERSAL",
                    funding_source=src,
                    debit_amount=ZERO,
                    credit_amount=amt,
                    offer_id=red.offer_id,
                    campaign_id=red.campaign_id,
                    redemption_id=red.id,
                    token_id=token.id,
                    hospital_id=red.hospital_id,
                    patient_id=red.patient_id,
                    cashfree_order_id=red.cashfree_order_id,
                    is_reversal=True,
                    description=f"Refund reversal for {red.coupon_code} (Token #{token.token_number}): {reason}",
                    created_by="refund_engine",
                )
            )
    return red


def offer_to_dict(
    offer: Offer,
    campaign: Optional[OfferCampaign] = None,
    hospital_name: Optional[str] = None,
    doctor_name: Optional[str] = None,
    branch_name: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "id": offer.id,
        "campaign_id": offer.campaign_id,
        "campaign_name": campaign.name if campaign else None,
        "campaign_type": campaign.campaign_type if campaign else "promotional",
        "code": offer.code,
        "title": offer.title,
        "description": offer.description,
        "discount_type": offer.discount_type,
        "discount_value": float(offer.discount_value or 0),
        "max_discount_amount": float(offer.max_discount_amount) if offer.max_discount_amount is not None else None,
        "min_consultation_amount": float(offer.min_consultation_amount or 0),
        "funding_model": offer.funding_model,
        "hospital_share_pct": float(offer.hospital_share_pct or 0),
        "platform_share_pct": float(offer.platform_share_pct or 0),
        "bank_share_pct": float(offer.bank_share_pct or 0),
        "target_hospital_id": offer.target_hospital_id,
        "target_hospital_name": hospital_name,
        "target_branch_id": getattr(offer, "target_branch_id", None),
        "target_branch_name": branch_name,
        "target_doctor_id": offer.target_doctor_id,
        "target_doctor_name": doctor_name,
        "new_patient_only": bool(offer.new_patient_only),
        "first_booking_only": bool(offer.first_booking_only),
        "per_patient_limit": int(offer.per_patient_limit or 1),
        "total_redemption_limit": offer.total_redemption_limit,
        "total_redeemed_count": int(offer.total_redeemed_count or 0),
        "total_reserved_count": int(offer.total_reserved_count or 0),
        "referral_owner_patient_id": offer.referral_owner_patient_id,
        "allowed_days": offer.allowed_days,
        "allowed_start_hour": offer.allowed_start_hour,
        "allowed_end_hour": offer.allowed_end_hour,
        "starts_at": offer.starts_at.isoformat() if offer.starts_at else None,
        "ends_at": offer.ends_at.isoformat() if offer.ends_at else None,
        "status": offer.status,
        "is_active": bool(offer.is_active),
        "approval_status": offer.approval_status,
        "requires_admin_confirmation": bool(offer.requires_admin_confirmation),
        "created_by_role": offer.created_by_role,
        "budget_limit": float(campaign.budget_limit) if campaign else 0.0,
        "budget_spent": float(campaign.budget_spent) if campaign else 0.0,
        "budget_reserved": float(campaign.budget_reserved) if campaign else 0.0,
        "created_at": offer.created_at.isoformat() if offer.created_at else None,
    }
