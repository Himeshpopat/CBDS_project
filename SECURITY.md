# Security Hardening Summary (`SECURITY.md`)

This document summarizes the security controls implemented for the Color Vision Detector Flask application, accepted architectural risks, and required manual deployment steps.

---

## 1. Implemented Security Controls

1. **Secrets & Environment Configuration**
   - Removed all hardcoded secrets (`SECRET_KEY`, `OTP_SENDER_EMAIL`, `OTP_SENDER_PASSWORD`).
   - Configuration loads from `os.environ` (with `python-dotenv` used only outside production).
   - Startup fails fast with a `RuntimeError` if required secrets or non-placeholder `SECRET_KEY` values are missing.
   - Added `.env.example`, `.gitignore` (excluding `.env`, `*.db`, `*.bak`, `__pycache__/`, `venv/`), and kept `test_results.db` untracked.
   - Removed `debug=True` and deleted the unauthenticated `/test-email` diagnostic route.

2. **OTP & Authentication Hardening**
   - OTPs are generated via `secrets.randbelow` (6 digits) and stored server-side in the database (`otp_codes`) as HMAC-SHA256 digests (`hmac.compare_digest` verification)—never in the Flask session cookie.
   - Enforced 10-minute OTP expiry, maximum 5 failed attempts before invalidation, single-use OTP and verification tokens (`token_used = 1`), 60-second per-email resend cooldown, a 5/hour cap, and automatic cleanup of expired OTP records older than the 1-hour rate-limit window (`DELETE FROM otp_codes WHERE expires_at < ? AND created_at < ?`).
   - Enforced a minimum 10-character (max 128-character) password policy with a common-password blocklist.
   - Kept login responses generic and constant-time (dummy hash verification when account is absent), while `/send-otp`, `/signup`, and `/send-reset-otp` return explicit conflict/missing-account guidance for UX as requested.

3. **CSRF Protection & Session Security**
   - Enabled `Flask-WTF` `CSRFProtect` across all `POST` forms and `fetch` JSON requests (`X-CSRFToken`).
   - Changed `/logout` to `POST` with CSRF protection.
   - Configured `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE="Lax"`, `SESSION_COOKIE_SECURE=True` in production, and a 2-hour sliding `PERMANENT_SESSION_LIFETIME`.
   - Called `session.clear()` on login and logout to prevent session fixation and state carryover.
   - Added `users.session_version`, incremented on password reset and checked on every request to invalidate prior sessions.

4. **Authorization & Access Control (IDOR Fixes)**
   - Added `_get_authorized_report()` enforcing strict ownership on `/report/<id>`, `/download-ishihara-report`, `/download-report`, `/download-mosaic-report`, and `/reports/<id>/delete`, returning `404` for unauthorized or nonexistent IDs.
   - Guest test adoption requires `user_id IS NULL`.
   - Replaced raw `request.url` in `pending_download` with an allow-listed `{endpoint, id}` dict resolved via `url_for()` (eliminating Host-header open redirect and `|safe` XSS).

