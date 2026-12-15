"""Color Vision Deficiency Detector — Flask application entrypoint."""

from datetime import timedelta
import gzip as _gzip
import http.client  # noqa: F401 - re-exported for backward compatibility
import os
import re
import smtplib  # noqa: F401 - re-exported for backward compatibility
import threading

from flask import Flask, jsonify, render_template, request, session, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from auth_service import (  # noqa: F401 - re-exported for backward compatibility
    _consume_verified_token,
    _is_json_request,
    _issue_otp,
    _mask_email,
    _otp_hmac,
    _send_otp_email,
    _send_via_brevo_api,
    _token_hash,
    _utcnow,
    _validate_age,
    _validate_email,
    _validate_name,
    _validate_password,
    _validate_username,
    _verify_otp_code,
)
from config import (
    BREVO_API_KEY,  # noqa: F401 - re-exported for backward compatibility
    DEFAULT_DB_PATH,
    IS_PRODUCTION,
    OTP_SENDER_EMAIL,  # noqa: F401
    OTP_SENDER_PASSWORD,  # noqa: F401
    SECRET_KEY,
    SENSITIVE_PATH_PREFIXES,
    SMTP_HOST,  # noqa: F401
    SMTP_PORT,  # noqa: F401
    SMTP_USER,  # noqa: F401
    detect_worker_count,
    get_ops_health,
    logger,
    ratelimit_startup_warning,
    record_error_event,
    resolve_ratelimit_storage_uri,
)
from db import (  # noqa: F401 - re-exported for backward compatibility
    DBError,
    DBIntegrityError,
    _get_authorized_report,
    _get_global_stats,
    _get_latest_modality_rows,
    _get_user_or_guest_tests,
    _invalidate_global_stats_cache,
    get_all_test_results,
    get_db,
    get_guest_session_results,  # noqa: F401
    guest_has_session_data,
    get_test_result_by_id,
    init_db,
    is_postgres,
    save_test_result,
    store_report,
)
from pdf_reports import (  # noqa: F401 - re-exported for backward compatibility
    _PDF_FILENAMES,
    _escape_pdf_text,
    _resolve_pdf_filename,
    build_pdf_buffer,
)
from routes_auth import register_auth_routes
from routes_screening import (  # noqa: F401
    _generate_pdf_report,
    _handle_pdf_download,
    register_screening_routes,
)
from scoring import (  # noqa: F401 - re-exported for backward compatibility
    CORRECT_D15_ORDER,
    D15_CAPS,
    D15_CONFUSION_AXES,
    ISHIHARA_PLATES,
    MOSAIC_PLATES,
    _build_tiles,
    _classify_modality_finding,
    _count_crossings,
    _parse_display_readiness,
    _score_mosaic_plate,
    _score_plate,
    _step_error,
    build_ishihara_diagnosis,
    build_unified_profile,
    diagnose_d15,
    diagnose_mosaic,
    score_d15,
)

# ---------------------------------------------------------------------------
# Flask application & security configuration
# ---------------------------------------------------------------------------
app = Flask(__name__)
app.secret_key = SECRET_KEY

if IS_PRODUCTION or os.environ.get("TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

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
    default_limits=["1200 per hour", "120 per minute"],
    storage_uri=resolve_ratelimit_storage_uri(),
    headers_enabled=True,
)
_rl_warning = ratelimit_startup_warning(
    resolve_ratelimit_storage_uri(), detect_worker_count()
)
if _rl_warning:
    logger.warning(_rl_warning)


@limiter.request_filter
def _exempt_static_and_health_requests() -> bool:
    """Exempt static asset requests and health probes from global IP rate limits."""
    return request.endpoint in ("static", "favicon", "healthz") or request.path.startswith(
        "/static/"
    )


# ---------------------------------------------------------------------------
# Security headers, session validation & error handlers
# ---------------------------------------------------------------------------
@app.before_request
def _verify_active_session():
    """Ensure logged-in sessions still match DB user & session_version."""
    if request.endpoint in ("static", "favicon", "healthz", "robots_txt", "sitemap_xml") or request.path.startswith("/static/"):
        return
    user_id = session.get("user_id")
    if user_id is None:
        return
    try:
        with get_db() as conn:
            row = conn.execute(
                "SELECT id, session_version FROM users WHERE id = %s",
                (user_id,),
            ).fetchone()
    except DBError:
        logger.exception("Database error verifying session")
        session.clear()
        return
    if row is None or row["session_version"] != session.get("session_version"):
        session.clear()


_STATIC_CACHE_LOCK = threading.Lock()
_STATIC_MTIME_CACHE: dict[str, int] = {}
_STATIC_GZIP_CACHE: dict[tuple[str, int, int], bytes] = {}
_COMPRESSIBLE_STATIC_TYPES = frozenset(
    {"text/css", "text/javascript", "application/javascript", "image/svg+xml"}
)


@app.context_processor
def _inject_static_version():
    """Append file mtime as ?v= on static URLs so browsers never serve stale JS/CSS."""

    def versioned_url_for(endpoint, **values):
        if endpoint == "static":
            filename = values.get("filename")
            if filename:
                with _STATIC_CACHE_LOCK:
                    cached = None if app.debug else _STATIC_MTIME_CACHE.get(filename)
                if cached is None:
                    file_path = os.path.join(app.static_folder or "static", filename)
                    if os.path.exists(file_path):
                        cached = int(os.path.getmtime(file_path))
                        with _STATIC_CACHE_LOCK:
                            _STATIC_MTIME_CACHE[filename] = cached
                if cached is not None:
                    values["v"] = cached
        return url_for(endpoint, **values)

    return {"url_for": versioned_url_for}


