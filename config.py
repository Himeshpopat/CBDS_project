"""Application configuration, privacy-safe logging, and error monitoring."""

from datetime import datetime, timezone
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import threading

from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

# ---------------------------------------------------------------------------
# Environment & secrets (python-dotenv for local development only)
# ---------------------------------------------------------------------------
IS_PRODUCTION = (
    os.environ.get("FLASK_ENV") == "production" or bool(os.environ.get("RENDER"))
)
if not IS_PRODUCTION:
    load_dotenv(override=False)

# ---------------------------------------------------------------------------
# Privacy-safe logging configuration
# ---------------------------------------------------------------------------
_LOG_LEVEL_NAME = os.environ.get("LOG_LEVEL", "INFO").strip().upper()
_LOG_LEVEL = getattr(logging, _LOG_LEVEL_NAME, logging.INFO)

logging.basicConfig(
    level=_LOG_LEVEL,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("cbds")
logger.setLevel(_LOG_LEVEL)

_LOG_FILE = os.environ.get("LOG_FILE", "").strip()
if _LOG_FILE:
    _log_dir = os.path.dirname(os.path.abspath(_LOG_FILE))
    if _log_dir:
        os.makedirs(_log_dir, exist_ok=True)
    _file_handler = RotatingFileHandler(
        _LOG_FILE, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    _file_handler.setLevel(_LOG_LEVEL)
    _file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    logger.addHandler(_file_handler)

_INSECURE_PLACEHOLDER_SECRETS = {
    "change-this-secret-key",
    "replace-with-a-64-char-random-hex-secret",
    "secret",
    "dev",
}


def require_env(name: str) -> str:
    """Return a required environment variable or fail fast."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            "Set it in the environment (or .env for local development)."
        )
    return value


SECRET_KEY = require_env("SECRET_KEY")
if SECRET_KEY in _INSECURE_PLACEHOLDER_SECRETS or len(SECRET_KEY) < 16:
    raise RuntimeError(
        "SECRET_KEY is missing, a placeholder, or too short (minimum 16 characters)."
    )

OTP_SENDER_EMAIL = require_env("OTP_SENDER_EMAIL")
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "").strip()
OTP_SENDER_PASSWORD = os.environ.get("OTP_SENDER_PASSWORD", "").strip()
if not BREVO_API_KEY and not OTP_SENDER_PASSWORD:
    raise RuntimeError(
        "Missing required environment variable: set OTP_SENDER_PASSWORD (SMTP) or BREVO_API_KEY (HTTPS)."
    )

SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
try:
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587").strip() or "587")
except ValueError as exc:
    raise RuntimeError("SMTP_PORT must be a valid integer port.") from exc
if not (1 <= SMTP_PORT <= 65535):
    raise RuntimeError("SMTP_PORT must be between 1 and 65535.")
SMTP_USER = os.environ.get("SMTP_USER", "").strip() or OTP_SENDER_EMAIL

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "test_results.db")


def normalize_postgres_url(raw_url: str, require_ssl: bool = True) -> str:
    """Normalize postgres:// to postgresql:// and enforce sslmode=require for remote hosts."""
    url = (raw_url or "").strip()
    if not url:
        return ""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    parsed = urlparse(url)
    query_pairs = dict(parse_qsl(parsed.query, keep_blank_values=True))
    is_local = (parsed.hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}
    if require_ssl and not is_local and "sslmode" not in query_pairs:
        query_pairs["sslmode"] = "require"
    return urlunparse(parsed._replace(query=urlencode(query_pairs)))


DATABASE_URL = normalize_postgres_url(os.environ.get("DATABASE_URL", ""))
DIRECT_DATABASE_URL = normalize_postgres_url(os.environ.get("DIRECT_DATABASE_URL", ""))

DB_POOL_MIN_SIZE = max(1, int(os.environ.get("DB_POOL_MIN_SIZE", "1")))
DB_POOL_MAX_SIZE = max(DB_POOL_MIN_SIZE, int(os.environ.get("DB_POOL_MAX_SIZE", "4")))
DB_POOL_TIMEOUT = float(os.environ.get("DB_POOL_TIMEOUT", "10.0"))
DB_POOL_MAX_LIFETIME = float(os.environ.get("DB_POOL_MAX_LIFETIME", "300.0"))
DB_POOL_MAX_IDLE = float(os.environ.get("DB_POOL_MAX_IDLE", "60.0"))

# ---------------------------------------------------------------------------
# Security & rate-limit constants
# ---------------------------------------------------------------------------
OTP_EXPIRY_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_HOURLY_CAP = 5
VERIFIED_TOKEN_EXPIRY_MINUTES = 15

LOGIN_MAX_FAILS_LOCKOUT = 5
LOGIN_LOCKOUT_SECONDS = 300  # 5 minutes

ALLOWED_GENDERS = {"", "Male", "Female", "Other", "Prefer not to say"}
ALLOWED_DOWNLOAD_ENDPOINTS = {
    "download_ishihara_report",
    "download_report",
    "download_mosaic_report",
    "download_unified_report",
}
EMAIL_RE = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$"
)
USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,30}$")

