"""
Non-destructive, Idempotent Migration & Safe Backfill for Q-Arovia
Single & Multiple Branch Hospital Account Management System.

Supports both PostgreSQL (Supabase production) and SQLite (isolated test suites):
- Creates `hospital_organizations` table if missing.
- Adds organization_id / branch_id / role / username / delegation columns safely.
- Migrates all existing single-branch hospitals into Organization + Initial Primary Branch
  without duplicating hospitals or losing any existing records.
"""

import os
import sys
from datetime import datetime
from sqlalchemy import inspect, text

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from database import engine, SessionLocal, Base
from models import (
    Hospital,
    HospitalOrganization,
    HospitalBranch,
    HospitalBranchPhoto,
    HospitalStaff,
    OrganizationDoctorProfile,
    Doctor,
    DoctorWeeklySchedule,
    DoctorScheduleException,
    Token,
    MedicalDocument,
    HospitalClosure,
    HospitalAnnouncement,
    HospitalDirectMessage,
    HospitalSetting,
)


def _add_column_safe(conn, insp, table_name: str, col_name: str, col_def: str, existing_cols_cache: dict):
    if table_name not in existing_cols_cache:
        if not insp.has_table(table_name):
            existing_cols_cache[table_name] = set()
            return
        existing_cols_cache[table_name] = {c["name"] for c in insp.get_columns(table_name)}
    if not existing_cols_cache[table_name] or col_name in existing_cols_cache[table_name]:
        return
    defn = col_def
    if conn.dialect.name == "sqlite":
        defn = defn.replace("TIMESTAMP", "DATETIME")
    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {defn}"))
    existing_cols_cache[table_name].add(col_name)


def ensure_hospital_org_and_primary_branch(db, hospital: Hospital) -> tuple[HospitalOrganization, HospitalBranch]:
    """
    Ensures a given Hospital row has a linked HospitalOrganization and at least one
    active primary HospitalBranch. Idempotent and safe under concurrent calls.
    """
    org = (
        db.query(HospitalOrganization)
        .filter(HospitalOrganization.owner_hospital_id == hospital.id)
        .first()
    )
    if not org:
        org = HospitalOrganization(
            name=hospital.name,
            owner_hospital_id=hospital.id,
            owner_user_id=hospital.id,
            email=hospital.email,
            phone=hospital.phone,
            city=hospital.city,
            address=hospital.address,
            is_active=not bool(getattr(hospital, "is_deleted", False)),
            created_at=getattr(hospital, "created_at", None) or datetime.utcnow(),
        )
        db.add(org)
        db.flush()

    if getattr(hospital, "organization_id", None) != org.id:
        hospital.organization_id = org.id

    branch = (
        db.query(HospitalBranch)
        .filter(HospitalBranch.hospital_id == hospital.id, HospitalBranch.is_active == True)
        .order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc())
        .first()
    )
    if not branch:
        hosp_img = getattr(hospital, "image_url", None)
        branch = HospitalBranch(
            hospital_id=hospital.id,
            organization_id=org.id,
            branch_code=f"BR-{hospital.id}-01",
            branch_name=f"{hospital.name} - Main Branch",
            description=getattr(hospital, "description", None),
            city=hospital.city,
            address=hospital.address,
            phone=hospital.phone,
            email=hospital.email,
            cover_image_url=hosp_img,
            opening_time=getattr(hospital, "opening_time", None) or "09:00",
            closing_time=getattr(hospital, "closing_time", None) or "21:00",
            break_start_time=getattr(hospital, "break_start_time", None) or "13:00",
            break_end_time=getattr(hospital, "break_end_time", None) or "14:00",
            daily_token_limit=getattr(hospital, "daily_token_limit", None) or 100,
            token_fee=getattr(hospital, "token_fee", None),
            ambulance_phone=getattr(hospital, "ambulance_phone", None),
            latitude=getattr(hospital, "latitude", None),
            longitude=getattr(hospital, "longitude", None),
            is_primary=True,
            is_active=True,
        )
        db.add(branch)
        db.flush()
        if hosp_img or getattr(hospital, "photo_base64", None):
            db.add(
                HospitalBranchPhoto(
                    organization_id=org.id,
                    hospital_id=hospital.id,
                    branch_id=branch.id,
                    photo_type="cover",
                    image_url=hosp_img or f"/hospital-photos/hospital_{hospital.id}.jpg",
                    photo_base64=getattr(hospital, "photo_base64", None),
                    is_cover=True,
                    sort_order=0,
                    caption="Main Branch Facility",
                )
            )
            db.flush()
    else:
        if getattr(branch, "organization_id", None) is None:
            branch.organization_id = org.id
        if not getattr(branch, "branch_code", None):
            branch.branch_code = f"BR-{hospital.id}-{branch.id:02d}"
        if getattr(branch, "is_primary", False) and not getattr(branch, "description", None) and getattr(hospital, "description", None):
            branch.description = hospital.description
        if getattr(branch, "is_primary", False) and not getattr(branch, "cover_image_url", None) and getattr(hospital, "image_url", None):
            branch.cover_image_url = hospital.image_url
        # Guarantee one primary branch exists among active branches
        has_primary = (
            db.query(HospitalBranch.id)
            .filter(
                HospitalBranch.hospital_id == hospital.id,
                HospitalBranch.is_active == True,
                HospitalBranch.is_primary == True,
            )
            .first()
        )
        if not has_primary:
            branch.is_primary = True

    return org, branch