5. **Rate Limiting, Headers & Validation**
   - Added `Flask-Limiter` rate limits on `/login`, `/signup`, `/send-otp`, `/verify-otp`, `/send-reset-otp`, `/verify-reset-otp`, `/forgot-password`, and PDF download routes, plus DB-backed per-account and per-IP progressive login lockouts. Rate-limit storage defaults to `memory://`; set `RATELIMIT_STORAGE_URI` (Redis) for more than one worker, and a startup warning is logged when memory storage is combined with more than one worker. `login_attempts` rows older than 24 hours are pruned on write (at most once every 10 minutes per database).
   - Set strict response headers (`Content-Security-Policy` with `script-src 'self'` and `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, `Strict-Transport-Security` with `max-age=31536000; includeSubDomains` when `SESSION_COOKIE_SECURE=1` or production TLS, and `Cache-Control: no-store` on sensitive routes).
   - Moved all inline scripts and event handlers into external files (`static/js/*.js`) so `script-src` requires zero `'unsafe-inline'`.
   - Enforced `MAX_CONTENT_LENGTH` (1 MB), safe JSON parsing (`get_json(silent=True)`), strict field validation (email, username, age, gender, test payloads), masked logging, and generic client errors.

6. **Server-Side Scoring & Database Hygiene**
   - Recomputed Ishihara, D-15, and Mosaic scores exclusively server-side (a Mosaic submission with no assigned tile in any round is rejected with HTTP 400 and saves nothing); removed client-score fallbacks, stripped answer keys from `ISHIHARA_PLATES` `"description"` and from the `/test` `<script id="plate-data">` payload (`id` + `image` only), bound `GET /test` (`ishihara_expected_ids`), `GET /d15` (`d15_nonce`), and `GET /mosaic` (`mosaic_expected_ids`) draws/nonces to the session so incomplete/replayed/single-round submissions are rejected with HTTP `400`, rate-limited screening POSTs (`12 per minute; 45 per hour`), and gated incomplete Mosaic axis rounds as inconclusive.
   - Added CIE L*u*v* Vingrys & King-Smith (1988) scatter/selectivity (`c_index`, `s_index`) gating to D-15 and excluded inconclusive submissions from `_get_global_stats()` distribution percentages.
   - Switched to a `get_db()` context manager with `PRAGMA foreign_keys = ON`, `init_db()` at startup, foreign key cascade from `test_results.user_id` to `users.id`, and indexes on `email`, `username`, and `user_id`.

7. **Privacy & User Data Controls**
   - Removed unused PII columns from `users` schema creation.
   - Added CSRF- and password-confirmed `/reports/<id>/delete` and `/account/delete` endpoints plus privacy notices.

---

## 2. Accepted / Residual Risks

- **Test coverage:** the suite runs on SQLite and on PostgreSQL (`CBDS_TEST_BACKEND=postgres`); browser tests are opt-in (`pytest -m e2e`). No automated test runs against Neon itself.
- **SQLite on Render's Ephemeral Disk:** On Render free/standard web services without a Persistent Disk, the local filesystem resets on redeploys/restarts, which would erase `test_results.db` and create/reset tables. If persistent user history is needed on Render, mount a Render Persistent Disk and point `CBDS_DB_PATH` to it (or migrate to managed PostgreSQL).
- **Single-Worker Gunicorn Concurrency:** `Procfile` uses `--workers 1 --threads 4` (`gunicorn app:app --workers 1 --threads 4 --bind 0.0.0.0:$PORT --timeout 60`) because the default `memory://` rate-limiter storage is process-local (as is SQLite, if used). Multi-worker scaling would require Redis for `RATELIMIT_STORAGE_URI` and PostgreSQL for the database.
- **CSP:** Neither `script-src` nor `style-src` allows `'unsafe-inline'`. Templates contain no `<style>` blocks or `style=` attributes (enforced by a regression test); styles live in `static/css/style.css` and `static/css/pages/*.css`, and dynamic values are applied from JavaScript through the CSSOM (`element.style.*`), which CSP permits.
- **Registration & Reset Availability Messages:** By user request, `/send-otp`, `/signup`, and `/send-reset-otp` return explicit messages (`"An account with this email already exists"`, `"Username is already taken"`, `"No account found with this email address"`) for usability, protected by rate limiting and CSRF tokens. `/login` remains generic and constant-time.
- **Guest Screening Records:** Unauthenticated users' test results remain in `test_results` with `user_id IS NULL` if never claimed by logging in. Consider a periodic cleanup job if long-term retention of guest rows is undesired.

---

## 3. Required Manual Actions (Before Deploying)

1. **Rotate / Configure SMTP & Secret Credentials:**
   - Revoke/delete the Gmail App Password that was previously hardcoded in `app.py` (even if switching to Brevo).
   - If using **Brevo**, copy your Brevo SMTP login (`SMTP_USER`), Brevo SMTP key (`OTP_SENDER_PASSWORD`), and verified sender email (`OTP_SENDER_EMAIL`), with `SMTP_HOST=smtp-relay.brevo.com` and `SMTP_PORT=587`.
   - Generate a fresh `SECRET_KEY`:
     ```bash
     python -c "import secrets; print(secrets.token_hex(32))"
     ```
2. **Configure Local Environment (for local testing):**
   - Copy `.env.example` to `.env` (never commit `.env`) and fill in `SECRET_KEY`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `OTP_SENDER_EMAIL`, and `OTP_SENDER_PASSWORD`.
3. **Configure Render Environment Variables:**
   - `SECRET_KEY` = newly generated 64-char hex secret
   - `OTP_SENDER_EMAIL` = verified sender email address
   - `BREVO_API_KEY` = Brevo HTTP API v3 key (`xkeysib-...`, recommended on Render Free Tier since outbound SMTP port 587 may be blocked; uses HTTPS port 443)
   - *Or* for SMTP instead of `BREVO_API_KEY`: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `OTP_SENDER_PASSWORD`
   - `FLASK_ENV` = `production`
   - `SESSION_COOKIE_SECURE` = `1`
   - (Optional) `CBDS_DB_PATH` = `/var/data/test_results.db` (if using a Render Persistent Disk)
4. **Push to GitHub:**
   - `origin` is attached to `https://github.com/Himeshpopat/CBDS_project.git`. Push from a network/SSH environment without TLS proxy interception (`git push -u origin main`). Verify `test_results.db` and `.env` are not included before pushing.
# Optional assistant security boundary

The assistant is disabled by default and separately gated on provider/deployment
eligibility. It inherits session validation, CSRF, CSP and rate limiting. Its model
can select only four schema-validated functions; it has no SQL, filesystem, shell,
network-fetch or administrative tool. Personal summaries use owned read-only DB
queries and remain local. The model returns evidence handles, never rendered
medical prose or arbitrary citations. Source integrity, output selection, budgets,
conversation ownership, cancellation, expiry and XSS controls are covered by
`tests/test_agent.py` and browser tests. See [agent operations](docs/AGENT.md) for
limits and [verification](docs/AGENT-VERIFICATION.md) for actual evidence.

Residual risks include imperfect redaction of user-entered text, provider-side
retention, model selecting irrelevant but reviewed material, single-process memory
budgets resetting on restart, and unverified live/Neon integration. No claim of
HIPAA compliance or clinical validation is implied. Keep the feature disabled
until the listed release gates are satisfied.
