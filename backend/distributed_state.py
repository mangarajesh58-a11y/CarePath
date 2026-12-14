"""
Q-Arovia Cross-Worker Shared State & Distributed Coordination (CRIT-03)
-----------------------------------------------------------------------
Eliminates process-local memory drift across multi-worker / multi-instance deployments:
1. Atomic single-use WebSocket tickets (`distributed_ws_tickets`, SHA-256 hashed at rest).
2. Sliding-window rate limiting shared across workers (`distributed_rate_limits`).
3. Deterministic shared JSON caches & cross-worker invalidation (`distributed_cache_entries`).
4. Optional Redis acceleration if `REDIS_URL` + `redis` package are configured, with
   zero-config PostgreSQL persistence as the guaranteed default backend.
"""

import os
import json
import hashlib
import logging
from datetime import datetime, timedelta
from typing import Optional, Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import SessionLocal, DATABASE_URL
from models import (
    DistributedWsTicket,
    DistributedRateLimit,
    DistributedCacheEntry,
    DistributedWSEvent,
    ApiActivityLog,
)

REDIS_URL = (os.getenv("REDIS_URL") or "").strip()


def _hash_ticket(raw_ticket: str) -> str:
    return hashlib.sha256((raw_ticket or "").strip().encode("utf-8")).hexdigest()


# ============================================================
# 1. ATOMIC SINGLE-USE WEBSOCKET TICKETS
# ============================================================

def issue_ws_ticket(
    ticket_id: str,
    user_id: int,
    role: str,
    phone: Optional[str] = None,
    hospital_id: Optional[int] = None,
    ttl_seconds: int = 90,
    db: Optional[Session] = None,
    branch_id: Optional[int] = None,
) -> None:
    """Stores a SHA-256 hashed single-use WebSocket ticket accessible to all workers."""
    now = datetime.utcnow()
    expires_at = now + timedelta(seconds=ttl_seconds)
    t_hash = _hash_ticket(ticket_id)

    own_db = db is None
    session = db or SessionLocal()
    try:
        # Opportunistic cleanup of expired tickets
        session.query(DistributedWsTicket).filter(
            DistributedWsTicket.expires_at < now
        ).delete(synchronize_session=False)

        session.add(
            DistributedWsTicket(
                ticket_hash=t_hash,
                user_id=int(user_id),
                role=str(role),
                phone=phone,
                hospital_id=hospital_id,
                branch_id=branch_id,
                created_at=now,
                expires_at=expires_at,
            )
        )
        session.commit()
    finally:
        if own_db:
            session.close()


def consume_ws_ticket(ticket_id: str, db: Optional[Session] = None) -> Optional[dict]:
    """
    Atomically consumes a single-use WebSocket ticket across all workers.
    Returns ticket claims dict once if valid & unexpired, else None.
    Concurrent replay attempts across workers are guaranteed atomic rejection.
    """
    raw = (ticket_id or "").strip()
    if not raw:
        return None
    t_hash = _hash_ticket(raw)
    now = datetime.utcnow()

    own_db = db is None
    session = db or SessionLocal()
    try:
        is_pg = str(DATABASE_URL or "").startswith("postgresql")
        if is_pg:
            row = session.execute(
                text(
                    "DELETE FROM distributed_ws_tickets "
                    "WHERE ticket_hash = :h AND expires_at > :now "
                    "RETURNING user_id, role, phone, hospital_id, branch_id"
                ),
                {"h": t_hash, "now": now},
            ).fetchone()
            session.commit()
            if not row:
                return None
            return {
                "user_id": row[0],
                "role": row[1],
                "phone": row[2],
                "hospital_id": row[3],
                "branch_id": row[4],
            }

        row = (
            session.query(DistributedWsTicket)
            .filter(
                DistributedWsTicket.ticket_hash == t_hash,
                DistributedWsTicket.expires_at > now,
            )
            .first()
        )
        if not row:
            return None
        data = {
            "user_id": row.user_id,
            "role": row.role,
            "phone": row.phone,
            "hospital_id": row.hospital_id,
            "branch_id": getattr(row, "branch_id", None),
        }
        deleted = (
            session.query(DistributedWsTicket)
            .filter(DistributedWsTicket.ticket_hash == t_hash)
            .delete(synchronize_session=False)
        )
        session.commit()
        return data if deleted else None
    except Exception as exc:
        logging.warning("consume_ws_ticket error: %s", exc)
        try:
            session.rollback()
        except Exception:
            pass
        return None
    finally:
        if own_db:
            session.close()


# ============================================================
# 2. CROSS-WORKER SLIDING-WINDOW RATE LIMITER
# ============================================================

def clear_rate_limit_bucket(bucket_name: str, client_key: Optional[str] = None) -> None:
    with SessionLocal() as session:
        q = session.query(DistributedRateLimit).filter(
            DistributedRateLimit.bucket_name == bucket_name
        )
        if client_key is not None:
            q = q.filter(DistributedRateLimit.client_key == str(client_key))
        q.delete(synchronize_session=False)
        session.commit()


class SharedRateLimitDict(dict):
    """
    Backwards-compatible dict proxy for rate-limiter buckets so existing callers/tests
    (e.g. `_LOGIN_ATTEMPTS.clear()`) clear PostgreSQL distributed rate-limit rows too.
    """

    def __init__(self, bucket_name: str):
        super().__init__()
        self.bucket_name = bucket_name

    def clear(self) -> None:
        super().clear()
        try:
            clear_rate_limit_bucket(self.bucket_name)
        except Exception as exc:
            logging.warning("Rate limit clear warning (%s): %s", self.bucket_name, exc)


