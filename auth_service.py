"""Authentication validation, OTP lifecycle, email dispatch, and lockout helpers."""

from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import hashlib
import hmac
import http.client
import json
import secrets
import smtplib
import sys
import threading
import time as _time

from flask import request, session

from config import (
    BREVO_API_KEY,
    COMMON_PASSWORDS,
    EMAIL_RE,
    LOGIN_LOCKOUT_SECONDS,
    LOGIN_MAX_FAILS_LOCKOUT,
    OTP_EXPIRY_MINUTES,
    OTP_HOURLY_CAP,
    OTP_MAX_ATTEMPTS,
    OTP_RESEND_COOLDOWN_SECONDS,
    OTP_SENDER_EMAIL,
    OTP_SENDER_PASSWORD,
    SECRET_KEY,
    SMTP_HOST,
    SMTP_PORT,
    SMTP_USER,
    USERNAME_RE,
    VERIFIED_TOKEN_EXPIRY_MINUTES,
    logger,
)
from db import _active_database_url, _resolve_db_path, get_db


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _mask_email(email: str) -> str:
    """Mask an email address for privacy-safe server logs."""
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def _is_json_request() -> bool:
    if request.is_json:
        return True
    accept = request.headers.get("Accept", "")
    return "application/json" in accept and "text/html" not in accept


def _validate_email(email: str) -> bool:
    return bool(email and len(email) <= 254 and EMAIL_RE.match(email))


def _validate_username(username: str) -> bool:
    return bool(username and USERNAME_RE.match(username))


def _validate_name(name: str) -> bool:
    if not name or len(name) > 100:
        return False
    return not any(ord(ch) < 32 for ch in name)


def _validate_age(raw_age) -> tuple[bool, int | None]:
    if raw_age is None or str(raw_age).strip() == "":
        return True, None
    try:
        age_val = int(str(raw_age).strip())
    except ValueError:
        return False, None
    if 1 <= age_val <= 120:
        return True, age_val
    return False, None


def _validate_password(password: str, username: str = "", email: str = "") -> str | None:
    """Enforce strong password policy. Returns error string or None."""
    if not password or len(password) < 10:
        return "Password must be at least 10 characters long."
    if len(password) > 128:
        return "Password must be at most 128 characters long."
    pw_lower = password.lower()
    if pw_lower in COMMON_PASSWORDS:
        return "This password is too common. Please choose a stronger password."
    if username and len(username) >= 3 and username.lower() in pw_lower:
        return "Password cannot contain your username."
    if email and "@" in email:
        local = email.split("@", 1)[0].lower()
        if len(local) >= 4 and local in pw_lower:
            return "Password cannot contain your email address."
    return None


def _otp_hmac(email: str, purpose: str, code: str) -> str:
    msg = f"{purpose}:{email}:{code}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _cfg(name: str, default):
    app_mod = sys.modules.get("app")
    if app_mod is not None and hasattr(app_mod, name):
        return getattr(app_mod, name)
    return default


def _send_via_brevo_api(recipient_email: str, subject: str, html_body: str) -> tuple[bool, str]:
    """Send email over HTTPS (port 443) via Brevo Transactional Email API."""
    sender_email = _cfg("OTP_SENDER_EMAIL", OTP_SENDER_EMAIL)
    api_key = _cfg("BREVO_API_KEY", BREVO_API_KEY)
    http_client_mod = _cfg("http", sys.modules[__name__].http)
    payload = json.dumps(
        {
            "sender": {"email": sender_email, "name": "Color Vision Detector"},
            "to": [{"email": recipient_email}],
            "subject": subject,
            "htmlContent": html_body,
        }
    )
    headers = {
        "accept": "application/json",
        "content-type": "application/json",
        "api-key": api_key,
    }
    conn = http_client_mod.client.HTTPSConnection("api.brevo.com", 443, timeout=15)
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

        if _cfg("BREVO_API_KEY", BREVO_API_KEY):
            return _send_via_brevo_api(recipient_email, subject, html_body)

        sender_email = _cfg("OTP_SENDER_EMAIL", OTP_SENDER_EMAIL)
        smtp_host = _cfg("SMTP_HOST", SMTP_HOST)
        smtp_port = _cfg("SMTP_PORT", SMTP_PORT)
        smtp_user = _cfg("SMTP_USER", SMTP_USER)
        smtp_password = _cfg("OTP_SENDER_PASSWORD", OTP_SENDER_PASSWORD)
        smtplib_mod = _cfg("smtplib", smtplib)

        message = MIMEMultipart("alternative")
        message["Subject"] = subject
        message["From"] = sender_email
        message["To"] = recipient_email
        message.attach(MIMEText(html_body, "html"))

        with smtplib_mod.SMTP(smtp_host, smtp_port, timeout=15) as server:
            server.starttls()
            server.login(smtp_user, smtp_password)
            server.sendmail(sender_email, recipient_email, message.as_string())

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


