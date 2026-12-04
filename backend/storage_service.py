"""
Q-Arovia Durable Private Object Storage Service (CRIT-02)
----------------------------------------------------------
Eliminates dependence on ephemeral Render container filesystems for:
- Patient medical documents & support ticket attachments (`medical-documents`)
- Hospital backup JSON archives (`hospital-backups`)
- Doctor profile photographs (`doctor-photos`)
- Hospital profile photographs, certificates & promotional media (`hospital-media`)

Dual-backend durability guarantee:
1. If SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY are configured in environment,
   objects are uploaded privately to Supabase Storage REST buckets as well as
   cached/persisted in PostgreSQL `durable_storage_objects`.
2. Even when external object-storage keys are absent (e.g. default Render env),
   all objects are persisted durably in PostgreSQL `durable_storage_objects`
   with SHA-256 checksums, surviving container restarts, redeploys, and
   multi-worker scaling.
"""

import os
import re
import hashlib
import logging
from datetime import datetime
from typing import Optional, Tuple

import requests
from sqlalchemy.orm import Session

from database import SessionLocal
from models import DurableStorageObject

BUCKET_MEDICAL_DOCS = "medical-documents"
BUCKET_HOSPITAL_BACKUPS = "hospital-backups"
BUCKET_DOCTOR_PHOTOS = "doctor-photos"
BUCKET_HOSPITAL_MEDIA = "hospital-media"

SUPABASE_URL = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or "").strip()

_ENSURED_REMOTE_BUCKETS = set()


def has_supabase_storage() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY)


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sanitize_object_key(key: str) -> str:
    """Normalizes storage keys safely, preventing path traversal or leading slashes."""
    clean = str(key or "").replace("\\", "/").strip("/")
    clean = re.sub(r"[^a-zA-Z0-9._/\-]", "_", clean)
    clean = re.sub(r"\.\.+", ".", clean)
    return clean.lstrip("/")


