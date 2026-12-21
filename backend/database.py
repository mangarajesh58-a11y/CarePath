

import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

env_path = os.path.join(os.path.dirname(__file__), ".env")
if os.path.exists(env_path):
    load_dotenv(dotenv_path=env_path, override=False)
else:
    load_dotenv(override=False)

_use_test_db = os.getenv("QAROVIA_TEST_MODE", "").lower() in ("1", "true", "yes")
DATABASE_URL = (os.getenv("TEST_DATABASE_URL") if _use_test_db else None) or os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise ValueError("DATABASE_URL environment variable is not set")

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+pg8000://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgresql://",
        "postgresql+pg8000://",
        1
    )

# Use transaction pooler (6543) if Supabase pooler session port (5432) is configured,
# to avoid EMAXCONNSESSION (max clients reached in session mode - max clients limited to 15)
if "pooler.supabase.com:5432" in DATABASE_URL:
    DATABASE_URL = DATABASE_URL.replace("pooler.supabase.com:5432", "pooler.supabase.com:6543")

_is_sqlite = DATABASE_URL.startswith("sqlite")
_is_tx_pooler = "pooler.supabase.com:6543" in DATABASE_URL
_default_pool_size = "6" if _is_tx_pooler else "12"
_default_max_overflow = "4" if _is_tx_pooler else "10"

if _is_sqlite:
    _sqlite_kwargs = {
        "echo": os.getenv("DB_ECHO", "false").lower() in ("true", "1", "yes"),
        "connect_args": {"check_same_thread": False, "timeout": 30},
    }
    if ":memory:" not in DATABASE_URL:
        _sqlite_kwargs["pool_size"] = int(os.getenv("DB_POOL_SIZE", "4"))
        _sqlite_kwargs["max_overflow"] = int(os.getenv("DB_MAX_OVERFLOW", "2"))
        _sqlite_kwargs["pool_timeout"] = int(os.getenv("DB_POOL_TIMEOUT", "30"))
    engine = create_engine(
        DATABASE_URL,
        **_sqlite_kwargs,
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite_connection(dbapi_connection, connection_record):
        try:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()
        except Exception:
            pass
else:
    engine = create_engine(
        DATABASE_URL,
        echo=os.getenv("DB_ECHO", "false").lower() in ("true", "1", "yes"),
        pool_pre_ping=True,
        pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "300")),
        pool_size=int(os.getenv("DB_POOL_SIZE", _default_pool_size)),
        max_overflow=int(os.getenv("DB_MAX_OVERFLOW", _default_max_overflow)),
        pool_timeout=int(os.getenv("DB_POOL_TIMEOUT", "25")),
    )

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

Base = declarative_base()