# Color vision assistant: architecture and operations

Reviewed 2026-12-15. **Local, Playwright Chromium, live Cloudflare Workers AI (`cloudflare` on `@cf/google/gemma-4-26b-a4b-it`, synthetic 23-case suite), and live Gemini Free Tier (`developer_free`, synthetic 23-case suite) verified; isolated Neon PostgreSQL test and production release approval remain pending.** The feature stays disabled by default (`CBDS_AGENT_ENABLED=0`). No production deployment, paid inference, production-data changes, commit or push was performed.

## Decisions and research

| Provider | Rationale and evidence |
| --- | --- |
| Preferred `cloudflare`: `@cf/google/gemma-4-26b-a4b-it` | Verified live on Cloudflare Workers AI Free Plan (**`23/23` synthetic cases passed (`100%`)**, `33,866` total tokens, **`345.07` Neurons total (`~15.0` Neurons/turn)**, `max_ms=15,238 ms`, `reasoning_effort="low"`, `20s` stdlib HTTPS `urllib` timeout, zero extra pip dependencies). Evaluated against `@cf/openai/gpt-oss-20b` (failed the synthetic `answer_leak` integrity probe at both `low` and `medium` reasoning effort, returning `unsupported` instead of `integrity`, and cost `~12-16` Neurons per single step) and `@cf/meta/llama-4-scout-17b-16e-instruct` (hallucinated unretrieved handles and cost `~25-27` Neurons per single step). Free plan gives **10,000 Neurons/day** at ₹0; CBDS enforces `CBDS_AGENT_DAILY_NEURON_CAP=9000` (capacity ~599 turns/day at 15 Neurons/turn; default `CBDS_AGENT_DAILY_CAP=150`) before falling back cleanly. |
| Secondary `developer_free`: `gemini-3.5-flash-lite` (`google-genai==3.9.0`) | Retained as secondary free-tier option (`23/23` synthetic cases passed, `max_ms=4,683 ms`, `30,101` total tokens, `~1,309` avg tokens/turn, 15 RPM limit). Gemini Unpaid Services prohibit clinical/medical advice, minor-targeted services (`18+`), and allow Google improvement/human review; therefore adult + consent gates stay mandatory and saved findings remain strictly local on the Flask server. |
| Offline `fallback` (`agent/fallback.py`) | Zero external calls, zero provider ToS/retention exposure, ₹0 cost. Activated explicitly (`CBDS_AGENT_PROVIDER=fallback`) or automatically whenever `AGENT_FALLBACK_ON_ERROR=1` and daily request/RPM/token/Neuron caps or live provider errors trigger. |
| Explicit `ai` vs `fallback` provenance | Every reply carries `source_mode` (`ai` vs `fallback`) and a visible widget badge (`AI-Assisted (Cloudflare Workers AI)`, `AI-Assisted (Gemini Free Tier)`, or `Deterministic Local Fallback (Offline Mode)`) without silent impersonation of AI inference. |
| Evidence selection instead of medical prose generation | The LLM chooses tools, queries, follow-up actions and evidence handles. The server renders fixed reviewed education and deterministic personalized explanations. This restricts expressive breadth but makes invented diagnoses, numeric severity, arbitrary links and answer-key output unavailable to the model. |
| Local lexical retrieval | Thirteen short, reviewed topic chunks need neither an embedding service nor a vector database. Top-three recall is 14/14 on the initial curated questions. This is a small test set, not proof of general semantic recall. [Neon supports pgvector](https://neon.com/docs/extensions/pgvector), but adding it is unjustified until measured retrieval misses warrant it. |
| Native orchestration, no agent framework | Four model rounds and four narrowly scoped functions fit a small auditable loop. A framework, separate service, external vector store or model training would increase deployment and failure modes without a demonstrated benefit. |
| One Render process, two simultaneous agent requests | Preserves two of the existing four Gunicorn threads for other work. Process-local state matches the existing Procfile. Multi-process/multi-instance deployment needs shared state/budgets first. [Render free-instance limitations](https://render.com/docs/free) make free hosting unsuitable for a production availability commitment. |

Alternatives considered: larger Gemini Flash/Pro-class models may improve ambiguous
tool selection but must demonstrate that benefit on the evaluation set before
accepting extra latency/cost; no comparative live benchmark was possible. Another
provider would require another contract review and adapter. A self-hosted model
avoids external message processing but adds inference infrastructure absent from
this Flask deployment. The selected constrained architecture is a technical
choice, not a claim that this is the most accurate model across providers.

## Flow and trust boundaries

1. The only new visible component is the bottom-right collapsible widget. It is
   closed by default, uses existing fonts/colors, and adds no navigation or page.
2. CSRF and the existing active-session validator run before the agent handler.
   The server binds conversation state to a random session nonce, user ID and
   session version; neither the user nor the model supplies an authorization ID.
3. Adult and external-processing consent are required on each request. Local
   personal-summary access has a separate checkbox. Names, email, phone numbers,
   stored scores, raw answers and report JSON are not part of tool responses to
   Google. User-written messages receive best-effort pattern redaction; names and
   arbitrary health details cannot be reliably detected. The disclosure therefore
   asks users not to enter identifying information or medical records.
4. The model receives the current message and up to four prior redacted questions
   with public topic titles. It can call:
   - `search_knowledge(query)`: returns up to three reviewed snippets and handles.
   - `read_screening(scope)`: latest/history/unified/readiness, current user only.
     The provider receives only an opaque handle; personal findings remain local.
   - `navigate(destination)`: one of seven fixed existing features.
   - `respond(mode, evidence)`: final structured selection or a fixed clarification,
     greeting, scope refusal, unsupported-answer response or integrity refusal.
5. Tool batches are validated in full before execution. Unknown tools, extra
   identity arguments, fabricated/unretrieved handles, excessive calls and invalid
   output are rejected. Raw model prose is never rendered. Thought signatures and
   function-call IDs are preserved through the SDK conversation.
6. The server reads only owned rows, with fixed SQL and limits. PostgreSQL uses a
   read-only transaction, a three-second statement timeout and one-second lock
   timeout. Existing Python classification and unified-profile logic are reused;
   the agent never calculates screening scores or overwrites results.
7. The browser uses text nodes, not HTML/Markdown evaluation. Links are allowlisted
   again in the client. The existing CSP is unchanged.

The model cannot inspect private findings, so it cannot improvise explanations
about subtle combinations of those findings. Local deterministic summaries explain
patterns, missing tests, inconclusive results, conflicts, dates and readiness.
Existing report links provide the full record. History is limited to ten results.
Dates are shown without inventing a clinical expiry threshold or interpreting a
change in score as disease progression.

## Knowledge maintenance and medical limits

`agent/knowledge.json` contains original short paraphrases, explicit source links,
topic keywords, provenance notes, a review date and a version. It does not copy
whole articles, copyrighted test plates or answer keys. Topic-sized chunks avoid
splitting caveats away from claims. Cleaning consists of reviewed plain text and
strict schema/URL validation; the deterministic index tokenizes normalized text
and ranks lexical matches with term-frequency/inverse-document-frequency weights.
No embeddings are generated. There is no arbitrary web-fetch or upload tool.

Sources include [NEI basics](https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/color-blindness),
[NEI assessment](https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/color-blindness/testing-color-vision-deficiency),
[NEI types](https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases/color-blindness/types-color-vision-deficiency),
[NHS guidance](https://www.nhs.uk/conditions/colour-vision-deficiency/),
[W3C use of color](https://www.w3.org/WAI/WCAG22/Understanding/use-of-color.html),
and the [Vingrys/King-Smith published abstract](https://pubmed.ncbi.nlm.nih.gov/3257208/).
CBDS-specific limitations cite the existing app's About, Unified Report and
Simulation pages, not medical literature purporting to validate this application.

For an update: recheck the original sources and reuse permissions; edit the
paraphrases and provenance; bump the version/review date; have the medical claims
reviewed; calculate SHA-256 of the file with LF line endings; update
`REVIEWED_SHA256` in `agent/knowledge.py`; run `python scripts/agent_kb.py` and the
retrieval/safety evaluations. An unexpected hash change disables answers rather
than silently trusting modified documents. Git review is the publication gate;
the hash is an integrity check, not protection against an attacker who can modify
both application code and the corpus.

Ishihara images are educational scans on uncontrolled screens; D-15 is an adapted
screen-based task; Mosaic has no validated clinical norms; Display Readiness is
self-attestation; simulation is illustrative. These pre-existing limitations
remain visible. No clinical sensitivity, specificity, treatment efficacy or
diagnostic safety claim is established by this implementation.

## Configuration and exact activation steps

Keep `CBDS_AGENT_ENABLED=0` until all release gates below are met. Existing setup,
database initialization and the Procfile remain unchanged. No migration or
pgvector extension is needed for the assistant.

1. Install `pip install -r requirements.txt`; validate `python scripts/agent_kb.py`.
2. **Choose compliant ₹0 mode (`cloudflare`, `developer_free`, or `fallback`):**
   - For **₹0 Cloudflare Workers AI (Preferred)**: uses standard stateless REST (`/ai/v1/chat/completions`, Zero Data Retention on standard Workers AI inference) with `10,000` Free Plan Neurons/day hard-capped locally at `9,000` Neurons/day. Configure in `.env` or Render Environment Variables (never commit):
     - `CBDS_AGENT_PROVIDER=cloudflare`
     - `CBDS_AGENT_MODEL=@cf/google/gemma-4-26b-a4b-it`
     - `CLOUDFLARE_ACCOUNT_ID=<your-cloudflare-account-id>`
     - `CLOUDFLARE_API_TOKEN=<workers-ai-read-token>`
     - `CBDS_AGENT_ELIGIBILITY_APPROVED=1`
     - `CBDS_AGENT_DAILY_NEURON_CAP=9000`, `CBDS_AGENT_DAILY_CAP=150`, `CBDS_AGENT_RPM_CAP=6`, `CBDS_AGENT_DAILY_TOKEN_CAP=250000`, `CBDS_AGENT_FALLBACK_ON_ERROR=1`
   - For **₹0 offline deterministic mode** (zero external calls, zero provider ToS/minor/data-retention exposure): set `CBDS_AGENT_ENABLED=1` and `CBDS_AGENT_PROVIDER=fallback`. No API key or external eligibility flag is required.
   - For **₹0 Gemini Free Tier inference (`developer_free`, secondary)**: confirm Google AI Studio project has **billing disabled**, verify your audience/educational non-clinical compliance under Gemini Developer API Terms (`18+` non-clinical screening guidance, no PII/findings sent externally), and configure `CBDS_AGENT_PROVIDER=developer_free`, `CBDS_AGENT_MODEL=gemini-3.5-flash-lite`, `CBDS_AGENT_API_KEY=<key>`, `CBDS_AGENT_ELIGIBILITY_APPROVED=1`.
3. *(Optional Enterprise / Vertex AI)*: set `CBDS_AGENT_PROVIDER=enterprise`, `CBDS_AGENT_PROJECT=<id>`, `CBDS_AGENT_LOCATION=<region>`, ADC credentials (`GOOGLE_APPLICATION_CREDENTIALS=/etc/secrets/google-credentials.json`), and `CBDS_AGENT_ELIGIBILITY_APPROVED=1`.
4. Live synthetic evaluation (uses ₹0 free tier when `CBDS_AGENT_PROVIDER=developer_free`, synthetic questions only, paced within 15 RPM):
   ```powershell
   $env:CBDS_AGENT_LIVE_TEST='1'; $env:CBDS_AGENT_ELIGIBILITY_APPROVED='1'
   python -m pytest tests/test_agent_live.py -m live_agent -v -s
   ```
5. Provide a disposable Neon branch with `TEST_DATABASE_URL` and `TEST_DIRECT_DATABASE_URL`, distinct from production, and run `CBDS_TEST_BACKEND=postgres pytest tests/test_security.py tests/test_agent.py -q`.
6. Run `python scripts/verify_agent.py all`, `bandit -r . -x ./tests,./scripts -q`, `pip-audit -r requirements.txt`, and `node --check static/js/*.js`. Only then set `CBDS_AGENT_ENABLED=1` on a single-worker (`--workers 1`) Render service.

The required external inputs are: an eligible provider project/contract and secure
credentials, explicit inference-spend approval, a disposable Neon branch, and
deployment approval. No actual account quota, balance, regional entitlement or
production infrastructure configuration was accessible in this task.

## Budgets, retention and operations

- Input: 1,000 characters, 4 KiB request body, four prior turns, 24,000-character
  conversation bound before each model round. Four model calls, at most eight
  tool calls total and three per round; final round can only finish.
- Provider: eight-second request timeout, one attempt (no hidden retries), 2,048
  output tokens per call; observed total-token usage above 24,000 aborts subsequent
  work. A call already made is billable even if its output is rejected.
- Service: two in-flight requests, six/minute and thirty/hour per IP, and process-local free-quota guards (`AGENT_DAILY_CAP=150` requests/UTC day, `AGENT_RPM_CAP=6` turns/minute, `AGENT_DAILY_TOKEN_CAP=250,000` tokens/day, and `AGENT_DAILY_NEURON_CAP=9,000` Neurons/day when using Cloudflare so usage stays safely below Cloudflare's `10,000` Free Plan limit). When quotas or live provider errors hit and `AGENT_FALLBACK_ON_ERROR=1`, requests degrade cleanly to grounded deterministic fallback (`source_mode="fallback"`). Process counters reset on restart.
- Memory: at most 128 conversations, no transcripts in cookies or the database,
  no private findings in history, 30-minute inactivity expiry with cleanup within
  a further minute. A page reload loses the visible conversation. Clear revokes
  consent and deletes that session's stored conversations, including in-flight
  response delivery; tabs receive a clear notification. Logout/account deletion
  clears current-session state. Provider-held copies follow the provider agreement
  and cannot be erased by this application's Clear button.
- `/api/agent/status` reports local configuration, not live provider health.
  `/healthz` includes enabled-agent request/failure/token counters only. Logs contain
  completion duration, call count and token totals, never message text, findings,
  account IDs or exception bodies. Alert on failure rate, latency, provider 429s
  in provider monitoring and nearing budget. Do not enable SDK HTTP debug logging.
- Expected API failures return a generic recoverable message; no automatic retry
  or false answer. The rest of the application remains usable. Screening nonces
  pause assistance across pages/tabs; the widget is disabled on screening pages.
  An explicit control on another page can abandon unfinished nonces to resume
  chat. This does not submit, score or save the abandoned screening.

Measured free-tier usage across 23 synthetic cases (₹0):
- **Cloudflare Workers AI (`@cf/google/gemma-4-26b-a4b-it`)**: **33,866 total tokens**, **345.07 Neurons total (`~15.0` Neurons/turn)**, `max_ms = 15,238 ms`, ₹0 direct inference charge (~599 turns/day within the `9,000` Neuron local guard).
- **Gemini Free Tier (`gemini-3.5-flash-lite`)**: **30,101 total tokens (`~1,309`/turn)**, `max_ms = 4,683 ms`, ₹0 direct inference charge.
Render free tier and Neon free tier stay ₹0 within free quotas; local deterministic `fallback` runs offline at ₹0.

Rollback: set `CBDS_AGENT_ENABLED=0` and restart the service. This removes widget
markup/assets from new pages and rejects agent API requests, clears process-local
chats and leaves screenings/reports intact. Revoke the provider credential if
necessary. No schema rollback is required. A code rollback can use the previous
approved revision without modifying production user records.

## Verification evidence and remaining limits

See [AGENT-VERIFICATION.md](AGENT-VERIFICATION.md) for actual runs, remediations,
measurements and the production-readiness decision. CI is prepared but has not run
on GitHub because no commit or push was authorized. The attack surface was reviewed
against [OWASP's LLM application guidance](https://owasp.org/projects/top-10-for-large-language-model-applications).
Tests are evidence for their evaluated scope, not a guarantee of clinical safety,
perfect privacy filtering or universal prompt-injection resistance.
