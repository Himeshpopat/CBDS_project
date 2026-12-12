# CBDS — End-to-End QA, Security & UX Audit Report

**Audit Date:** 2026-12-12  
**Scope:** Complete codebase inspection, automated security/functional suite (`pytest`), static analysis (`bandit`), isolated edge-case/concurrency probes, and read-only production health/route verification (`https://color-blindness-app.onrender.com`).  
**Constraint Compliance:** Audit only — zero application, test, or production configuration files were modified.

---

## 1. Overall Score & Category Breakdown

**Overall Production-Readiness Score:** **82 / 100**  
**Verdict:** **Conditionally Ready (Strong security and architecture, but 2 High-severity clinical/UX logic defects and unverified live-browser & disposable-Neon E2E runs remain before final sign-off).**

| Category | Score | Summary Assessment |
| :--- | :---: | :--- |
| **Security & Data Isolation** | **93 / 100** | Strong CSRF, strict CSP (`script-src 'self'`), HSTS, constant-time OTP HMAC, `session_version` invalidation, IDOR `404` isolation, and `bandit` 0 issues. Minor gap: unbounded `login_attempts` growth for non-returning IPs. |
| **Database & Backend Reliability** | **86 / 100** | Production confirmed on Neon PostgreSQL (`/healthz` returned `backend: "postgresql"`). `psycopg_pool` bounds (`1–4`), `prepare_threshold=None`, and strict `DIRECT_DATABASE_URL` separation are well designed. Live Neon E2E test was skipped locally (`TEST_DATABASE_URL` unset). |
| **Functional Completeness** | **82 / 100** | Core screening, OTP, accounts, PDFs, UR, DR, and PS work end-to-end in isolated tests (`28 passed`). Mosaic allows accidental all-unassigned round submission; D-15 reversed/high-TES scoring has a classification bug. |
| **Clinical & Screening Accuracy** | **74 / 100** | Ishihara & Mosaic control-plate gating and disclaimers are solid, but `diagnose_d15` misclassifies a completely reversed arrangement (`TES=26`) as `"Borderline"` and still emits absolute diagnostic labels (`"Protanopia — Red Blind"`). |
| **UI / UX & Navigation** | **78 / 100** | Clean glassmorphic layout and guest PDF downloads work, but guests have no navigation link on `/result` or navbar to reach `/unified-report`, and `/reports` shows `"No reports yet"` to guests with completed session tests. |
| **Accessibility** | **84 / 100** | Skip links, `<main>` landmarks, keyboard-operable D-15 `<button>` discs, Mosaic arrow-key grid, and `aria-live` regions are implemented in code; live screen-reader/keyboard browser execution was not tested (Chrome DevTools unavailable). |
| **Performance & Operations** | **80 / 100** | Gzip compression, immutable static caching, plate preloading, and `/healthz` telemetry are active. Live Render TTFB ranged `305–1052 ms`; Lighthouse and live mobile viewport rendering could not be executed. |

---

## 2. Complete Feature-Wise Checklist

