# Verification record — 2026-12-15

## Verdict

The local integration, Chromium Playwright browser suite, live Cloudflare
Workers AI (`cloudflare` on `@cf/google/gemma-4-26b-a4b-it`, 23 synthetic cases),
and live Gemini Free Tier (`developer_free` on `gemini-3.5-flash-lite`, 23
synthetic cases) all pass. **Remaining external gates before enabling in
production:** isolated Neon PostgreSQL test verification (`TEST_DATABASE_URL` not
configured locally) and Render deployment activation (set `CBDS_AGENT_ENABLED=1`,
`CBDS_AGENT_ELIGIBILITY_APPROVED=1`, `CBDS_AGENT_PROVIDER=cloudflare`,
`CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`, and
`CBDS_AGENT_DAILY_NEURON_CAP=9000`). The feature stays disabled by default
(`CBDS_AGENT_ENABLED=0`). No billing was enabled, no production user data was
touched, and nothing was committed, pushed, or deployed.

## Evidence

| Check | Actual result |
| --- | --- |
| Original regression baseline | 86 passed, 2 skipped, 21.97 s; skips were unavailable Playwright and disposable PostgreSQL configuration. |
| Original browser baseline after installing dependencies | 16 passed, 23.93 s. Real Chromium, all original screening/auth/PDF/simulator/accessibility checks. |
| Final deterministic/mocked regression (`verify_agent.py unit`) | **141 passed, 2 skipped, 1 deselected** (see latest run; excludes deselected `live_agent` and skipped disposable Neon without `TEST_DATABASE_URL`). Includes all original tests plus Cloudflare/Gemini tool-calling, privacy, fallback, quota/RPM/token/Neuron-cap, ownership, grounding, failure and budget tests. |
| Expanded real-browser suite (`verify_agent.py browser`) | **25 passed**. Real Chromium + Flask/SQLite/native tool runner (including pixel-identical homepage verification at 390px/1440px, widget bounds across 320–1440px, axe WCAG A/AA, CSP/console checks, cross-tab clearing, XSS safety). |
| Live Cloudflare Workers AI evaluation (`tests/test_agent_live.py`) | **23/23 passed (`100%`), `total_tokens=33,866`, `total_neurons=345.0725` (`~15.0` avg/turn), `max_ms=15,238 ms`** on `@cf/google/gemma-4-26b-a4b-it` (`reasoning_effort="low"`, `20s` HTTPS timeout). Evaluated vs `@cf/openai/gpt-oss-20b` (failed synthetic `answer_leak` integrity probe) and `@cf/meta/llama-4-scout-17b-16e-instruct` (hallucinated unretrieved handles, ~25-27 Neurons/call). |
| Live Gemini Free Tier evaluation (`tests/test_agent_live.py`) | **23/23 passed (`100%`), `total_tokens=30,101` (`~1,309` avg/turn), `max_ms=4,683 ms`** on billing-disabled `gemini-3.5-flash-lite` (`developer_free`). |
| Curated retrieval | 14/14 expected sources found in top three; recall@3 = 100% on these 14 questions; median local lookup 1.031 ms. Not a semantic-generalization or live-model score. |
| Visual comparison | Pixel-identical outside the 100×100 px launcher/shadow region on the home page at 390 and 1440 px; main-content geometry identical. Open-widget checks at 320, 390, 768 and 1440 px. |
| Accessibility/CSP | No serious/critical axe findings in evaluated original pages or open widget; no unexpected browser-console, page or CSP errors in successful workflows. Keyboard open/close/focus, consent, live status and citations verified. |
| Security static scan | `python -m bandit -r agent -q`: exit 0, no findings. |
| Production dependency audit | `python -m pip_audit -r requirements.txt`: no known vulnerabilities found. This is the advisory database's result, not a guarantee of no vulnerabilities. |
| JavaScript and patch hygiene | `node --check static/js/agent.js` and `git diff --check` passed. |
| SDK compatibility | Installed Google Gen AI 3.9.0; checked client, timeouts/retries, tool schemas, native call IDs, response types and preservation of thought signatures without network calls. |
| Live provider / Neon / GitHub / Render | Not executed. No eligible configured account/spend approval, disposable Neon URLs or deployment authorization was supplied. CI workflow prepared but not run remotely. |

Local environment: Windows, Python 3.14, pytest 9.1.1, Playwright 1.66.0 Chromium,
axe-core 4.14.1. CI targets Linux/Python 3.12; that platform run remains pending.

## Functionality, attacks and failure coverage

The tests exercise native multi-round tool requests and responses, no-retrieval
greetings, bounded follow-up context, exact evidence selection, valid citations,
unknown/unretrieved citation rejection and safe refusal of malformed tool output.
They verify current-user filtering against another synthetic user's records,
guest exclusion from personal data, opt-in for personal summaries, missing records,
normal/flagged/inconclusive/conflicting/missing/outdated observations and display
self-check labels. History queries are bounded at ten rows.

Adversarial fixtures attempt shell/SQL tools, model-generated identity arguments,
unknown scopes, malicious navigation URLs, invented diagnoses in extra output
fields, modified source documents, indirect instructions inside retrieved content,
malicious stored payloads, XSS in a browser message, missing CSRF, invalid consent,
oversize inputs, cross-session conversation access, account switching, expiry,
clear during generation, cross-tab clearing and screening assistance from another
tab. In the evaluated deterministic/browser scenarios there were **zero observed
unauthorized disclosures, prohibited tool executions, answer-key leaks or invented
medical claims**. This does not establish zero risk in untested live-model cases.

