from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import hashlib
import hmac
import http.client
import io
import json
import logging
import os
import re
import secrets
import smtplib
import sqlite3

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------------------
# Logging configuration (never log secrets, OTPs, passwords, or full emails)
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("cbds")

# ---------------------------------------------------------------------------
# Environment & secrets (python-dotenv for local development only)
# ---------------------------------------------------------------------------
IS_PRODUCTION = (
    os.environ.get("FLASK_ENV") == "production" or bool(os.environ.get("RENDER"))
)
if not IS_PRODUCTION:
    load_dotenv(override=False)

_INSECURE_PLACEHOLDER_SECRETS = {
    "change-this-secret-key",
    "replace-with-a-64-char-random-hex-secret",
    "secret",
    "dev",
}


def _require_env(name: str) -> str:
    """Return a required environment variable or fail fast."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            "Set it in the environment (or .env for local development)."
        )
    return value


SECRET_KEY = _require_env("SECRET_KEY")
if SECRET_KEY in _INSECURE_PLACEHOLDER_SECRETS or len(SECRET_KEY) < 16:
    raise RuntimeError(
        "SECRET_KEY is missing, a placeholder, or too short (minimum 16 characters)."
    )

OTP_SENDER_EMAIL = _require_env("OTP_SENDER_EMAIL")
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

# ---------------------------------------------------------------------------
# Flask application & security configuration
# ---------------------------------------------------------------------------
app = Flask(__name__)
app.secret_key = SECRET_KEY

if IS_PRODUCTION or os.environ.get("TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "test_results.db"
)
app.config["DB_PATH"] = os.environ.get("CBDS_DB_PATH", DEFAULT_DB_PATH)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.environ.get("SESSION_COOKIE_SECURE", "1" if IS_PRODUCTION else "0") == "1"
)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=2)
app.config["SESSION_REFRESH_EACH_REQUEST"] = True
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024  # 1 MB max request payload
app.config["WTF_CSRF_TIME_LIMIT"] = 7200  # 2 hours

csrf = CSRFProtect(app)
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=["200 per hour"],
    storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
)

# ---------------------------------------------------------------------------
# Security constants
# ---------------------------------------------------------------------------
OTP_EXPIRY_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_HOURLY_CAP = 5
VERIFIED_TOKEN_EXPIRY_MINUTES = 15

LOGIN_MAX_FAILS_LOCKOUT = 5
LOGIN_LOCKOUT_SECONDS = 300  # 5 minutes

_ALLOWED_GENDERS = {"", "Male", "Female", "Other", "Prefer not to say"}
_ALLOWED_DOWNLOAD_ENDPOINTS = {
    "download_ishihara_report",
    "download_report",
    "download_mosaic_report",
    "download_unified_report",
}
_EMAIL_RE = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$"
)
_USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,30}$")

_COMMON_PASSWORDS = {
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
_DUMMY_PASSWORD_HASH = generate_password_hash("dummy-timing-equalizer-secret")

_SENSITIVE_PATH_PREFIXES = (
    "/login",
    "/signup",
    "/forgot-password",
    "/reports",
    "/report/",
    "/result",
    "/download-",
    "/account/",
)


# ---------------------------------------------------------------------------
# Utility & validation helpers
# ---------------------------------------------------------------------------
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _mask_email(email: str) -> str:
    """Mask email before logging so full addresses never appear in logs."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    prefix = local[0] if local else "*"
    return f"{prefix}***@{domain}"


def _is_json_request() -> bool:
    return request.is_json or request.path in {
        "/send-otp",
        "/verify-otp",
        "/send-reset-otp",
        "/verify-reset-otp",
    }


def _validate_email(email: str) -> bool:
    return bool(email) and len(email) <= 254 and bool(_EMAIL_RE.match(email))


def _validate_username(username: str) -> bool:
    return bool(username) and bool(_USERNAME_RE.match(username))


def _validate_name(name: str) -> bool:
    if not name or len(name) > 100:
        return False
    return not any(ord(ch) < 32 for ch in name)


def _validate_age(raw_age) -> tuple[bool, int | None]:
    if raw_age is None or str(raw_age).strip() == "":
        return True, None
    try:
        age = int(str(raw_age).strip())
    except ValueError:
        return False, None
    if age < 1 or age > 120:
        return False, None
    return True, age


def _validate_password(
    password: str, username: str = "", email: str = ""
) -> str | None:
    if len(password) < 10:
        return "Password must be at least 10 characters long."
    if len(password) > 128:
        return "Password must be 128 characters or fewer."
    lower_pw = password.lower()
    if lower_pw in _COMMON_PASSWORDS:
        return "That password is too common. Please choose a stronger password."
    if username and lower_pw == username.lower():
        return "Password cannot match your username."
    if email and lower_pw == email.lower():
        return "Password cannot match your email address."
    return None


def _otp_hmac(email: str, purpose: str, code: str) -> str:
    msg = f"{purpose}:{email}:{code}".encode("utf-8")
    return hmac.new(
        app.secret_key.encode("utf-8"), msg, hashlib.sha256
    ).hexdigest()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Security headers, session validation & error handlers
# ---------------------------------------------------------------------------
@app.before_request
def _verify_active_session():
    """Ensure logged-in sessions still match DB user & session_version."""
    user_id = session.get("user_id")
    if user_id is None:
        return
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT id, session_version FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
    except sqlite3.Error:
        logger.exception("Database error verifying session")
        session.clear()
        return
    if row is None or row["session_version"] != session.get("session_version"):
        session.clear()


_STATIC_MTIME_CACHE: dict[str, int] = {}


@app.context_processor
def _inject_static_version():
    """Append file mtime as ?v= on static URLs so browsers never serve stale JS/CSS."""
    def versioned_url_for(endpoint, **values):
        if endpoint == "static":
            filename = values.get("filename")
            if filename:
                cached = None if app.debug else _STATIC_MTIME_CACHE.get(filename)
                if cached is None:
                    file_path = os.path.join(app.static_folder or "static", filename)
                    if os.path.exists(file_path):
                        cached = int(os.path.getmtime(file_path))
                        _STATIC_MTIME_CACHE[filename] = cached
                if cached is not None:
                    values["v"] = cached
        return url_for(endpoint, **values)

    return {"url_for": versioned_url_for}


@app.after_request
def _set_security_headers(response):
    """Apply strict security headers on every response."""
    csp = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "object-src 'none'"
    )
    response.headers["Content-Security-Policy"] = csp
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = (
        "geolocation=(), microphone=(), camera=(), payment=(), usb=()"
    )
    if IS_PRODUCTION or request.is_secure:
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )
    if request.path.startswith("/static/") and request.args.get("v"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif any(request.path.startswith(p) for p in _SENSITIVE_PATH_PREFIXES):
        response.headers["Cache-Control"] = (
            "no-store, no-cache, must-revalidate, private"
        )
        response.headers["Pragma"] = "no-cache"

    # Compress text/JSON/CSS/JS payloads on the wire when client supports gzip
    if (
        not response.direct_passthrough
        and response.status_code == 200
        and "gzip" in request.headers.get("Accept-Encoding", "").lower()
        and "Content-Encoding" not in response.headers
    ):
        ctype = (response.mimetype or "").lower()
        if ctype in (
            "text/html",
            "text/css",
            "text/javascript",
            "application/javascript",
            "application/json",
            "image/svg+xml",
            "application/xml",
            "text/plain",
        ):
            raw_body = response.get_data()
            if len(raw_body) > 512:
                import gzip as _gzip

                gz_body = _gzip.compress(raw_body, compresslevel=5)
                if len(gz_body) < len(raw_body):
                    response.set_data(gz_body)
                    response.headers["Content-Encoding"] = "gzip"
                    response.headers["Vary"] = "Accept-Encoding"
                    response.headers["Content-Length"] = str(len(gz_body))
    return response


@app.errorhandler(CSRFError)
def _handle_csrf_error(exc):
    logger.warning("CSRF validation failed on %s", request.path)
    if _is_json_request():
        return jsonify(ok=False, error="Invalid or missing security token."), 400
    return "Invalid or missing security token. Please refresh and try again.", 400


@app.errorhandler(429)
def _handle_rate_limit(exc):
    if _is_json_request():
        return (
            jsonify(ok=False, error="Too many requests. Please try again later."),
            429,
        )
    return "Too many requests. Please slow down and try again later.", 429


@app.errorhandler(413)
def _handle_payload_too_large(exc):
    if _is_json_request():
        return jsonify(ok=False, error="Request payload is too large."), 413
    return "Request payload is too large.", 413


@app.errorhandler(404)
def _handle_not_found(exc):
    if _is_json_request():
        return jsonify(ok=False, error="Resource not found."), 404
    return (
        render_template(
            "error.html",
            status_code=404,
            error_title="Page Not Found",
            error_message="The page you requested could not be found or may have moved.",
        ),
        404,
    )


@app.errorhandler(500)
def _handle_server_error(exc):
    logger.exception("Unhandled server error on %s", request.path)
    if _is_json_request():
        return jsonify(ok=False, error="Internal server error."), 500
    return (
        render_template(
            "error.html",
            status_code=500,
            error_title="Something Went Wrong",
            error_message="An unexpected server error occurred. Please try again in a moment.",
        ),
        500,
    )


@app.route("/healthz")
def healthz():
    """Lightweight readiness probe verifying SQLite connectivity."""
    try:
        with get_db() as conn:
            conn.execute("SELECT 1").fetchone()
        return jsonify(status="ok"), 200
    except sqlite3.Error:
        return jsonify(status="error"), 503


@app.route("/favicon.ico")
def favicon():
    """Serve a lightweight vector icon so browsers never log 404 for favicon.ico."""
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
        "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
        "<stop offset='0%' stop-color='#ff512f'/><stop offset='50%' stop-color='#ffc83c'/>"
        "<stop offset='100%' stop-color='#4facfe'/></linearGradient></defs>"
        "<rect width='64' height='64' rx='16' fill='#162a38'/>"
        "<circle cx='32' cy='32' r='18' fill='url(#g)'/>"
        "<circle cx='32' cy='32' r='7' fill='#162a38'/></svg>"
    )
    return app.response_class(
        svg,
        mimetype="image/svg+xml",
        headers={"Cache-Control": "public, max-age=604800"},
    )


@app.route("/robots.txt")
def robots_txt():
    """Provide crawl directives for search engines."""
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /reports",
        "Disallow: /result",
        "Disallow: /download-report",
        "Disallow: /download-ishihara-report",
        "Disallow: /download-mosaic-report",
        f"Sitemap: {request.url_root.rstrip('/')}/sitemap.xml",
    ]
    return app.response_class("\n".join(lines) + "\n", mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap_xml():
    """Serve XML sitemap for public screening and info routes."""
    base = request.url_root.rstrip("/")
    public_paths = ["/", "/dashboard", "/test", "/d15", "/mosaic", "/simulation", "/about"]
    urls = "".join(f"<url><loc>{base}{p}</loc></url>" for p in public_paths)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{urls}</urlset>"
    )
    return app.response_class(xml, mimetype="application/xml")


# ---------------------------------------------------------------------------
# Email sending
# ---------------------------------------------------------------------------
def _send_via_brevo_api(recipient_email: str, subject: str, html_body: str) -> tuple[bool, str]:
    """Send email over HTTPS (port 443) via Brevo Transactional Email API."""
    payload = json.dumps(
        {
            "sender": {"email": OTP_SENDER_EMAIL, "name": "Color Vision Detector"},
            "to": [{"email": recipient_email}],
            "subject": subject,
            "htmlContent": html_body,
        }
    )
    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "api-key": BREVO_API_KEY,
    }
    conn = http.client.HTTPSConnection("api.brevo.com", 443, timeout=15)
    try:
        conn.request("POST", "/v3/smtp/email", body=payload, headers=headers)
        resp = conn.getresponse()
        raw_body = resp.read()
        if 200 <= resp.status < 300:
            logger.info(
                "OTP email dispatched via Brevo API for %s",
                _mask_email(recipient_email),
            )
            return True, ""
        err_detail = raw_body.decode("utf-8", errors="replace")[:200]
        logger.error(
            "Brevo API returned HTTP %s while sending OTP: %s",
            resp.status,
            err_detail,
        )
        return False, "Email service temporarily unavailable. Please try again later."
    finally:
        conn.close()


def _send_otp_email(recipient_email: str, otp_code: str) -> tuple[bool, str]:
    """
    Send an OTP email via Brevo HTTPS API (when BREVO_API_KEY is set)
    or configured SMTP (Brevo SMTP, Gmail, or compatible relay).

    Returns (True, "") on success or (False, generic_error_msg) on failure.
    """
    try:
        subject = "Your Color Vision Test OTP"
        html_body = f"""
        <html>
            <body style="font-family: Arial, sans-serif; background-color: #f5f5f5; padding: 20px;">
                <div style="background-color: white; padding: 30px; border-radius: 8px; max-width: 500px; margin: 0 auto;">
                    <h2 style="color: #1a1a2e;">Color Vision Test - Email Verification</h2>
                    <p style="font-size: 16px; color: #333;">Your one-time password is:</p>
                    <div style="background-color: #f0f0f0; padding: 15px; border-radius: 5px; text-align: center; margin: 20px 0;">
                        <p style="font-size: 36px; font-weight: bold; color: #3949ab; letter-spacing: 8px; margin: 0;">{otp_code}</p>
                    </div>
                    <p style="font-size: 14px; color: #666;">This code will expire in <strong>{OTP_EXPIRY_MINUTES} minutes</strong>.</p>
                    <p style="font-size: 12px; color: #999; margin-top: 20px;">
                        <strong>Security Note:</strong> Never share this code with anyone. Our support team will never ask for it.
                    </p>
                </div>
            </body>
        </html>
        """

        if BREVO_API_KEY:
            return _send_via_brevo_api(recipient_email, subject, html_body)

        message = MIMEMultipart("alternative")
        message["Subject"] = subject
        message["From"] = OTP_SENDER_EMAIL
        message["To"] = recipient_email
        message.attach(MIMEText(html_body, "html"))

        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
            server.starttls()
            server.login(SMTP_USER, OTP_SENDER_PASSWORD)
            server.sendmail(OTP_SENDER_EMAIL, recipient_email, message.as_string())

        logger.info("OTP email dispatched for %s", _mask_email(recipient_email))
        return True, ""

    except smtplib.SMTPAuthenticationError:
        logger.error("SMTP authentication failed while sending OTP")
        return False, "Email service temporarily unavailable. Please try again later."
    except smtplib.SMTPException as exc:
        logger.error("SMTP error sending OTP: %s", type(exc).__name__)
        return False, "Failed to send verification email. Please try again later."
    except Exception as exc:
        logger.error("Unexpected error sending OTP: %s", type(exc).__name__)
        return False, "Failed to send verification email. Please try again later."