@app.context_processor
def _inject_guest_session_flag():
    """Expose whether a guest has session results so the navbar can show report links."""
    return {"guest_has_data": guest_has_session_data()}


@app.after_request
def _set_security_headers(response):
    """Apply strict security headers on every response."""
    csp = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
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
    if request.path.startswith("/static/"):
        if request.args.get("v"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "public, max-age=86400"
    elif any(request.path.startswith(p) for p in SENSITIVE_PATH_PREFIXES) or (
        session.get("user_id") is not None and not request.path.startswith("/static/")
    ):
        response.headers["Cache-Control"] = (
            "no-store, no-cache, must-revalidate, private"
        )
        response.headers["Pragma"] = "no-cache"

    if (
        response.direct_passthrough
        and response.status_code == 200
        and request.path.startswith("/static/")
        and (response.mimetype or "").lower() in _COMPRESSIBLE_STATIC_TYPES
    ):
        # send_file streams static assets as passthrough, which skipped compression.
        response.direct_passthrough = False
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
                gz_body = None
                is_static = request.path.startswith("/static/") and not app.debug
                if is_static:
                    rel_name = request.path[len("/static/") :]
                    with _STATIC_CACHE_LOCK:
                        gz_key = (rel_name, _STATIC_MTIME_CACHE.get(rel_name, 0), len(raw_body))
                        gz_body = _STATIC_GZIP_CACHE.get(gz_key)
                if gz_body is None:
                    compressed = _gzip.compress(raw_body, compresslevel=4)
                    if len(compressed) < len(raw_body):
                        gz_body = compressed
                        if is_static:
                            with _STATIC_CACHE_LOCK:
                                if len(_STATIC_GZIP_CACHE) < 64:
                                    _STATIC_GZIP_CACHE[gz_key] = gz_body
                if gz_body is not None:
                    response.set_data(gz_body)
                    response.headers["Content-Encoding"] = "gzip"
                    response.headers["Vary"] = "Accept-Encoding"
                    response.headers["Content-Length"] = str(len(gz_body))
    return response


@app.errorhandler(CSRFError)
def _handle_csrf_error(exc):
    record_error_event("csrf", type(exc).__name__)
    logger.warning("CSRF validation failed on %s", request.path)
    if _is_json_request():
        return jsonify(ok=False, error="Invalid or missing security token."), 400
    return "Invalid or missing security token. Please refresh and try again.", 400


@app.errorhandler(429)
def _handle_rate_limit(exc):
    record_error_event("429", type(exc).__name__)
    logger.warning("Rate limit exceeded on %s %s", request.method, request.path)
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
    record_error_event("500", type(exc).__name__)
    logger.error(
        "Unhandled server error (%s) on %s %s",
        type(exc).__name__,
        request.method,
        request.path,
    )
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
@limiter.exempt
def healthz():
    """Lightweight readiness probe verifying DB connectivity and error telemetry."""
    try:
        with get_db() as conn:
            conn.execute("SELECT 1").fetchone()
        ops = get_ops_health()
        agent_state = app.extensions.get("color_agent")
        if agent_state is not None and app.config.get("AGENT_ENABLED"):
            with agent_state.lock:
                ops["agent"] = {"enabled": True, **agent_state.metrics}
        return jsonify(
            status="ok",
            backend="postgresql" if is_postgres() else "sqlite",
            **ops,
        ), 200
    except DBError:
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


_SAFE_HOST_RE = re.compile(r"^[a-z0-9.-]+(?::\d{1,5})?$", re.I)


def _canonical_base_url() -> str:
    """Return validated canonical base URL, never reflecting untrusted Host headers."""
    from config import PUBLIC_BASE_URL

    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    host = (request.host or "").strip()
    hostname = host.split(":", 1)[0].lower()
    allowed_hosts = {"localhost", "127.0.0.1"}
    render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip().lower()
    if render_host:
        allowed_hosts.add(render_host)
    if host and _SAFE_HOST_RE.match(host) and hostname in allowed_hosts:
        scheme = "https" if (IS_PRODUCTION or request.is_secure) else request.scheme
        return f"{scheme}://{host}"
    return "https://localhost"


@app.route("/robots.txt")
def robots_txt():
    """Provide crawl directives for search engines."""
    base = _canonical_base_url()
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /reports",
        "Disallow: /unified-report",
        "Disallow: /result",
        "Disallow: /download-report",
        "Disallow: /download-ishihara-report",
        "Disallow: /download-mosaic-report",
        "Disallow: /download-unified-report",
        f"Sitemap: {base}/sitemap.xml",
    ]
    return app.response_class("\n".join(lines) + "\n", mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap_xml():
    """Serve XML sitemap for public screening and info routes."""
    from markupsafe import escape as xml_escape

    base = str(xml_escape(_canonical_base_url()))
    public_paths = [
        "/",
        "/dashboard",
        "/test",
        "/d15",
        "/mosaic",
        "/simulation",
        "/about",
        "/privacy",
    ]
    urls = "".join(f"<url><loc>{base}{p}</loc></url>" for p in public_paths)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{urls}</urlset>"
    )
    return app.response_class(xml, mimetype="application/xml")


# Initialize local SQLite schema automatically; PostgreSQL schema runs via `python db.py init`
if not is_postgres():
    init_db()
register_auth_routes(app, limiter)
register_screening_routes(app, limiter)

# Optional assistant is isolated from deterministic screening and scoring.
from agent.routes import register_agent
register_agent(app, limiter)


if __name__ == "__main__":
    app.run(debug=False)