COMMON_PASSWORDS = {
    "1234567890",
    "12345678901",
    "123456789a",
    "password123",
    "password1234",
    "qwerty12345",
    "qwertyuiop",
    "letmein123",
    "admin12345",
    "welcome123",
    "iloveyou12",
    "sunshine12",
    "football12",
    "princess12",
    "dragon1234",
    "baseball12",
    "monkey1234",
    "shadow1234",
    "master1234",
    "superman12",
    "trustno123",
    "passw0rd12",
    "abc1234567",
    "colorvision",
    "0000000000",
    "1111111111",
}

# Precomputed dummy hash for constant-time-like response when login user is absent
DUMMY_PASSWORD_HASH = generate_password_hash("dummy-timing-equalizer-secret")

SENSITIVE_PATH_PREFIXES = (
    "/login",
    "/signup",
    "/forgot-password",
    "/reports",
    "/report/",
    "/unified-report",
    "/result",
    "/download-",
    "/account/",
)
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")

# ---------------------------------------------------------------------------
# Lightweight privacy-safe error monitoring state
# ---------------------------------------------------------------------------
_STARTED_AT = datetime.now(timezone.utc)
_ERROR_LOCK = threading.Lock()
_ERROR_METRICS = {
    "server_errors_500": 0,
    "csrf_failures": 0,
    "rate_limit_hits": 0,
    "last_500_at": None,
    "last_500_type": None,
}


def record_error_event(kind: str, exc_name: str | None = None) -> None:
    """Record anonymized error metrics without storing PII or payloads."""
    with _ERROR_LOCK:
        if kind == "500":
            _ERROR_METRICS["server_errors_500"] += 1
            _ERROR_METRICS["last_500_at"] = datetime.now(timezone.utc).isoformat()
            _ERROR_METRICS["last_500_type"] = exc_name or "Exception"
        elif kind == "csrf":
            _ERROR_METRICS["csrf_failures"] += 1
        elif kind == "429":
            _ERROR_METRICS["rate_limit_hits"] += 1


def get_ops_health() -> dict:
    """Return non-sensitive operational metrics for health probes."""
    uptime_s = int((datetime.now(timezone.utc) - _STARTED_AT).total_seconds())
    with _ERROR_LOCK:
        metrics = dict(_ERROR_METRICS)
    return {
        "uptime_seconds": max(0, uptime_s),
        "metrics": metrics,
    }


# ---------------------------------------------------------------------------
# Rate-limiter storage configuration
# ---------------------------------------------------------------------------
DEFAULT_RATELIMIT_STORAGE_URI = "memory://"
_RATELIMIT_SCHEMES = (
    "memory://",
    "redis://",
    "rediss://",
    "redis+unix://",
    "valkey://",
    "valkeys://",
    "memcached://",
)


def resolve_ratelimit_storage_uri(env=None) -> str:
    """Return RATELIMIT_STORAGE_URI (default memory://); reject unknown schemes."""
    env = os.environ if env is None else env
    uri = (env.get("RATELIMIT_STORAGE_URI", "") or "").strip()
    if not uri:
        return DEFAULT_RATELIMIT_STORAGE_URI
    if not uri.lower().startswith(_RATELIMIT_SCHEMES):
        raise RuntimeError(
            "RATELIMIT_STORAGE_URI must start with one of: "
            + ", ".join(_RATELIMIT_SCHEMES)
        )
    return uri


def detect_worker_count(env=None) -> int:
    """Best-effort Gunicorn worker count from WEB_CONCURRENCY or GUNICORN_CMD_ARGS (default 1)."""
    env = os.environ if env is None else env
    raw = (env.get("WEB_CONCURRENCY", "") or "").strip()
    if raw.isdigit() and int(raw) >= 1:
        return int(raw)
    match = re.search(
        r"(?:--workers(?:=|\s+)|(?<!\S)-w\s*)(\d+)", env.get("GUNICORN_CMD_ARGS", "") or ""
    )
    if match and int(match.group(1)) >= 1:
        return int(match.group(1))
    return 1


def ratelimit_startup_warning(storage_uri: str, workers: int) -> str | None:
    """Return a warning when per-process memory storage is combined with >1 worker."""
    if storage_uri.lower().startswith("memory://") and workers > 1:
        return (
            f"Rate limiter uses memory:// storage with {workers} workers; limits are "
            "tracked per worker and not shared. Set RATELIMIT_STORAGE_URI to a Redis URL."
        )
    return None

