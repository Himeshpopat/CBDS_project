# Color Vision Deficiency Detector (CBDS)

A security-hardened Flask web application for screening **Color Vision Deficiency (CVD)** using three complementary color-vision tests, a live image simulator, interactive analytics, and downloadable clinical-style PDF reports.

**Live App:** [color-blindness-app.onrender.com](https://color-blindness-app.onrender.com)  
**Security Documentation:** [SECURITY.md](SECURITY.md)

> **Medical Disclaimer:** This application is an educational and awareness screening tool. It is **not** a substitute for professional ophthalmic or clinical diagnosis.

---

## Features

### 1. Three Color Vision Screening Tests
- **Ishihara Plate Test (`/test`):** Selects 10 randomized plates from a 15-plate bank (diagnostic, transformation, and vanishing plates) and scores responses strictly on the server to screen for normal vision, Protanopia/Protanomaly (red weakness), and Deuteranopia/Deuteranomaly (green weakness).
- **Farnsworth D-15 Arrangement Test (`/d15`):** Interactive drag-and-drop (and mobile tap-to-swap) 16-cap hue arrangement test. Scores total error and confusion-axis crossings (Protan, Deutan, Tritan) using Bowman / Vingrys & King-Smith rules and renders an HTML5 Canvas polar arrangement diagram.
- **Mosaic Color Test (`/mosaic`):** 3-round, 6×6 (36-tile) color-grouping challenge across Control, Red-Green, and Blue-Yellow plates with server-side ground-truth scoring.

### 2. Color Vision Deficiency Simulator (`/simulation`)
- Upload any image locally in the browser (never uploaded to the server) and preview approximate **Normal Vision**, **Protanopia**, and **Deuteranopia** filters side by side.

### 3. Analytics, History & PDF Reports
- **Dashboard (`/dashboard`):** Displays global screening statistics (Chart.js doughnut chart) for guests and recent personal test history for signed-in users.
- **Reports & Analytics (`/reports`, `/report/<id>`):** Full test history table, diagnosis distribution pie chart, tests-over-time bar chart, and per-test breakdowns.
- **PDF Export (`/download-ishihara-report`, `/download-report`, `/download-mosaic-report`):** Generates in-memory PDF reports via ReportLab containing patient details, diagnosis summary, and plate/cap/round tables.
- **Guest Test Adoption:** Guests who complete a test can log in or sign up afterward to automatically attach their guest screening result to their account and download the PDF.

### 4. Account Management & Privacy Controls
- **3-Step Email OTP Signup (`/signup`) & Password Reset (`/forgot-password`):** Verified via 6-digit one-time codes sent through **Brevo HTTPS API** (or SMTP fallback).
- **User Data Ownership:** Signed-in users can delete individual test results (`/reports/<id>/delete`) or permanently delete their account and all stored screening data (`/account/delete`) with password and CSRF confirmation.
- **Dark / B&W UI Toggle:** Built-in UI contrast toggle that preserves test plate and disc colors.

---

## Security Architecture

This application is hardened against OWASP Top 10 and ASVS Level 1–2 threats (see [SECURITY.md](SECURITY.md) for full details and accepted risks):

- **Environment-Managed Secrets:** `SECRET_KEY` and email credentials are loaded from environment variables with fail-fast startup checks.
- **Server-Side HMAC OTPs:** 6-digit OTPs are generated with `secrets.randbelow`, stored only as HMAC-SHA256 digests in SQLite (`otp_codes`), verified in constant time (`hmac.compare_digest`), never stored in cookies, expire in 10 minutes, lock after 5 wrong attempts, enforce a 60-second cooldown and hourly cap, and auto-purge expired records.
- **CSRF & Session Security:** `Flask-WTF` `CSRFProtect` on all `POST` forms and `fetch` JSON requests (`X-CSRFToken`), `POST`-only `/logout`, `session.clear()` on login/logout, `HttpOnly` / `SameSite=Lax` / `Secure` (production) cookies, 2-hour sliding idle timeout, and `session_version` invalidation across active sessions on password reset.
- **Access Control (No IDOR):** `/report/<id>`, PDF downloads, and report deletion enforce ownership against the signed-in user (or active guest session) and return `404` for unauthorized IDs.
- **Rate Limiting & Brute-Force Protection:** `Flask-Limiter` limits auth, OTP, and PDF routes alongside SQLite-backed per-account and per-IP progressive login lockouts.
- **Strict Security Headers & CSP:** `Content-Security-Policy` with zero `'unsafe-inline'` scripts (`script-src 'self' https://cdn.jsdelivr.net`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, HSTS in production, and `Cache-Control: no-store` on sensitive routes.
- **Server-Side Scoring & Parameterized SQL:** All test answers are validated and scored server-side; all SQLite queries are parameterized with `PRAGMA foreign_keys = ON` and `ON DELETE CASCADE`.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Backend** | Python 3, Flask `3.1.3`, Gunicorn `25.3.0` |
| **Security** | Flask-WTF `1.3.0`, Flask-Limiter `4.1.1`, python-dotenv `1.2.2`, Werkzeug |
| **Database** | SQLite (with WAL mode & foreign-key constraints) |
| **PDF Generation** | ReportLab `4.4.10` |
| **Frontend** | Jinja2 Templates, Vanilla JS, CSS3, Chart.js (CDN) |
| **Email Delivery** | Brevo Transactional Email API (`api.brevo.com:443`) or SMTP (`587` STARTTLS) |
| **Testing & Audits** | `pytest`, `bandit`, `pip-audit` |

---

## Project Structure

```text
CBDS/
├── app.py                   # Flask app, routes, scoring, OTP, DB, PDF & security controls
├── Procfile                 # Production Gunicorn start command for Render
├── requirements.txt         # Pinned Python dependencies
├── queries.sql              # Reference SQL queries & view definition
├── .env.example             # Environment variable template (placeholders only)
├── .gitignore               # Excludes .env, *.db, caches, and virtualenvs
├── SECURITY.md              # Security controls, accepted risks & deployment checklist
├── static/
│   ├── css/style.css        # Shared styling + B/W accessibility mode
│   ├── images/              # Ishihara plates (1–15) & dashboard icons
│   └── js/
│       ├── script.js        # Shared navigation, B/W toggle, Ishihara, Mosaic, D-15 diagram
│       ├── d15.js           # Farnsworth D-15 drag-and-drop / touch arrangement logic
│       ├── auth.js          # Multi-step signup & password-reset OTP client flow
│       ├── charts.js        # Dashboard & Reports Chart.js + delete form toggles
│       └── sim.js           # Browser-side CVD image simulator
├── templates/
│   ├── index.html
│   ├── dashboard.html
│   ├── test.html
│   ├── d15.html
│   ├── mosaic.html
│   ├── result.html
│   ├── reports.html
│   ├── simulation.html
│   ├── about.html
│   ├── login.html
│   ├── signup.html
│   └── forgot_password.html
└── tests/
    └── test_security.py     # Security attack tests & end-to-end functional walkthrough
```

---

## Local Setup

### 1. Clone & Install Dependencies
```bash
git clone https://github.com/Himeshpopat/CBDS_project.git
cd CBDS_project
python -m venv venv
# Windows (PowerShell):
.\venv\Scripts\Activate.ps1
# macOS / Linux:
# source venv/bin/activate

pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` (never commit `.env`):
```bash
cp .env.example .env
```

Generate a strong `SECRET_KEY`:
```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Fill in `.env` using **either** the Brevo HTTPS API (recommended) **or** SMTP:

| Variable | Required | Description |
| :--- | :--- | :--- |
| `SECRET_KEY` | Yes | Random hex secret (minimum 16 chars; 64 hex chars recommended) |
| `OTP_SENDER_EMAIL` | Yes | Verified sender email address used in the `From` field |
| `BREVO_API_KEY` | Either this or SMTP | Brevo REST API v3 key (`xkeysib-...`) over HTTPS port `443` |
| `OTP_SENDER_PASSWORD` | If not using `BREVO_API_KEY` | Brevo SMTP key (`xsmtpsib-...`) or Gmail App Password |
| `SMTP_HOST` | Optional | SMTP relay host (defaults to `smtp.gmail.com`; set `smtp-relay.brevo.com` for Brevo SMTP) |
| `SMTP_PORT` | Optional | SMTP port (defaults to `587`) |
| `SMTP_USER` | Optional | SMTP login username (defaults to `OTP_SENDER_EMAIL`) |
| `FLASK_ENV` | Optional | `development` locally, `production` on Render |
| `SESSION_COOKIE_SECURE` | Optional | `0` for local HTTP (`127.0.0.1`), `1` in HTTPS production |
| `CBDS_DB_PATH` | Optional | Custom SQLite path (defaults to `./test_results.db`) |

### 3. Run Locally
```bash
python app.py
```
Open `http://127.0.0.1:5000` in your browser.

---

## Deploying to Render

1. Connect `Himeshpopat/CBDS_project` (`main` branch) to a Render Web Service.
2. **Build Command:**
   ```bash
   pip install -r requirements.txt
   ```
3. **Start Command** (matches [Procfile](Procfile)):
   ```bash
   gunicorn app:app --workers 1 --threads 4 --bind 0.0.0.0:$PORT --timeout 60
   ```
   *(Uses 1 worker + 4 threads so SQLite locking and in-memory rate limits stay consistent per instance.)*
4. **Environment Variables** in Render:
   - `SECRET_KEY` = generated 64-char hex secret
   - `OTP_SENDER_EMAIL` = verified Brevo sender email
   - `BREVO_API_KEY` = Brevo API v3 key (`xkeysib-...`) *(recommended on Render Free Tier, where outbound SMTP port 587 may be blocked)*
   - `FLASK_ENV` = `production`
   - `SESSION_COOKIE_SECURE` = `1`
5. *(Optional Persistence)* Render's default filesystem is ephemeral across deploys. To retain `test_results.db` across restarts, attach a Render Persistent Disk (e.g., `/var/data`) and set `CBDS_DB_PATH=/var/data/test_results.db`.

---

## Verification & Security Scans

Run the automated test suite (covers CSRF rejection, IDOR `404` enforcement, OTP cookie non-leakage, 6th-attempt lockout, resend cooldown, login rate limits, server-side scoring integrity, security headers, `ProxyFix`, Brevo API/SMTP transport, and full end-to-end user flows):

```bash
pytest -v
```

Run static analysis and dependency vulnerability checks:

```bash
bandit -r . -x ./tests
pip-audit -r requirements.txt
```