def upgrade(target_engine=None, run_backfill: bool = True):
    eng = target_engine or engine
    Base.metadata.create_all(
        bind=eng,
        tables=[
            HospitalOrganization.__table__,
            HospitalBranch.__table__,
            HospitalBranchPhoto.__table__,
            HospitalStaff.__table__,
            OrganizationDoctorProfile.__table__,
        ],
        checkfirst=True,
    )

    insp = inspect(eng)
    cols_cache: dict = {}

    schema_additions = {
        "hospitals": {
            "organization_id": "INTEGER NULL",
        },
        "hospital_branches": {
            "organization_id": "INTEGER NULL",
            "branch_code": "VARCHAR(40) NULL",
            "description": "TEXT NULL",
            "logo_url": "VARCHAR(500) NULL",
            "logo_base64": "TEXT NULL",
            "cover_image_url": "VARCHAR(500) NULL",
            "break_start_time": "VARCHAR(10) NULL DEFAULT '13:00'",
            "break_end_time": "VARCHAR(10) NULL DEFAULT '14:00'",
            "available_days": "VARCHAR(120) NULL",
            "daily_token_limit": "INTEGER NULL DEFAULT 100",
            "token_fee": "INTEGER NULL",
            "ambulance_phone": "VARCHAR(50) NULL",
            "departments_json": "TEXT NULL",
            "specialties_json": "TEXT NULL",
            "updated_at": "TIMESTAMP NULL",
        },
        "hospital_staff": {
            "organization_id": "INTEGER NULL",
            "user_id": "INTEGER NULL",
            "username": "VARCHAR(120) NULL",
            "can_manage_staff": "BOOLEAN NOT NULL DEFAULT FALSE",
            "can_view_branch_reports": "BOOLEAN NOT NULL DEFAULT TRUE",
            "can_view_finance": "BOOLEAN NOT NULL DEFAULT FALSE",
            "created_by_user_id": "INTEGER NULL",
            "updated_at": "TIMESTAMP NULL",
        },
        "doctors": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
            "doctor_profile_id": "INTEGER NULL",
        },
        "offers": {
            "target_branch_id": "INTEGER NULL",
        },
        "offer_campaigns": {
            "owner_branch_id": "INTEGER NULL",
        },
        "offer_redemptions": {
            "branch_id": "INTEGER NULL",
        },
        "discount_ledger": {
            "branch_id": "INTEGER NULL",
        },
        "hospital_advertisements": {
            "branch_id": "INTEGER NULL",
        },
        "doctor_weekly_schedules": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
        },
        "doctor_schedule_exceptions": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
        },
        "tokens": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
            "branch_name": "VARCHAR(255) NULL",
        },
        "hospital_closures": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
            "doctor_profile_id": "INTEGER NULL",
        },
        "hospital_announcements": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
        },
        "hospital_direct_messages": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
            "doctor_profile_id": "INTEGER NULL",
        },
        "hospital_settings": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
        },
        "token_sequences": {
            "branch_id": "INTEGER NULL",
            "doctor_id": "INTEGER NULL",
        },
        "medical_documents": {
            "organization_id": "INTEGER NULL",
            "branch_id": "INTEGER NULL",
        },
        "distributed_ws_tickets": {
            "branch_id": "INTEGER NULL",
        },
    }

    if eng.dialect.name == "postgresql":
        with eng.connect() as ro_conn:
            all_cols = ro_conn.execute(text(
                "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'"
            )).fetchall()
            for tbl_r, col_r in all_cols:
                cols_cache.setdefault(tbl_r, set()).add(col_r)
        # Fast exit if schema already migrated and backfilled
        missing_any = False
        for tbl, cols in schema_additions.items():
            if tbl in cols_cache and any(c not in cols_cache[tbl] for c in cols):
                missing_any = True
                break
        if missing_any:
            for tbl, cols in schema_additions.items():
                if not cols_cache.get(tbl):
                    continue
                missing_cols = [(c, d) for c, d in cols.items() if c not in cols_cache[tbl]]
                if not missing_cols:
                    continue
                add_clauses = ", ".join(f"ADD COLUMN IF NOT EXISTS {c} {d}" for c, d in missing_cols)
                for attempt in range(4):
                    try:
                        with eng.begin() as conn:
                            conn.execute(text("SET LOCAL lock_timeout = '4000ms'"))
                            conn.execute(text(f"ALTER TABLE {tbl} {add_clauses}"))
                        for c, _ in missing_cols:
                            cols_cache[tbl].add(c)
                        break
                    except Exception as ddl_err:
                        if attempt == 3:
                            raise ddl_err
                        import time
                        time.sleep(0.6)
    else:
        for tbl, cols in schema_additions.items():
            if insp.has_table(tbl):
                cols_cache[tbl] = {c["name"] for c in insp.get_columns(tbl)}
            else:
                cols_cache[tbl] = set()
        for tbl, cols in schema_additions.items():
            if not cols_cache.get(tbl):
                continue
            for col_name, col_def in cols.items():
                if col_name in cols_cache[tbl]:
                    continue
                with eng.begin() as conn:
                    defn = col_def.replace("TIMESTAMP", "DATETIME")
                    conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col_name} {defn}"))
                    cols_cache[tbl].add(col_name)

    index_stmts = [
        "CREATE INDEX IF NOT EXISTS ix_hospitals_organization_id ON hospitals (organization_id)",
        "CREATE INDEX IF NOT EXISTS ix_hospital_branches_organization_id ON hospital_branches (organization_id)",
        "CREATE INDEX IF NOT EXISTS ix_hospital_branch_photos_branch_id ON hospital_branch_photos (branch_id)",
        "CREATE INDEX IF NOT EXISTS ix_hospital_staff_organization_id ON hospital_staff (organization_id)",
        "CREATE INDEX IF NOT EXISTS ix_hospital_staff_user_id ON hospital_staff (user_id)",
        "CREATE INDEX IF NOT EXISTS ix_organization_doctor_profiles_org_id ON organization_doctor_profiles (organization_id)",
        "CREATE INDEX IF NOT EXISTS ix_doctors_organization_id ON doctors (organization_id)",
        "CREATE INDEX IF NOT EXISTS ix_doctors_branch_id ON doctors (branch_id)",
        "CREATE INDEX IF NOT EXISTS ix_doctors_doctor_profile_id ON doctors (doctor_profile_id)",
        "CREATE INDEX IF NOT EXISTS ix_offers_target_branch_id ON offers (target_branch_id)",
        "CREATE INDEX IF NOT EXISTS ix_tokens_organization_id ON tokens (organization_id)",
        "CREATE INDEX IF NOT EXISTS ix_tokens_branch_id ON tokens (branch_id)",
        "CREATE INDEX IF NOT EXISTS ix_token_sequences_branch_id ON token_sequences (branch_id)",
        "CREATE INDEX IF NOT EXISTS ix_medical_documents_organization_id ON medical_documents (organization_id)",
        "CREATE INDEX IF NOT EXISTS ix_medical_documents_branch_id ON medical_documents (branch_id)",
    ]
    if eng.dialect.name == "postgresql":
        # Upgrade legacy token & token_sequences constraints/indexes to be branch/doctor_id aware (safe per-branch Token #1 isolation)
        try:
            with eng.connect() as conn:
                legacy_cons = {
                    r[0]
                    for r in conn.execute(text(
                        "SELECT conname FROM pg_constraint WHERE conname IN ('uq_tokens_queue_number', 'uq_token_sequences', 'uq_token_sequences_legacy') "
                        "UNION SELECT indexname FROM pg_indexes WHERE indexname IN ('uq_tokens_queue_number', 'uq_token_sequences', 'uq_token_sequences_unlinked', 'uq_token_sequences_branch_doc_norm')"
                    )).fetchall()
                }
                ts_pk_def = conn.execute(text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'token_sequences'::regclass AND conname = 'token_sequences_pkey'"
                )).scalar()
                ts_unlinked_def = conn.execute(text(
                    "SELECT indexdef FROM pg_indexes WHERE tablename = 'token_sequences' AND indexname = 'uq_token_sequences_unlinked'"
                )).scalar()
                ts_doc_def = conn.execute(text(
                    "SELECT indexdef FROM pg_indexes WHERE tablename = 'token_sequences' AND indexname = 'uq_token_sequences_doc_id'"
                )).scalar()
            needs_ts_pk_upgrade = bool(ts_pk_def and "PRIMARY KEY (hospital_id, department, doctor, appointment_date)" in ts_pk_def)
            needs_ts_unlinked_upgrade = bool(ts_unlinked_def and "branch_id" not in ts_unlinked_def) or ("uq_token_sequences_branch_doc_norm" not in legacy_cons)
            needs_ts_doc_upgrade = bool(ts_doc_def and "branch_id" not in ts_doc_def)
            if legacy_cons or needs_ts_pk_upgrade or needs_ts_unlinked_upgrade or needs_ts_doc_upgrade:
                with eng.begin() as conn:
                    conn.execute(text("SET LOCAL lock_timeout = '4000ms'"))
                    if "uq_tokens_queue_number" in legacy_cons:
                        conn.execute(text("ALTER TABLE tokens DROP CONSTRAINT IF EXISTS uq_tokens_queue_number"))
                        conn.execute(text("DROP INDEX IF EXISTS uq_tokens_queue_number"))
                        conn.execute(text("DROP INDEX IF EXISTS uq_tokens_doc_name_date_num"))
                    if "uq_token_sequences" in legacy_cons or "uq_token_sequences_legacy" in legacy_cons:
                        conn.execute(text("ALTER TABLE token_sequences DROP CONSTRAINT IF EXISTS uq_token_sequences"))
                        conn.execute(text("ALTER TABLE token_sequences DROP CONSTRAINT IF EXISTS uq_token_sequences_legacy"))
                        conn.execute(text("DROP INDEX IF EXISTS uq_token_sequences"))
                    if needs_ts_pk_upgrade:
                        conn.execute(text("ALTER TABLE token_sequences ADD COLUMN IF NOT EXISTS id BIGSERIAL"))
                        conn.execute(text("ALTER TABLE token_sequences DROP CONSTRAINT IF EXISTS token_sequences_pkey"))
                        conn.execute(text("ALTER TABLE token_sequences ADD CONSTRAINT token_sequences_pkey PRIMARY KEY (id)"))
                    if needs_ts_doc_upgrade:
                        conn.execute(text("DROP INDEX IF EXISTS uq_token_sequences_doc_id"))
                    if needs_ts_unlinked_upgrade:
                        conn.execute(text("DROP INDEX IF EXISTS uq_token_sequences_unlinked"))
                for idx_sql in [
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_tokens_doc_date_num ON tokens (hospital_id, doctor_id, appointment_date, token_number) WHERE doctor_id IS NOT NULL",
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_tokens_branch_doc_name_date_num ON tokens (hospital_id, COALESCE(branch_id, 0), department, doctor, appointment_date, token_number) WHERE doctor_id IS NULL",
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_token_sequences_doc_id ON token_sequences (hospital_id, COALESCE(branch_id, 0), doctor_id, appointment_date) WHERE doctor_id IS NOT NULL",
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_token_sequences_branch_doc_norm ON token_sequences (hospital_id, COALESCE(branch_id, 0), LOWER(TRIM(doctor)), appointment_date) WHERE doctor_id IS NULL",
                ]:
                    with eng.begin() as conn:
                        conn.execute(text(idx_sql))
        except Exception as cons_err:
            print("Multi-branch constraint upgrade notice:", cons_err)

    if eng.dialect.name == "postgresql":
        index_stmts.append(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_hospital_staff_username_lower "
            "ON hospital_staff (LOWER(username)) WHERE username IS NOT NULL"
        )
    else:
        index_stmts.extend([
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_hospital_staff_username_lower "
            "ON hospital_staff (username) WHERE username IS NOT NULL",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_tokens_doc_date_num "
            "ON tokens (hospital_id, doctor_id, appointment_date, token_number) WHERE doctor_id IS NOT NULL",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_tokens_branch_doc_name_date_num "
            "ON tokens (hospital_id, COALESCE(branch_id, 0), department, doctor, appointment_date, token_number) WHERE doctor_id IS NULL",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_token_sequences_doc_id "
            "ON token_sequences (hospital_id, COALESCE(branch_id, 0), doctor_id, appointment_date) WHERE doctor_id IS NOT NULL",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_token_sequences_branch_doc_norm "
            "ON token_sequences (hospital_id, COALESCE(branch_id, 0), LOWER(TRIM(doctor)), appointment_date) WHERE doctor_id IS NULL",
        ])
    if eng.dialect.name != "postgresql" or missing_any:
        for idx_sql in index_stmts:
            try:
                with eng.begin() as conn:
                    conn.execute(text(idx_sql))
            except Exception:
                pass

    if not run_backfill:
        return {"organizations": 0, "branches": 0, "doctors_updated": 0, "tokens_updated": 0}

    SessionFactory = SessionLocal if eng is engine else None
    if SessionFactory is None:
        from sqlalchemy.orm import sessionmaker
        SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    db = SessionFactory()
    stats = {"organizations": 0, "branches": 0, "doctors_updated": 0, "tokens_updated": 0, "staff_updated": 0}
    try:
        from sqlalchemy.orm import defer
        # Fast pre-check: if every hospital has org, no doctor lacks branch/profile, no token/staff lacks branch,
        # and no primary branch with hospital photo lacks HospitalBranchPhoto, exit fast!
        needs_hosp = db.query(Hospital.id).filter(Hospital.organization_id == None).first() is not None
        needs_doc = db.query(Doctor.id).filter((Doctor.branch_id == None) | (Doctor.doctor_profile_id == None)).first() is not None
        needs_tok = db.query(Token.id).filter(
            (Token.branch_id == None) | (Token.organization_id == None) | (Token.branch_name == None)
        ).first() is not None
        needs_mdoc = db.query(MedicalDocument.id).filter(
            MedicalDocument.token_id != None,
            (MedicalDocument.branch_id == None) | (MedicalDocument.organization_id == None),
        ).first() is not None
        needs_stf = db.query(HospitalStaff.id).filter(
            (HospitalStaff.branch_id == None) | (HospitalStaff.organization_id == None)
        ).first() is not None
        needs_br_photo = (
            db.query(HospitalBranch.id)
            .join(Hospital, Hospital.id == HospitalBranch.hospital_id)
            .filter(
                HospitalBranch.is_primary == True,
                HospitalBranch.cover_image_url == None,
                Hospital.image_url != None,
            )
            .first()
            is not None
        )
        if not (needs_hosp or needs_doc or needs_tok or needs_mdoc or needs_stf or needs_br_photo):
            return stats

        hospitals = (
            db.query(Hospital)
            .options(defer(Hospital.certificate_base64), defer(Hospital.photo_base64))
            .order_by(Hospital.id.asc())
            .all()
        )
        existing_orgs = {
            o.owner_hospital_id: o
            for o in db.query(HospitalOrganization).all()
        }
        existing_branches_by_h = {}
        for b in db.query(HospitalBranch).filter(HospitalBranch.is_active == True).order_by(HospitalBranch.is_primary.desc(), HospitalBranch.id.asc()).all():
            existing_branches_by_h.setdefault(b.hospital_id, []).append(b)

        primary_branch_map = {}
        org_map = {}
        for hosp in hospitals:
            org = existing_orgs.get(hosp.id)
            if not org:
                org = HospitalOrganization(
                    name=hosp.name,
                    owner_hospital_id=hosp.id,
                    owner_user_id=hosp.id,
                    email=hosp.email,
                    phone=hosp.phone,
                    city=hosp.city,
                    address=hosp.address,
                    is_active=not bool(getattr(hosp, "is_deleted", False)),
                    created_at=getattr(hosp, "created_at", None) or datetime.utcnow(),
                )
                db.add(org)
                db.flush()
                existing_orgs[hosp.id] = org
                stats["organizations"] += 1
            if hosp.organization_id != org.id:
                hosp.organization_id = org.id
            org_map[hosp.id] = org.id

            blist = existing_branches_by_h.get(hosp.id, [])
            if not blist:
                br = HospitalBranch(
                    hospital_id=hosp.id,
                    organization_id=org.id,
                    branch_code=f"BR-{hosp.id}-01",
                    branch_name=f"{hosp.name} - Main Branch",
                    city=hosp.city,
                    address=hosp.address,
                    phone=hosp.phone,
                    email=hosp.email,
                    opening_time=getattr(hosp, "opening_time", None) or "09:00",
                    closing_time=getattr(hosp, "closing_time", None) or "21:00",
                    break_start_time=getattr(hosp, "break_start_time", None) or "13:00",
                    break_end_time=getattr(hosp, "break_end_time", None) or "14:00",
                    daily_token_limit=getattr(hosp, "daily_token_limit", None) or 100,
                    ambulance_phone=getattr(hosp, "ambulance_phone", None),
                    latitude=getattr(hosp, "latitude", None),
                    longitude=getattr(hosp, "longitude", None),
                    is_primary=True,
                    is_active=True,
                )
                db.add(br)
                db.flush()
                blist = [br]
                stats["branches"] += 1
            else:
                br = blist[0]
                if br.organization_id is None:
                    br.organization_id = org.id
                if not any(x.is_primary for x in blist):
                    br.is_primary = True
                if br.is_primary and not br.description and hosp.description:
                    br.description = hosp.description
                if br.is_primary and not br.cover_image_url and hosp.image_url:
                    br.cover_image_url = hosp.image_url
            if br.is_primary and (hosp.image_url or hosp.photo_base64):
                has_br_photo = db.query(HospitalBranchPhoto.id).filter(
                    HospitalBranchPhoto.branch_id == br.id
                ).first()
                if not has_br_photo:
                    db.add(
                        HospitalBranchPhoto(
                            organization_id=org.id,
                            hospital_id=hosp.id,
                            branch_id=br.id,
                            photo_type="cover",
                            image_url=hosp.image_url or f"/hospital-photos/hospital_{hosp.id}.jpg",
                            photo_base64=getattr(hosp, "photo_base64", None),
                            is_cover=True,
                            sort_order=0,
                            caption="Main Branch Facility",
                        )
                    )
            primary_branch_map[hosp.id] = (br.id, br.branch_name)

        db.commit()

        # Batch update doctors, org doctor profiles, staff, tokens, schedules, closures, announcements, messages, settings
        all_docs = db.query(Doctor).options(defer(Doctor.photo_base64)).all()
        existing_profiles = {}
        for prof in db.query(OrganizationDoctorProfile).options(defer(OrganizationDoctorProfile.photo_base64)).all():
            existing_profiles[(prof.hospital_id, (prof.name or "").strip().lower(), (prof.department or "").strip().lower())] = prof
        doc_branch_map = {}
        for d in all_docs:
            oid = org_map.get(d.hospital_id)
            pbr = primary_branch_map.get(d.hospital_id)
            if oid and d.organization_id is None:
                d.organization_id = oid
            if pbr and d.branch_id is None:
                d.branch_id = pbr[0]
                stats["doctors_updated"] += 1
            if d.doctor_profile_id is None and (d.organization_id or oid):
                pkey = (d.hospital_id, (d.name or "").strip().lower(), (d.department or "").strip().lower())
                prof = existing_profiles.get(pkey)
                if not prof:
                    prof = OrganizationDoctorProfile(
                        organization_id=d.organization_id or oid,
                        hospital_id=d.hospital_id,
                        name=d.name,
                        department=d.department,
                        specialization=d.specialization,
                        experience=d.experience,
                        image_url=d.image_url,
                        default_token_fee=d.token_fee,
                        is_active=True,
                    )
                    db.add(prof)
                    db.flush()
                    existing_profiles[pkey] = prof
                d.doctor_profile_id = prof.id
            doc_branch_map[d.id] = (d.organization_id or oid, d.branch_id or (pbr[0] if pbr else None))

        for st in db.query(HospitalStaff).all():
            oid = org_map.get(st.hospital_id)
            pbr = primary_branch_map.get(st.hospital_id)
            changed = False
            if oid and st.organization_id is None:
                st.organization_id = oid
                changed = True
            if pbr and st.branch_id is None:
                st.branch_id = pbr[0]
                changed = True
            if st.user_id is None:
                st.user_id = st.id
                changed = True
            if changed:
                stats["staff_updated"] += 1

        branch_name_lookup = {
            b.id: b.branch_name
            for b in db.query(HospitalBranch.id, HospitalBranch.branch_name).all()
        }
        for tok in db.query(Token).filter(
            (Token.branch_id == None) | (Token.organization_id == None) | (Token.branch_name == None)
        ).all():
            oid = org_map.get(tok.hospital_id)
            pbr = primary_branch_map.get(tok.hospital_id)
            inferred_br = doc_branch_map.get(tok.doctor_id, (None, None))[1] if tok.doctor_id else None
            target_bid = tok.branch_id or inferred_br or (pbr[0] if pbr else None)
            if oid and tok.organization_id is None:
                tok.organization_id = oid
            if target_bid and tok.branch_id is None:
                tok.branch_id = target_bid
            if target_bid and not tok.branch_name:
                tok.branch_name = branch_name_lookup.get(target_bid, pbr[1] if pbr else None)
            stats["tokens_updated"] += 1

        # Backfill MedicalDocument.organization_id and MedicalDocument.branch_id from its Token where provable
        for mdoc in db.query(MedicalDocument).filter(
            (MedicalDocument.branch_id == None) | (MedicalDocument.organization_id == None)
        ).all():
            if not mdoc.token_id:
                continue
            tok_src = db.query(Token.organization_id, Token.branch_id).filter(Token.id == mdoc.token_id).first()
            if tok_src:
                if mdoc.organization_id is None and tok_src[0] is not None:
                    mdoc.organization_id = tok_src[0]
                if mdoc.branch_id is None and tok_src[1] is not None:
                    mdoc.branch_id = tok_src[1]

        for ws in db.query(DoctorWeeklySchedule).filter(
            (DoctorWeeklySchedule.branch_id == None) | (DoctorWeeklySchedule.organization_id == None)
        ).all():
            oid, bid = doc_branch_map.get(ws.doctor_id, (None, None))
            if oid:
                ws.organization_id = ws.organization_id or oid
            if bid:
                ws.branch_id = ws.branch_id or bid

        for ex in db.query(DoctorScheduleException).filter(
            (DoctorScheduleException.branch_id == None) | (DoctorScheduleException.organization_id == None)
        ).all():
            oid, bid = doc_branch_map.get(ex.doctor_id, (None, None))
            if oid:
                ex.organization_id = ex.organization_id or oid
            if bid:
                ex.branch_id = ex.branch_id or bid

        for hid, oid in org_map.items():
            pbr_id = primary_branch_map[hid][0]
            db.query(HospitalSetting).filter(
                HospitalSetting.hospital_id == hid,
                HospitalSetting.organization_id == None,
            ).update({"organization_id": oid}, synchronize_session=False)
            db.query(HospitalClosure).filter(
                HospitalClosure.hospital_id == hid,
                HospitalClosure.organization_id == None,
            ).update({"organization_id": oid}, synchronize_session=False)
            db.query(HospitalAnnouncement).filter(
                HospitalAnnouncement.hospital_id == hid,
                HospitalAnnouncement.organization_id == None,
            ).update({"organization_id": oid}, synchronize_session=False)
            db.query(HospitalDirectMessage).filter(
                HospitalDirectMessage.hospital_id == hid,
                HospitalDirectMessage.organization_id == None,
                HospitalDirectMessage.sender_role == "admin",
            ).update({"organization_id": oid}, synchronize_session=False)
            db.query(HospitalDirectMessage).filter(
                HospitalDirectMessage.hospital_id == hid,
                HospitalDirectMessage.organization_id == None,
                HospitalDirectMessage.sender_role != "admin",
            ).update({"organization_id": oid, "branch_id": pbr_id}, synchronize_session=False)

        db.commit()
    finally:
        db.close()

    return stats


if __name__ == "__main__":
    res = upgrade()
    print("Multi-branch non-destructive migration completed:", res)