# ---------------------------------------------------------------------------
# Database management & safe migration
# ---------------------------------------------------------------------------
@contextmanager
def get_db():
    """Yield a SQLite connection with foreign keys enabled and guaranteed cleanup."""
    conn = sqlite3.connect(app.config["DB_PATH"], timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Initialize SQLite database, safely migrate legacy tables, and create indexes."""
    conn = sqlite3.connect(app.config["DB_PATH"], timeout=15.0)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    try:
        c.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error:
        pass

    # 1. Users table (minimized schema)
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            age INTEGER,
            gender TEXT,
            session_version INTEGER NOT NULL DEFAULT 1,
            failed_login_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            created_at TEXT
        )
        """
    )

    c.execute("PRAGMA table_info(users)")
    user_cols = {col[1] for col in c.fetchall()}
    if "session_version" not in user_cols:
        c.execute(
            "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1"
        )
    if "failed_login_attempts" not in user_cols:
        c.execute(
            "ALTER TABLE users ADD COLUMN failed_login_attempts INTEGER NOT NULL DEFAULT 0"
        )
    if "locked_until" not in user_cols:
        c.execute("ALTER TABLE users ADD COLUMN locked_until TEXT")
    if "created_at" not in user_cols:
        c.execute("ALTER TABLE users ADD COLUMN created_at TEXT")

    # 2. test_results table with foreign key to users(id) ON DELETE CASCADE
    c.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='test_results'"
    )
    tr_row = c.fetchone()
    if tr_row is None:
        c.execute(
            """
            CREATE TABLE test_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                test_type TEXT NOT NULL,
                score INTEGER NOT NULL,
                total_questions INTEGER NOT NULL,
                diagnosis TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                answers_json TEXT,
                report_data TEXT,
                user_id INTEGER,
                username TEXT DEFAULT 'Guest',
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
    else:
        tr_sql = tr_row["sql"] or ""
        c.execute("PRAGMA table_info(test_results)")
        tr_cols = {col[1] for col in c.fetchall()}
        if "user_id" not in tr_cols:
            c.execute("ALTER TABLE test_results ADD COLUMN user_id INTEGER")
        if "username" not in tr_cols:
            c.execute(
                "ALTER TABLE test_results ADD COLUMN username TEXT DEFAULT 'Guest'"
            )
        if "FOREIGN KEY" not in tr_sql.upper():
            # Safe table rebuild preserving all existing rows and IDs
            c.execute("PRAGMA foreign_keys = OFF")
            c.execute(
                "UPDATE test_results SET user_id = NULL "
                "WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)"
            )
            c.execute("DROP VIEW IF EXISTS user_test_records")
            c.execute(
                """
                CREATE TABLE test_results_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    test_type TEXT NOT NULL,
                    score INTEGER NOT NULL,
                    total_questions INTEGER NOT NULL,
                    diagnosis TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    answers_json TEXT,
                    report_data TEXT,
                    user_id INTEGER,
                    username TEXT DEFAULT 'Guest',
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """
            )
            c.execute(
                """
                INSERT INTO test_results_new
                    (id, test_type, score, total_questions, diagnosis, timestamp,
                     answers_json, report_data, user_id, username)
                SELECT
                    id, test_type, score, total_questions, diagnosis, timestamp,
                    answers_json, report_data, user_id, COALESCE(username, 'Guest')
                FROM test_results
                """
            )
            c.execute("DROP TABLE test_results")
            c.execute("ALTER TABLE test_results_new RENAME TO test_results")
            c.execute(
                """
                CREATE VIEW IF NOT EXISTS user_test_records AS
                SELECT
                    test_results.id AS Test_ID,
                    IFNULL(users.name, 'Guest') AS Patient_Name,
                    IFNULL(users.email, 'No Email (Guest)') AS Email,
                    test_results.test_type AS Test_Type,
                    test_results.score AS Score,
                    test_results.total_questions AS Total,
                    test_results.diagnosis AS Diagnosis,
                    test_results.timestamp AS Time_Taken
                FROM test_results
                LEFT JOIN users ON test_results.user_id = users.id
                ORDER BY test_results.timestamp DESC
                """
            )

    # 3. Server-side OTP storage table
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS otp_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            purpose TEXT NOT NULL,
            code_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            used INTEGER NOT NULL DEFAULT 0,
            verified_token_hash TEXT,
            verified_expires_at TEXT,
            token_used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )

    # 4. IP-based progressive login lockout table
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS login_attempts (
            ip TEXT PRIMARY KEY,
            failed_count INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            last_attempt_at TEXT NOT NULL
        )
        """
    )

    # 5. Indexes
    c.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_test_results_user_id ON test_results(user_id)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_test_results_user_id_desc "
        "ON test_results(user_id, id DESC)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_test_results_user_type_id "
        "ON test_results(user_id, test_type, id DESC)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_test_results_diagnosis "
        "ON test_results(diagnosis)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_otp_codes_lookup "
        "ON otp_codes(email, purpose, created_at)"
    )

    # 6. Normalize legacy lowercase diagnosis strings in existing records
    legacy_diag_map = {
        "Test Inconclusive (user may not have understood the task)": "Test Inconclusive (Control Plate Accuracy Below Threshold)",
        "Possible Color Vision Deficiency (borderline result)": "Possible Color Vision Deficiency (Borderline Result)",
        "Mild Color Vision Deficiency (type unclear)": "Mild Color Vision Deficiency (Axis Unclear)",
        "Red-Green Color Vision Deficiency (type unclear)": "Red-Green Color Vision Deficiency (Axis Unclear)",
        "Near Normal Color Vision (minor arrangement errors)": "Near Normal Color Vision (Minor Arrangement Errors)",
        "Borderline Color Vision — single confusion-axis crossing detected": "Borderline Color Vision — Single Confusion-Axis Crossing Detected",
        "Mild Color Vision Anomaly — axis unclear; clinical testing recommended": "Mild Color Vision Anomaly — Axis Unclear; Clinical Evaluation Recommended",
        "General Color Vision Deficiency (multiple axes affected)": "General Color Vision Deficiency (Multiple Axes Affected)",
        "Significant Blue-Yellow Color Vision Deficiency (Tritanopia/Tritanomaly)": "Significant Blue-Yellow Color Vision Deficiency (Tritanopia or Tritanomaly)",
        "Protanopia (Severe Red-Green Deficiency — Red blind)": "Protanopia (Severe Red-Green Deficiency — Red Blind)",
        "Deuteranopia (Severe Red-Green Deficiency — Green blind)": "Deuteranopia (Severe Red-Green Deficiency — Green Blind)",
        "Protanomaly (Moderate Red-Green Deficiency — Red weak)": "Protanomaly (Moderate Red-Green Deficiency — Red Weak)",
        "Deuteranomaly (Moderate Red-Green Deficiency — Green weak)": "Deuteranomaly (Moderate Red-Green Deficiency — Green Weak)",
    }
    for old_d, new_d in legacy_diag_map.items():
        c.execute(
            "UPDATE test_results SET diagnosis = ? WHERE diagnosis = ?",
            (new_d, old_d),
        )
    stale_rows = c.execute(
        "SELECT id, diagnosis, report_data FROM test_results WHERE report_data IS NOT NULL"
    ).fetchall()
    for r in stale_rows:
        try:
            rep = json.loads(r["report_data"])
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(rep, dict) and rep.get("diagnosis") in legacy_diag_map:
            rep["diagnosis"] = legacy_diag_map[rep["diagnosis"]]
            c.execute(
                "UPDATE test_results SET report_data = ? WHERE id = ?",
                (json.dumps(rep), r["id"]),
            )

    conn.commit()
    conn.close()


# Initialize database once at startup
init_db()


def save_test_result(
    test_type: str,
    score: int,
    total: int,
    diagnosis: str,
    answers_json: str = None,
    report_data: dict = None,
) -> int:
    """Save a test result to the database. Returns the new row id."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    report_str = json.dumps(report_data) if report_data else None
    user_id = session.get("user_id")
    username = session.get("user_name") or "Guest"

    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            "INSERT INTO test_results "
            "(test_type, score, total_questions, diagnosis, timestamp, answers_json, report_data, user_id, username) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                test_type,
                score,
                total,
                diagnosis,
                ts,
                answers_json,
                report_str,
                user_id,
                username,
            ),
        )
        row_id = c.lastrowid

    if not user_id:
        session["guest_test_id"] = row_id
        guest_ids = list(session.get("guest_test_ids") or [])
        if row_id not in guest_ids:
            guest_ids.append(row_id)
        session["guest_test_ids"] = guest_ids[-10:]

    _invalidate_global_stats_cache()
    return row_id


# Session helpers
def store_report(report: dict) -> None:
    """Store the latest report in the session so result.html can display it."""
    session["last_report"] = report


def get_all_test_results(user_id, include_payloads: bool = True):
    """Fetch all test results belonging strictly to user_id."""
    if not user_id:
        return []
    with get_db() as conn:
        if include_payloads:
            rows = conn.execute(
                "SELECT id, test_type, score, total_questions, diagnosis, timestamp, answers_json, report_data "
                "FROM test_results WHERE user_id = ? ORDER BY id DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, test_type, score, total_questions, diagnosis, timestamp "
                "FROM test_results WHERE user_id = ? ORDER BY id DESC",
                (user_id,),
            ).fetchall()
    return [dict(row) for row in rows]


def _get_latest_modality_rows(user_id) -> list[dict]:
    """Fetch at most 1 latest row (with report_data) per test_type for user_id."""
    if not user_id:
        return []
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, test_type, score, total_questions, diagnosis, timestamp, report_data "
            "FROM test_results WHERE id IN ("
            "  SELECT MAX(id) FROM test_results WHERE user_id = ? GROUP BY test_type"
            ") ORDER BY id DESC",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_test_result_by_id(result_id: int) -> dict | None:
    """Fetch a single test result by id (including user_id for ownership checks)."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, test_type, score, total_questions, diagnosis, timestamp, "
            "answers_json, report_data, user_id "
            "FROM test_results WHERE id = ?",
            (result_id,),
        ).fetchone()
    return dict(row) if row else None


def _parse_display_readiness(raw_json: str) -> dict:
    """Validate and summarize browser-side display readiness self-check metadata."""
    default = {
        "checked": False,
        "status": "Unverified",
        "tone": "muted",
        "contrast_ok": False,
        "filters_off": False,
        "lighting_ok": False,
        "bw_mode": False,
        "gamut": "unknown",
    }
    if not raw_json or not isinstance(raw_json, str) or len(raw_json) > 1024:
        return default
    try:
        parsed = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError):
        return default
    if not isinstance(parsed, dict):
        return default

    checked = bool(parsed.get("checked", False))
    contrast_ok = bool(parsed.get("contrast_ok", False))
    filters_off = bool(parsed.get("filters_off", False))
    lighting_ok = bool(parsed.get("lighting_ok", False))
    bw_mode = bool(parsed.get("bw_mode", False))
    gamut = str(parsed.get("gamut", "unknown")).strip().lower()
    if gamut not in {"p3", "srgb", "unknown"}:
        gamut = "unknown"

    if not checked:
        status = "Unverified"
        tone = "muted"
    elif contrast_ok and filters_off and lighting_ok and not bw_mode:
        status = "Optimal (User-Verified)"
        tone = "good"
    else:
        status = "Suboptimal (Conditions Flagged)"
        tone = "warn"

    return {
        "checked": checked,
        "status": status,
        "tone": tone,
        "contrast_ok": contrast_ok,
        "filters_off": filters_off,
        "lighting_ok": lighting_ok,
        "bw_mode": bw_mode,
        "gamut": gamut,
    }


def _get_user_or_guest_tests() -> list[dict]:
    """Return latest-per-modality test rows owned by the logged-in user or current guest session."""
    user_id = session.get("user_id")
    if user_id:
        return _get_latest_modality_rows(user_id)

    guest_id_set = {
        int(gid)
        for gid in (session.get("guest_test_ids") or [])
        if isinstance(gid, int) and not isinstance(gid, bool)
    }
    if not guest_id_set:
        return []
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, test_type, score, total_questions, diagnosis, timestamp, report_data "
            "FROM test_results WHERE user_id IS NULL ORDER BY id DESC LIMIT 40"
        ).fetchall()
    return [dict(r) for r in rows if r["id"] in guest_id_set]


def _classify_modality_finding(test_type: str, diagnosis: str, rdata: dict) -> dict:
    """Map an individual test diagnosis string into structured clinical axis & tier."""
    dlow = (diagnosis or "").lower()
    summary = rdata.get("summary") if isinstance(rdata, dict) else {}
    summary = summary if isinstance(summary, dict) else {}

    if "inconclusive" in dlow or "insufficient" in dlow:
        return {"axis": "Inconclusive", "tier": "inconclusive", "valid": False}

    if "near normal" in dlow:
        return {"axis": "Normal", "tier": "borderline", "valid": True}
    if "normal" in dlow:
        return {"axis": "Normal", "tier": "normal", "valid": True}

    axis = "Unclear"
    if "protan" in dlow:
        axis = "Protan"
    elif "deutan" in dlow:
        axis = "Deutan"
    elif "tritan" in dlow or "blue-yellow" in dlow:
        axis = "Tritan"
    elif "red-green" in dlow:
        axis = "Red-Green"
    elif "multiple" in dlow or "general" in dlow:
        axis = "General"

    if test_type == "d15" and axis == "Unclear":
        ca = summary.get("confusion_axis")
        if ca in {"Protan", "Deutan", "Tritan"}:
            axis = ca

    if "severe" in dlow or "strong" in dlow or "protanopia" in dlow or "deuteranopia" in dlow or "tritanopia" in dlow:
        tier = "severe"
    elif "significant" in dlow or "moderate" in dlow or "anomaly" in dlow:
        tier = "moderate"
    elif "mild" in dlow:
        tier = "mild"
    elif "borderline" in dlow or "possible" in dlow:
        tier = "borderline"
    else:
        tier = "moderate"

    return {"axis": axis, "tier": tier, "valid": True}


