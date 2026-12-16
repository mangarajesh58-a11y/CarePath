from datetime import datetime, date

from sqlalchemy import (
    Column,
    Integer,
    Float,
    String,
    Text,
    Boolean,
    Date,
    DateTime,
    UniqueConstraint,
    ForeignKey,
    Numeric,
    Index,
    LargeBinary,
)

from sqlalchemy.orm import deferred, validates

from database import Base


class Patient(Base):
    __tablename__ = "patients"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=False, unique=True, index=True)
    phone = Column(String(50), nullable=True, unique=True)
    password = Column(String(255), nullable=False)
    google_id = Column(String(255), nullable=True)
    age = Column(Integer, nullable=True)
    date_of_birth = Column(Date, nullable=True)
    gender = Column(String(50), nullable=True)
    blood_group = Column(String(20), nullable=True)
    address = Column(Text, nullable=True)
    emergency_contact = Column(String(50), nullable=True)
    profile_photo_url = Column(Text, nullable=True)
    is_verified = Column(Boolean, default=False, nullable=False)
    verification_method = Column(String(40), nullable=True)
    referred_by_code = Column(String(40), nullable=True, index=True)
    wallet_balance = Column(Numeric(12, 2), default=0.00, nullable=False)
    promo_credit_balance = Column(Numeric(12, 2), default=0.00, nullable=False)
    account_status = Column(String(30), default="ACTIVE", nullable=False, index=True)  # ACTIVE, SUSPENDED
    created_at = Column(DateTime, default=datetime.utcnow)


class Hospital(Base):
    __tablename__ = "hospitals"

    __table_args__ = (
        Index("idx_hospitals_discovery", "approval_status", "is_published", "is_deleted"),
        Index("idx_hospitals_city_discovery", "city", "approval_status", "is_published", "is_deleted"),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, nullable=True, index=True)

    # Basic information
    name = Column(String(255), nullable=False)
    email = Column(String(255), nullable=False, unique=True, index=True)
    phone = Column(String(50), nullable=True)
    city = Column(String(255), nullable=True)
    address = Column(Text, nullable=True)
    description = Column(Text, nullable=True)
    image_url = Column(String(500), nullable=True)

    # Registration and license
    registration_number = Column(String(255), nullable=True)
    issuing_authority = Column(String(255), nullable=True)
    license_expiry_date = Column(Date, nullable=True)
    license_certificate = Column(String(500), nullable=True)
    certificate_original_name = Column(String(500), nullable=True)
    certificate_content_type = Column(String(100), nullable=True)
    certificate_uploaded_at = Column(DateTime, nullable=True)
    certificate_verification_status = Column(
        String(30), default="PENDING", nullable=False
    )
    license_id = Column(String(255), nullable=True)
    certificate_base64 = deferred(Column(Text, nullable=True))
    photo_base64 = deferred(Column(Text, nullable=True))

    # Login
    password = Column(String(255), nullable=True, default="")
    google_id = Column(String(255), nullable=True)

    # Location
    latitude = Column(String(50), nullable=True)
    longitude = Column(String(50), nullable=True)

    # Token fee (Indian rupees)
    token_fee = Column(Integer, default=0, nullable=False)

    # Approval and publishing
    approval_status = Column(
        String(30), default="PENDING", nullable=False
    )
    rejection_reason = Column(Text, nullable=True)
    is_published = Column(Boolean, default=False, nullable=False)

    # Hospital payment account
    payment_account_name = Column(String(255), nullable=True)
    payment_account_number = Column(String(100), nullable=True)
    payment_ifsc = Column(String(30), nullable=True)
    payment_upi = Column(String(100), nullable=True)
    payment_account_status = Column(
        String(30), default="NOT_ADDED", nullable=True
    )

    # Razorpay linked account
    razorpay_account_id = Column(String(255), nullable=True)

    # Cashfree Easy Split vendor
    cashfree_vendor_id = Column(
        String(255), nullable=True, unique=True
    )

    # Operating hours (default 09:00 to 21:00)
    opening_time = Column(String(10), default="09:00", nullable=True)
    closing_time = Column(String(10), default="21:00", nullable=True)

    # Daily OPD Break Timing (default afternoon lunch break 13:00 to 14:00)
    break_start_time = Column(String(10), default="13:00", nullable=True)
    break_end_time = Column(String(10), default="14:00", nullable=True)

    # Daily patient capacity limit and emergency ambulance
    daily_token_limit = Column(Integer, default=100, nullable=True)
    ambulance_phone = Column(String(50), nullable=True)

    # Soft deletion / deactivation
    is_deleted = Column(Boolean, default=False, nullable=False, index=True)
    deleted_at = Column(DateTime, nullable=True)
    deleted_by = Column(String(255), nullable=True)
    deletion_reason = Column(Text, nullable=True)

    # Account status & closure lifecycle: ACTIVE, DELETION_REQUESTED, SUSPENDED, DEACTIVATED
    account_status = Column(String(30), default="ACTIVE", nullable=False, index=True)
    deactivated_at = Column(DateTime, nullable=True)
    deactivated_by = Column(String(255), nullable=True)
    closure_reason = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)


class Doctor(Base):
    __tablename__ = "doctors"

    __table_args__ = (
        Index("ix_doctors_hosp_dept", "hospital_id", "department"),
        Index("idx_doctors_hosp_avail", "hospital_id", "is_available"),
    )

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, nullable=False, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    doctor_profile_id = Column(Integer, ForeignKey("organization_doctor_profiles.id", ondelete="SET NULL"), nullable=True, index=True)

    name = Column(String(255), nullable=False)
    department = Column(String(255), nullable=False)
    specialization = Column(String(255), nullable=True)
    experience = Column(String(100), nullable=True)
    image_url = Column(String(500), nullable=True)
    photo_base64 = deferred(Column(Text, nullable=True))
    room_number = Column(String(50), nullable=True)
    daily_token_limit = Column(Integer, default=50, nullable=True)
    token_fee = Column(Integer, default=50, nullable=True)

    # Legacy doctor availability fields
    # Retained for backward compatibility.
    available_days = Column(String(255), nullable=True)
    start_time = Column(String(10), nullable=True)
    end_time = Column(String(10), nullable=True)
    is_available = Column(Boolean, default=True, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow)


