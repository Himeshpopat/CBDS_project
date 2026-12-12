"""Authentication, OTP verification, password reset, and account deletion routes."""

from datetime import datetime, timedelta

from flask import flash, jsonify, redirect, render_template, request, session, url_for
from flask_limiter.util import get_remote_address
from werkzeug.security import check_password_hash, generate_password_hash

from auth_service import (
    _consume_verified_token,
    _is_ip_locked,
    _issue_otp,
    _mask_email,
    _record_failed_ip_attempt,
    _utcnow,
    _validate_age,
    _validate_email,
    _validate_name,
    _validate_password,
    _validate_username,
    _verify_otp_code,
)
from config import (
    ALLOWED_DOWNLOAD_ENDPOINTS,
    ALLOWED_GENDERS,
    DUMMY_PASSWORD_HASH,
    LOGIN_LOCKOUT_SECONDS,
    LOGIN_MAX_FAILS_LOCKOUT,
    logger,
)
from db import DBIntegrityError, _invalidate_global_stats_cache, get_db


def register_auth_routes(app, limiter) -> None:
    """Register authentication, OTP, and account management routes on app."""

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
                "SELECT id FROM users WHERE email = %s", (email,)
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
                    "SELECT id FROM users WHERE username = %s", (username,)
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
            if gender not in ALLOWED_GENDERS:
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
                        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (name, username, email, hashed, age_val, gender or None, created_at),
                    )
                logger.info("New account created for %s", _mask_email(email))
                flash("Account created successfully! Please log in.", "success")
                return redirect(url_for("login"))
            except DBIntegrityError as exc:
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
                    check_password_hash(DUMMY_PASSWORD_HASH, password)
                    logger.warning("Login blocked due to IP lockout")
                    return render_template(
                        "login.html",
                        error="Too many failed login attempts. Please try again later.",
                    ), 429

                user_row = conn.execute(
                    "SELECT * FROM users WHERE email = %s OR username = %s",
                    (identity, identity),
                ).fetchone()

                if user_row is None:
                    check_password_hash(DUMMY_PASSWORD_HASH, password)
                    _record_failed_ip_attempt(conn, ip_addr, now)
                    return render_template(
                        "login.html", error="Invalid username/email or password."
                    ), 401

                if user_row["locked_until"] and now < datetime.fromisoformat(
                    user_row["locked_until"]
                ):
                    check_password_hash(DUMMY_PASSWORD_HASH, password)
                    _record_failed_ip_attempt(conn, ip_addr, now)
                    logger.warning("Login blocked for locked user_id=%s", user_row["id"])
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
                        "UPDATE users SET failed_login_attempts = %s, locked_until = %s WHERE id = %s",
                        (fails, acct_locked, user_row["id"]),
                    )
                    _record_failed_ip_attempt(conn, ip_addr, now)
                    return render_template(
                        "login.html", error="Invalid username/email or password."
                    ), 401

                conn.execute(
                    "UPDATE users SET failed_login_attempts = 0, locked_until = NULL WHERE id = %s",
                    (user_row["id"],),
                )
                conn.execute("DELETE FROM login_attempts WHERE ip = %s", (ip_addr,))

                last_guest_id = session.get("guest_test_id")
                guest_ids = list(session.get("guest_test_ids") or [])
                if last_guest_id is not None:
                    guest_ids.append(last_guest_id)
                pending_download = session.get("pending_download")

                session.clear()
                session.permanent = True
                session["user_id"] = user_row["id"]
                session["user_name"] = user_row["username"]
                session["session_version"] = user_row["session_version"]

                for gid in set(guest_ids):
                    if isinstance(gid, int) and not isinstance(gid, bool):
                        conn.execute(
                            "UPDATE test_results SET user_id = %s, username = %s "
                            "WHERE id = %s AND user_id IS NULL",
                            (user_row["id"], user_row["username"], gid),
                        )

            logger.info("User logged in: user_id=%s", user_row["id"])

            if isinstance(pending_download, dict):
                ep = pending_download.get("endpoint")
                rid = pending_download.get("id")
                if rid is None and isinstance(last_guest_id, int) and not isinstance(last_guest_id, bool):
                    rid = last_guest_id
                if ep in ALLOWED_DOWNLOAD_ENDPOINTS and (
                    rid is None or (isinstance(rid, int) and not isinstance(rid, bool))
                ):
                    session["auto_download"] = {"endpoint": ep, "id": rid}

            return redirect(url_for("dashboard"))

        return render_template("login.html")

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        return redirect(url_for("index"))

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
                    "UPDATE users SET password = %s, session_version = session_version + 1, "
                    "failed_login_attempts = 0, locked_until = NULL WHERE email = %s",
                    (hashed, email),
                )

            logger.info("Password reset completed for %s", _mask_email(email))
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
                "SELECT id FROM users WHERE email = %s", (email,)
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
                "SELECT email, password FROM users WHERE id = %s", (user_id,)
            ).fetchone()
            if not user_row or not check_password_hash(user_row["password"], password):
                flash("Incorrect password. Account was not deleted.", "error")
                return redirect(url_for("reports"))

            conn.execute("DELETE FROM test_results WHERE user_id = %s", (user_id,))
            conn.execute("DELETE FROM otp_codes WHERE email = %s", (user_row["email"],))
            conn.execute("DELETE FROM users WHERE id = %s", (user_id,))

        logger.info("Account deleted: user_id=%s", user_id)
        _invalidate_global_stats_cache()
        session.clear()
        flash("Your account and all test results have been permanently deleted.", "success")
        return redirect(url_for("index"))