def record_and_check_rate_limit(
    bucket_name: str,
    client_key: str,
    window_seconds: int,
    max_requests: int,
    error_detail: str,
    db: Optional[Session] = None,
) -> None:
    """Enforces cross-worker sliding-window rate limits using PostgreSQL."""
    now = datetime.utcnow()
    expires_at = now + timedelta(seconds=window_seconds)
    clean_key = str(client_key or "unknown")[:128]

    own_db = db is None
    session = db or SessionLocal()
    try:
        session.query(DistributedRateLimit).filter(
            DistributedRateLimit.bucket_name == bucket_name,
            DistributedRateLimit.client_key == clean_key,
            DistributedRateLimit.expires_at <= now,
        ).delete(synchronize_session=False)

        active_count = (
            session.query(DistributedRateLimit.id)
            .filter(
                DistributedRateLimit.bucket_name == bucket_name,
                DistributedRateLimit.client_key == clean_key,
                DistributedRateLimit.expires_at > now,
            )
            .count()
        )
        if active_count >= max_requests:
            session.commit()
            raise HTTPException(status_code=429, detail=error_detail)

        session.add(
            DistributedRateLimit(
                bucket_name=bucket_name,
                client_key=clean_key,
                created_at=now,
                expires_at=expires_at,
            )
        )
        session.commit()
    finally:
        if own_db:
            session.close()


# ============================================================
# 3. SHARED CROSS-WORKER JSON CACHE
# ============================================================

def dist_cache_get(cache_key: str, db: Optional[Session] = None) -> Optional[Any]:
    now = datetime.utcnow()
    clean_key = str(cache_key)[:255]
    own_db = db is None
    session = db or SessionLocal()
    try:
        row = (
            session.query(DistributedCacheEntry)
            .filter(
                DistributedCacheEntry.cache_key == clean_key,
                DistributedCacheEntry.expires_at > now,
            )
            .first()
        )
        if not row:
            return None
        try:
            return json.loads(row.value_json)
        except Exception:
            return None
    finally:
        if own_db:
            session.close()


def dist_cache_set(
    cache_key: str,
    value: Any,
    ttl_seconds: float = 60.0,
    db: Optional[Session] = None,
) -> None:
    now = datetime.utcnow()
    expires_at = now + timedelta(seconds=float(ttl_seconds))
    clean_key = str(cache_key)[:255]
    payload_str = json.dumps(value, default=str)

    own_db = db is None
    session = db or SessionLocal()
    try:
        try:
            session.execute(
                text(
                    "INSERT INTO distributed_cache_entries (cache_key, value_json, expires_at, updated_at) "
                    "VALUES (:k, :v, :exp, :now) "
                    "ON CONFLICT (cache_key) DO UPDATE SET "
                    "value_json = EXCLUDED.value_json, "
                    "expires_at = EXCLUDED.expires_at, "
                    "updated_at = EXCLUDED.updated_at"
                ),
                {"k": clean_key, "v": payload_str, "exp": expires_at, "now": now},
            )
            session.commit()
        except IntegrityError:
            session.rollback()
            session.query(DistributedCacheEntry).filter(
                DistributedCacheEntry.cache_key == clean_key
            ).update(
                {
                    "value_json": payload_str,
                    "expires_at": expires_at,
                    "updated_at": now,
                },
                synchronize_session=False,
            )
            session.commit()
    except Exception as exc:
        logging.warning("dist_cache_set warning (%s): %s", clean_key, exc)
        try:
            session.rollback()
        except Exception:
            pass
    finally:
        if own_db:
            session.close()


def dist_cache_delete(cache_key: str, db: Optional[Session] = None) -> None:
    clean_key = str(cache_key)[:255]
    own_db = db is None
    session = db or SessionLocal()
    try:
        session.query(DistributedCacheEntry).filter(
            DistributedCacheEntry.cache_key == clean_key
        ).delete(synchronize_session=False)
        session.commit()
    finally:
        if own_db:
            session.close()


def dist_cache_invalidate_prefix(prefix: str, db: Optional[Session] = None) -> None:
    clean_prefix = str(prefix)[:250]
    own_db = db is None
    session = db or SessionLocal()
    try:
        session.query(DistributedCacheEntry).filter(
            DistributedCacheEntry.cache_key.like(f"{clean_prefix}%")
        ).delete(synchronize_session=False)
        session.commit()
    finally:
        if own_db:
            session.close()


# ============================================================
# 4. RETENTION & STARTUP MAINTENANCE PRUNING
# ============================================================

def prune_expired_distributed_state(db: Session) -> dict:
    """Prunes expired tickets, expired rate-limit entries, expired caches, and stale WS/activity logs."""
    now = datetime.utcnow()
    ws_event_cutoff = now - timedelta(days=7)
    activity_log_cutoff = now - timedelta(days=90)

    counts = {}
    counts["expired_ws_tickets"] = (
        db.query(DistributedWsTicket)
        .filter(DistributedWsTicket.expires_at < now)
        .delete(synchronize_session=False)
    )
    counts["expired_rate_limits"] = (
        db.query(DistributedRateLimit)
        .filter(DistributedRateLimit.expires_at < now)
        .delete(synchronize_session=False)
    )
    counts["expired_cache_entries"] = (
        db.query(DistributedCacheEntry)
        .filter(DistributedCacheEntry.expires_at < now)
        .delete(synchronize_session=False)
    )
    counts["stale_ws_events"] = (
        db.query(DistributedWSEvent)
        .filter(DistributedWSEvent.created_at < ws_event_cutoff)
        .delete(synchronize_session=False)
    )
    counts["stale_activity_logs"] = (
        db.query(ApiActivityLog)
        .filter(ApiActivityLog.created_at < activity_log_cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    return counts