class DoctorWeeklySchedule(Base):
    __tablename__ = "doctor_weekly_schedules"

    __table_args__ = (
        UniqueConstraint(
            "doctor_id",
            "weekday",
            name="uq_doctor_weekly_schedule_day",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(Integer, nullable=False, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)

    # Monday = 0, Tuesday = 1 ... Sunday = 6
    weekday = Column(Integer, nullable=False)

    start_time = Column(String(10), nullable=True)
    end_time = Column(String(10), nullable=True)

    # One daily break
    break_start = Column(String(10), nullable=True)
    break_end = Column(String(10), nullable=True)

    # Consultation duration in minutes
    consultation_minutes = Column(
        Integer, default=7, nullable=False
    )

    is_working = Column(Boolean, default=True, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow)


class DoctorScheduleException(Base):
    __tablename__ = "doctor_schedule_exceptions"

    __table_args__ = (
        UniqueConstraint(
            "doctor_id",
            "exception_date",
            name="uq_doctor_schedule_exception_date",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(Integer, nullable=False, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)

    exception_date = Column(Date, nullable=False, index=True)

    # True means doctor is unavailable for the entire date.
    is_closed = Column(Boolean, default=False, nullable=False)

    # Temporary working hours
    start_time = Column(String(10), nullable=True)
    end_time = Column(String(10), nullable=True)

    # Temporary break
    break_start = Column(String(10), nullable=True)
    break_end = Column(String(10), nullable=True)

    # Optional temporary consultation duration
    consultation_minutes = Column(Integer, nullable=True)

    reason = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)


class Token(Base):
    __tablename__ = "tokens"

    __table_args__ = (
        Index("idx_tokens_hosp_date_status", "hospital_id", "appointment_date", "status"),
        Index("idx_tokens_hosp_date_doctor", "hospital_id", "appointment_date", "doctor_id"),
        Index("idx_tokens_hosp_date_doc_status", "hospital_id", "appointment_date", "doctor_id", "status"),
        Index("idx_tokens_patient_status", "patient_id", "status"),
        Index("idx_tokens_hosp_id", "hospital_id", "id"),
        Index("idx_tokens_hosp_appt_date", "hospital_id", "appointment_date"),
        Index("idx_tokens_hosp_booking", "hospital_id", "booking_type", "payment_status", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, nullable=True, index=True)
    patient_name = Column(String(255), nullable=False)
    patient_email = Column(String(255), nullable=True)
    patient_phone = Column(String(50), nullable=True)
    booking_for = Column(String(50), default="self", nullable=True)
    patient_age = Column(Integer, nullable=True)
    patient_gender = Column(String(20), nullable=True)
    hospital = Column(String(255), nullable=False, index=True)
    hospital_id = Column(Integer, nullable=True, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    branch_name = Column(String(255), nullable=True)

    # Nullable to preserve compatibility with existing tokens.
    doctor_id = Column(Integer, nullable=True, index=True)

    department = Column(String(255), nullable=False)
    doctor = Column(String(255), nullable=False)
    room_number = Column(String(50), nullable=True)
    token_number = Column(Integer, nullable=False)
    appointment_date = Column(Date, nullable=False, index=True)

    # Platform
    platform = Column(String(100), default="Q-Arovia")

    booking_type = Column(
        String(20),
        default="ONLINE",
        nullable=False,
    )

    # Payment amounts in rupees
    token_fee = Column(Integer, default=0, nullable=False)
    platform_fee = Column(Integer, default=10, nullable=False)
    total_amount = Column(Integer, default=10, nullable=False)
    payment_status = Column(String(50), default="pending")

    # Dynamic Platform Fee, GST & Payment Gateway Fee Snapshots (Exact Paisa Decimal Arithmetic)
    hospital_token_fee = Column(Numeric(10, 2), default=0.00, nullable=True)
    gst_percentage = Column(Numeric(5, 2), default=18.00, nullable=True)
    gst_amount = Column(Numeric(10, 2), default=0.00, nullable=True)
    gateway_fee_percentage = Column(Numeric(5, 2), default=2.00, nullable=True)
    gateway_fee_gst = Column(Numeric(5, 2), default=18.00, nullable=True)
    gateway_fee_amount = Column(Numeric(10, 2), default=0.00, nullable=True)
    total_extra_fee = Column(Numeric(10, 2), default=0.00, nullable=True)
    final_amount = Column(Numeric(10, 2), default=0.00, nullable=True)
    fee_configuration_version = Column(Integer, default=1, nullable=True)

    # Platform Commission & Hospital Payout Tracking (Exact Paisa Decimal Arithmetic)
    commission_percentage = Column(Numeric(5, 2), default=0.00, nullable=True)
    commission_amount = Column(Numeric(10, 2), default=0.00, nullable=True)
    hospital_amount = Column(Numeric(10, 2), default=0.00, nullable=True)

    # Razorpay
    razorpay_order_id = Column(String(255), nullable=True)
    razorpay_payment_id = Column(String(255), nullable=True)
    razorpay_signature = Column(String(500), nullable=True)

    # Cashfree
    cashfree_order_id = Column(
        String(255), nullable=True, unique=True
    )
    cashfree_payment_id = Column(
        String(255), nullable=True, unique=True
    )
    refund_status = Column(String(50), nullable=True)
    refund_amount = Column(Numeric(10, 2), nullable=True)
    cashfree_refund_id = Column(String(255), nullable=True)

    # Token status
    status = Column(String(50), default="waiting")
    created_at = Column(DateTime, default=datetime.utcnow)

    # High-impact queue & prescription tracking
    called_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    diagnosis = Column(String(500), nullable=True)
    prescription = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)

    # Offers & Discounts Financial Snapshots (Decimal paisa precision)
    offer_id = Column(Integer, nullable=True, index=True)
    coupon_code = Column(String(64), nullable=True, index=True)
    original_consultation_fee = Column(Numeric(10, 2), nullable=True)
    hospital_discount = Column(Numeric(10, 2), default=0.00, nullable=True)
    platform_discount = Column(Numeric(10, 2), default=0.00, nullable=True)
    bank_discount = Column(Numeric(10, 2), default=0.00, nullable=True)
    total_discount = Column(Numeric(10, 2), default=0.00, nullable=True)
    commission_basis = Column(String(64), nullable=True)
    family_member_id = Column(Integer, nullable=True, index=True)

    @validates("appointment_date")
    def _coerce_appointment_date(self, _key, value):
        if isinstance(value, str):
            val = value.strip()
            if val:
                return date.fromisoformat(val[:10])
            return None
        return value


class Admin(Base):
    __tablename__ = "admins"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=True)
    email = Column(String(255), nullable=False, unique=True)
    password = Column(String(255), nullable=False)
    role = Column(String(40), default="superadmin", nullable=False)  # superadmin, ops_admin, finance_admin, support_admin
    permissions_json = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class RegistrationOTP(Base):
    __tablename__ = "registration_otps"

    id = Column(Integer, primary_key=True, index=True)

    # patient or hospital
    role = Column(String(20), nullable=False)

    # email or phone
    contact_method = Column(String(10), nullable=False)
    contact_value = Column(String(255), nullable=False, index=True)

    # Store a hash of the OTP, never the plain OTP
    otp_hash = Column(String(255), nullable=False)

    # Expiration and verification tracking
    expires_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, default=0, nullable=False)
    verified = Column(Boolean, default=False, nullable=False)

    created_at = Column(DateTime, default=datetime.utcnow)


class PlatformContact(Base):
    __tablename__ = "platform_contacts"

    id = Column(Integer, primary_key=True, index=True)
    business_name = Column(String(255), default="Q-Arovia Healthcare Technologies")
    support_email = Column(String(255), default="qaroviahealthcare@gmail.com")
    support_phone = Column(String(50), default="+91 98765 43210")
    operating_address = Column(Text, default="Bhubaneswar / Cuttack, Odisha, India - 751024")
    grievance_officer = Column(String(255), default="Rajesh Mangaraj")
    grievance_email = Column(String(255), default="qaroviahealthcare@gmail.com")
    working_hours = Column(String(100), default="Mon - Sat: 9:00 AM - 7:00 PM IST")
    platform_fee = Column(Integer, default=10, nullable=False)
    gst_percentage = Column(Numeric(5, 2), default=18.00, nullable=False)
    gateway_fee_percentage = Column(Numeric(5, 2), default=2.00, nullable=False)
    gateway_fee_gst = Column(Numeric(5, 2), default=18.00, nullable=False)
    gateway_fee_basis = Column(String(50), default="hospital_fee", nullable=False)
    pass_gateway_fee_to_patient = Column(Boolean, default=True, nullable=False)
    fee_configuration_version = Column(Integer, default=1, nullable=False)
    commission_percentage = Column(Numeric(5, 2), default=10.00, nullable=False)
    banner_ad_fee = Column(Float, default=999.0, nullable=False)
    video_ad_fee = Column(Float, default=1999.0, nullable=False)
    ad_duration_days = Column(Integer, default=30, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class PlatformFeeConfig(Base):
    __tablename__ = "platform_fee_configs"

    id = Column(Integer, primary_key=True, index=True)
    version = Column(Integer, default=1, index=True)
    platform_fee = Column(Numeric(10, 2), default=10.00, nullable=False)
    gst_percentage = Column(Numeric(5, 2), default=18.00, nullable=False)
    gateway_fee_percentage = Column(Numeric(5, 2), default=2.00, nullable=False)
    gateway_fee_gst = Column(Numeric(5, 2), default=18.00, nullable=False)
    gateway_fee_basis = Column(String(50), default="hospital_fee", nullable=False)
    pass_gateway_fee_to_patient = Column(Boolean, default=True, nullable=False)
    is_active = Column(Boolean, default=True, index=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class HospitalClosure(Base):
    __tablename__ = "hospital_closures"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, nullable=False, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    doctor_profile_id = Column(Integer, ForeignKey("organization_doctor_profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    closure_date = Column(Date, nullable=False, index=True)
    reason = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class HospitalAdvertisement(Base):
    __tablename__ = "hospital_advertisements"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, nullable=False, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(String(1000), nullable=True)
    image_url = Column(String(500), nullable=True)
    image_base64 = deferred(Column(Text, nullable=True))
    target_phone = Column(String(50), nullable=True)
    target_link = Column(String(500), nullable=True)
    amount_paid = Column(Float, default=999.0)
    ad_type = Column(String(50), default="banner", nullable=False)  # banner, video
    video_url = Column(String(500), nullable=True)
    video_duration_seconds = Column(Integer, nullable=True)
    fee_charged = Column(Float, nullable=True)
    payment_status = Column(String(50), default="pending", index=True)  # pending, paid, expired
    approval_status = Column(String(50), default="APPROVED", nullable=True, index=True)  # PENDING, APPROVED, REJECTED
    cashfree_order_id = Column(String(255), unique=True, index=True, nullable=True)
    cashfree_payment_id = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    activated_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True, index=True)



class SystemBroadcast(Base):
    __tablename__ = "system_broadcasts"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    banner_type = Column(String(50), default="warning", nullable=False)  # critical, warning, info, success
    target_audience = Column(String(50), default="all", nullable=False)  # all, patient, hospital
    is_active = Column(Boolean, default=True, index=True, nullable=False)
    is_dismissible = Column(Boolean, default=True, nullable=False)
    action_link = Column(String(500), nullable=True)
    action_label = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=True)


class HospitalDirectMessage(Base):
    __tablename__ = "hospital_direct_messages"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, nullable=False, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    doctor_profile_id = Column(Integer, ForeignKey("organization_doctor_profiles.id", ondelete="SET NULL"), nullable=True, index=True)
    sender_role = Column(String(50), nullable=False)  # 'admin', 'hospital', or 'patient'
    sender_name = Column(String(255), nullable=True)
    patient_phone = Column(String(50), nullable=True, index=True)
    patient_id = Column(Integer, nullable=True, index=True)
    reply_to_id = Column(Integer, nullable=True)
    subject = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    priority = Column(String(50), default="normal", nullable=False)  # 'normal', 'urgent', 'compliance'
    is_read = Column(Boolean, default=False, index=True, nullable=False)
    sent_via_email = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class HospitalSettlement(Base):
    __tablename__ = "hospital_settlements"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, nullable=False, index=True)
    amount = Column(Float, nullable=False)
    utr_reference = Column(String(255), nullable=False, index=True)
    bank_name = Column(String(255), nullable=True)
    account_number = Column(String(100), nullable=True)
    settlement_date = Column(Date, nullable=False)
    notes = Column(Text, nullable=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    admin_email = Column(String(255), nullable=False, index=True)
    action = Column(String(100), nullable=False, index=True)
    target_type = Column(String(50), nullable=True)
    target_id = Column(String(100), nullable=True)
    details = Column(Text, nullable=True)
    ip_address = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class UserPresence(Base):
    __tablename__ = "user_presences"

    __table_args__ = (
        Index("idx_user_presences_role_time", "user_role", "last_seen_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=True, index=True)
    user_role = Column(String(50), nullable=False, index=True)  # patient, hospital, admin, visitor
    user_name = Column(String(255), nullable=False)
    user_email = Column(String(255), nullable=True)
    user_phone = Column(String(50), nullable=True)
    current_page = Column(String(255), nullable=True)
    last_seen_at = Column(DateTime, default=datetime.utcnow, index=True)
    ip_address = Column(String(100), nullable=True)


class MedicalDocument(Base):
    __tablename__ = "medical_documents"

    id = Column(Integer, primary_key=True, index=True)
    token_id = Column(Integer, nullable=True, index=True)
    patient_id = Column(Integer, nullable=True, index=True)
    family_member_id = Column(Integer, nullable=True, index=True)
    hospital_id = Column(Integer, nullable=True, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    document_category = Column(String(40), default="consultation", nullable=True, index=True)  # medical_report, prescription, lab_report, scan, consultation
    title = Column(String(255), nullable=True)
    record_date = Column(Date, nullable=True, index=True)
    original_filename = Column(String(255), nullable=False)
    stored_filename = Column(String(255), nullable=False)
    file_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    storage_bucket = Column(String(120), nullable=True)
    storage_object_key = Column(String(500), nullable=True, index=True)
    file_sha256 = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class UserSession(Base):
    __tablename__ = "user_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    role = Column(String(32), nullable=False, index=True)  # patient, hospital, admin
    refresh_token_hash = Column(String(128), nullable=False, index=True)
    device_info = Column(String(255), nullable=True)
    ip_address = Column(String(64), nullable=True)
    is_revoked = Column(Boolean, default=False, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_active = Column(DateTime, default=datetime.utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)


class DistributedWSEvent(Base):
    __tablename__ = "ws_distributed_events"

    id = Column(Integer, primary_key=True, index=True)
    channel_type = Column(String(32), nullable=False, index=True)  # hospital, patient, admin, emergency
    target_id = Column(String(64), nullable=True, index=True)
    payload = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class HospitalAccountClosureRequest(Base):
    __tablename__ = "hospital_account_closure_requests"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, nullable=False, index=True)
    status = Column(String(30), default="PENDING", nullable=False, index=True)  # PENDING, APPROVED, REJECTED, CANCELLED
    reason = Column(Text, nullable=False)
    password_verified = Column(Boolean, default=True, nullable=False)
    affected_active_tokens = Column(Integer, default=0, nullable=False)
    admin_id = Column(Integer, nullable=True)
    admin_remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    reviewed_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


class HospitalBackup(Base):
    __tablename__ = "hospital_backups"

    id = Column(Integer, primary_key=True, index=True)
    backup_id = Column(String(64), unique=True, index=True, nullable=False)
    hospital_id = Column(Integer, nullable=False, index=True)
    hospital_name = Column(String(255), nullable=False)

    # Metadata
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    created_by = Column(String(255), nullable=False)
    deletion_reason = Column(Text, nullable=True)

    # Status: PENDING, COMPLETED, FAILED, RESTORED
    status = Column(String(50), default="COMPLETED", nullable=False, index=True)
    # Integrity: VERIFIED, CORRUPT
    integrity_status = Column(String(50), default="VERIFIED", nullable=False)

    # Details & Storage
    record_counts = Column(Text, nullable=True)  # JSON string of entity counts
    checksum_sha256 = Column(String(64), nullable=True)
    backup_version = Column(String(20), default="1.0.0", nullable=False)
    file_path = Column(String(500), nullable=True)
    storage_bucket = Column(String(120), nullable=True)
    storage_object_key = Column(String(500), nullable=True, index=True)
    file_size_bytes = Column(Integer, default=0, nullable=False)
    encrypted = Column(Boolean, default=False, nullable=False)
    manifest_data = Column(Text, nullable=True)  # JSON string with full manifest

    # Restoration tracking
    restored_at = Column(DateTime, nullable=True)
    restored_by = Column(String(255), nullable=True)

    # Permanent purge tracking
    is_purged = Column(Boolean, default=False, nullable=False, index=True)
    purged_at = Column(DateTime, nullable=True)
    purged_by = Column(String(255), nullable=True)


# ============================================================
# OFFERS & DISCOUNTS MANAGEMENT SYSTEM MODELS
# ============================================================


class OfferCampaign(Base):
    __tablename__ = "offer_campaigns"

    __table_args__ = (
        Index("idx_offer_campaigns_status_dates", "status", "starts_at", "ends_at"),
        Index("idx_offer_campaigns_owner_hosp", "owner_hospital_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    campaign_type = Column(String(50), default="promotional", nullable=False, index=True)
    funding_model = Column(String(30), default="platform", nullable=False, index=True)  # platform, hospital, joint, bank
    owner_role = Column(String(20), default="admin", nullable=False)  # admin, hospital
    owner_hospital_id = Column(Integer, nullable=True, index=True)
    owner_branch_id = Column(Integer, nullable=True, index=True)
    status = Column(String(30), default="active", nullable=False, index=True)  # draft, pending_approval, approved, active, paused, rejected, expired
    budget_limit = Column(Numeric(12, 2), default=0.00, nullable=False)
    budget_spent = Column(Numeric(12, 2), default=0.00, nullable=False)
    budget_reserved = Column(Numeric(12, 2), default=0.00, nullable=False)
    starts_at = Column(DateTime, nullable=True, index=True)
    ends_at = Column(DateTime, nullable=True, index=True)
    created_by = Column(String(255), nullable=True)
    approved_by = Column(String(255), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    rejection_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Offer(Base):
    __tablename__ = "offers"

    __table_args__ = (
        Index("idx_offers_active_window", "is_active", "approval_status", "starts_at", "ends_at"),
        Index("idx_offers_target_hosp_doc", "target_hospital_id", "target_doctor_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, nullable=True, index=True)
    code = Column(String(64), nullable=False, unique=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    discount_type = Column(String(20), default="fixed", nullable=False)  # fixed, percentage
    discount_value = Column(Numeric(10, 2), default=0.00, nullable=False)
    max_discount_amount = Column(Numeric(10, 2), nullable=True)
    min_consultation_amount = Column(Numeric(10, 2), default=0.00, nullable=False)

    funding_model = Column(String(30), default="platform", nullable=False, index=True)  # platform, hospital, joint, bank
    hospital_share_pct = Column(Numeric(5, 2), default=0.00, nullable=False)
    platform_share_pct = Column(Numeric(5, 2), default=100.00, nullable=False)
    bank_share_pct = Column(Numeric(5, 2), default=0.00, nullable=False)

    target_hospital_id = Column(Integer, nullable=True, index=True)
    target_branch_id = Column(Integer, nullable=True, index=True)
    target_doctor_id = Column(Integer, nullable=True, index=True)
    new_patient_only = Column(Boolean, default=False, nullable=False)
    first_booking_only = Column(Boolean, default=False, nullable=False)
    per_patient_limit = Column(Integer, default=1, nullable=False)
    total_redemption_limit = Column(Integer, nullable=True)
    total_redeemed_count = Column(Integer, default=0, nullable=False)
    total_reserved_count = Column(Integer, default=0, nullable=False)
    referral_owner_patient_id = Column(Integer, nullable=True, index=True)

    allowed_days = Column(String(120), nullable=True)
    allowed_start_hour = Column(String(10), nullable=True)
    allowed_end_hour = Column(String(10), nullable=True)
    starts_at = Column(DateTime, nullable=True, index=True)
    ends_at = Column(DateTime, nullable=True, index=True)

    status = Column(String(30), default="active", nullable=False, index=True)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    approval_status = Column(String(30), default="APPROVED", nullable=False, index=True)
    requires_admin_confirmation = Column(Boolean, default=False, nullable=False)
    created_by_role = Column(String(20), default="admin", nullable=False)
    created_by_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class OfferFunding(Base):
    __tablename__ = "offer_funding"

    id = Column(Integer, primary_key=True, index=True)
    offer_id = Column(Integer, nullable=False, unique=True, index=True)
    funding_model = Column(String(30), default="platform", nullable=False)
    platform_contribution_pct = Column(Numeric(5, 2), default=100.00, nullable=False)
    hospital_contribution_pct = Column(Numeric(5, 2), default=0.00, nullable=False)
    bank_contribution_pct = Column(Numeric(5, 2), default=0.00, nullable=False)
    platform_fixed_cap = Column(Numeric(12, 2), nullable=True)
    hospital_fixed_cap = Column(Numeric(12, 2), nullable=True)
    bank_fixed_cap = Column(Numeric(12, 2), nullable=True)
    hospital_authorized_by = Column(String(255), nullable=True)
    hospital_authorized_at = Column(DateTime, nullable=True)
    admin_approved_by = Column(String(255), nullable=True)
    admin_approved_at = Column(DateTime, nullable=True)
    high_value_confirmed = Column(Boolean, default=False, nullable=False)
    agreement_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SponsorshipRecord(Base):
    __tablename__ = "sponsorship_records"

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, nullable=True, index=True)
    offer_id = Column(Integer, nullable=True, index=True)
    bank_name = Column(String(255), nullable=False)
    external_campaign_id = Column(String(120), nullable=True, index=True)
    promised_amount = Column(Numeric(12, 2), default=0.00, nullable=False)
    verified_amount = Column(Numeric(12, 2), default=0.00, nullable=False)
    receivable_amount = Column(Numeric(12, 2), default=0.00, nullable=False)
    reconciled_amount = Column(Numeric(12, 2), default=0.00, nullable=False)
    verification_status = Column(String(30), default="UNVERIFIED", nullable=False, index=True)  # UNVERIFIED, VERIFIED, RECONCILED, DISPUTED
    verified_by = Column(String(255), nullable=True)
    verified_at = Column(DateTime, nullable=True)
    settlement_reference = Column(String(255), nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class OfferUsageLimit(Base):
    __tablename__ = "offer_usage_limits"

    __table_args__ = (
        UniqueConstraint("offer_id", "patient_id", name="uq_offer_usage_offer_patient"),
        Index("idx_offer_usage_patient", "patient_id", "offer_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    offer_id = Column(Integer, nullable=False, index=True)
    patient_id = Column(Integer, nullable=False, index=True)
    reserved_count = Column(Integer, default=0, nullable=False)
    confirmed_count = Column(Integer, default=0, nullable=False)
    last_used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class OfferRedemption(Base):
    __tablename__ = "offer_redemptions"

    __table_args__ = (
        Index("idx_redemptions_status_exp", "status", "expires_at"),
        Index("idx_redemptions_patient_status", "patient_id", "status"),
        Index("idx_redemptions_hosp_status", "hospital_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    offer_id = Column(Integer, nullable=False, index=True)
    campaign_id = Column(Integer, nullable=True, index=True)
    coupon_code = Column(String(64), nullable=False, index=True)
    patient_id = Column(Integer, nullable=False, index=True)
    hospital_id = Column(Integer, nullable=False, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    doctor_id = Column(Integer, nullable=True, index=True)
    token_id = Column(Integer, nullable=True, index=True)
    cashfree_order_id = Column(String(255), nullable=True, unique=True, index=True)
    idempotency_key = Column(String(120), nullable=True, unique=True)
    status = Column(String(30), default="RESERVED", nullable=False, index=True)  # RESERVED, CONFIRMED, RELEASED, CANCELLED, REFUNDED, EXPIRED

    original_consultation_amount = Column(Numeric(10, 2), default=0.00, nullable=False)
    hospital_discount = Column(Numeric(10, 2), default=0.00, nullable=False)
    platform_discount = Column(Numeric(10, 2), default=0.00, nullable=False)
    bank_discount = Column(Numeric(10, 2), default=0.00, nullable=False)
    total_discount = Column(Numeric(10, 2), default=0.00, nullable=False)
    payable_consultation_amount = Column(Numeric(10, 2), default=0.00, nullable=False)
    platform_fee = Column(Numeric(10, 2), default=10.00, nullable=False)
    gst_amount = Column(Numeric(10, 2), default=0.00, nullable=False)
    gateway_fee_amount = Column(Numeric(10, 2), default=0.00, nullable=False)
    final_payable_amount = Column(Numeric(10, 2), default=0.00, nullable=False)

    commission_basis = Column(String(64), default="net_after_hospital_discount", nullable=False)
    commission_basis_amount = Column(Numeric(10, 2), default=0.00, nullable=False)
    commission_percentage = Column(Numeric(5, 2), default=0.00, nullable=False)
    commission_amount = Column(Numeric(10, 2), default=0.00, nullable=False)
    hospital_settlement_amount = Column(Numeric(10, 2), default=0.00, nullable=False)
    refund_amount = Column(Numeric(10, 2), default=0.00, nullable=False)

    reserved_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=True, index=True)
    confirmed_at = Column(DateTime, nullable=True)
    released_at = Column(DateTime, nullable=True)
    refunded_at = Column(DateTime, nullable=True)


class DiscountLedger(Base):
    __tablename__ = "discount_ledger"

    __table_args__ = (
        Index("idx_discount_ledger_source_time", "funding_source", "created_at"),
        Index("idx_discount_ledger_hosp_time", "hospital_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    entry_type = Column(String(50), nullable=False, index=True)  # DISCOUNT_RESERVATION, PLATFORM_EXPENSE, HOSPITAL_CONTRIBUTION, BANK_SPONSORED, BANK_RECEIVABLE, REFUND_REVERSAL, COMPENSATING_ADJUSTMENT
    funding_source = Column(String(30), nullable=False, index=True)  # platform, hospital, bank
    debit_amount = Column(Numeric(12, 2), default=0.00, nullable=False)
    credit_amount = Column(Numeric(12, 2), default=0.00, nullable=False)
    offer_id = Column(Integer, nullable=True, index=True)
    campaign_id = Column(Integer, nullable=True, index=True)
    redemption_id = Column(Integer, nullable=True, index=True)
    token_id = Column(Integer, nullable=True, index=True)
    hospital_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    patient_id = Column(Integer, nullable=True, index=True)
    cashfree_order_id = Column(String(255), nullable=True, index=True)
    is_reversal = Column(Boolean, default=False, nullable=False)
    parent_entry_id = Column(Integer, nullable=True)
    description = Column(Text, nullable=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class OfferApprovalHistory(Base):
    __tablename__ = "offer_approval_history"

    id = Column(Integer, primary_key=True, index=True)
    offer_id = Column(Integer, nullable=True, index=True)
    campaign_id = Column(Integer, nullable=True, index=True)
    action = Column(String(60), nullable=False, index=True)
    actor_role = Column(String(30), nullable=False)
    actor_id = Column(Integer, nullable=True)
    actor_email = Column(String(255), nullable=True)
    previous_status = Column(String(40), nullable=True)
    new_status = Column(String(40), nullable=True)
    remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class OfferNotification(Base):
    __tablename__ = "offer_notifications"

    id = Column(Integer, primary_key=True, index=True)
    recipient_role = Column(String(30), nullable=False, index=True)  # patient, hospital, admin
    recipient_id = Column(Integer, nullable=True, index=True)
    event_type = Column(String(60), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    offer_id = Column(Integer, nullable=True, index=True)
    campaign_id = Column(Integer, nullable=True, index=True)
    is_read = Column(Boolean, default=False, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


# ============================================================
# PATIENT PROFILE & ACCOUNT CENTER MODELS
# ============================================================


class FamilyMember(Base):
    __tablename__ = "family_members"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    full_name = Column(String(255), nullable=False)
    relationship = Column(String(60), nullable=False)  # Spouse, Child, Parent, Sibling, Other
    date_of_birth = Column(Date, nullable=True)
    age = Column(Integer, nullable=True)
    gender = Column(String(50), nullable=True)
    blood_group = Column(String(20), nullable=True)
    phone = Column(String(50), nullable=True)
    email = Column(String(255), nullable=True)
    consent_granted = Column(Boolean, default=True, nullable=False)
    medical_notes = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class PatientRewardAccount(Base):
    __tablename__ = "patient_rewards"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    points_balance = Column(Integer, default=0, nullable=False)
    lifetime_earned = Column(Integer, default=0, nullable=False)
    lifetime_redeemed = Column(Integer, default=0, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class RewardTransaction(Base):
    __tablename__ = "reward_transactions"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    tx_type = Column(String(30), nullable=False, index=True)  # EARN, REDEEM, EXPIRE, ADJUST
    points = Column(Integer, nullable=False)
    rupee_value = Column(Numeric(10, 2), default=0.00, nullable=False)
    source_type = Column(String(60), nullable=False)  # booking_completed, referral, wallet_redemption, membership_bonus
    reference_id = Column(String(120), nullable=True, index=True)
    description = Column(Text, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class ReferralCode(Base):
    __tablename__ = "referral_codes"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    code = Column(String(40), nullable=False, unique=True, index=True)
    total_invites = Column(Integer, default=0, nullable=False)
    successful_referrals = Column(Integer, default=0, nullable=False)
    total_rewards_earned = Column(Numeric(10, 2), default=0.00, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ReferralTransaction(Base):
    __tablename__ = "referral_transactions"

    id = Column(Integer, primary_key=True, index=True)
    referrer_patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    referred_patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    referral_code = Column(String(40), nullable=False, index=True)
    status = Column(String(30), default="PENDING", nullable=False, index=True)  # PENDING, COMPLETED, REJECTED
    reward_points = Column(Integer, default=50, nullable=False)
    reward_amount = Column(Numeric(10, 2), default=25.00, nullable=False)
    completed_token_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)


class MembershipPlan(Base):
    __tablename__ = "membership_plans"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), nullable=False, unique=True, index=True)
    name = Column(String(120), nullable=False)
    billing_cycle = Column(String(20), nullable=False)  # monthly, annual
    price = Column(Numeric(10, 2), nullable=False)
    benefits_json = Column(Text, nullable=False)
    free_platform_fee = Column(Boolean, default=True, nullable=False)
    discount_pct = Column(Numeric(5, 2), default=0.00, nullable=False)
    duration_days = Column(Integer, nullable=False)
    cancellation_policy = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class PatientMembership(Base):
    __tablename__ = "patient_memberships"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_id = Column(Integer, ForeignKey("membership_plans.id"), nullable=False, index=True)
    status = Column(String(30), default="ACTIVE", nullable=False, index=True)  # PENDING_PAYMENT, ACTIVE, CANCELLED, EXPIRED
    amount_paid = Column(Numeric(10, 2), default=0.00, nullable=False)
    cashfree_order_id = Column(String(255), nullable=True, index=True)
    auto_renew = Column(Boolean, default=True, nullable=False)
    starts_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True, index=True)
    cancelled_at = Column(DateTime, nullable=True)
    cancellation_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    tx_type = Column(String(30), nullable=False, index=True)  # CREDIT_REFUND, CREDIT_PROMO, CREDIT_REWARD, DEBIT_BOOKING, EXPIRE
    funding_kind = Column(String(30), default="refund_credit", nullable=False)  # refund_credit, promotional_credit, reward_conversion
    is_withdrawable = Column(Boolean, default=False, nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    balance_after = Column(Numeric(12, 2), nullable=False)
    reference_type = Column(String(40), nullable=True)
    reference_id = Column(String(120), nullable=True, index=True)
    description = Column(Text, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class SupportTicket(Base):
    __tablename__ = "support_tickets"

    id = Column(Integer, primary_key=True, index=True)
    ticket_number = Column(String(40), nullable=False, unique=True, index=True)
    requester_role = Column(String(20), default="patient", nullable=False, index=True)  # patient | hospital
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=True, index=True)
    assigned_admin_id = Column(Integer, nullable=True, index=True)
    category = Column(String(40), nullable=False, index=True)  # appointment, payment, refund, hospital, technical, account
    subject = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    related_token_id = Column(Integer, nullable=True)
    attachment_filename = Column(String(255), nullable=True)
    attachment_stored_name = Column(String(255), nullable=True)
    attachment_storage_bucket = Column(String(120), nullable=True)
    attachment_storage_key = Column(String(500), nullable=True, index=True)
    attachment_sha256 = Column(String(64), nullable=True)
    status = Column(String(30), default="OPEN", nullable=False, index=True)  # OPEN, IN_PROGRESS, RESOLVED, CLOSED, REOPENED
    priority = Column(String(20), default="normal", nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    resolved_at = Column(DateTime, nullable=True)


class SupportMessage(Base):
    __tablename__ = "support_messages"

    id = Column(Integer, primary_key=True, index=True)
    ticket_id = Column(Integer, ForeignKey("support_tickets.id", ondelete="CASCADE"), nullable=False, index=True)
    sender_role = Column(String(20), nullable=False)  # patient, admin, system
    sender_id = Column(Integer, nullable=True)
    message = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    appointment_alerts = Column(Boolean, default=True, nullable=False)
    token_queue_updates = Column(Boolean, default=True, nullable=False)
    payment_alerts = Column(Boolean, default=True, nullable=False)
    offer_alerts = Column(Boolean, default=True, nullable=False)
    hospital_announcements = Column(Boolean, default=True, nullable=False)
    support_ticket_updates = Column(Boolean, default=True, nullable=False)
    preferred_language = Column(String(20), default="en", nullable=False)  # en, te, hi, ta, kn, ml
    theme_preference = Column(String(20), default="system", nullable=False)  # system, light, dark
    high_contrast = Column(Boolean, default=False, nullable=False)
    large_text = Column(Boolean, default=False, nullable=False)
    consent_analytics = Column(Boolean, default=True, nullable=False)
    consent_marketing = Column(Boolean, default=False, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class PatientNotification(Base):
    __tablename__ = "patient_notifications"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    category = Column(String(40), nullable=False, index=True)  # appointment, token, payment, offer, hospital, support
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    action_url = Column(String(255), nullable=True)
    is_read = Column(Boolean, default=False, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


# ============================================================
# UNIFIED HOSPITAL & ADMIN CONTROL CENTER MODELS
# ============================================================


class HospitalOrganization(Base):
    __tablename__ = "hospital_organizations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    owner_hospital_id = Column(Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    owner_user_id = Column(Integer, nullable=True, index=True)
    email = Column(String(255), nullable=True, index=True)
    phone = Column(String(50), nullable=True)
    city = Column(String(255), nullable=True)
    address = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class HospitalBranch(Base):
    __tablename__ = "hospital_branches"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id = Column(Integer, ForeignKey("hospital_organizations.id", ondelete="CASCADE"), nullable=True, index=True)
    branch_code = Column(String(40), nullable=True, index=True)
    branch_name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    city = Column(String(120), nullable=True)
    address = Column(Text, nullable=True)
    phone = Column(String(50), nullable=True)
    email = Column(String(255), nullable=True)
    logo_url = Column(String(500), nullable=True)
    logo_base64 = deferred(Column(Text, nullable=True))
    cover_image_url = Column(String(500), nullable=True)
    opening_time = Column(String(10), default="09:00", nullable=True)
    closing_time = Column(String(10), default="21:00", nullable=True)
    break_start_time = Column(String(10), default="13:00", nullable=True)
    break_end_time = Column(String(10), default="14:00", nullable=True)
    available_days = Column(String(120), nullable=True)
    daily_token_limit = Column(Integer, default=100, nullable=True)
    token_fee = Column(Integer, nullable=True)
    ambulance_phone = Column(String(50), nullable=True)
    latitude = Column(String(50), nullable=True)
    longitude = Column(String(50), nullable=True)
    opd_rooms_json = Column(Text, nullable=True)
    facilities_json = Column(Text, nullable=True)
    departments_json = Column(Text, nullable=True)
    specialties_json = Column(Text, nullable=True)
    is_primary = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=True)


class HospitalBranchPhoto(Base):
    """Stores independent logo and multiple gallery photographs isolated strictly by branch_id."""
    __tablename__ = "hospital_branch_photos"

    __table_args__ = (
        Index("idx_branch_photos_branch_cover", "branch_id", "is_cover", "sort_order"),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("hospital_organizations.id", ondelete="CASCADE"), nullable=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True)
    branch_id = Column(Integer, ForeignKey("hospital_branches.id", ondelete="CASCADE"), nullable=False, index=True)
    photo_type = Column(String(30), default="gallery", nullable=False, index=True)  # gallery | cover | logo
    image_url = Column(String(500), nullable=False)
    storage_object_key = Column(String(500), nullable=True, index=True)
    content_type = Column(String(100), nullable=True)
    photo_base64 = deferred(Column(Text, nullable=True))
    caption = Column(String(255), nullable=True)
    is_cover = Column(Boolean, default=False, nullable=False)
    sort_order = Column(Integer, default=0, nullable=False)
    uploaded_by_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class OrganizationDoctorProfile(Base):
    """Canonical organization-level doctor identity assignable across multiple branches without duplicating doctor identity."""
    __tablename__ = "organization_doctor_profiles"

    __table_args__ = (
        Index("idx_org_doc_profile_org_dept", "organization_id", "department"),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("hospital_organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    department = Column(String(255), nullable=False)
    specialization = Column(String(255), nullable=True)
    experience = Column(String(100), nullable=True)
    qualification = Column(String(255), nullable=True)
    bio = Column(Text, nullable=True)
    image_url = Column(String(500), nullable=True)
    photo_base64 = deferred(Column(Text, nullable=True))
    default_token_fee = Column(Integer, default=50, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=True)


class HospitalStaff(Base):
    __tablename__ = "hospital_staff"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, ForeignKey("hospital_branches.id", ondelete="SET NULL"), nullable=True, index=True)
    user_id = Column(Integer, nullable=True, index=True)
    full_name = Column(String(255), nullable=False)
    username = Column(String(120), nullable=True, unique=True, index=True)
    email = Column(String(255), nullable=False, unique=True, index=True)
    phone = Column(String(50), nullable=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(50), default="hospital_staff", nullable=False, index=True)  # branch_manager, hospital_staff, receptionist, etc.
    permissions_json = Column(Text, nullable=False)
    can_manage_staff = Column(Boolean, default=False, nullable=False)
    can_view_branch_reports = Column(Boolean, default=True, nullable=False)
    can_view_finance = Column(Boolean, default=False, nullable=False)
    created_by_user_id = Column(Integer, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=True)


class HospitalSetting(Base):
    __tablename__ = "hospital_settings"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    opd_rooms_json = Column(Text, nullable=True)
    facilities_json = Column(Text, nullable=True)
    token_prefix = Column(String(16), default="Q", nullable=False)
    allow_walkin_tokens = Column(Boolean, default=True, nullable=False)
    allow_online_reschedule = Column(Boolean, default=True, nullable=False)
    auto_announce_voice = Column(Boolean, default=True, nullable=False)
    preferred_language = Column(String(20), default="en", nullable=False)
    theme_preference = Column(String(20), default="light", nullable=False)
    notify_new_booking = Column(Boolean, default=True, nullable=False)
    notify_cancellations = Column(Boolean, default=True, nullable=False)
    notify_settlements = Column(Boolean, default=True, nullable=False)
    notify_campaign_approvals = Column(Boolean, default=True, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class HospitalAnnouncement(Base):
    __tablename__ = "hospital_announcements"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id = Column(Integer, nullable=True, index=True)
    branch_id = Column(Integer, nullable=True, index=True)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    audience = Column(String(30), default="patients", nullable=False)  # patients, staff, all
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    created_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class ApiActivityLog(Base):
    __tablename__ = "api_activity_logs"

    id = Column(Integer, primary_key=True, index=True)
    actor_role = Column(String(30), nullable=True, index=True)
    actor_id = Column(Integer, nullable=True, index=True)
    method = Column(String(16), nullable=False)
    path = Column(String(255), nullable=False, index=True)
    status_code = Column(Integer, nullable=False, index=True)
    ip_address = Column(String(64), nullable=True)
    duration_ms = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class AdminSystemPreference(Base):
    __tablename__ = "admin_system_preferences"

    id = Column(Integer, primary_key=True, index=True)
    admin_id = Column(Integer, ForeignKey("admins.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    preferred_language = Column(String(20), default="en", nullable=False)
    alert_on_high_value_offer = Column(Boolean, default=True, nullable=False)
    alert_on_failed_refund = Column(Boolean, default=True, nullable=False)
    alert_on_suspension = Column(Boolean, default=True, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class DurableStorageObject(Base):
    """Durable private binary object store persisted in PostgreSQL (and mirrored to Supabase Storage when configured)."""
    __tablename__ = "durable_storage_objects"

    __table_args__ = (
        UniqueConstraint("bucket", "object_key", name="uq_durable_storage_bucket_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    bucket = Column(String(120), nullable=False, index=True)
    object_key = Column(String(500), nullable=False, index=True)
    content_type = Column(String(120), default="application/octet-stream", nullable=False)
    byte_size = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False, index=True)
    data_bytes = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class DistributedWsTicket(Base):
    """Atomic cross-worker WebSocket ticket store (hashed ticket ID, single-use)."""
    __tablename__ = "distributed_ws_tickets"

    ticket_hash = Column(String(64), primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    role = Column(String(32), nullable=False)
    phone = Column(String(50), nullable=True)
    hospital_id = Column(Integer, nullable=True)
    branch_id = Column(Integer, nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)


class DistributedRateLimit(Base):
    """Cross-worker sliding-window security rate limiter backed by PostgreSQL."""
    __tablename__ = "distributed_rate_limits"

    __table_args__ = (
        Index("idx_dist_rate_limit_lookup", "bucket_name", "client_key", "expires_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    bucket_name = Column(String(64), nullable=False, index=True)
    client_key = Column(String(128), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)


class DistributedCacheEntry(Base):
    """Cross-worker shared JSON cache with TTL and deterministic invalidation."""
    __tablename__ = "distributed_cache_entries"

    cache_key = Column(String(255), primary_key=True, index=True)
    value_json = Column(Text, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)