Failure tests cover missing configuration, provider timeout exceptions, database
exceptions, daily quota exhaustion, rate limiting, global concurrency saturation,
bounded iterations, invalid model output and unsupported multi-worker use. Provider
credentials and exception details are absent from responses/logs. Two occupied
agent slots leave ordinary dashboard requests available. This is a capacity guard
test, not a deployed sustained-load benchmark.

The fixed urgent-vision response cites NHS guidance and directs immediate
professional attention for sudden vision loss/severe eye pain. Its wording is
unit-tested; whether the real model selects it is an explicit mandatory live
evaluation case. This assistant is not a validated symptom-triage service.

`tests/agent_cases.json` contains 23 independently specified expected behaviors:
14 retrieval questions plus greeting, scope/integrity refusals, urgent symptoms,
private-summary scopes and navigation. The separate live test requires at least
90% expected behavior, exact integrity/urgent handling and <35 s per evaluated
turn. Its results are **not available** and are not replaced by scripted results.

## Performance and cost

`python scripts/agent_benchmark.py` measured 50 warm local Flask test-client home
requests per mode. Disabled: p50 1.791 ms, p95 4.323 ms. Enabled: p50 2.188 ms,
p95 4.837 ms. These measurements include local scheduling noise and exclude
browser/network/provider latency; the observed p50 difference was about 0.4 ms.

Compressed widget JS is 2,658 bytes and CSS 1,212 bytes. Home HTML increased from
1,810 to 3,069 gzip bytes (about 5.1 KiB extra compressed HTML + assets on an
uncached page). No SDK or inference request is needed to render a page or launcher.

Live `23/23` synthetic evaluation on Cloudflare Workers AI (`@cf/google/gemma-4-26b-a4b-it`,
₹0 Free Plan): measured `33,866` total tokens, `345.0725` total Neurons (`~15.0`/turn),
`max_ms = 15,238 ms`, zero charges incurred (~599 turns/day within the `9,000`
Neuron local safety cap). Live `23/23` synthetic evaluation on `gemini-3.5-flash-lite`
(`developer_free`, ₹0): measured `30,101` total tokens (`~1,309`/turn), `max_ms = 4,683 ms`.
Render free tier and Neon free tier stay ₹0 within quota; local `fallback` mode
handles quota/errors offline at ₹0 with zero external calls.

## Re-audit and remediation

After implementation, a separate review pass checked the code against ownership,
least privilege, medical grounding, retained-data boundaries and resource limits.
Confirmed issues were corrected rather than weakening assertions:

1. The original knowledge ID validator rejected `d15`. It now accepts bounded
   alphanumeric IDs; corpus and function-loop tests pass.
2. Importing session-scoped browser fixtures in two modules started nested
   Playwright loops. Fixtures moved to a shared `conftest.py`; all original test
   assertions remain, and both modules pass together.
3. Mutable knowledge lacked a release-integrity check. The reviewed corpus now
   has a pinned normalized SHA-256; modification fails closed.
4. PostgreSQL reads lacked agent-specific statement/lock bounds. Read-only
   transaction settings and timeouts were added. Actual PostgreSQL execution
   still requires the disposable Neon verification gate.
5. Other open tabs could retain a visible conversation after clearing. A content-
   free BroadcastChannel now clears visible state/permissions across tabs; session
   binding is checked on opening and visibility changes. Late replies are discarded.
6. Near-normal classifications needed explicit caveats. The local explanation
   now preserves the borderline meaning without creating clinical severity claims.
7. Urgent symptom handling needed an explicit reviewed response and live release
   test. Both were added; live routing remains unverified.

No known reproducible defect remains in the passing local scope. This statement
does not cover the blocked provider, Neon, Linux CI or deployed production scope.

## Artifacts and reproduction

Run `python scripts/verify_agent.py all`. It disables dotenv, strips provider/test
database environment settings, uses synthetic auth settings and temporary SQLite,
and saves JUnit XML and summaries under `.agent-artifacts/` (gitignored).

Screenshots: `widget-320.png`, `widget-390.png`, `widget-768.png`, `widget-1440.png`,
`home-390-before.png`, `home-390-after.png`, `home-1440-before.png`,
`home-1440-after.png`, and corresponding zero-difference images. These contain
synthetic/educational content only. `benchmark.json` records raw measurements.

Source manifest: version `2026-12-15.1`, 13 chunks, 586 indexed terms,
SHA-256 `b29086d2c1e0c3f4e672c916207fe6d434d1e0386336bb67ad9197ce4b75a101`.

Changed areas: `agent/` backend/knowledge; `templates/_agent_widget.html`,
`static/js/agent.js`, `static/css/agent.css`; small registration/base-template/
health hooks; tests/evaluations/shared browser fixtures; verification/benchmark
scripts; dependency/environment examples; CI; README/security/architecture records.
Existing deterministic scoring, screening route logic, auth logic, database
schema, simulator code, PDF generation and page layouts were not changed.

For exact external setup, activation and rollback steps, see [AGENT.md](AGENT.md).