def _dispatch_otp_email(recipient_email: str, otp_code: str) -> tuple[bool, str]:
    """Call app._send_otp_email when loaded so test patches on app_module apply."""
    app_mod = sys.modules.get("app")
    sender = getattr(app_mod, "_send_otp_email", None) if app_mod is not None else None
    if callable(sender):
        return sender(recipient_email, otp_code)
    return _send_otp_email(recipient_email, otp_code)


def _issue_otp(email: str, purpose: str, should_send: bool) -> tuple[bool, str, int]:
    """
    Enforce per-email cooldown and hourly cap, store HMAC-hashed OTP server-side,
    and optionally dispatch email.
    """
    now = _utcnow()
    cooldown_cutoff = (now - timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS)).isoformat()
    hour_cutoff = (now - timedelta(hours=1)).isoformat()

    with get_db() as conn:
        conn.execute(
            "DELETE FROM otp_codes WHERE expires_at < %s AND created_at < %s",
            (now.isoformat(), hour_cutoff),
        )

        recent = conn.execute(
            "SELECT created_at FROM otp_codes "
            "WHERE email = %s AND purpose = %s AND created_at > %s "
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
            "WHERE email = %s AND purpose = %s AND created_at > %s",
            (email, purpose, hour_cutoff),
        ).fetchone()["cnt"]
        if hourly_count >= OTP_HOURLY_CAP:
            return (
                False,
                "Too many verification requests. Please try again later.",
                429,
            )

        conn.execute(
            "UPDATE otp_codes SET used = 1 WHERE email = %s AND purpose = %s AND used = 0",
            (email, purpose),
        )

        otp_code = f"{secrets.randbelow(900000) + 100000}"
        if should_send:
            code_hash = _otp_hmac(email, purpose, otp_code)
        else:
            code_hash = _otp_hmac(email, purpose, secrets.token_hex(16))

        expires_at = (now + timedelta(minutes=OTP_EXPIRY_MINUTES)).isoformat()
        row = conn.execute(
            "INSERT INTO otp_codes (email, purpose, code_hash, expires_at, attempts, used, created_at) "
            "VALUES (%s, %s, %s, %s, 0, 0, %s) RETURNING id",
            (email, purpose, code_hash, expires_at, now.isoformat()),
        ).fetchone()
        otp_id = row["id"]

    if should_send:
        ok_flag, err_msg = _dispatch_otp_email(email, otp_code)
        if not ok_flag:
            with get_db() as conn:
                conn.execute("DELETE FROM otp_codes WHERE id = %s", (otp_id,))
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
            "WHERE email = %s AND purpose = %s AND used = 0 "
            "ORDER BY id DESC LIMIT 1",
            (email, purpose),
        ).fetchone()

        if not row:
            return False, None, "Invalid or expired verification code.", 400

        if now > datetime.fromisoformat(row["expires_at"]):
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = %s", (row["id"],))
            return False, None, "Code has expired. Please request a new one.", 400

        if row["attempts"] >= OTP_MAX_ATTEMPTS:
            conn.execute("UPDATE otp_codes SET used = 1 WHERE id = %s", (row["id"],))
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
            upd = conn.execute(
                "UPDATE otp_codes "
                "SET attempts = attempts + 1, "
                "used = CASE WHEN attempts + 1 >= %s THEN 1 ELSE used END "
                "WHERE id = %s AND used = 0 RETURNING attempts, used",
                (OTP_MAX_ATTEMPTS, row["id"]),
            ).fetchone()
            if not upd or upd["used"] == 1:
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
        upd = conn.execute(
            "UPDATE otp_codes SET used = 1, verified_token_hash = %s, "
            "verified_expires_at = %s, token_used = 0 WHERE id = %s AND used = 0",
            (_token_hash(token), verified_expires, row["id"]),
        )
        if upd.rowcount != 1:
            return False, None, "Invalid or expired verification code.", 400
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
            "WHERE email = %s AND purpose = %s AND verified_token_hash = %s AND token_used = 0 "
            "ORDER BY id DESC LIMIT 1",
            (email, purpose, token_digest),
        ).fetchone()
        if not row or not row["verified_expires_at"]:
            return False
        if now > datetime.fromisoformat(row["verified_expires_at"]):
            conn.execute(
                "UPDATE otp_codes SET token_used = 1 WHERE id = %s", (row["id"],)
            )
            return False
        upd = conn.execute(
            "UPDATE otp_codes SET token_used = 1 WHERE id = %s AND token_used = 0",
            (row["id"],),
        )
        if upd.rowcount != 1:
            return False
    return True