| Feature / Route | Status | Evidence & Notes |
| :--- | :---: | :--- |
| **Production Neon PostgreSQL (`/healthz`)** | **PASS** | `GET https://color-blindness-app.onrender.com/healthz` → `200 OK`, `{"backend":"postgresql","status":"ok","metrics":{"server_errors_500":0,...}}`. |
| **Public Pages (`/`, `/about`, `/privacy`, `/simulation`)** | **PASS** | All returned `200 OK` on live Render with `HSTS=True` and `CSP=True`; `test_privacy_policy_and_seo_routes` passed. |
| **SEO & Infra (`/robots.txt`, `/sitemap.xml`, `/favicon.ico`)** | **PASS** | All returned `200 OK` on live Render; private/PDF routes disallowed in `robots.txt`; `/privacy` included in `sitemap.xml`. |
| **Signup + Auto-OTP + Conflict Checks (`/signup`, `/send-otp`, `/verify-otp`)** | **PASS** | Verified in `pytest` (`test_account_conflict_and_login_anti_enumeration`, `test_otp_not_in_session_cookie_and_6th_wrong_attempt_rejected`, `test_otp_resend_cooldown`, Brevo SMTP/API mocks). |
| **Login, Lockout & Session Security (`/login`, `/logout`, `/forgot-password`)** | **PASS** | Verified in `pytest`: `session_version` invalidation on password reset, progressive IP/account lockout, CSRF rejection, anti-enumeration. |
| **Rate Limiting & Static Exemption** | **PASS** | Verified in `pytest` (`test_rate_limit_exempts_static_and_healthz`, `test_login_rate_limit_triggers`). Note: `memory://` storage resets per process. |
| **Ishihara Test (`/test`, `/ishihara-submit`)** | **PASS** | Server-side scoring, Plate #4 (`"2"`), Control Plate #1 gating, whitespace trimming (`" 12 "`), and tampering rejection verified. |
| **Farnsworth D-15 Test (`/d15`, `/submit-d15`)** | **PARTIAL** | Permutation validation, polar diagram, and PDF export pass; **FAIL** on high-TES reversed sequence classification (`TES=26` → `"Borderline"`) and absolute diagnostic wording. |
| **Mosaic Test (`/mosaic`, `/submit-mosaic`)** | **PARTIAL** | Server-side scoring, control gating, and threshold checks pass; UX gap allows advancing rounds with 0 tiles assigned without confirmation. |
| **Display Readiness (`DR`)** | **PASS** | Verified parsing (`Optimal`, `Suboptimal`, `Unverified`), persistence, and inclusion in PDFs/UR. |
| **Unified Report (`UR` — `/unified-report`)** | **PASS** | Agreement synthesis, inconclusive exclusion, split explanation, and conflict detection verified in `pytest`. |
| **Guest & Auth PDF Downloads (`/download-*`)** | **PASS** | Session-scoped guest PDFs and `404` cross-session isolation verified in `pytest`; cookie sizes stay `< 900` bytes. |
| **Reports History & Deletion (`/reports`, `/reports/<id>/delete`, `/account/delete`)** | **PARTIAL** | Auth CRUD, password-confirmed deletion, and `CASCADE` pass; guest `/reports` UX is inconsistent (shows `"No reports yet"` without link to `/unified-report`). |
| **Personalized Simulator (`PS` — `/simulation`)** | **PASS (Backend) / NOT TESTED (Canvas)** | Preset generation & HTML rendering verified (`200 OK`); client-side Canvas image upload/filtering not executed in live browser. |
| **Neon PostgreSQL E2E Suite (`test_neon_postgres_end_to_end_when_configured`)** | **NOT TESTED** | Skipped (`TEST_DATABASE_URL` / `TEST_DIRECT_DATABASE_URL` not set in environment). |
| **Live Browser Mobile/Tablet/Desktop & Lighthouse** | **NOT TESTED** | Chrome DevTools remote debugging unavailable (`DevToolsActivePort` missing) and `playwright`/`selenium` not installed. |

---

## 3. Identified Defects (Evidence-Backed)

### High Severity