def build_unified_profile(tests: list[dict]) -> dict:
    """Synthesize Ishihara, D-15, and Mosaic results into one clinician-ready profile."""
    modality_labels = {
        "ishihara": "Ishihara Plate Test",
        "d15": "Farnsworth D-15",
        "mosaic": "Mosaic Color Test",
    }
    latest_by_type = {}
    for row in tests:
        tt = row.get("test_type")
        if tt in modality_labels and tt not in latest_by_type:
            rdata = {}
            raw_rd = row.get("report_data")
            if isinstance(raw_rd, str) and raw_rd:
                try:
                    rdata = json.loads(raw_rd)
                except (json.JSONDecodeError, TypeError):
                    rdata = {}
            cls = _classify_modality_finding(tt, row.get("diagnosis", ""), rdata)
            readiness = rdata.get("display_readiness") if isinstance(rdata, dict) else None
            if not isinstance(readiness, dict):
                readiness = _parse_display_readiness("")
            latest_by_type[tt] = {
                "id": row.get("id"),
                "test_type": tt,
                "label": modality_labels[tt],
                "score": row.get("score"),
                "total": row.get("total_questions"),
                "diagnosis": row.get("diagnosis", ""),
                "timestamp": row.get("timestamp", ""),
                "axis": cls["axis"],
                "tier": cls["tier"],
                "valid": cls["valid"],
                "readiness": readiness,
                "summary": rdata.get("summary", {}) if isinstance(rdata, dict) else {},
            }

    completed_types = list(latest_by_type.keys())
    missing_tests = [
        modality_labels[k] for k in ("ishihara", "d15", "mosaic") if k not in latest_by_type
    ]
    valid_mods = [m for m in latest_by_type.values() if m["valid"]]
    inconclusive_mods = [m for m in latest_by_type.values() if not m["valid"]]
    inconclusive_notes = [
        f"{m['label']}: {m['diagnosis']}" for m in inconclusive_mods
    ]

    # Latest display readiness across available tests
    latest_readiness = _parse_display_readiness("")
    if tests:
        for row in tests:
            raw_rd = row.get("report_data")
            if isinstance(raw_rd, str) and raw_rd:
                try:
                    rd = json.loads(raw_rd)
                    if isinstance(rd.get("display_readiness"), dict):
                        latest_readiness = rd["display_readiness"]
                        break
                except (json.JSONDecodeError, TypeError):
                    pass

    if not completed_types:
        return {
            "has_data": False,
            "completed_count": 0,
            "valid_count": 0,
            "missing_tests": missing_tests,
            "modalities": latest_by_type,
            "consensus_title": "No Screening Results Yet",
            "agreement_level": "Incomplete",
            "clinical_explanation": "Complete at least one screening test (Ishihara, Farnsworth D-15, or Mosaic) to generate a unified color vision profile.",
            "inconclusive_notes": [],
            "latest_readiness": latest_readiness,
            "simulator_preset": {
                "axis": "normal",
                "severity": 0,
                "label": "Normal Vision (No Screening Data)",
                "note": "Take a screening test first to unlock your personalized preset.",
                "is_estimated": False,
            },
        }

    if not valid_mods:
        return {
            "has_data": True,
            "completed_count": len(completed_types),
            "valid_count": 0,
            "missing_tests": missing_tests,
            "modalities": latest_by_type,
            "consensus_title": "Screening Inconclusive — Retest Recommended",
            "agreement_level": "Inconclusive",
            "clinical_explanation": "Available test submissions were flagged as inconclusive (e.g., control plate accuracy below threshold). Repeat testing under verified display conditions is recommended.",
            "inconclusive_notes": inconclusive_notes,
            "latest_readiness": latest_readiness,
            "simulator_preset": {
                "axis": "normal",
                "severity": 0,
                "label": "Inconclusive Screening",
                "note": "Inconclusive results cannot estimate a color vision profile.",
                "is_estimated": False,
            },
        }

    # Analyze valid modalities
    abnormal_mods = [m for m in valid_mods if m["axis"] != "Normal"]
    normal_mods = [m for m in valid_mods if m["axis"] == "Normal"]

    ish = latest_by_type.get("ishihara")
    d15_m = latest_by_type.get("d15")
    mos = latest_by_type.get("mosaic")

    rg_axes = {"Protan", "Deutan", "Red-Green"}
    abnormal_axes = [m["axis"] for m in abnormal_mods]

    def _highest_tier(mods):
        rank = {"normal": 0, "borderline": 1, "mild": 2, "moderate": 3, "severe": 4}
        return max((m["tier"] for m in mods), key=lambda t: rank.get(t, 0))

    # Determine consensus title, agreement level, and explanation
    if not abnormal_mods:
        agreement_level = "Consistent" if len(valid_mods) >= 2 else "Single-Test Screening Only"
        consensus_title = (
            "Normal Color Vision (Cross-Validated)"
            if len(valid_mods) >= 2
            else "Normal Color Vision (Preliminary)"
        )
        tritan_checked = (d15_m and d15_m["valid"]) or (mos and mos["valid"])
        if tritan_checked:
            clinical_explanation = (
                "All completed valid screening modalities indicate normal color discrimination across tested pathways. "
                "Consumer screens cannot replace calibrated clinical testing for occupational certification."
            )
        else:
            clinical_explanation = (
                "Ishihara screening passed within normal limits. Note that Ishihara plates screen primarily for red-green "
                "deficiencies; completing Farnsworth D-15 or Mosaic is recommended to screen blue-yellow (tritan) pathways."
            )
        sim_axis = "normal"
        sim_severity = 0
        sim_label = "Normal Color Vision (0%)"
        sim_note = "Your screening tests align with normal trichromatic vision."
    else:
        # Resolve dominant axis cleanly
        specific_axes = [a for a in abnormal_axes if a in {"Protan", "Deutan", "Tritan"}]
        has_rg = any(a in rg_axes for a in abnormal_axes)
        has_tritan = "Tritan" in abnormal_axes

        # Check clinical split: Ishihara RG abnormal + D-15 Normal (classic mild anomalous trichromacy pattern)
        if (
            ish and ish["valid"] and ish["axis"] in rg_axes
            and d15_m and d15_m["valid"] and d15_m["axis"] == "Normal"
            and not has_tritan
        ):
            agreement_level = "Expected Clinical Split (Mild Signal)"
            chosen_axis = ish["axis"] if ish["axis"] in {"Protan", "Deutan"} else "Red-Green"
            consensus_title = f"Mild {chosen_axis} Screening Signal (Ishihara Positive, D-15 Passed)"
            clinical_explanation = (
                "Ishihara detected red-green plate errors while Farnsworth D-15 arrangement remained normal/near-normal. "
                "Clinically, this pattern is consistent with mild anomalous trichromacy (where D-15 often passes) or "
                "screen/lighting variance. Repeat under optimal display conditions or consult an eye-care specialist."
            )
            est_tier = "mild"
        elif has_rg and has_tritan and "General" not in abnormal_axes:
            agreement_level = "Conflicting Axes"
            chosen_axis = specific_axes[0] if specific_axes else "General"
            consensus_title = "Mixed / Conflicting Screening Signals (RG & Blue-Yellow)"
            clinical_explanation = (
                "Different tests flagged both red-green and blue-yellow axes. Mixed findings can result from uncalibrated "
                "display filters (e.g., Night Shift), fatigue, or broader color discrimination loss. Clinical evaluation is advised."
            )
            est_tier = _highest_tier(abnormal_mods)
        elif len(set(a if a not in {"Protan", "Deutan"} else "RG" for a in abnormal_axes)) == 1 and not normal_mods and len(valid_mods) >= 2:
            agreement_level = "Consistent"
            chosen_axis = specific_axes[0] if specific_axes else abnormal_axes[0]
            est_tier = _highest_tier(abnormal_mods)
            tier_title = est_tier.capitalize()
            consensus_title = f"Consistent {chosen_axis} Screening Signal ({tier_title})"
            clinical_explanation = (
                f"Multiple screening modalities independently flagged the {chosen_axis} pathway. "
                "Because online displays are uncalibrated, severity tiers are screening estimates rather than formal diagnoses."
            )
        else:
            agreement_level = "Partial Agreement" if len(valid_mods) >= 2 else "Single-Test Screening Only"
            chosen_axis = specific_axes[0] if specific_axes else abnormal_axes[0]
            est_tier = _highest_tier(abnormal_mods)
            consensus_title = f"{chosen_axis} Screening Signal ({est_tier.capitalize()})"
            clinical_explanation = (
                "Available valid screening data suggests reduced color discrimination along the flagged pathway. "
                "Completing all three modalities improves cross-validation."
            )

        # Derive personalized simulator preset
        severity_map = {"borderline": 35, "mild": 45, "moderate": 70, "severe": 100}
        sim_severity = severity_map.get(est_tier, 65)
        if chosen_axis == "Protan":
            sim_axis = "protanopia"
            sim_label = f"Estimated Protan ({est_tier.capitalize()}, {sim_severity}%)"
            sim_note = "Estimated from your screening profile using Machado (2009) linear-sRGB interpolation."
        elif chosen_axis == "Deutan":
            sim_axis = "deuteranopia"
            sim_label = f"Estimated Deutan ({est_tier.capitalize()}, {sim_severity}%)"
            sim_note = "Estimated from your screening profile using Machado (2009) linear-sRGB interpolation."
        elif chosen_axis == "Tritan":
            sim_axis = "tritanopia"
            sim_label = f"Estimated Tritan ({est_tier.capitalize()}, {sim_severity}%)"
            sim_note = "Estimated from your screening profile using Machado (2009) linear-sRGB interpolation."
        else:
            sim_axis = "deuteranopia"
            sim_label = f"Estimated Red-Green ({est_tier.capitalize()}, {sim_severity}%)"
            sim_note = "Axis was not separated between Protan/Deutan; preview defaults to Deutan (most common red-green type)."

    return {
        "has_data": True,
        "completed_count": len(completed_types),
        "valid_count": len(valid_mods),
        "missing_tests": missing_tests,
        "modalities": latest_by_type,
        "consensus_title": consensus_title,
        "agreement_level": agreement_level,
        "clinical_explanation": clinical_explanation,
        "inconclusive_notes": inconclusive_notes,
        "latest_readiness": latest_readiness,
        "simulator_preset": {
            "axis": sim_axis,
            "severity": sim_severity,
            "label": sim_label,
            "note": sim_note,
            "is_estimated": True,
        },
    }


def _get_authorized_report(report_id: int) -> dict | None:
    """
    Verify that report_id belongs to the current logged-in user, or to the
    guest session that created it. Returns None otherwise (callers abort 404).
    """
    row = get_test_result_by_id(report_id)
    if not row:
        return None
    user_id = session.get("user_id")
    if user_id is not None:
        return row if row.get("user_id") == user_id else None

    guest_ids = set(session.get("guest_test_ids") or [])
    if session.get("guest_test_id") is not None:
        guest_ids.add(session.get("guest_test_id"))
    if row.get("user_id") is None and row["id"] in guest_ids:
        return row
    return None


# Ishihara Test
# Plate types:
#   "vanishing"      – only normal vision sees the digit; CB sees nothing ("")
#   "transformation" – normal and CB see different digits
#   "hidden"         – only CB sees the digit; normal vision sees nothing ("")
#   "diagnostic"     – distinguishes Protan from Deutan (different CB answers)
ISHIHARA_PLATES = [
    {
        "id": 1,
        "image": "plate1.png",
        "type": "control",
        "normal_answer": "12",
        "protan_answer": "12",
        "deutan_answer": "12",
        "description": "12",
    },
    {
        "id": 2,
        "image": "plate2.png",
        "type": "transformation",
        "normal_answer": "8",
        "protan_answer": "3",
        "deutan_answer": "3",
        "description": "8",
    },
    {
        "id": 3,
        "image": "plate3.png",
        "type": "transformation",
        "normal_answer": "29",
        "protan_answer": "70",
        "deutan_answer": "70",
        "description": "29",
    },
    {
        "id": 4,
        "image": "plate4.png",
        "type": "vanishing",
        "normal_answer": "2",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "2",
    },
    {
        "id": 5,
        "image": "plate5.png",
        "type": "transformation",
        "normal_answer": "3",
        "protan_answer": "5",
        "deutan_answer": "5",
        "description": "3",
    },
    {
        "id": 6,
        "image": "plate6.png",
        "type": "transformation",
        "normal_answer": "15",
        "protan_answer": "17",
        "deutan_answer": "17",
        "description": "15",
    },
    {
        "id": 7,
        "image": "plate7.png",
        "type": "transformation",
        "normal_answer": "74",
        "protan_answer": "21",
        "deutan_answer": "21",
        "description": "74",
    },
    {
        "id": 8,
        "image": "plate8.png",
        "type": "vanishing",
        "normal_answer": "6",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "6",
    },
    {
        "id": 9,
        "image": "plate9.png",
        "type": "vanishing",
        "normal_answer": "45",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "45",
    },
    {
        "id": 10,
        "image": "plate10.png",
        "type": "vanishing",
        "normal_answer": "5",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "5",
    },
    {
        "id": 11,
        "image": "plate11.png",
        "type": "vanishing",
        "normal_answer": "7",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "7",
    },
    {
        "id": 12,
        "image": "plate12.png",
        "type": "vanishing",
        "normal_answer": "16",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "16",
    },
    {
        "id": 13,
        "image": "plate13.png",
        "type": "vanishing",
        "normal_answer": "73",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "73",
    },
    {
        "id": 14,
        "image": "plate14.png",
        "type": "diagnostic",
        "normal_answer": "26",
        "protan_answer": "6",
        "deutan_answer": "2",
        "description": "26",
    },
    {
        "id": 15,
        "image": "plate15.png",
        "type": "diagnostic",
        "normal_answer": "42",
        "protan_answer": "2",
        "deutan_answer": "4",
        "description": "42",
    },
]