def _is_ip_locked(conn, ip_addr: str, now: datetime) -> bool:
    row = conn.execute(
        "SELECT failed_count, locked_until FROM login_attempts WHERE ip = %s",
        (ip_addr,),
    ).fetchone()
    if row and row["locked_until"]:
        if now < datetime.fromisoformat(row["locked_until"]):
            return True
    return False


LOGIN_ATTEMPT_RETENTION = timedelta(hours=24)
LOGIN_ATTEMPT_PRUNE_INTERVAL_SECONDS = 600.0
_LOGIN_PRUNE_LOCK = threading.Lock()
_LOGIN_PRUNE_LAST: dict[str, float] = {}


def _prune_login_attempts(conn, now: datetime, key: str = "", force: bool = False) -> bool:
    """Delete login_attempts rows older than 24h, at most once per interval per database.

    Called from the write path; returns True when a DELETE was executed.
    """
    mono = _time.monotonic()
    with _LOGIN_PRUNE_LOCK:
        last = _LOGIN_PRUNE_LAST.get(key)
        if not force and last is not None and mono - last < LOGIN_ATTEMPT_PRUNE_INTERVAL_SECONDS:
            return False
        _LOGIN_PRUNE_LAST[key] = mono
    cutoff = (now - LOGIN_ATTEMPT_RETENTION).isoformat()
    conn.execute("DELETE FROM login_attempts WHERE last_attempt_at < %s", (cutoff,))
    return True


def _record_failed_ip_attempt(conn, ip_addr: str, now: datetime) -> None:
    _prune_login_attempts(conn, now, key=_active_database_url() or _resolve_db_path())
    now_iso = now.isoformat()
    lock_1 = (now + timedelta(seconds=LOGIN_LOCKOUT_SECONDS)).isoformat()
    lock_2 = (now + timedelta(seconds=LOGIN_LOCKOUT_SECONDS * 2)).isoformat()
    first_lock = lock_1 if LOGIN_MAX_FAILS_LOCKOUT <= 1 else None
    conn.execute(
        """
        INSERT INTO login_attempts (ip, failed_count, locked_until, last_attempt_at)
        VALUES (%s, 1, %s, %s)
        ON CONFLICT(ip) DO UPDATE SET
            failed_count = login_attempts.failed_count + 1,
            locked_until = CASE
                WHEN login_attempts.failed_count + 1 >= %s THEN %s
                WHEN login_attempts.failed_count + 1 >= %s THEN %s
                ELSE login_attempts.locked_until
            END,
            last_attempt_at = excluded.last_attempt_at
        """,
        (
            ip_addr,
            first_lock,
            now_iso,
            LOGIN_MAX_FAILS_LOCKOUT * 2,
            lock_2,
            LOGIN_MAX_FAILS_LOCKOUT,
            lock_1,
        ),
    )