def _supabase_headers(content_type: Optional[str] = None) -> dict:
    headers = {
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _ensure_supabase_bucket(bucket: str) -> None:
    if not has_supabase_storage() or bucket in _ENSURED_REMOTE_BUCKETS:
        return
    try:
        resp = requests.post(
            f"{SUPABASE_URL}/storage/v1/bucket",
            headers=_supabase_headers("application/json"),
            json={"id": bucket, "name": bucket, "public": False},
            timeout=10,
        )
        if resp.status_code in (200, 201, 409):
            _ENSURED_REMOTE_BUCKETS.add(bucket)
    except Exception as exc:
        logging.warning("Supabase Storage bucket ensure failed (%s): %s", bucket, exc)


def _upload_to_supabase(bucket: str, object_key: str, data: bytes, content_type: str) -> bool:
    if not has_supabase_storage():
        return False
    _ensure_supabase_bucket(bucket)
    try:
        headers = _supabase_headers(content_type or "application/octet-stream")
        headers["x-upsert"] = "true"
        resp = requests.post(
            f"{SUPABASE_URL}/storage/v1/object/{bucket}/{object_key}",
            headers=headers,
            data=data,
            timeout=20,
        )
        return resp.status_code in (200, 201)
    except Exception as exc:
        logging.warning("Supabase Storage upload warning (%s/%s): %s", bucket, object_key, exc)
        return False


def _download_from_supabase(bucket: str, object_key: str) -> Optional[bytes]:
    if not has_supabase_storage():
        return None
    try:
        resp = requests.get(
            f"{SUPABASE_URL}/storage/v1/object/authenticated/{bucket}/{object_key}",
            headers=_supabase_headers(),
            timeout=20,
        )
        if resp.status_code == 200 and resp.content is not None:
            return resp.content
    except Exception as exc:
        logging.warning("Supabase Storage download warning (%s/%s): %s", bucket, object_key, exc)
    return None


def _delete_from_supabase(bucket: str, object_key: str) -> bool:
    if not has_supabase_storage():
        return False
    try:
        resp = requests.delete(
            f"{SUPABASE_URL}/storage/v1/object/{bucket}/{object_key}",
            headers=_supabase_headers(),
            timeout=15,
        )
        return resp.status_code in (200, 204, 404)
    except Exception as exc:
        logging.warning("Supabase Storage delete warning (%s/%s): %s", bucket, object_key, exc)
        return False


def store_object(
    bucket: str,
    object_key: str,
    data: bytes,
    content_type: str = "application/octet-stream",
    db: Optional[Session] = None,
) -> dict:
    """Persists bytes durably with SHA-256 digest (PostgreSQL + optional private Supabase Storage)."""
    if data is None or len(data) == 0:
        raise ValueError("Cannot store empty object.")
    clean_bucket = sanitize_object_key(bucket)
    clean_key = sanitize_object_key(object_key)
    sha = compute_sha256_bytes(data)
    ct = (content_type or "application/octet-stream").strip()

    remote_ok = _upload_to_supabase(clean_bucket, clean_key, data, ct)

    own_db = db is None
    session = db or SessionLocal()
    try:
        existing = (
            session.query(DurableStorageObject)
            .filter(
                DurableStorageObject.bucket == clean_bucket,
                DurableStorageObject.object_key == clean_key,
            )
            .first()
        )
        now = datetime.utcnow()
        if existing:
            existing.content_type = ct
            existing.byte_size = len(data)
            existing.sha256 = sha
            existing.data_bytes = data
            existing.updated_at = now
        else:
            existing = DurableStorageObject(
                bucket=clean_bucket,
                object_key=clean_key,
                content_type=ct,
                byte_size=len(data),
                sha256=sha,
                data_bytes=data,
                created_at=now,
                updated_at=now,
            )
            session.add(existing)
        if own_db:
            session.commit()
        else:
            session.flush()
    finally:
        if own_db:
            session.close()

    return {
        "bucket": clean_bucket,
        "object_key": clean_key,
        "sha256": sha,
        "byte_size": len(data),
        "content_type": ct,
        "remote_backed": remote_ok,
    }


def fetch_object(
    bucket: str,
    object_key: str,
    db: Optional[Session] = None,
    expected_sha256: Optional[str] = None,
) -> Optional[Tuple[bytes, str, str]]:
    """
    Retrieves durable object bytes + content_type + sha256.
    Verifies expected_sha256 when provided. Returns None if not found.
    """
    clean_bucket = sanitize_object_key(bucket)
    clean_key = sanitize_object_key(object_key)
    if not clean_bucket or not clean_key:
        return None

    own_db = db is None
    session = db or SessionLocal()
    try:
        row = (
            session.query(DurableStorageObject)
            .filter(
                DurableStorageObject.bucket == clean_bucket,
                DurableStorageObject.object_key == clean_key,
            )
            .first()
        )
        if row and row.data_bytes is not None:
            raw = bytes(row.data_bytes)
            sha = compute_sha256_bytes(raw)
            if expected_sha256 and sha != expected_sha256:
                raise ValueError("Stored object failed SHA-256 integrity verification.")
            return raw, (row.content_type or "application/octet-stream"), sha
    finally:
        if own_db:
            session.close()

    remote_bytes = _download_from_supabase(clean_bucket, clean_key)
    if remote_bytes is not None:
        sha = compute_sha256_bytes(remote_bytes)
        if expected_sha256 and sha != expected_sha256:
            raise ValueError("Remote stored object failed SHA-256 integrity verification.")
        return remote_bytes, "application/octet-stream", sha

    return None


def delete_object(
    bucket: str,
    object_key: str,
    db: Optional[Session] = None,
) -> bool:
    """Deletes object from durable PostgreSQL store and optional Supabase Storage."""
    clean_bucket = sanitize_object_key(bucket)
    clean_key = sanitize_object_key(object_key)
    if not clean_bucket or not clean_key:
        return False

    _delete_from_supabase(clean_bucket, clean_key)

    own_db = db is None
    session = db or SessionLocal()
    try:
        deleted = (
            session.query(DurableStorageObject)
            .filter(
                DurableStorageObject.bucket == clean_bucket,
                DurableStorageObject.object_key == clean_key,
            )
            .delete(synchronize_session=False)
        )
        if own_db:
            session.commit()
        else:
            session.flush()
        return bool(deleted)
    finally:
        if own_db:
            session.close()


def object_exists(
    bucket: str,
    object_key: str,
    db: Optional[Session] = None,
) -> bool:
    clean_bucket = sanitize_object_key(bucket)
    clean_key = sanitize_object_key(object_key)
    if not clean_bucket or not clean_key:
        return False

    own_db = db is None
    session = db or SessionLocal()
    try:
        found = (
            session.query(DurableStorageObject.id)
            .filter(
                DurableStorageObject.bucket == clean_bucket,
                DurableStorageObject.object_key == clean_key,
            )
            .first()
        )
        if found:
            return True
    finally:
        if own_db:
            session.close()
    return _download_from_supabase(clean_bucket, clean_key) is not None