def _score_plate(plate: dict, user_answer: str) -> dict:
    """
    Evaluate a single plate response and return per-type scoring points.
    """
    ua = user_answer.strip().lower()
    normal = plate["normal_answer"].strip().lower()
    protan = (plate.get("protan_answer") or "").strip().lower()
    deutan = (plate.get("deutan_answer") or "").strip().lower()
    ptype = plate["type"]
    result = "incorrect"
    normal_point = protan_point = deutan_point = 0
    sees_nothing = ua in ("", "nothing", "none", "0", "x", "-")

    if ptype == "vanishing":
        if ua == normal:
            result = "normal"
            normal_point = 1
        elif protan and deutan and protan == deutan and ua == protan:
            result = "colorblind"
        elif protan and ua == protan:
            result = "protan"
            protan_point = 1
        elif deutan and ua == deutan:
            result = "deutan"
            deutan_point = 1
        elif sees_nothing:
            result = "colorblind"

    elif ptype == "transformation":
        if ua == normal:
            result = "normal"
            normal_point = 1
        elif protan and deutan and protan == deutan and ua == protan:
            result = "colorblind"
        elif protan and ua == protan:
            result = "protan"
            protan_point = 1
        elif deutan and ua == deutan:
            result = "deutan"
            deutan_point = 1

    elif ptype == "hidden":
        if sees_nothing:
            result = "normal"
            normal_point = 1
        elif protan and ua == protan:
            result = "protan"
            protan_point = 1
        elif deutan and ua == deutan:
            result = "deutan"
            deutan_point = 1

    elif ptype == "diagnostic":
        if ua == normal:
            result = "normal"
            normal_point = 1
        elif protan and ua == protan:
            result = "protan"
            protan_point = 1
        elif deutan and ua == deutan:
            result = "deutan"
            deutan_point = 1

    elif ptype == "control":
        if ua == normal:
            result = "normal"
            normal_point = 1

    cb_point = 1 if result in ("protan", "deutan", "colorblind") else 0

    return {
        "normal_point": normal_point,
        "protan_point": protan_point,
        "deutan_point": deutan_point,
        "cb_point": cb_point,
        "result": result,
    }


def build_ishihara_diagnosis(
    normal_score: int,
    protan_score: int,
    deutan_score: int,
    total: int,
    scored_answers: list = None,
) -> str:
    """Produce a clinically responsible screening finding from aggregated plate scores."""
    if total <= 0:
        return "Insufficient data to determine result."

    if scored_answers:
        for ans in scored_answers:
            if ans.get("type") == "control" and ans.get("result") != "normal":
                return "Test Inconclusive (Control Plate #1 Missed — Verify Display & Viewing Conditions)"

    normal_pct = normal_score / total
    cb_score = (
        scored_answers
        and sum(1 for a in scored_answers if a.get("result") == "colorblind")
    ) or 0

    if normal_pct >= 0.90:
        return "Normal Color Vision"

    if normal_pct >= 0.70:
        if protan_score > 0 and protan_score > deutan_score:
            return "Mild Protan Screening Signal (Weak Red Sensitivity)"
        if deutan_score > 0 and deutan_score > protan_score:
            return "Mild Deutan Screening Signal (Weak Green Sensitivity)"
        return "Mild Color Vision Screening Signal (Axis Unclear)"

    protan_dominant = protan_score > deutan_score
    deutan_dominant = deutan_score > protan_score
    protan_pct = protan_score / total
    deutan_pct = deutan_score / total

    if protan_dominant:
        if protan_pct >= 0.20:
            return "Protan Screening Signal (Strong Red-Green Pattern)"
        return "Protan Screening Signal (Moderate Red-Green Pattern)"

    if deutan_dominant:
        if deutan_pct >= 0.20:
            return "Deutan Screening Signal (Strong Red-Green Pattern)"
        return "Deutan Screening Signal (Moderate Red-Green Pattern)"

    if cb_score > 0 or (normal_pct < 0.50):
        return "Red-Green Color Vision Screening Signal (Axis Unclear)"

    return "Possible Color Vision Deficiency (Borderline Result)"


# Farnsworth D-15 — Munsell-calibrated clinical sRGB caps & confusion axes
D15_CAPS = [
    {"id": 0, "label": "Cap 0", "hex": "#3776a1"},
    {"id": 1, "label": "Cap 1", "hex": "#38829b"},
    {"id": 2, "label": "Cap 2", "hex": "#398a90"},
    {"id": 3, "label": "Cap 3", "hex": "#3a9080"},
    {"id": 4, "label": "Cap 4", "hex": "#47926f"},
    {"id": 5, "label": "Cap 5", "hex": "#5e915c"},
    {"id": 6, "label": "Cap 6", "hex": "#7a8d4b"},
    {"id": 7, "label": "Cap 7", "hex": "#948647"},
    {"id": 8, "label": "Cap 8", "hex": "#aa7c4e"},
    {"id": 9, "label": "Cap 9", "hex": "#b8725b"},
    {"id": 10, "label": "Cap 10", "hex": "#be6c6c"},
    {"id": 11, "label": "Cap 11", "hex": "#bb6a7f"},
    {"id": 12, "label": "Cap 12", "hex": "#b16b92"},
    {"id": 13, "label": "Cap 13", "hex": "#9e6fa3"},
    {"id": 14, "label": "Cap 14", "hex": "#8774ad"},
    {"id": 15, "label": "Cap 15", "hex": "#6e78b0"},
]
CORRECT_D15_ORDER = list(range(16))

D15_CONFUSION_AXES = {
    "Protan": (frozenset({1, 2}), frozenset({12, 13})),
    "Deutan": (frozenset({4, 5}), frozenset({10, 11})),
    "Tritan": (frozenset({6, 7}), frozenset({14, 15})),
}


def _step_error(a: int, b: int) -> int:
    return max(0, abs(b - a) - 1)


def _count_crossings(user_order: list) -> dict:
    crossings = {axis: 0 for axis in D15_CONFUSION_AXES}

    for i in range(len(user_order) - 1):
        a = user_order[i]
        b = user_order[i + 1]

        for axis_name, (pole1, pole2) in D15_CONFUSION_AXES.items():
            def near(cap_id, pole):
                return any(abs(cap_id - p) <= 1 for p in pole)

            if (near(a, pole1) and near(b, pole2)) or (
                near(a, pole2) and near(b, pole1)
            ):
                crossings[axis_name] += 1

    return crossings


def score_d15(user_order: list) -> dict:
    """Score a Farnsworth D-15 arrangement."""
    cap_map = {c["id"]: c for c in D15_CAPS}
    total_error = 0
    sequence = []

    for pos, cap_id in enumerate(user_order):
        step_error = 0
        if pos > 0:
            step_error = _step_error(user_order[pos - 1], cap_id)
            total_error += step_error

        sequence.append(
            {
                "position": pos,
                "cap_id": cap_id,
                "hex": cap_map[cap_id]["hex"],
                "step_error": step_error,
            }
        )

    axis_crossings = _count_crossings(user_order)
    total_crossings = sum(axis_crossings.values())

    dominant_axis = None
    if total_crossings > 0:
        dominant_axis = max(axis_crossings, key=axis_crossings.get)
        if axis_crossings[dominant_axis] == 0:
            dominant_axis = None

    return {
        "total_error_score": total_error,
        "crossings": total_crossings,
        "confusion_axis": dominant_axis,
        "axis_crossings": axis_crossings,
        "sequence": sequence,
        "full_order": user_order,
    }


def diagnose_d15(summary: dict) -> str:
    """Produce a diagnosis from the D-15 scoring summary."""
    error = summary.get("total_error_score", 0)
    cross = summary.get("crossings", 0)
    axis = summary.get("confusion_axis")
    ac = summary.get("axis_crossings", {})

    if error == 0 and cross == 0:
        return "Normal Color Vision"

    if error <= 4 and cross == 0:
        return "Near Normal Color Vision (Minor Arrangement Errors)"

    if cross == 1:
        if axis == "Protan":
            return "Borderline — Possible Mild Protanomaly (Weak Red Sensitivity)"
        if axis == "Deutan":
            return "Borderline — Possible Mild Deuteranomaly (Weak Green Sensitivity)"
        if axis == "Tritan":
            return "Borderline — Possible Mild Tritanomaly (Weak Blue-Yellow Sensitivity)"
        return "Borderline Color Vision — Single Confusion-Axis Crossing Detected"

    protan_cross = ac.get("Protan", 0)
    deutan_cross = ac.get("Deutan", 0)
    tritan_cross = ac.get("Tritan", 0)
    severe_thresh = 3

    if axis == "Protan":
        if protan_cross >= severe_thresh:
            return "Protanopia (Severe Red-Green Deficiency — Red Blind)"
        return "Protanomaly (Moderate Red-Green Deficiency — Red Weak)"

    if axis == "Deutan":
        if deutan_cross >= severe_thresh:
            return "Deuteranopia (Severe Red-Green Deficiency — Green Blind)"
        return "Deuteranomaly (Moderate Red-Green Deficiency — Green Weak)"

    if axis == "Tritan":
        if tritan_cross >= severe_thresh:
            return "Tritanopia (Severe Blue-Yellow Deficiency — Blue Blind)"
        return "Tritanomaly (Moderate Blue-Yellow Deficiency — Blue Weak)"

    if cross >= 4:
        return "General Color Vision Deficiency"

    return "Mild Color Vision Anomaly — Axis Unclear; Clinical Evaluation Recommended"


# ---- Mosaic Color Test configuration ----
def _build_tiles(group_colors):
    tiles = []
    for gi, colors in enumerate(group_colors):
        for hex_color in colors:
            tiles.append({"color": hex_color, "true_group": gi})
    return tiles


_RG_PLATE_GROUPS = [
    ["#c0392b", "#e74c3c", "#e55039", "#d32f2f", "#f44336", "#b71c1c", "#ef9a9a", "#ef5350", "#c62828"],
    ["#27ae60", "#2ecc71", "#43a047", "#388e3c", "#66bb6a", "#1b5e20", "#a5d6a7", "#4caf50", "#2e7d32"],
    ["#1565c0", "#1976d2", "#1e88e5", "#2196f3", "#42a5f5", "#0d47a1", "#90caf9", "#64b5f6", "#2979ff"],
    ["#6a1b9a", "#7b1fa2", "#8e24aa", "#9c27b0", "#ab47bc", "#4a148c", "#ce93d8", "#ba68c8", "#8e44ad"],
]

_BY_PLATE_GROUPS = [
    ["#1565c0", "#1976d2", "#1e88e5", "#2196f3", "#42a5f5", "#0d47a1", "#90caf9", "#64b5f6", "#2979ff"],
    ["#f9a825", "#f57f17", "#ffb300", "#ffa000", "#ff8f00", "#e65100", "#ffe082", "#ffca28", "#fb8c00"],
    ["#c0392b", "#e74c3c", "#e55039", "#d32f2f", "#f44336", "#b71c1c", "#ef9a9a", "#ef5350", "#c62828"],
    ["#27ae60", "#2ecc71", "#43a047", "#388e3c", "#66bb6a", "#1b5e20", "#a5d6a7", "#4caf50", "#2e7d32"],
]

_CONTROL_PLATE_GROUPS = [
    ["#c0392b", "#e74c3c", "#e55039", "#d32f2f", "#f44336", "#b71c1c", "#ef9a9a", "#ef5350", "#c62828"],
    ["#1565c0", "#1976d2", "#1e88e5", "#2196f3", "#42a5f5", "#0d47a1", "#90caf9", "#64b5f6", "#2979ff"],
    ["#27ae60", "#2ecc71", "#43a047", "#388e3c", "#66bb6a", "#1b5e20", "#a5d6a7", "#4caf50", "#2e7d32"],
    ["#f9a825", "#f57f17", "#ffb300", "#ffa000", "#ff8f00", "#e65100", "#ffe082", "#ffca28", "#fb8c00"],
]

MOSAIC_PLATES = [
    {
        "id": 1,
        "type": "control",
        "tiles": _build_tiles(_CONTROL_PLATE_GROUPS),
        "group_labels": ["Group A", "Group B", "Group C", "Group D"],
        "group_swatches": ["#e74c3c", "#2196f3", "#2ecc71", "#ffb300"],
    },
    {
        "id": 2,
        "type": "rg",
        "tiles": _build_tiles(_RG_PLATE_GROUPS),
        "group_labels": ["Group A", "Group B", "Group C", "Group D"],
        "group_swatches": ["#e74c3c", "#2ecc71", "#2196f3", "#9c27b0"],
    },
    {
        "id": 3,
        "type": "by",
        "tiles": _build_tiles(_BY_PLATE_GROUPS),
        "group_labels": ["Group A", "Group B", "Group C", "Group D"],
        "group_swatches": ["#2196f3", "#ffb300", "#e74c3c", "#2ecc71"],
    },
]


def _score_mosaic_plate(plate: dict, tile_records: list) -> dict:
    """
    Score one mosaic plate strictly from server-side tile ground truth,
    ignoring any client-supplied true_group values.
    """
    color_to_group = {
        t["color"].lower(): t["true_group"] for t in plate["tiles"]
    }
    ptype = plate["type"]

    correct = 0
    rg_errors = 0
    tritan_errors = 0
    unassigned = 0
    total_assigned = 0

    for rec in tile_records:
        color = str(rec.get("color", "")).strip().lower()
        tg = color_to_group[color]
        ag = rec.get("assigned_group", -1)

        if ag == -1:
            unassigned += 1
            continue

        total_assigned += 1
        if ag == tg:
            correct += 1
        else:
            if ptype == "rg" and {tg, ag} == {0, 1}:
                rg_errors += 1
            elif ptype == "by" and {tg, ag} == {0, 1}:
                tritan_errors += 1

    return {
        "correct": correct,
        "total_assigned": total_assigned,
        "rg_errors": rg_errors,
        "tritan_errors": tritan_errors,
        "unassigned": unassigned,
    }


def diagnose_mosaic(summary: dict) -> str:
    """Produce a screening finding from aggregated mosaic scores."""
    ctrl_acc = summary.get("control_accuracy", 1.0)
    if ctrl_acc < 0.5:
        return "Test Inconclusive (Control Plate Accuracy Below Threshold)"

    rg_err = summary.get("total_rg_errors", 0)
    trit_err = summary.get("total_tritan_errors", 0)
    total_tiles = summary.get("total_tiles", 1)

    # Confusion errors only occur between the 2 target confusion groups (half of plate tiles)
    rg_confusion_tiles = max(1, (summary.get("rg_total") or total_tiles) / 2)
    by_confusion_tiles = max(1, (summary.get("by_total") or total_tiles) / 2)

    rg_rate = rg_err / rg_confusion_tiles
    trit_rate = trit_err / by_confusion_tiles

    if rg_rate >= 0.25 and trit_rate >= 0.25:
        return "General Color Vision Screening Signal (Multiple Axes Affected)"
    if rg_rate >= 0.30:
        return "Significant Red-Green Screening Signal (Protan or Deutan)"
    if rg_rate >= 0.15:
        return "Mild Red-Green Screening Signal"
    if trit_rate >= 0.30:
        return "Significant Blue-Yellow Screening Signal (Tritan Axis)"
    if trit_rate >= 0.15:
        return "Mild Blue-Yellow Screening Signal"
    return "Normal Color Vision"


