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
    Numeric,
    Index,
)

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
    gender = Column(String(50), nullable=True)
    blood_group = Column(String(20), nullable=True)
    address = Column(Text, nullable=True)
    emergency_contact = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class Hospital(Base):
    __tablename__ = "hospitals"

    __table_args__ = (
        Index("idx_hospitals_discovery", "approval_status", "is_published", "is_deleted"),
        Index("idx_hospitals_city_discovery", "city", "approval_status", "is_published", "is_deleted"),
    )

    id = Column(Integer, primary_key=True, index=True)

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
    certificate_base64 = Column(Text, nullable=True)
    photo_base64 = Column(Text, nullable=True)

    # Login
    password = Column(String(255), nullable=False)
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

    name = Column(String(255), nullable=False)
    department = Column(String(255), nullable=False)
    specialization = Column(String(255), nullable=True)
    experience = Column(String(100), nullable=True)
    image_url = Column(String(500), nullable=True)
    photo_base64 = Column(Text, nullable=True)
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

    # Token status
    status = Column(String(50), default="waiting")
    created_at = Column(DateTime, default=datetime.utcnow)

    # High-impact queue & prescription tracking
    called_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    diagnosis = Column(String(500), nullable=True)
    prescription = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)


class Admin(Base):
    __tablename__ = "admins"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=True)
    email = Column(String(255), nullable=False, unique=True)
    password = Column(String(255), nullable=False)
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
    closure_date = Column(Date, nullable=False, index=True)
    reason = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class HospitalAdvertisement(Base):
    __tablename__ = "hospital_advertisements"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(String(1000), nullable=True)
    image_url = Column(String(500), nullable=True)
    image_base64 = Column(Text, nullable=True)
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
    token_id = Column(Integer, nullable=False, index=True)
    patient_id = Column(Integer, nullable=True, index=True)
    hospital_id = Column(Integer, nullable=True, index=True)
    original_filename = Column(String(255), nullable=False)
    stored_filename = Column(String(255), nullable=False)
    file_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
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