1. **D-15 Reversed / High-Error Arrangement Misclassified as "Borderline"**
   - **Location:** [scoring.py](file:///c:/Users/himes/Desktop/CBDS/scoring.py#L698-L744) (`diagnose_d15`)
   - **Reproduction:** Submit `[0, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 15]` to `POST /submit-d15`.
   - **Evidence:** Observed live test output: `D-15 reversed status: 200 diagnosis: Borderline — Possible Mild Protanomaly (Weak Red Sensitivity)` despite `total_error_score = 26` (two 13-cap jumps).
   - **Root Cause:** `if cross == 1:` short-circuits before inspecting `total_error_score`, and non-crossing high-TES sequences (`cross == 0`, `error > 4`) fall through to `"Mild Color Vision Anomaly"`.

2. **D-15 Still Emits Absolute Diagnostic Labels Instead of Screening Signals**
   - **Location:** [scoring.py](file:///c:/Users/himes/Desktop/CBDS/scoring.py#L727-L738) (`diagnose_d15`)
   - **Reproduction:** Submit 3+ Protan/Deutan/Tritan crossings on `/submit-d15`.
   - **Evidence:** Returns `"Protanopia (Severe Red-Green Deficiency — Red Blind)"`, `"Deuteranopia (... Green Blind)"`, `"Tritanopia (... Blue Blind)"`, contradicting the non-diagnostic screening disclaimer.
   - **Root Cause:** `build_ishihara_diagnosis` was updated to `"Screening Signal"`, whereas `diagnose_d15` retained clinical condition names.

### Medium Severity

3. **Guests Cannot Discover `/unified-report` From `/result` or Navbar, and `/reports` Displays Empty State**
   - **Location:** [templates/base.html](file:///c:/Users/himes/Desktop/CBDS/templates/base.html#L44-L46), [templates/result.html](file:///c:/Users/himes/Desktop/CBDS/templates/result.html#L323-L329), [routes_screening.py](file:///c:/Users/himes/Desktop/CBDS/routes_screening.py#L148-L162)
   - **Reproduction:** Complete tests as a guest, then view `/result` or navigate to `/reports`.
   - **Evidence:** Probe output: `Guest /reports status: 200 has Unified link: False has No reports yet: True`.
   - **Root Cause:** `base.html` and `result.html` gate the Reports/Unified links behind `session.get('user_id')`, and `/reports` passes `tests=[]` for guests even when `guest_profile` has data.

4. **Mosaic Allows Submitting Empty / All-Unassigned Rounds Without Client Confirmation**
   - **Location:** [static/js/script.js](file:///c:/Users/himes/Desktop/CBDS/static/js/script.js#L494-L520) (`mosaicSubmitRound`)
   - **Reproduction:** Open `/mosaic`, click `Next →` 3 times without selecting any tiles.
   - **Evidence:** `POST /submit-mosaic` with all `assigned_group: -1` succeeds (`200 OK`) and saves an `"Test Inconclusive"` record to DB/global stats.
   - **Root Cause:** No check in `mosaicSubmitRound()` verifying at least minimal tile assignment or prompting confirmation before advancing.

5. **Unbounded Growth of `login_attempts` Table for Non-Returning IPs**
   - **Location:** [auth_service.py](file:///c:/Users/himes/Desktop/CBDS/auth_service.py#L401-L421), [routes_auth.py](file:///c:/Users/himes/Desktop/CBDS/routes_auth.py#L259)
   - **Evidence:** Rows in `login_attempts` are only deleted upon successful login from that exact IP; expired lockouts from scanners/bots remain indefinitely.

### Low Severity

6. **Ishihara Client Input Accepts Non-Numeric Text Without Inline Guidance**
   - **Location:** [templates/test.html](file:///c:/Users/himes/Desktop/CBDS/templates/test.html#L19), [static/js/script.js](file:///c:/Users/himes/Desktop/CBDS/static/js/script.js) (`nextQuestion`)
   - **Evidence:** Typing accidental letters (e.g., `"o"` instead of `"0"`) submits without warning and scores `0` points.

7. **In-Memory Rate Limiter Default (`memory://`)**
   - **Location:** [app.py](file:///c:/Users/himes/Desktop/CBDS/app.py#L114-L118)
   - **Evidence:** Safe for current single-worker `Procfile` (`--workers 1 --threads 4`), but counters reset on dyno restarts and will not share state if scaled to multiple workers/instances without `RATELIMIT_STORAGE_URI` (Redis).

---

## 4. Assessment Across Core Quality Dimensions

- **Security:** Strong baseline (`bandit` 0 issues; strict CSP, HSTS, CSRF, IDOR `404` checks, constant-time OTP HMAC, proxy-aware IP extraction, concurrency-safe reads `{200}`).
- **Functionality & Clinical Accuracy:** Solid multi-test architecture and DR/UR/PS integration, undermined only by D-15 high-TES/reversal handling and diagnostic label phrasing.
- **Usability & Accessibility:** Keyboard/ARIA foundations are present in templates/JS; guest navigation to Unified Report and accidental empty-Mosaic submission need polish.
- **Performance & Reliability:** Live Render endpoints respond cleanly (`305–1052 ms`, `0` server `500`s); gzip and static cache headers are active.

---

## 5. Missing Safeguards Affecting User Trust

1. **D-15 Reversal / Effort-Check Guardrail:** Flagging high-TES / reversed arrangements (`error >= 16` with low directional consistency) as `"Inconclusive / Reversed Sequence — Please Re-verify Order"` rather than `"Borderline Mild Protanomaly"`.
2. **Disposable Neon CI/CD Gate:** Ensuring `test_neon_postgres_end_to_end_when_configured` is executed against `cbds-test` before every production release.

---

## 6. Prioritized Fix Plan

| Priority | Issue | Impact | Effort |
| :---: | :--- | :--- | :---: |
| **High** | Fix `diagnose_d15` high-TES / reversal classification & replace `"Protanopia/Deuteranopia/Tritanopia — Blind"` with screening-signal terminology | Prevents false mild/diagnostic claims on reversed or severe tests | Low |
| **High** | Execute `test_neon_postgres_end_to_end_when_configured` against disposable `cbds-test` + run live Chrome/Lighthouse pass | Closes remaining unverified runtime coverage | Low |
| **Medium** | Expose `"View Unified Report"` link to guests with session tests on `/result` and `/reports` | Unlocks key differentiator for non-logged-in users | Low |
| **Medium** | Warn/confirm in `mosaicSubmitRound` when `0` tiles are assigned in a round | Prevents accidental inconclusive submissions & polluted stats | Low |
| **Medium** | Periodically prune stale `login_attempts` rows (e.g., `last_attempt_at` > 24h) | Prevents unbounded DB table growth | Low |
| **Low** | Gently validate/warn on non-digit typos (like `"o"`/`"none"`) in Ishihara input | Reduces accidental user input errors | Low |

---

## 7. Honest Production-Readiness Verdict

The application is **architecturally sound, security-hardened, and running on Neon PostgreSQL in production**, with **28/28 local automated tests and `bandit` passing**. However, it should **not** be marked fully complete until:
1. The **D-15 `diagnose_d15` high-TES/reversal misclassification & diagnostic wording** are fixed.
2. **Live Neon E2E testing** (`cbds-test`) and **live browser/Lighthouse mobile & accessibility verification** are executed and recorded as passing.

**Audit complete. Waiting for your approval before implementing any fixes.**