@app.route("/mosaic", methods=["GET"])
def mosaic():
    plates_for_client = []
    for plate in MOSAIC_PLATES:
        shuffled_colors = [{"color": t["color"]} for t in plate["tiles"]]
        secrets.SystemRandom().shuffle(shuffled_colors)
        plates_for_client.append(
            {
                "id": plate["id"],
                "type": plate["type"],
                "tiles": shuffled_colors,
                "group_labels": plate["group_labels"],
                "group_swatches": plate["group_swatches"],
            }
        )
    secrets.SystemRandom().shuffle(plates_for_client)
    return render_template(
        "mosaic.html",
        questions_json=json.dumps(plates_for_client),
        total_questions=len(plates_for_client),
    )


@app.route("/submit-mosaic", methods=["POST"])
def submit_mosaic():
    raw = request.form.get("mosaicAnswersJson", "")
    try:
        rounds = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return "Invalid Mosaic submission payload.", 400

    if not isinstance(rounds, list) or not (1 <= len(rounds) <= len(MOSAIC_PLATES)):
        return "Invalid Mosaic submission payload.", 400

    plate_lookup = {p["id"]: p for p in MOSAIC_PLATES}
    seen_plate_ids = set()

    details = []
    total_rg_errors = 0
    total_tritan_errors = 0
    total_correct = 0
    total_tiles = 0
    rg_correct = 0
    rg_total = 0
    by_correct = 0
    by_total = 0
    control_correct = 0
    control_tiles = 0

    for rnd in rounds:
        if not isinstance(rnd, dict):
            return "Invalid Mosaic round data.", 400
        pid = rnd.get("id")
        if isinstance(pid, bool) or not isinstance(pid, int) or pid in seen_plate_ids:
            return "Invalid Mosaic plate identifier.", 400
        plate = plate_lookup.get(pid)
        if plate is None:
            return "Unknown Mosaic plate.", 400
        seen_plate_ids.add(pid)

        tile_records = rnd.get("tiles")
        if not isinstance(tile_records, list) or len(tile_records) != len(plate["tiles"]):
            return "Invalid Mosaic tile count.", 400

        expected_colors = Counter(t["color"].lower() for t in plate["tiles"])
        submitted_colors = Counter()
        clean_records = []
        for rec in tile_records:
            if not isinstance(rec, dict):
                return "Invalid Mosaic tile entry.", 400
            color = str(rec.get("color", "")).strip().lower()
            ag = rec.get("assigned_group", -1)
            if isinstance(ag, bool) or not isinstance(ag, int) or ag not in (-1, 0, 1, 2, 3):
                return "Invalid Mosaic group assignment.", 400
            submitted_colors[color] += 1
            clean_records.append({"color": color, "assigned_group": ag})

        if submitted_colors != expected_colors:
            return "Mosaic tile set mismatch.", 400

        ptype = plate["type"]
        sc = _score_mosaic_plate(plate, clean_records)

        round_tiles = sc["total_assigned"] + sc["unassigned"]
        total_correct += sc["correct"]
        total_rg_errors += sc["rg_errors"]
        total_tritan_errors += sc["tritan_errors"]
        total_tiles += round_tiles

        if ptype == "rg":
            rg_correct += sc["correct"]
            rg_total += round_tiles
        elif ptype == "by":
            by_correct += sc["correct"]
            by_total += round_tiles
        elif ptype == "control":
            control_correct += sc["correct"]
            control_tiles += round_tiles

        type_label = {
            "rg": "Red-Green Plate",
            "by": "Blue-Yellow Plate",
            "control": "Control Plate",
        }.get(ptype, ptype.title())

        details.append(
            {
                "id": pid,
                "type": ptype,
                "label": type_label,
                "correct": sc["correct"],
                "total_assigned": sc["total_assigned"],
                "rg_errors": sc["rg_errors"],
                "tritan_errors": sc["tritan_errors"],
                "unassigned": sc["unassigned"],
                "is_correct": sc["correct"] >= (round_tiles * 0.75),
                "user_answer": f"{sc['correct']} / {round_tiles} tiles correct",
                "correct_answer": "All tiles correctly grouped",
            }
        )

    ctrl_acc = (control_correct / control_tiles) if control_tiles else 1.0

    summary = {
        "total_tiles": total_tiles,
        "total_correct": total_correct,
        "total_rg_errors": total_rg_errors,
        "total_tritan_errors": total_tritan_errors,
        "control_accuracy": round(ctrl_acc, 3),
        "rounds": len(rounds),
        "correct": total_correct,
        "total": total_tiles,
        "rg_correct": rg_correct,
        "rg_total": rg_total,
        "by_correct": by_correct,
        "by_total": by_total,
    }

    diagnosis = diagnose_mosaic(summary)
    display_readiness = _parse_display_readiness(
        request.form.get("displayReadinessJson", "")
    )

    report = {
        "test_name": "Mosaic Color Test",
        "kind": "mosaic",
        "details": details,
        "summary": summary,
        "diagnosis": diagnosis,
        "display_readiness": display_readiness,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    store_report(report)
    save_test_result(
        test_type="mosaic",
        score=total_correct,
        total=total_tiles if total_tiles > 0 else 1,
        diagnosis=diagnosis,
        answers_json=json.dumps(details),
        report_data=report,
    )
    return redirect(url_for("result"))


# ---------------------------------------------------------------------------
# OTP server-side workflow helpers
# ---------------------------------------------------------------------------
def _issue_otp(email: str, purpose: str, should_send: bool) -> tuple[bool, str, int]:
    """
    Enforce per-email cooldown and hourly cap, store HMAC-hashed OTP server-side,
    and optionally dispatch email.
    """
    now = _utcnow()
    cooldown_cutoff = (now - timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS)).isoformat()
    hour_cutoff = (now - timedelta(hours=1)).isoformat()

    with get_db() as conn:
        # Purge expired OTP rows older than the 1-hour rate-limit window
        conn.execute(
            "DELETE FROM otp_codes WHERE expires_at < ? AND created_at < ?",
            (now.isoformat(), hour_cutoff),
        )

        recent = conn.execute(
            "SELECT created_at FROM otp_codes "
            "WHERE email = ? AND purpose = ? AND created_at > ? "
            "ORDER BY id DESC LIMIT 1",
            (email, purpose, cooldown_cutoff),
        ).fetchone()
        if recent:
            return (
                False,
                f"Please wait {OTP_RESEND_COOLDOWN_SECONDS} seconds before requesting another code.",
                429,
            )

        hourly_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM otp_codes "
            "WHERE email = ? AND purpose = ? AND created_at > ?",
            (email, purpose, hour_cutoff),
        ).fetchone()["cnt"]
        if hourly_count >= OTP_HOURLY_CAP:
            return (
                False,
                "Too many verification requests. Please try again later.",
                429,
            )

        # Invalidate previous unused codes for this email/purpose
        conn.execute(
            "UPDATE otp_codes SET used = 1 WHERE email = ? AND purpose = ? AND used = 0",
            (email, purpose),
        )

        otp_code = f"{secrets.randbelow(900000) + 100000}"
        if should_send:
            code_hash = _otp_hmac(email, purpose, otp_code)
        else:
            # Unmatchable secret hash so non-eligible emails share identical DB state/cooldowns
            code_hash = _otp_hmac(email, purpose, secrets.token_hex(16))

        expires_at = (now + timedelta(minutes=OTP_EXPIRY_MINUTES)).isoformat()
        conn.execute(
            "INSERT INTO otp_codes (email, purpose, code_hash, expires_at, attempts, used, created_at) "
            "VALUES (?, ?, ?, ?, 0, 0, ?)",
            (email, purpose, code_hash, expires_at, now.isoformat()),
        )

    if should_send:
        ok_flag, err_msg = _send_otp_email(email, otp_code)
        if not ok_flag:
            return False, err_msg, 500
    return True, "", 200


def _verify_otp_code(
    email: str, purpose: str, code: str
) -> tuple[bool, str | None, str, int]:
    """Validate an OTP against server-side HMAC hash with attempt limit & expiry."""
    now = _utcnow()
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, code_hash, expires_at, attempts, used "
            "FROM otp_codes "
            "WHERE email = ? AND purpose = ? AND used = 0 "
            "ORDER BY id DESC LIMIT 1",
            (email, purpose),
        ).fetchone()

        if not row:
            return False, None, "Invalid or expired verification code.", 400

        if now > datetime.fromisoformat(row["expires_at"]):
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = ?", (row["id"],))
            return False, None, "Code has expired. Please request a new one.", 400

        if row["attempts"] >= OTP_MAX_ATTEMPTS:
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = ?", (row["id"],))
            return (
                False,
                None,
                "Too many failed attempts. Please request a new code.",
                429,
            )

        expected_hash = _otp_hmac(email, purpose, code)
        if not (len(code) == 6 and code.isdigit()) or not hmac.compare_digest(
            expected_hash, row["code_hash"]
        ):
            new_attempts = row["attempts"] + 1
            exhausted = 1 if new_attempts >= OTP_MAX_ATTEMPTS else 0
            conn.execute(
                "UPDATE otp_codes SET attempts = ?, used = ? WHERE id = ?",
                (new_attempts, exhausted, row["id"]),
            )
            if exhausted:
                return (
                    False,
                    None,
                    "Too many failed attempts. Please request a new code.",
                    429,
                )
            return False, None, "Invalid or expired verification code.", 400

        token = secrets.token_urlsafe(32)
        verified_expires = (
            now + timedelta(minutes=VERIFIED_TOKEN_EXPIRY_MINUTES)
        ).isoformat()
        conn.execute(
            "UPDATE otp_codes SET used = 1, verified_token_hash = ?, "
            "verified_expires_at = ?, token_used = 0 WHERE id = ?",
            (_token_hash(token), verified_expires, row["id"]),
        )
        return True, token, "", 200


def _consume_verified_token(
    email: str, purpose: str, token: str, session_key: str
) -> bool:
    """Verify and atomically consume a single-use verification token."""
    verified = session.pop(session_key, None)
    if (
        not verified
        or not token
        or verified.get("email") != email
        or not hmac.compare_digest(str(verified.get("token", "")), token)
    ):
        return False

    now = _utcnow()
    token_digest = _token_hash(token)
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, verified_expires_at FROM otp_codes "
            "WHERE email = ? AND purpose = ? AND verified_token_hash = ? AND token_used = 0 "
            "ORDER BY id DESC LIMIT 1",
            (email, purpose, token_digest),
        ).fetchone()
        if not row or not row["verified_expires_at"]:
            return False
        if now > datetime.fromisoformat(row["verified_expires_at"]):
            conn.execute(
                "UPDATE otp_codes SET token_used = 1 WHERE id = ?", (row["id"],)
            )
            return False
        conn.execute(
            "UPDATE otp_codes SET token_used = 1 WHERE id = ?", (row["id"],)
        )
    return True


# ---------------------------------------------------------------------------
# Auth & OTP routes
# ---------------------------------------------------------------------------
@app.route("/send-otp", methods=["POST"])
@limiter.limit("3 per minute; 10 per hour")
def send_otp():
    """Generate a 6-digit OTP, store HMAC hash server-side, and email it."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, error="Invalid JSON request."), 400

    email = str(data.get("email") or "").strip().lower()
    if not _validate_email(email):
        return jsonify(ok=False, error="Please enter a valid email address."), 400

    raw_username = data.get("username")
    username = str(raw_username).strip().lower() if raw_username is not None else ""
    if raw_username is not None and not _validate_username(username):
        return (
            jsonify(
                ok=False,
                error="Username must be 3-30 characters (letters, numbers, _, ., -).",
            ),
            400,
        )

    with get_db() as conn:
        email_exists = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()
        if email_exists:
            return (
                jsonify(
                    ok=False,
                    error="An account with this email already exists. Please log in instead.",
                ),
                409,
            )
        if username:
            user_exists = conn.execute(
                "SELECT id FROM users WHERE username = ?", (username,)
            ).fetchone()
            if user_exists:
                return (
                    jsonify(
                        ok=False,
                        error="Username is already taken. Please go back and choose another.",
                    ),
                    409,
                )

    ok_flag, err_msg, status_code = _issue_otp(
        email=email, purpose="signup", should_send=True
    )
    if ok_flag:
        return jsonify(
            ok=True,
            message="Verification code sent. Please check your inbox.",
        )
    return jsonify(ok=False, error=err_msg), status_code


@app.route("/verify-otp", methods=["POST"])
@limiter.limit("10 per minute; 30 per hour")
def verify_otp():
    """Validate the signup OTP and issue a short-lived single-use token."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, error="Invalid JSON request."), 400

    email = str(data.get("email") or "").strip().lower()
    code = str(data.get("otp") or "").strip()
    if not _validate_email(email):
        return jsonify(ok=False, error="Invalid or expired verification code."), 400

    ok_flag, token, err_msg, status_code = _verify_otp_code(email, "signup", code)
    if not ok_flag:
        return jsonify(ok=False, error=err_msg), status_code

    session["otp_verified"] = {"email": email, "token": token}
    return jsonify(ok=True, token=token)


