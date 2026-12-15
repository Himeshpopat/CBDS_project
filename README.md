<div align="center">

# Color Vision Deficiency Detector (CVDD)

**A security-hardened color vision screening, cross-test synthesis, and browser-local assistive simulation platform built with Flask, Psycopg 3 (Neon PostgreSQL), Vanilla JS, Canvas, and ReportLab.**

[![Live Demo](https://img.shields.io/badge/Live%20App-Render-4facfe?style=for-the-badge&logo=render&logoColor=white)](https://color-blindness-app.onrender.com)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.1.3-000000?style=for-the-badge&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![Tests](https://img.shields.io/badge/Pytest-86%20Passing%20%2B%202%20skipped-2ea44f?style=for-the-badge&logo=pytest&logoColor=white)](tests/test_security.py)
[![Security](https://img.shields.io/badge/Bandit-0%20Issues-ff512f?style=for-the-badge&logo=owasp&logoColor=white)](SECURITY.md)

<br/>

| Ishihara Plate Screening | Farnsworth D-15 Arrangement | Mosaic Hue Grouping |
| :---: | :---: | :---: |
| <img src="static/images/plate1.png" width="120" alt="Ishihara Control Plate"/> | <img src="static/images/wheel.png" width="110" alt="Farnsworth D-15 Color Wheel"/> | <img src="static/images/color-box.png" width="110" alt="Mosaic Color Grid"/> |

</div>

> **Medical Disclaimer:** This application is an educational and awareness screening tool designed for preliminary self-assessment. Consumer displays are not hardware-calibrated; results are **not** a clinical diagnosis or a substitute for evaluation by a licensed optometrist or ophthalmologist.

---

## Table of Contents

- [Key Capabilities](#key-capabilities)
- [System Architecture](#system-architecture)
- [End-to-End Screening Workflow](#end-to-end-screening-workflow)
- [Algorithms & Screening Methodology](#algorithms--screening-methodology)
- [Performance & Security Engineering](#performance--security-engineering)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Local Setup & Configuration](#local-setup--configuration)
- [Deploying to Render](#deploying-to-render)
- [Testing & Verification](#testing--verification)
- [Limitations & References](#limitations--references)

---

## Key Capabilities

### 1. Pre-Test Display Readiness (`DR`)
- Embedded inline across **Ishihara**, **Farnsworth D-15**, and **Mosaic** tests.
- Evaluates **4 dark luminance steps** (`#0a0a0a` to `#464646`) and **4 light luminance steps** (`#c8c8c8` to `#ffffff`) alongside warm-filter / Night Shift / tinted-lens and room-lighting self-checks.
- Captures passive browser gamut (`p3` / `srgb`) and UI accessibility mode (`bw-mode`) telemetry, persisting across the session via `sessionStorage` and recording `Optimal (User-Verified)`, `Suboptimal (Conditions Flagged)`, or `Unverified` onto saved reports and PDFs.

### 2. Multi-Modality Screening Suite
- **Ishihara Plate Test (`/test`):** Administers Control Plate #1 (`12`) first to verify visual comprehension, followed by 9 randomized plates from a 15-plate bank (`233px–640px` historical educational reproductions; educational awareness only). Server binds `session["ishihara_expected_ids"]`, omits answer keys from the client payload, and evaluates binary pass/refer + Protan/Deutan separation without claiming mild/moderate/strong severity (`_score_plate`, `build_ishihara_diagnosis`).
- **Farnsworth D-15 Arrangement (`/d15`):** Interactive double-anchored 14-movable-cap (16-cap total: fixed `START` cap `0` and `END` cap `15` with 14 movable discs) uncalibrated sRGB web adaptation (not standardized Munsell 5/4 pigment caps) with unified **Pointer Events** drag-and-drop (mouse, trackpad, and mobile touch), tap-to-swap, and full keyboard navigation (`Tab`, `Enter`/`Space`, `ArrowLeft`/`ArrowRight`, `Home`/`End`, `Escape`). Computes Total Error Score (`_step_error`), exact confusion-axis crossings (`_count_crossings`), CIE $L^*u^*v^*$ Vingrys & King-Smith (1988) moment-of-inertia indices (`c_index`, `s_index`, `confusion_angle`) to gate non-selective/random orders inconclusive, and renders a HiDPI Canvas polar diagram.
- **Mosaic Color Test (`/mosaic`):** Experimental, unvalidated 3 rounds × 36 tiles heuristic (Control, Red-Green, Blue-Yellow) using Machado (2009) cone-confusion sRGB approximations with no published clinical norms, control-plate gating (`< 50%` accuracy flagged inconclusive), and confusion-tile normalized scoring (`diagnose_mosaic`).

### 3. Unified Cross-Test Profile & Screening PDFs (`/unified-report`, `/reports`)
- **Cross-Test Synthesis (`build_unified_profile`):** Combines the latest Ishihara, D-15, and Mosaic results into a unified screening profile for both logged-in users and active guest sessions.
- **Screening Edge-Case Handling:** Tracks incomplete batteries (`X / 3 Modalities`), excludes inconclusive submissions from axis synthesis, flags conflicting axes, and explains expected screening splits (e.g., Ishihara Red-Green positive with passed D-15 indicating mild anomalous trichromacy).
- **Session-Scoped PDF Exports:** Generates in-memory ReportLab PDFs for individual tests (`/download-ishihara-report`, `/download-report`, `/download-mosaic-report`) and the composite report (`/download-unified-report`) for both signed-in users and guests (scoped strictly to the active session).

### 4. Personalized Browser-Local Simulator (`PS` — `/simulation`)
- Processes uploaded images **100% locally in browser `<canvas>`** memory (zero server uploads).
- Implements **Machado et al. (2009)** linear-sRGB LMS dichromacy matrices with precomputed gamma LUTs and continuous **Severity Interpolation (`0%–100%`)**.
- Includes a 1-click **"Apply My Profile"** illustrative axis preset derived from the user's Unified Screening Profile (cannot infer cone-loss percentages; defaults to dichromacy endpoint while manual slider explores 0%–100%), with real-time `requestAnimationFrame` slider updates and reused TypedArray buffers.

### 5. Analytics, Accounts & Privacy Controls
- **Zero-Dependency HiDPI Canvas Charts (`charts.js`):** Interactive doughnut and timeline charts on `/about` (global stats) and `/reports` (personal analytics).
- **Frictionless 3-Step OTP Auth (`/signup`, `/forgot-password`):** Clicking **Continue →** on Step 1 validates inputs and automatically dispatches a 6-digit HMAC-SHA256 OTP via **Brevo HTTPS API** (or SMTP fallback).
- **Full Data Ownership & Privacy Policy (`/privacy`):** Transparent data collection/retention disclosure; signed-in users can delete individual results (`/reports/<id>/delete`) or permanently erase their account and all records (`/account/delete`).

---

## System Architecture

```mermaid
flowchart LR
    subgraph Client ["Browser (Vanilla JS + HiDPI Canvas)"]
        UI["Jinja2 Responsive UI\n(Mobile-First + B/W Mode)"]
        DR["readiness.js\nLuminance & Env Check"]
        SIM["sim.js\nMachado 2009 Local Canvas"]
        D15["d15.js & script.js\nPointer Drag / Plate Preload"]
        CH["charts.js\nZero-Dep HiDPI Charts"]
    end

    subgraph Security ["Flask Edge & Security Layer"]
        HDR["Strict CSP (script-src 'self')\nCSRF · Rate Limiter · Gzip"]
    end

    subgraph Core ["Backend Engine (app.py)"]
        SCORE["Server-Side Scoring\nIshihara · D-15 · Mosaic"]
        SYNTH["Unified Profile Engine\nCross-Test Agreement & Preset"]
        PDF["ReportLab Generator\nIn-Memory Screening PDFs"]
        AUTH["Auth & OTP Service\nHMAC-SHA256 · Lockouts"]
    end

    subgraph Data ["Persistence & External"]
        DB[("Neon PostgreSQL\nPooled App + Direct DDL\n(Local SQLite Fallback)")]
        MAIL["Brevo API (:443)\nor SMTP (:587)"]
    end

    Client <-->|"HTTPS / CSRF / Gzip"| Security
    Security <--> Core
    Core <--> DB
    AUTH --> MAIL
```

---

## End-to-End Screening Workflow

```mermaid
flowchart TD
    A["1. Display Readiness Check\n4 Dark/Light Steps + Warm Filter & Lighting Check"] --> B["2. Screening Modalities\nIshihara (10 Plates) · Farnsworth D-15 · Mosaic (3×36)"]
    B --> C["3. Server-Side Scoring\nControl-Plate Gating + Axis & Error Analysis"]
    C --> D["4. Unified Cross-Test Profile\nAgreement Synthesis · Incomplete/Split/Conflict Detection"]
    D --> E["5a. Screening PDF Export\nSingle-Test & Unified Screening Reports"]
    D --> F["5b. Personalized Simulator\nAuto-Preset Axis & Severity (0%–100% Linear-sRGB)"]
```

---

## Algorithms & Screening Methodology

1. **Ishihara Pseudoisochromatic Screening (`_score_plate`, `build_ishihara_diagnosis`)**
   - `GET /test` binds the 10 issued plate IDs in `session["ishihara_expected_ids"]` and omits answer strings from client HTML/JSON; `/ishihara-submit` rejects incomplete or mismatched plate sets (`HTTP 400`).
   - Plate #1 (`control`, numeral `"12"`) gates test validity; missing Plate #1 flags the session inconclusive, and binary pass/refer + diagnostic (`26`, `42`) axis separation avoids invented mild/moderate/strong tiers.
2. **Farnsworth D-15 Polar & Moment Analysis (`score_d15`, `diagnose_d15`)**
   - Total Error Score sums adjacent cap-step deviations $\sum \max(0, |c_{i+1} - c_i| - 1)$ across the 16-cap sequence.
   - Exact confusion-axis crossings count transitions bridging opposite disjoint poles (**Protan** `{1,2} ↔ {12,13}`, **Deutan** `{4,5} ↔ {10,11}`, **Tritan** `{6,7} ↔ {14,15}`) without overlapping neighbor tolerance, paired with CIE $L^*u^*v^*$ Vingrys & King-Smith (1988) moment-of-inertia (`c_index`, `s_index`, `confusion_angle`) gating to flag non-selective/random arrangements as inconclusive.
3. **Mosaic Confusion Heuristic (`_score_mosaic_plate`, `diagnose_mosaic`)**
   - Control round accuracy $< 50\%$ gates inconclusive submissions.
   - Uses Machado (2009) linear-sRGB confusion-axis approximations normalized by confusion-pair tile pool ($18$ tiles per axis plate); remains an unvalidated heuristic with no clinical norms.
4. **Linear-sRGB Severity Simulation (`sim.js`)**
   - Converts 8-bit sRGB to linear light via precomputed `SRGB_TO_LIN` LUT, interpolates $M(\alpha) = (1 - \alpha)I + \alpha M_{\text{dichromat}}$ using Machado et al. (2009) endpoints, and quantizes back via `LIN_TO_SRGB`.

---

## Performance & Security Engineering

| Domain | Implemented Controls & Measured Optimizations |
| :--- | :--- |
| **Security (OWASP)** | Strict CSP (`script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`; `style-src 'self'` with no `'unsafe-inline'`, since all styles live in CSS files under `static/css/`), `Flask-WTF` CSRF on all forms/JSON calls, IDOR-safe ownership checks returning `404`, constant-time `hmac.compare_digest` OTP verification, `session_version` invalidation on password reset, `Flask-Limiter` (memory:// default, Redis via `RATELIMIT_STORAGE_URI`, startup warning when memory storage meets more than one worker) + progressive IP/account lockouts with a throttled 24-hour `login_attempts` cleanup, parameterized SQL with `ON DELETE CASCADE`. |
| **Database & Caching** | SQLite WAL mode with composite indexes (`(user_id, id DESC)`, `(user_id, test_type, id DESC)`, `(diagnosis)`), payload-free history queries, `MAX(id) GROUP BY test_type` for unified profiles, and a 30-second TTL cache for global screening statistics. |
| **Network & Rendering** | On-the-wire `gzip` compression of HTML, JSON, CSS and JS (static `style.css` measured 27,462 → 6,292 bytes), immutable caching on versioned `/static/?v=` assets, `defer` scripts, next-plate image preloading in Ishihara, and cached `ImageData` + `requestAnimationFrame` throttling in `sim.js`. |

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Backend** | Python 3, Flask `3.1.3`, Gunicorn `25.3.0` |
| **Security** | Flask-WTF `1.3.0`, Flask-Limiter `4.1.1`, python-dotenv `1.2.2`, Werkzeug |
| **Database** | Neon PostgreSQL via Psycopg 3 (`psycopg[binary]`, `psycopg_pool`) + local SQLite fallback |
| **PDF Engine** | ReportLab `4.4.10` |
| **Frontend** | Jinja2, Vanilla JS (zero framework/CDN dependencies), CSS3, HiDPI HTML5 Canvas |
| **Email** | Brevo Transactional Email API (`api.brevo.com:443`) or SMTP (`587` STARTTLS) |
| **Verification** | `pytest`, `bandit`, `node --check` |

---

## Project Structure

```text
CBDS/
├── app.py                   # Flask app factory, security headers, rate-limit filter, error monitoring, /healthz
├── config.py                # Env validation, Neon URL normalization, pool bounds, logging & error metrics
├── db.py                    # Psycopg 3 ConnectionPool, direct-URL schema init (`init`), SQLite fallback
├── db_backup.py             # SQLite online backup/restore + PostgreSQL schema/pg_dump verification CLI
├── auth_service.py          # Validation, HMAC-SHA256 OTP lifecycle, Brevo/SMTP dispatch & lockouts
├── routes_auth.py           # Auth, OTP, password reset & account deletion routes
├── routes_screening.py      # Screening tests, unified profile, privacy & session-scoped PDF routes
├── scoring.py               # Screening scoring (Ishihara, D-15, Mosaic), Display Readiness & Unified Profile
├── pdf_reports.py           # In-memory ReportLab screening PDF generator
├── Procfile                 # Production Gunicorn start command
├── requirements.txt         # Pinned Python dependencies
├── .env.example             # Environment variable template (placeholders only)
├── .gitignore               # Excludes .env, *.db, caches, and virtualenvs
├── SECURITY.md              # Security architecture, controls & deployment checklist
├── static/
│   ├── css/style.css        # Shared glassmorphic styling, responsive layout, skip-link & B/W mode
│   ├── images/              # 15 distinct Ishihara plates (plate1–plate15) & dashboard icons
│   └── js/
│       ├── script.js        # Navigation drawer, B/W mode, Ishihara (w/ preload), Mosaic, D-15 polar plot
│       ├── readiness.js     # Pre-test Display Readiness contrast & viewing check
│       ├── d15.js           # Unified Pointer Events drag-and-drop + tap-to-swap for D-15
│       ├── sim.js           # Browser-local Machado (2009) linear-sRGB simulator w/ cached buffers & rAF
│       ├── charts.js        # Zero-dependency HiDPI Canvas doughnut & timeline charts
│       └── auth.js          # Auto-OTP Step 1->2 signup & password-reset client flow
├── templates/
│   ├── base.html            # Shared layout, skip-link, <main> landmark, minimal/full navbar
│   ├── _display_readiness.html
│   ├── index.html, about.html, dashboard.html
│   ├── test.html, d15.html, mosaic.html, result.html
│   ├── reports.html, unified_report.html, simulation.html, privacy.html
│   └── login.html, signup.html, forgot_password.html
├── static/css/pages/        # Per-page stylesheets (formerly inline `<style>` blocks)
├── pytest.ini               # Markers (`sqlite_only`, `e2e`); browser tests excluded from the default run
├── scripts/loadtest.py      # ~50-client concurrency check (status counts, p50/p95)
└── tests/
    ├── test_security.py     # Security, auth, DB layer (SQLite + PostgreSQL), PDF, backup, guest links, Mosaic, rate-limit config
    ├── test_scoring_vectors.py  # Ishihara key and D-15 test vectors (perfect, reversed, random, axes)
    └── e2e/test_browser.py  # Playwright: guest journey, auth, simulator upload at 5 widths, axe, CSP/console checks
```

---

## Local Setup & Configuration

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
python -c "import secrets; print(secrets.token_hex(32))"
```

| Variable | Required | Description |
| :--- | :--- | :--- |
| `SECRET_KEY` | Yes | Random hex secret (minimum 16 chars; 64 hex chars recommended) |
| `OTP_SENDER_EMAIL` | Yes | Verified sender email address used in the `From` header |
| `BREVO_API_KEY` | Either this or SMTP | Brevo REST API v3 key (`xkeysib-...`) over HTTPS port `443` |
| `OTP_SENDER_PASSWORD` | If not using `BREVO_API_KEY` | Brevo SMTP key (`xsmtpsib-...`) or App Password |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` | Optional | SMTP relay settings (defaults to `smtp.gmail.com` / `587` / `OTP_SENDER_EMAIL`; `.env.example` uses `smtp-relay.brevo.com`) |
| `FLASK_ENV` | Optional | `development` locally, `production` on Render |
| `SESSION_COOKIE_SECURE` | Optional | `0` for local HTTP (`127.0.0.1`), `1` in HTTPS production |
| `DATABASE_URL` | Neon Prod | Neon pooled connection URL (`-pooler` host, `sslmode=require`) for runtime queries; omit locally for SQLite fallback |
| `DIRECT_DATABASE_URL` | Neon Schema | Neon direct (unpooled) connection URL strictly required for `python db.py init` |
| `DB_POOL_MIN_SIZE` / `DB_POOL_MAX_SIZE` | Optional | Per-worker Psycopg pool bounds (defaults `1` / `4`; aggregate connections = `workers × max_size × instances`) |
| `CBDS_DB_PATH` | Optional | Local SQLite fallback path when `DATABASE_URL` is unset (defaults to `./test_results.db`) |
| `RATELIMIT_STORAGE_URI` | Optional | Rate-limit backend URI (defaults to `memory://`; `redis://`, `rediss://`, `memcached://` accepted; other schemes fail at startup). A warning is logged if `memory://` is used while `WEB_CONCURRENCY` or `GUNICORN_CMD_ARGS` indicates more than 1 worker |
| `WEB_CONCURRENCY` | Optional | Worker count hint used only for the rate-limit startup warning |
| `TRUST_PROXY` | Optional | `1` enables ProxyFix outside production (production enables it automatically) |
| `DB_POOL_TIMEOUT` / `DB_POOL_MAX_LIFETIME` / `DB_POOL_MAX_IDLE` | Optional | Psycopg pool timings in seconds (defaults `10` / `300` / `60`) |
| `LOG_LEVEL` / `LOG_FILE` | Optional | Logging level (`INFO` default) and optional rotating log file path |

### 3. Run Locally
```bash
python app.py
```
Open `http://127.0.0.1:5000`.

---

## Deploying to Render (with Neon PostgreSQL)

1. Provision a **Neon PostgreSQL** database and copy both the **Pooled** (`-pooler`) and **Direct** connection strings.
2. Connect `Himeshpopat/CBDS_project` (`main` branch) to a Render Web Service.
3. **Build Command:** `pip install -r requirements.txt`
4. **Pre-Deploy / One-Time Schema Initialization** (run once per environment via Render Pre-Deploy Command or Shell, **not** on worker startup):
   ```bash
   python db.py init
   ```
5. **Start Command** (matches [Procfile](Procfile), unchanged):
   ```bash
   gunicorn app:app --workers 1 --threads 4 --bind 0.0.0.0:$PORT --timeout 60
   ```
   With `DB_POOL_MAX_SIZE=4` and 1 Gunicorn worker × 4 threads, aggregate runtime pool connections per Render instance are `1 × 4 = 4` (scaling linearly as `workers × max_size × instances`).
6. Set `FLASK_ENV=production`, `SESSION_COOKIE_SECURE=1`, `SECRET_KEY`, `OTP_SENDER_EMAIL`, `BREVO_API_KEY`, `DATABASE_URL` (pooled), and `DIRECT_DATABASE_URL` (direct) in Render Environment Variables. If scaling beyond `--workers 1`, configure `RATELIMIT_STORAGE_URI` with Redis so rate-limit counters are shared across workers.
7. **Operations, Backup & Rollback:**
   - Monitor service readiness, active DB backend, and anonymized error counters via `GET /healthz`.
   - Use Neon Point-in-Time Recovery (PITR) / database branching or `pg_dump` for PostgreSQL backups, and [db_backup.py](db_backup.py) for PostgreSQL schema verification or local SQLite online backups.
   - **Rollback:** To revert to a prior revision or local SQLite mode, redeploy the previous Render commit (or unset `DATABASE_URL` only in non-production environments; in Neon, restore to a pre-deploy branch/PITR snapshot).

---

## Testing & Verification

```bash
pip install pytest bandit pip-audit

# Default suite on SQLite (86 passed, 2 skipped = PostgreSQL integration + browser E2E)
pytest -q

# Whole suite on a throwaway PostgreSQL database (87 passed). Never point this at production:
export TEST_DATABASE_URL=postgresql://user:pass@127.0.0.1:5432/cbds_test
CBDS_TEST_BACKEND=postgres TEST_DIRECT_DATABASE_URL=$TEST_DATABASE_URL pytest -q

# Browser tests (16): guest journey, signup/login/logout, simulator upload at 320/375/768/1024/1440 px, axe
pip install playwright && python -m playwright install chromium
npm install --no-save axe-core            # optional; axe tests skip without it
pytest -m e2e tests/e2e -q

# Static analysis and dependency audit
bandit -r . -x ./tests,./scripts -q
pip-audit -r requirements.txt
node --check static/js/script.js static/js/d15.js static/js/sim.js static/js/charts.js static/js/auth.js static/js/readiness.js

# Concurrency check against a running instance (start it with TRUST_PROXY=1)
python scripts/loadtest.py http://127.0.0.1:8000 50
```

---

## Limitations & References

- **Hardware Calibration:** Web browsers cannot measure physical display luminance ($\text{cd/m}^2$), D65 white-point accuracy, or OS-level color filters (`Night Shift` / `True Tone`); Display Readiness relies on visual step verification and user self-attestation.
- **Scoring & Asset Validity:** The D-15 uses uncalibrated sRGB swatches (not standardized Munsell 5/4 pigment caps) analyzed with cap-step TES, exact pole crossings, and CIE $L^*u^*v^*$ Vingrys & King-Smith (1988) selectivity moments (`c_index`, `s_index`, `confusion_angle`); Ishihara uses mixed-resolution (`233px–640px`) educational scans without quantitative severity grading; Mosaic is an experimental unvalidated heuristic with no published clinical norms. No diagnostic sensitivity or specificity figures are claimed (see `/about`).
- **Screening Scope:** Ishihara (10-plate randomized draw from 15-plate bank), double-anchored 14-movable-cap (16-cap total) D-15, and the experimental Mosaic heuristic provide preliminary screening awareness only, not formal clinical diagnoses.
- **Scientific References:**
  - Ishihara, S. *Tests for Colour-Blindness* (Pseudoisochromatic screening methodology).
  - Farnsworth, D. *The Farnsworth Dichotomous Test for Color Blindness, Panel D-15*.
  - Machado, G. M., Oliveira, M. M., & Fernandes, L. A. F. (2009). *"A Physiologically-based Model for Simulation of Color Vision Deficiency."* IEEE Transactions on Visualization and Computer Graphics, 15(6), 1291–1298.
# Optional color vision assistant

The integrated assistant is a closed-by-default floating widget (`CBDS_AGENT_ENABLED`,
default `0`) engineered for **₹0 deployment**. Public runtime inference supports
**Cloudflare Workers AI Free Plan** (`CBDS_AGENT_PROVIDER=cloudflare` on
`@cf/google/gemma-4-26b-a4b-it`, with `CBDS_AGENT_FREE_TIER_CONFIRMED=1` and a local
`9,000` Neurons/day guard below Cloudflare's `10,000`/day limit) alongside a
**100% offline Deterministic Local Fallback** (`agent/fallback.py`, `CBDS_AGENT_PROVIDER=fallback`).
Greetings, urgent-vision guidance, integrity refusals, navigation, and saved personal
summaries resolve deterministically on the CBDS server at `0` external tokens; general
educational questions use single-round pre-retrieved inference with only reviewed topic
labels/snippets sent externally (`source_mode` `"ai"` vs `"fallback"`, with `(Offline fallback)`
noted unobtrusively when local fallback handles a request). Personal screening findings
never leave the server, and existing screening math, UI, auth, and security controls
remain untouched.

Read [architecture, provider eligibility and ₹0 activation](docs/AGENT.md) and
[verification evidence and remaining gates](docs/AGENT-VERIFICATION.md) before enabling.
Isolated Neon PostgreSQL testing (`TEST_DATABASE_URL`) and production deployment approval
remain pending.

Reproduce local offline & Chromium verification with `pip install -r requirements-dev.txt`,
`python -m playwright install chromium`,
`npm install --no-save --package-lock=false axe-core@4.14.1`, then
`py scripts/verify_agent.py all` (`189 passed` unit + `27 passed` Chromium E2E). Run live
synthetic Cloudflare evaluation with `CBDS_AGENT_LIVE_TEST=1 CBDS_AGENT_FREE_TIER_CONFIRMED=1 py -m pytest tests/test_agent_live.py -m live_agent -v`.