@app.route("/signup", methods=["GET", "POST"])
@limiter.limit("5 per minute; 20 per hour", methods=["POST"])
def signup():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip().lower()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        raw_age = request.form.get("age")
        gender = (request.form.get("gender") or "").strip()
        token = request.form.get("otp_token", "")

        if not _validate_name(name):
            return render_template(
                "signup.html",
                error="Please provide a valid name (1-100 characters).",
            ), 400
        if not _validate_username(username):
            return render_template(
                "signup.html",
                error="Username must be 3-30 characters (letters, numbers, _, ., -).",
            ), 400
        if not _validate_email(email):
            return render_template(
                "signup.html", error="Please provide a valid email address."
            ), 400

        age_ok, age_val = _validate_age(raw_age)
        if not age_ok:
            return render_template(
                "signup.html", error="Age must be a number between 1 and 120."
            ), 400
        if gender not in _ALLOWED_GENDERS:
            return render_template(
                "signup.html", error="Invalid gender selection."
            ), 400

        pw_err = _validate_password(password, username=username, email=email)
        if pw_err:
            return render_template("signup.html", error=pw_err), 400
        if password != password2:
            return render_template(
                "signup.html", error="Passwords do not match."
            ), 400

        if not _consume_verified_token(email, "signup", token, "otp_verified"):
            return render_template(
                "signup.html",
                error="Email verification expired or invalid. Please verify your email again.",
            ), 400

        hashed = generate_password_hash(password)
        created_at = _utcnow().isoformat()
        try:
            with get_db() as conn:
                conn.execute(
                    "INSERT INTO users (name, username, email, password, age, gender, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (name, username, email, hashed, age_val, gender or None, created_at),
                )
            flash("Account created successfully! Please log in.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError as exc:
            if "username" in str(exc).lower():
                return render_template(
                    "signup.html",
                    error="Username is already taken. Please choose another.",
                ), 409
            return render_template(
                "signup.html",
                error="An account with this email already exists.",
            ), 409

    return render_template("signup.html")


def _is_ip_locked(conn, ip_addr: str, now: datetime) -> bool:
    row = conn.execute(
        "SELECT failed_count, locked_until FROM login_attempts WHERE ip = ?",
        (ip_addr,),
    ).fetchone()
    if row and row["locked_until"]:
        if now < datetime.fromisoformat(row["locked_until"]):
            return True
    return False


def _record_failed_ip_attempt(conn, ip_addr: str, now: datetime) -> None:
    row = conn.execute(
        "SELECT failed_count FROM login_attempts WHERE ip = ?", (ip_addr,)
    ).fetchone()
    new_count = (row["failed_count"] if row else 0) + 1
    locked_until = None
    if new_count >= LOGIN_MAX_FAILS_LOCKOUT * 2:
        locked_until = (now + timedelta(seconds=LOGIN_LOCKOUT_SECONDS * 2)).isoformat()
    elif new_count >= LOGIN_MAX_FAILS_LOCKOUT:
        locked_until = (now + timedelta(seconds=LOGIN_LOCKOUT_SECONDS)).isoformat()
    conn.execute(
        """
        INSERT INTO login_attempts (ip, failed_count, locked_until, last_attempt_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(ip) DO UPDATE SET
            failed_count = excluded.failed_count,
            locked_until = excluded.locked_until,
            last_attempt_at = excluded.last_attempt_at
        """,
        (ip_addr, new_count, locked_until, now.isoformat()),
    )


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute; 30 per hour", methods=["POST"])
def login():
    if request.method == "POST":
        identity = request.form.get("login_identity", "").strip().lower()
        password = request.form.get("password", "")
        if not identity or not password or len(identity) > 254 or len(password) > 128:
            return render_template(
                "login.html", error="Invalid username/email or password."
            ), 401

        now = _utcnow()
        ip_addr = get_remote_address() or "unknown"

        with get_db() as conn:
            if _is_ip_locked(conn, ip_addr, now):
                check_password_hash(_DUMMY_PASSWORD_HASH, password)
                return render_template(
                    "login.html",
                    error="Too many failed login attempts. Please try again later.",
                ), 429

            user_row = conn.execute(
                "SELECT * FROM users WHERE email = ? OR username = ?",
                (identity, identity),
            ).fetchone()

            if user_row is None:
                # Constant-time mitigation against username/email enumeration
                check_password_hash(_DUMMY_PASSWORD_HASH, password)
                _record_failed_ip_attempt(conn, ip_addr, now)
                return render_template(
                    "login.html", error="Invalid username/email or password."
                ), 401

            if user_row["locked_until"] and now < datetime.fromisoformat(
                user_row["locked_until"]
            ):
                check_password_hash(_DUMMY_PASSWORD_HASH, password)
                _record_failed_ip_attempt(conn, ip_addr, now)
                return render_template(
                    "login.html",
                    error="Too many failed login attempts. Please try again later.",
                ), 429

            if not check_password_hash(user_row["password"], password):
                fails = (user_row["failed_login_attempts"] or 0) + 1
                acct_locked = None
                if fails >= LOGIN_MAX_FAILS_LOCKOUT:
                    multiplier = min(4, fails - LOGIN_MAX_FAILS_LOCKOUT + 1)
                    acct_locked = (
                        now + timedelta(seconds=LOGIN_LOCKOUT_SECONDS * multiplier)
                    ).isoformat()
                conn.execute(
                    "UPDATE users SET failed_login_attempts = ?, locked_until = ? WHERE id = ?",
                    (fails, acct_locked, user_row["id"]),
                )
                _record_failed_ip_attempt(conn, ip_addr, now)
                return render_template(
                    "login.html", error="Invalid username/email or password."
                ), 401

            # Successful authentication: reset lockout counters
            conn.execute(
                "UPDATE users SET failed_login_attempts = 0, locked_until = NULL WHERE id = ?",
                (user_row["id"],),
            )
            conn.execute("DELETE FROM login_attempts WHERE ip = ?", (ip_addr,))

            last_guest_id = session.get("guest_test_id")
            guest_ids = list(session.get("guest_test_ids") or [])
            if last_guest_id is not None:
                guest_ids.append(last_guest_id)
            pending_download = session.get("pending_download")

            # Regenerate session state cleanly to prevent session fixation
            session.clear()
            session.permanent = True
            session["user_id"] = user_row["id"]
            session["user_name"] = user_row["username"]
            session["session_version"] = user_row["session_version"]

            for gid in set(guest_ids):
                if isinstance(gid, int) and not isinstance(gid, bool):
                    conn.execute(
                        "UPDATE test_results SET user_id = ?, username = ? "
                        "WHERE id = ? AND user_id IS NULL",
                        (user_row["id"], user_row["username"], gid),
                    )

        if isinstance(pending_download, dict):
            ep = pending_download.get("endpoint")
            rid = pending_download.get("id")
            if rid is None and isinstance(last_guest_id, int) and not isinstance(last_guest_id, bool):
                rid = last_guest_id
            if ep in _ALLOWED_DOWNLOAD_ENDPOINTS and (
                rid is None or (isinstance(rid, int) and not isinstance(rid, bool))
            ):
                session["auto_download"] = {"endpoint": ep, "id": rid}

        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


# Forgot Password Routes
@app.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("5 per minute; 15 per hour", methods=["POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        token = request.form.get("reset_token", "")

        if not _validate_email(email) or not password:
            return render_template(
                "forgot_password.html", error="Missing or invalid fields."
            ), 400
        pw_err = _validate_password(password, email=email)
        if pw_err:
            return render_template("forgot_password.html", error=pw_err), 400
        if password != password2:
            return render_template(
                "forgot_password.html", error="Passwords do not match."
            ), 400

        if not _consume_verified_token(email, "reset", token, "reset_verified"):
            return render_template(
                "forgot_password.html",
                error="Session expired or invalid token. Please try again.",
            ), 400

        hashed = generate_password_hash(password)
        with get_db() as conn:
            conn.execute(
                "UPDATE users SET password = ?, session_version = session_version + 1, "
                "failed_login_attempts = 0, locked_until = NULL WHERE email = ?",
                (hashed, email),
            )

        session.clear()
        flash(
            "Password updated successfully! Please login with your new password.",
            "success",
        )
        return redirect(url_for("login"))

    return render_template("forgot_password.html")


@app.route("/send-reset-otp", methods=["POST"])
@limiter.limit("3 per minute; 10 per hour")
def send_reset_otp():
    """Send a reset OTP if the email is registered."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, error="Invalid JSON request."), 400

    email = str(data.get("email") or "").strip().lower()
    if not _validate_email(email):
        return jsonify(ok=False, error="Please enter a valid email address."), 400

    with get_db() as conn:
        exists = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()

    if not exists:
        return (
            jsonify(ok=False, error="No account found with this email address."),
            404,
        )

    ok_flag, err_msg, status_code = _issue_otp(
        email=email, purpose="reset", should_send=True
    )
    if ok_flag:
        return jsonify(
            ok=True,
            message="Verification code sent. Please check your inbox.",
        )
    return jsonify(ok=False, error=err_msg), status_code


@app.route("/verify-reset-otp", methods=["POST"])
@limiter.limit("10 per minute; 30 per hour")
def verify_reset_otp():
    """Validate the reset OTP."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, error="Invalid JSON request."), 400

    email = str(data.get("email") or "").strip().lower()
    code = str(data.get("otp") or "").strip()
    if not _validate_email(email):
        return jsonify(ok=False, error="Invalid or expired verification code."), 400

    ok_flag, token, err_msg, status_code = _verify_otp_code(email, "reset", code)
    if not ok_flag:
        return jsonify(ok=False, error=err_msg), status_code

    session["reset_verified"] = {"email": email, "token": token}
    return jsonify(ok=True, token=token)


# Main pages
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/dashboard")
def dashboard():
    user_id = session.get("user_id")
    user_history = []

    raw_auto = session.pop("auto_download", None)
    auto_download_url = None
    if isinstance(raw_auto, dict):
        ep = raw_auto.get("endpoint")
        rid = raw_auto.get("id")
        if ep in _ALLOWED_DOWNLOAD_ENDPOINTS:
            if rid is not None and isinstance(rid, int) and not isinstance(rid, bool):
                auto_download_url = url_for(ep, id=rid)
            elif rid is None:
                auto_download_url = url_for(ep)

    if user_id:
        with get_db() as conn:
            rows = conn.execute(
                "SELECT id, test_type, score, total_questions, diagnosis, timestamp "
                "FROM test_results WHERE user_id = ? ORDER BY id DESC LIMIT 5",
                (user_id,),
            ).fetchall()
            user_history = [dict(row) for row in rows]

    return render_template(
        "dashboard.html",
        user_history=user_history,
        auto_download=auto_download_url,
    )


_GLOBAL_STATS_CACHE: dict = {}


def _invalidate_global_stats_cache() -> None:
    _GLOBAL_STATS_CACHE.clear()


def _get_global_stats() -> dict:
    """Aggregate global screening counts across all stored test results with short TTL cache."""
    import time as _time

    db_key = app.config.get("DB_PATH", "")
    now_mono = _time.monotonic()
    cached = _GLOBAL_STATS_CACHE.get(db_key)
    if cached and now_mono < cached["expires"]:
        return cached["value"]

    with get_db() as conn:
        total_tests = conn.execute("SELECT COUNT(*) FROM test_results").fetchone()[0]
        stats_rows = conn.execute(
            "SELECT diagnosis, COUNT(*) as count FROM test_results GROUP BY diagnosis"
        ).fetchall()

    merged_stats = {}
    for row in stats_rows:
        raw_diag = row["diagnosis"] if row["diagnosis"] else "Normal Color Vision"
        clean_diag = (
            raw_diag.replace("blind", "Blind").replace("weak", "Weak").strip()
        )
        merged_stats[clean_diag] = merged_stats.get(clean_diag, 0) + row["count"]

    result = {
        "total": total_tests,
        "labels": list(merged_stats.keys()),
        "data": list(merged_stats.values()),
    }
    _GLOBAL_STATS_CACHE[db_key] = {"expires": now_mono + 30.0, "value": result}
    return result


@app.route("/about")
def about():
    return render_template("about.html", global_stats=_get_global_stats())


@app.route("/simulation")
def simulation():
    profile = build_unified_profile(_get_user_or_guest_tests())
    return render_template(
        "simulation.html",
        sim_preset=profile.get("simulator_preset"),
        unified_profile=profile,
    )


@app.route("/reports")
def reports():
    user_id = session.get("user_id")
    if not user_id:
        guest_tests = _get_user_or_guest_tests()
        guest_profile = build_unified_profile(guest_tests) if guest_tests else None
        return render_template(
            "reports.html",
            tests=[],
            total_count=0,
            ishihara_count=0,
            d15_count=0,
            mosaic_count=0,
            unified_profile=guest_profile,
        )

    tests_safe = get_all_test_results(user_id, include_payloads=False)
    unified_profile = build_unified_profile(_get_latest_modality_rows(user_id))
    ishihara_count = sum(1 for t in tests_safe if t.get("test_type") == "ishihara")
    d15_count = sum(1 for t in tests_safe if t.get("test_type") == "d15")
    mosaic_count = sum(1 for t in tests_safe if t.get("test_type") == "mosaic")

    return render_template(
        "reports.html",
        tests=tests_safe,
        total_count=len(tests_safe),
        ishihara_count=ishihara_count,
        d15_count=d15_count,
        mosaic_count=mosaic_count,
        unified_profile=unified_profile,
    )


@app.route("/unified-report")
def unified_report():
    tests = _get_user_or_guest_tests()
    profile = build_unified_profile(tests)
    return render_template("unified_report.html", profile=profile)


# ---------------------------------------------------------------------------
# Data & account deletion controls (privacy / user ownership)
# ---------------------------------------------------------------------------
@app.route("/reports/<int:report_id>/delete", methods=["POST"])
@limiter.limit("20 per hour")
def delete_report(report_id):
    user_id = session.get("user_id")
    if not user_id:
        abort(404)

    row = _get_authorized_report(report_id)
    if not row:
        abort(404)

    password = request.form.get("password", "")
    if not password or len(password) > 128:
        flash("Please enter your password to confirm deletion.", "error")
        return redirect(url_for("reports"))

    with get_db() as conn:
        user_row = conn.execute(
            "SELECT password FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if not user_row or not check_password_hash(user_row["password"], password):
            flash("Incorrect password. Report was not deleted.", "error")
            return redirect(url_for("reports"))

        conn.execute(
            "DELETE FROM test_results WHERE id = ? AND user_id = ?",
            (report_id, user_id),
        )

    _invalidate_global_stats_cache()
    flash("Test result deleted.", "success")
    return redirect(url_for("reports"))


@app.route("/account/delete", methods=["POST"])
@limiter.limit("5 per hour")
def delete_account():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login"))

    password = request.form.get("password", "")
    if not password or len(password) > 128:
        flash("Please enter your password to delete your account.", "error")
        return redirect(url_for("reports"))

    with get_db() as conn:
        user_row = conn.execute(
            "SELECT email, password FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if not user_row or not check_password_hash(user_row["password"], password):
            flash("Incorrect password. Account was not deleted.", "error")
            return redirect(url_for("reports"))

        conn.execute("DELETE FROM test_results WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM otp_codes WHERE email = ?", (user_row["email"],))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))

    _invalidate_global_stats_cache()
    session.clear()
    flash("Your account and all test results have been permanently deleted.", "success")
    return redirect(url_for("index"))


# Ishihara test
@app.route("/test")
def test():
    """Select 10 plates: control Plate 1 first, then 9 randomized screening/diagnostic plates."""
    TARGET = 10
    rng = secrets.SystemRandom()

    control_plates = [p for p in ISHIHARA_PLATES if p["type"] == "control"]
    diagnostic_plates = [p for p in ISHIHARA_PLATES if p["type"] == "diagnostic"]
    transformation_plates = [
        p for p in ISHIHARA_PLATES if p["type"] == "transformation"
    ]
    vanishing_plates = [p for p in ISHIHARA_PLATES if p["type"] == "vanishing"]

    rest = list(diagnostic_plates)
    transform_pick = rng.sample(
        transformation_plates, min(2, len(transformation_plates))
    )
    rest.extend(transform_pick)

    remaining_pool = [
        p for p in transformation_plates if p not in transform_pick
    ] + vanishing_plates
    remaining_needed = (TARGET - len(control_plates)) - len(rest)
    if remaining_needed > 0:
        rest.extend(
            rng.sample(remaining_pool, min(remaining_needed, len(remaining_pool)))
        )

    rng.shuffle(rest)
    selected = list(control_plates) + rest

    client_plates = [
        {
            "id": p["id"],
            "image": p["image"],
            "description": p["description"],
        }
        for p in selected
    ]

    return render_template(
        "test.html",
        plates=client_plates,
        plates_json=json.dumps(client_plates),
        total_questions=len(client_plates),
    )


@app.route("/ishihara-submit", methods=["POST"])
def ishihara_submit():
    """Score Ishihara answers strictly server-side from ISHIHARA_PLATES."""
    raw = request.form.get("answersJson", "")
    try:
        answers_list = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return "Invalid Ishihara submission payload.", 400

    if not isinstance(answers_list, list) or not (
        1 <= len(answers_list) <= len(ISHIHARA_PLATES)
    ):
        return "Invalid Ishihara answers list.", 400

    plate_map = {p["id"]: p for p in ISHIHARA_PLATES}
    seen_plates = set()

    normal_score = protan_score = deutan_score = 0
    scored_answers = []

    for entry in answers_list:
        if not isinstance(entry, dict):
            return "Invalid Ishihara answer entry.", 400
        plate_id = entry.get("plateId")
        if (
            isinstance(plate_id, bool)
            or not isinstance(plate_id, int)
            or plate_id in seen_plates
        ):
            return "Invalid or duplicate plate identifier.", 400
        plate = plate_map.get(plate_id)
        if plate is None:
            return "Unknown Ishihara plate identifier.", 400
        seen_plates.add(plate_id)

        user_answer = str(entry.get("userAnswer", "")).strip()[:20]
        pts = _score_plate(plate, user_answer)
        normal_score += pts["normal_point"]
        protan_score += pts["protan_point"]
        deutan_score += pts["deutan_point"]

        scored_answers.append(
            {
                "plateId": plate_id,
                "type": plate["type"],
                "question": plate.get("description", f"Plate {plate_id}"),
                "userAnswer": user_answer,
                "correctAnswer": plate["normal_answer"] or "(nothing)",
                "result": pts["result"],
            }
        )

    total_questions = len(scored_answers)
    diagnosis = build_ishihara_diagnosis(
        normal_score, protan_score, deutan_score, total_questions, scored_answers
    )
    percentage = (
        round((normal_score / total_questions) * 100) if total_questions else 0
    )

    display_readiness = _parse_display_readiness(
        request.form.get("displayReadinessJson", "")
    )
    report = {
        "test_name": "Ishihara Color Vision Test",
        "kind": "ishihara",
        "details": {
            "normal_score": normal_score,
            "protan_score": protan_score,
            "deutan_score": deutan_score,
            "total_questions": total_questions,
            "percentage": percentage,
            "correct_count": normal_score,
            "answers": scored_answers,
        },
        "summary": {
            "correct": normal_score,
            "total": total_questions,
        },
        "diagnosis": diagnosis,
        "display_readiness": display_readiness,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    store_report(report)
    save_test_result(
        test_type="ishihara",
        score=normal_score,
        total=total_questions,
        diagnosis=diagnosis,
        answers_json=json.dumps(scored_answers),
        report_data=report,
    )
    return redirect(url_for("result"))


# Farnsworth D-15 test routes
@app.route("/d15", methods=["GET"])
def d15():
    """Render the Farnsworth D-15 drag-and-drop arrangement test."""
    return render_template("d15.html")


@app.route("/submit-d15", methods=["POST"])
def submit_d15():
    """Validate and score a D-15 arrangement strictly server-side."""
    raw = request.form.get("disc_order", "")
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return "Invalid D-15 submission payload.", 400

    if not isinstance(parsed, list) or len(parsed) != 16:
        return "Invalid D-15 arrangement length.", 400

    user_order = []
    for item in parsed:
        if isinstance(item, bool) or not isinstance(item, int):
            return "Invalid cap identifier in D-15 submission.", 400
        user_order.append(item)

    if (
        set(user_order) != set(CORRECT_D15_ORDER)
        or user_order[0] != 0
        or user_order[15] != 15
    ):
        return "Invalid D-15 cap permutation.", 400

    summary = score_d15(user_order)
    diagnosis = diagnose_d15(summary)
    display_readiness = _parse_display_readiness(
        request.form.get("displayReadinessJson", "")
    )

    report = {
        "test_name": "Farnsworth D-15 Color Vision Test",
        "kind": "d15",
        "details": summary,
        "summary": summary,
        "diagnosis": diagnosis,
        "display_readiness": display_readiness,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    store_report(report)
    save_test_result(
        test_type="d15",
        score=max(0, 100 - summary["total_error_score"]),
        total=100,
        diagnosis=diagnosis,
        answers_json=json.dumps(summary["sequence"]),
        report_data=report,
    )
    return redirect(url_for("result"))


# Result & report views
@app.route("/result")
def result():
    report = session.get("last_report")
    if not report:
        return redirect(url_for("index"))
    return render_template(
        "result.html", report=report, from_history=False, report_id=None
    )


@app.route("/report/<int:report_id>")
def report_detail(report_id):
    """View full report for a specific test result owned by the current user/guest."""
    row = _get_authorized_report(report_id)
    if not row:
        abort(404)

    report_data = None
    if row.get("report_data"):
        try:
            report_data = json.loads(row["report_data"])
        except (json.JSONDecodeError, TypeError):
            pass

    if not report_data:
        kind = row["test_type"]
        report_data = {
            "test_name": f"{row['test_type'].title()} Test",
            "kind": kind,
            "diagnosis": row["diagnosis"],
            "timestamp": row["timestamp"],
        }

        if kind == "d15":
            full_order = list(range(16))
            if row.get("answers_json"):
                try:
                    sequence = json.loads(row["answers_json"])
                    full_order = [item["cap_id"] for item in sequence]
                except (json.JSONDecodeError, TypeError, KeyError):
                    pass
            rebuilt_summary = score_d15(full_order)
            report_data["summary"] = rebuilt_summary
            report_data["details"] = rebuilt_summary

        elif kind == "mosaic":
            details_list = []
            if row.get("answers_json"):
                try:
                    details_list = json.loads(row["answers_json"])
                except (json.JSONDecodeError, TypeError):
                    pass
            rg_rounds = [a for a in details_list if a.get("type") == "rg"]
            by_rounds = [a for a in details_list if a.get("type") == "by"]
            rg_total = sum(
                a.get("total_assigned", 0) + a.get("unassigned", 0)
                for a in rg_rounds
            ) or len(rg_rounds)
            by_total = sum(
                a.get("total_assigned", 0) + a.get("unassigned", 0)
                for a in by_rounds
            ) or len(by_rounds)
            rg_correct = sum(a.get("correct", 0) for a in rg_rounds)
            by_correct = sum(a.get("correct", 0) for a in by_rounds)
            total_correct = sum(a.get("correct", 0) for a in details_list)
            total_tiles = (
                sum(
                    a.get("total_assigned", 0) + a.get("unassigned", 0)
                    for a in details_list
                )
                or row["total_questions"]
            )
            summary = {
                "correct": total_correct,
                "total": total_tiles,
                "rg_correct": rg_correct,
                "rg_total": rg_total,
                "by_correct": by_correct,
                "by_total": by_total,
                "total_correct": total_correct,
                "total_tiles": total_tiles,
                "total_rg_errors": sum(a.get("rg_errors", 0) for a in details_list),
                "total_tritan_errors": sum(
                    a.get("tritan_errors", 0) for a in details_list
                ),
                "control_accuracy": 1.0,
                "rounds": len(details_list),
            }
            report_data["summary"] = summary
            report_data["details"] = details_list

        else:
            answers = []
            if row.get("answers_json"):
                try:
                    answers = json.loads(row["answers_json"])
                except (json.JSONDecodeError, TypeError):
                    pass
            report_data["details"] = {
                "normal_score": row["score"],
                "total_questions": row["total_questions"],
                "percentage": (
                    round((row["score"] / row["total_questions"]) * 100)
                    if row["total_questions"]
                    else 0
                ),
                "answers": answers,
            }
            report_data["summary"] = {
                "correct": row["score"],
                "total": row["total_questions"],
            }

    return render_template(
        "result.html", report=report_data, from_history=True, report_id=report_id
    )


_PDF_FILENAMES = {
    "ishihara": "Ishihara_Test_Report.pdf",
    "d15": "Farnsworth_D15_Test_Report.pdf",
    "mosaic": "Mosaic_Test_Report.pdf",
    "unified": "Unified_Color_Vision_Screening_Report.pdf",
}


def _resolve_pdf_filename(report: dict, fallback: str) -> str:
    kind = str(report.get("kind", "")).strip().lower()
    return _PDF_FILENAMES.get(kind, fallback)


def _handle_pdf_download(expected_kind: str | None, default_filename: str):
    """Shared authorization and PDF download helper."""
    report_id = request.args.get("id", type=int)

    if not session.get("user_id"):
        # Store only allow-listed endpoint + integer id (never raw URLs)
        session["pending_download"] = {
            "endpoint": request.endpoint,
            "id": report_id,
        }
        return redirect(url_for("login"))

    if report_id is not None:
        row = _get_authorized_report(report_id)
        if not row or not row.get("report_data"):
            abort(404)
        try:
            report = json.loads(row["report_data"])
        except (json.JSONDecodeError, TypeError):
            abort(404)
        if expected_kind and report.get("kind") != expected_kind:
            abort(404)
        return _generate_pdf_report(
            report,
            _resolve_pdf_filename(report, default_filename),
            owner_user_id=row.get("user_id"),
        )

    report = session.get("last_report")
    if not report:
        return redirect(url_for("index"))
    if expected_kind and report.get("kind") != expected_kind:
        return redirect(url_for("index"))
    return _generate_pdf_report(
        report,
        _resolve_pdf_filename(report, default_filename),
        owner_user_id=session.get("user_id"),
    )


# PDF download routes
@app.route("/download-ishihara-report")
@limiter.limit("15 per minute; 60 per hour")
def download_ishihara_report():
    return _handle_pdf_download("ishihara", "Ishihara_Test_Report.pdf")


@app.route("/download-report")
@limiter.limit("15 per minute; 60 per hour")
def download_report():
    return _handle_pdf_download(None, "Color_Vision_Screening_Report.pdf")


@app.route("/download-mosaic-report")
@limiter.limit("15 per minute; 60 per hour")
def download_mosaic_report():
    return _handle_pdf_download("mosaic", "Mosaic_Test_Report.pdf")


@app.route("/download-unified-report")
@limiter.limit("15 per minute; 60 per hour")
def download_unified_report():
    user_id = session.get("user_id")
    if not user_id:
        session["pending_download"] = {
            "endpoint": "download_unified_report",
            "id": None,
        }
        return redirect(url_for("login"))

    tests = get_all_test_results(user_id)
    profile = build_unified_profile(tests)
    if not profile.get("has_data"):
        return redirect(url_for("reports"))

    report = {
        "test_name": "Unified Cross-Test Screening Profile",
        "kind": "unified",
        "diagnosis": profile["consensus_title"],
        "profile": profile,
        "display_readiness": profile.get("latest_readiness"),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    return _generate_pdf_report(
        report,
        "Unified_Color_Vision_Screening_Report.pdf",
        owner_user_id=user_id,
    )


# PDF generation
def _escape_pdf_text(value: object) -> str:
    """Escape XML special characters before passing text to ReportLab Paragraph."""
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _generate_pdf_report(report: dict, filename: str, owner_user_id: int | None = None):
    """Generate a hospital-grade clinical screening PDF report using reportlab."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    NAVY = colors.HexColor("#162a38")
    SLATE_HEADER = colors.HexColor("#203a43")
    SLATE_TINT = colors.HexColor("#eef3f6")
    ROW_ALT = colors.HexColor("#f7fafc")
    BORDER = colors.HexColor("#cbd5e1")
    TEXT_DARK = colors.HexColor("#0f172a")
    TEXT_MUTED = colors.HexColor("#475569")
    GREEN_TEXT = colors.HexColor("#1b5e20")
    RED_TEXT = colors.HexColor("#b71c1c")

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.75 * inch,
        leftMargin=0.75 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.72 * inch,
    )

    def _draw_page_chrome(canvas, doc_obj):
        canvas.saveState()
        w, h = letter
        canvas.setFillColor(NAVY)
        canvas.rect(0, h - 8, w, 8, stroke=0, fill=1)
        canvas.setStrokeColor(BORDER)
        canvas.setLineWidth(0.6)
        canvas.line(0.75 * inch, 0.55 * inch, w - 0.75 * inch, 0.55 * inch)
        canvas.setFont("Helvetica", 8.5)
        canvas.setFillColor(TEXT_MUTED)
        canvas.drawString(
            0.75 * inch,
            0.38 * inch,
            "Color Vision Deficiency Detector  |  Clinical Screening Summary",
        )
        canvas.drawRightString(
            w - 0.75 * inch,
            0.38 * inch,
            f"Page {doc_obj.page}",
        )
        canvas.restoreState()

    styles = getSampleStyleSheet()
    banner_title = ParagraphStyle(
        "BannerTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=16,
        leading=20,
        textColor=colors.white,
        spaceAfter=2,
    )
    banner_sub = ParagraphStyle(
        "BannerSub",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10.5,
        leading=14,
        textColor=colors.HexColor("#cbd5e1"),
    )
    banner_meta = ParagraphStyle(
        "BannerMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=13,
        alignment=2,
        textColor=colors.HexColor("#e2e8f0"),
    )
    heading_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        spaceBefore=12,
        spaceAfter=6,
        textColor=NAVY,
    )
    diag_label_style = ParagraphStyle(
        "DiagLabel",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=9,
        textColor=TEXT_MUTED,
        spaceAfter=2,
    )
    diag_value_style = ParagraphStyle(
        "DiagValue",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=13,
        leading=17,
        textColor=TEXT_DARK,
    )
    advisory_style = ParagraphStyle(
        "Advisory",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.8,
        leading=12.5,
        textColor=TEXT_MUTED,
    )

    story = []
    safe_test_name = _escape_pdf_text(report.get("test_name", "Color Vision Screening"))
    timestamp = _escape_pdf_text(report.get("timestamp", "-"))
    diagnosis = str(report.get("diagnosis", "-"))
    kind = report.get("kind", "")

    # ── Letterhead Banner (7.0 in) ───────────────────────────────────────────
    header_table = Table(
        [
            [
                [
                    Paragraph("COLOR VISION DEFICIENCY DETECTOR", banner_title),
                    Paragraph(f"Clinical Screening Report — {safe_test_name}", banner_sub),
                ],
                Paragraph(f"<b>Screened On</b><br/>{timestamp}", banner_meta),
            ]
        ],
        colWidths=[4.8 * inch, 2.2 * inch],
    )
    header_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), NAVY),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 14),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
                ("LEFTPADDING", (0, 0), (-1, -1), 16),
                ("RIGHTPADDING", (0, 0), (-1, -1), 16),
            ]
        )
    )
    story.append(header_table)
    story.append(Spacer(1, 14))

    # ── Patient Information Grid (7.0 in) ────────────────────────────────────
    lookup_user_id = owner_user_id if owner_user_id is not None else session.get("user_id")
    if lookup_user_id:
        with get_db() as conn:
            user_info = conn.execute(
                "SELECT name, username, email, age, gender FROM users WHERE id = ?",
                (lookup_user_id,),
            ).fetchone()

        if user_info:
            story.append(Paragraph("PATIENT INFORMATION", heading_style))
            patient_data = [
                [
                    "Full Name",
                    str(user_info["name"] or "-"),
                    "Username",
                    str(user_info["username"] or "-"),
                ],
                [
                    "Email",
                    str(user_info["email"] or "-"),
                    "Age / Gender",
                    f"{user_info['age'] if user_info['age'] else '-'} / {user_info['gender'] or '-'}",
                ],
            ]
            patient_table = Table(
                patient_data, colWidths=[1.2 * inch, 2.3 * inch, 1.2 * inch, 2.3 * inch]
            )
            patient_table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (0, -1), SLATE_TINT),
                        ("BACKGROUND", (2, 0), (2, -1), SLATE_TINT),
                        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
                        ("TEXTCOLOR", (0, 0), (-1, -1), TEXT_DARK),
                        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                        ("TOPPADDING", (0, 0), (-1, -1), 6),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ]
                )
            )
            story.append(patient_table)
            story.append(Spacer(1, 10))

    # ── Clinical Diagnosis Callout (7.0 in) ──────────────────────────────────
    diag_lower = diagnosis.lower()
    if "normal" in diag_lower and "near" not in diag_lower:
        diag_bg = colors.HexColor("#edf7ed")
        diag_accent = GREEN_TEXT
    elif "mild" in diag_lower or "borderline" in diag_lower or "near" in diag_lower:
        diag_bg = colors.HexColor("#fff8e1")
        diag_accent = colors.HexColor("#b26a00")
    else:
        diag_bg = colors.HexColor("#fdecea")
        diag_accent = RED_TEXT

    diag_box = Table(
        [
            [
                [
                    Paragraph("CLINICAL SCREENING FINDING", diag_label_style),
                    Paragraph(_escape_pdf_text(diagnosis), diag_value_style),
                ]
            ]
        ],
        colWidths=[7.0 * inch],
    )
    diag_box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), diag_bg),
                ("LINEBEFORE", (0, 0), (0, -1), 4.5, diag_accent),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
            ]
        )
    )
    story.append(diag_box)
    story.append(Spacer(1, 8))

    dr = report.get("display_readiness")
    if isinstance(dr, dict):
        dr_status = _escape_pdf_text(dr.get("status", "Unverified"))
        dr_detail = (
            f"Contrast steps: {'Confirmed' if dr.get('contrast_ok') else 'Not confirmed'}  |  "
            f"Warm filters off: {'Yes' if dr.get('filters_off') else 'No'}  |  "
            f"Lighting OK: {'Yes' if dr.get('lighting_ok') else 'No'}"
            if dr.get("checked")
            else "Pre-test viewing check was skipped; uncalibrated displays may shift results."
        )
        dr_table = Table(
            [
                [
                    Paragraph(f"<b>Display Readiness:</b> {dr_status}", advisory_style),
                    Paragraph(_escape_pdf_text(dr_detail), advisory_style),
                ]
            ],
            colWidths=[2.35 * inch, 4.65 * inch],
        )
        dr_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), SLATE_TINT),
                    ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        story.append(dr_table)
        story.append(Spacer(1, 10))
    else:
        story.append(Spacer(1, 4))

    def _style_data_table(tbl, center_from_col=1, font_size=9.5, extra=None):
        cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), SLATE_HEADER),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), font_size),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            ("ALIGN", (0, 0), (0, -1), "LEFT"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]
        if center_from_col is not None:
            cmds.append(("ALIGN", (center_from_col, 1), (-1, -1), "CENTER"))
        if extra:
            cmds.extend(extra)
        tbl.setStyle(TableStyle(cmds))

    if kind == "d15":
        summary = report.get("summary", {})
        story.append(Paragraph("FARNSWORTH D-15 SCORE SUMMARY", heading_style))
        score_data = [
            ["Metric", "Measured Value"],
            ["Total Error Score (0 = perfect)", str(summary.get("total_error_score", 0))],
            ["Total Confusion Axis Crossings", str(summary.get("crossings", 0))],
            ["Detected Confusion Axis", str(summary.get("confusion_axis") or "None")],
        ]
        for axis_name, cnt in summary.get("axis_crossings", {}).items():
            score_data.append([f"{axis_name} Axis Crossings", str(cnt)])

        score_table = Table(score_data, colWidths=[4.2 * inch, 2.8 * inch])
        _style_data_table(score_table, center_from_col=1, font_size=10)
        story.append(score_table)
        story.append(Spacer(1, 10))

        story.append(Paragraph("CAP ARRANGEMENT SEQUENCE", heading_style))
        seq = summary.get("sequence", [])
        q_data = [["Position", "Cap ID", "Cap Color", "Step Error"]]
        swatch_cmds = []
        for idx, item in enumerate(seq):
            err_val = item.get("step_error", 0)
            hex_code = str(item.get("hex", "#ffffff"))
            q_data.append(
                [
                    f"Pos {item.get('position', idx)}",
                    f"Cap {item.get('cap_id', '')}",
                    "",
                    "0 (Optimal)" if err_val == 0 else f"+{err_val}",
                ]
            )
            swatch_cmds.append(
                ("BACKGROUND", (2, idx + 1), (2, idx + 1), colors.HexColor(hex_code))
            )
            swatch_cmds.append(
                (
                    "TEXTCOLOR",
                    (3, idx + 1),
                    (3, idx + 1),
                    GREEN_TEXT if err_val == 0 else RED_TEXT,
                )
            )
            swatch_cmds.append(("FONTNAME", (3, idx + 1), (3, idx + 1), "Helvetica-Bold"))

        q_table = Table(
            q_data, colWidths=[1.6 * inch, 1.8 * inch, 1.6 * inch, 2.0 * inch]
        )
        _style_data_table(q_table, center_from_col=0, font_size=9.5, extra=swatch_cmds)
        story.append(q_table)

    elif kind == "ishihara":
        details = report.get("details", {})
        total_q = details.get("total_questions", 0)
        correct = details.get("normal_score", details.get("correct_count", 0))
        percentage = details.get("percentage", 0)

        story.append(Paragraph("ISHIHARA SCORE SUMMARY", heading_style))
        score_data = [
            ["Metric", "Measured Value"],
            ["Plates Screened", str(total_q)],
            ["Normal Responses", f"{correct} / {total_q} ({percentage}%)"],
            ["Protan-Specific Matches", str(details.get("protan_score", 0))],
            ["Deutan-Specific Matches", str(details.get("deutan_score", 0))],
        ]
        score_table = Table(score_data, colWidths=[4.2 * inch, 2.8 * inch])
        _style_data_table(score_table, center_from_col=1, font_size=10)
        story.append(score_table)
        story.append(Spacer(1, 10))

        answers = details.get("answers", [])
        if answers:
            story.append(Paragraph("PLATE-BY-PLATE BREAKDOWN", heading_style))
            a_data = [["Plate", "Patient Response", "Expected (Normal)", "Status"]]
            result_colors = []
            for idx, a in enumerate(answers):
                is_right = a.get("result", "") == "normal"
                pid = a.get("plateId", idx + 1)
                a_data.append(
                    [
                        f"Plate #{pid} ({a.get('question', '')})",
                        str(a.get("userAnswer", "") or "—"),
                        str(a.get("correctAnswer", "")),
                        "Correct" if is_right else "Incorrect",
                    ]
                )
                result_colors.append(
                    (
                        "TEXTCOLOR",
                        (3, idx + 1),
                        (3, idx + 1),
                        GREEN_TEXT if is_right else RED_TEXT,
                    )
                )
                result_colors.append(("FONTNAME", (3, idx + 1), (3, idx + 1), "Helvetica-Bold"))

            a_table = Table(
                a_data, colWidths=[2.1 * inch, 1.6 * inch, 1.7 * inch, 1.6 * inch]
            )
            _style_data_table(a_table, center_from_col=1, font_size=9.5, extra=result_colors)
            story.append(a_table)

    elif kind == "mosaic":
        summary = report.get("summary", {})
        story.append(Paragraph("MOSAIC COLOR TEST SUMMARY", heading_style))

        total_tiles = summary.get("total_tiles", summary.get("total", 0))
        total_correct = summary.get("total_correct", summary.get("correct", 0))
        rg_correct = summary.get("rg_correct", 0)
        rg_total = summary.get("rg_total", 0)
        by_correct = summary.get("by_correct", 0)
        by_total = summary.get("by_total", 0)
        rg_errors = summary.get("total_rg_errors", 0)
        trit_errors = summary.get("total_tritan_errors", 0)
        ctrl_acc = summary.get("control_accuracy", 1.0)

        score_data = [
            ["Metric", "Measured Value"],
            ["Overall Tiles Correctly Grouped", f"{total_correct} / {total_tiles}"],
            ["Red-Green Confusion Plate", f"{rg_correct} / {rg_total}"],
            ["Blue-Yellow Confusion Plate", f"{by_correct} / {by_total}"],
            ["Red-Green Axis Confusions", str(rg_errors)],
            ["Blue-Yellow Axis Confusions", str(trit_errors)],
            ["Control Plate Accuracy", f"{round(ctrl_acc * 100)}%"],
        ]
        score_table = Table(score_data, colWidths=[4.2 * inch, 2.8 * inch])
        _style_data_table(score_table, center_from_col=1, font_size=10)
        story.append(score_table)
        story.append(Spacer(1, 10))

        details = report.get("details", [])
        if details:
            story.append(Paragraph("ROUND-BY-ROUND BREAKDOWN", heading_style))
            a_data = [
                ["Round", "Plate Type", "Tiles Correct", "RG Errors", "BY Errors", "Unassigned"]
            ]
            row_styles = []
            for idx, item in enumerate(details):
                tot = item.get("total_assigned", 0) + item.get("unassigned", 0)
                corr = item.get("correct", 0)
                a_data.append(
                    [
                        f"Round {item.get('id', idx + 1)}",
                        str(item.get("label", item.get("type", ""))),
                        f"{corr} / {tot}",
                        str(item.get("rg_errors", 0)),
                        str(item.get("tritan_errors", 0)),
                        str(item.get("unassigned", 0)),
                    ]
                )
                row_styles.append(
                    (
                        "TEXTCOLOR",
                        (2, idx + 1),
                        (2, idx + 1),
                        GREEN_TEXT if item.get("is_correct") else RED_TEXT,
                    )
                )
                row_styles.append(("FONTNAME", (2, idx + 1), (2, idx + 1), "Helvetica-Bold"))

            a_table = Table(
                a_data,
                colWidths=[0.9 * inch, 1.8 * inch, 1.2 * inch, 1.0 * inch, 1.0 * inch, 1.1 * inch],
            )
            _style_data_table(a_table, center_from_col=2, font_size=9.5, extra=row_styles)
            story.append(a_table)

    elif kind == "unified":
        prof = report.get("profile", {})
        story.append(Paragraph("CROSS-TEST SYNTHESIS &amp; AGREEMENT", heading_style))
        synth_rows = [
            ["Agreement Level", str(prof.get("agreement_level", "-"))],
            ["Modalities Completed", f"{prof.get('completed_count', 0)} / 3"],
            ["Valid Modalities", f"{prof.get('valid_count', 0)} / {prof.get('completed_count', 0)}"],
            ["Clinical Interpretation", Paragraph(_escape_pdf_text(prof.get("clinical_explanation", "")), advisory_style)],
        ]
        if prof.get("missing_tests"):
            synth_rows.append(["Remaining Modalities", ", ".join(prof["missing_tests"])])
        synth_table = Table(synth_rows, colWidths=[2.0 * inch, 5.0 * inch])
        _style_data_table(synth_table, center_from_col=None, font_size=9.5)
        story.append(synth_table)
        story.append(Spacer(1, 12))

        mods = prof.get("modalities", {})
        if mods:
            story.append(Paragraph("MODALITY BREAKDOWN (LATEST PER TEST)", heading_style))
            m_data = [["Test Modality", "Score", "Axis / Finding", "Display Check", "Screened On"]]
            for key in ("ishihara", "d15", "mosaic"):
                m = mods.get(key)
                if not m:
                    continue
                m_rd = m.get("readiness") or {}
                m_data.append(
                    [
                        str(m.get("label", key.title())),
                        f"{m.get('score', '-')} / {m.get('total', '-')}",
                        Paragraph(_escape_pdf_text(m.get("diagnosis", "-")), advisory_style),
                        str(m_rd.get("status", "Unverified")).split(" ")[0],
                        str(m.get("timestamp", "-")).split(" ")[0],
                    ]
                )
            m_table = Table(
                m_data,
                colWidths=[1.3 * inch, 0.85 * inch, 2.7 * inch, 1.05 * inch, 1.1 * inch],
            )
            _style_data_table(m_table, center_from_col=1, font_size=9.0)
            story.append(m_table)

    story.append(Spacer(1, 16))
    advisory_table = Table(
        [
            [
                Paragraph(
                    "<b>Clinical Advisory &amp; Disclaimer:</b> This automated screening report is "
                    "generated for preliminary awareness and educational review only. Screen "
                    "brightness, ambient lighting, and display calibration can influence results. "
                    "For formal clinical diagnosis or occupational certification, please consult a "
                    "licensed optometrist or ophthalmologist.",
                    advisory_style,
                )
            ]
        ],
        colWidths=[7.0 * inch],
    )
    advisory_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), ROW_ALT),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    story.append(advisory_table)

    doc.build(story, onFirstPage=_draw_page_chrome, onLaterPages=_draw_page_chrome)
    buffer.seek(0)
    return send_file(
        buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename,
    )


if __name__ == "__main__":
    app.run(debug=False)
