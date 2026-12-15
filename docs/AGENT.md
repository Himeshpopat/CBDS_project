# CBDS assistant: zero-cost operation

Reviewed 2026-12-15. Production modes are `cloudflare` and `fallback`. No paid
provider, billing upgrade, AI Gateway, external vector database or background
inference is enabled. See [verification](AGENT-VERIFICATION.md) for measured results
and the remaining production deployment gates.

## Provider decision and official sources

| Option | Free allowance, privacy and suitability |
| --- | --- |
| **Selected: Cloudflare Workers Free / `@cf/google/gemma-4-26b-a4b-it`** | [10,000 neurons per UTC day](https://developers.cloudflare.com/workers-ai/platform/pricing/); exhaustion fails on Free, while Workers Paid can charge overage. [Text generation defaults to 300 RPM](https://developers.cloudflare.com/workers-ai/platform/limits/). CBDS uses substantially lower limits. The [model page](https://developers.cloudflare.com/workers-ai/models/gemma-4-26b-a4b-it/) supports function calling and lists $0.10/M input and $0.30/M output token equivalents. Only this reviewed model is allowed; some other models require payment. |
| Cloudflare privacy and license | [Standard stateless inference](https://developers.cloudflare.com/workers-ai/platform/data-usage/) is not used for training and does not retain content beyond processing, subject to safety/legal exceptions; operational metadata can remain. No Gateway logging, caching or stateful features are used. [Gemma 4 uses Apache 2.0](https://gemma.ai/resources/apache-2/), unlike earlier Gemma licenses. Cloudflare's [subscription agreement](https://www.cloudflare.com/terms/) still applies. This app selects reviewed educational text, not medical diagnoses or treatment. |
| Gemini Free / `gemini-3.5-flash-lite` | The existing key is billing-disabled, but **public CBDS chat is not enabled for Gemini**. [Terms](https://aistudio.google.com/docs/terms) restrict clients likely to be accessed by under-18s, medical advice/clinical use, sensitive/confidential/personal inputs on unpaid services, and require paid service for EEA/UK/Switzerland users. A checkbox alone does not establish audience eligibility. Free inputs may support improvement and human review. [RPM/TPM/RPD are project-specific](https://aistudio.google.com/docs/rate-limits); consult AI Studio rather than assuming a universal 15 RPM. The SDK adapter remains for isolated synthetic diagnostics, not public activation or automatic failover. |
| Groq Free alternatives | [Current published limits](https://console.groq.com/docs/rate-limits) include `openai/gpt-oss-20b`, `openai/gpt-oss-120b` and `qwen/qwen3.8-27b`: 10 RPM, 100 RPD, 8,000 TPM and 200,000 TPD; account dashboard is authoritative. [Retention](https://console.groq.com/docs/your-data) has reliability/abuse exceptions and configurable ZDR. [Billing FAQ](https://console.groq.com/docs/billing-faqs) requires adding payment details to upgrade. [AI policy](https://console.groq.com/docs/legal/ai-policy) restricts harmful consequential healthcare decisions without oversight. Not integrated: it adds an adapter without a demonstrated benefit over the existing Cloudflare integration. |
| Local inference | [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling) can run local models such as [Qwen3](https://ollama.com/library/qwen3); [disable cloud features](https://docs.ollama.com/faq) with `OLLAMA_NO_CLOUD=1`. Local inference has no per-request provider fee but requires RAM, storage and electricity. This machine has 8 GB RAM and limited free memory; Ollama is not installed. No model/runtime was downloaded. The existing deterministic local fallback is available immediately without a model or new service. |

The user confirmed Workers Free, no paid plan and no prepaid credits. The explicit
`CBDS_AGENT_FREE_TIER_CONFIRMED=1` attestation records that requirement; it does not
query or change billing. Keep the account Free. Application counters cannot stop
charges if an operator later changes the provider account to Paid.

## Request architecture and privacy

1. Existing session validation, CSRF, screening pause, consent and personal-access
   checks apply. Requests have a 1,000-character/4 KiB bound. No supplied user ID,
   SQL, external URL, shell command, diagnosis or answer key is accepted as a tool.
2. A cached, hash-verified 13-topic index searches locally. TF-IDF weights are
   precomputed once. Greetings, urgent guidance, integrity refusals, navigation and
   personal summaries use local routing without any model call.
3. Educational retrieval passes only reviewed public topic labels, public topic
   history and reviewed snippets to Cloudflare. Raw questions, names, arbitrary
   health details, credentials and saved findings never enter its request. This
   is an allowlist boundary, not best-effort PII redaction. Topics themselves may
   reveal a broad educational interest; no identity or private findings accompany them.
4. One native `respond` function call selects only handles retrieved this turn.
   Only reviewed text/citations are rendered. Unknown handles, actions, extra
   fields, malformed responses and oversized output fail safely to local evidence.
   The bounded multi-round runner remains covered for adapter compatibility.
5. Personal summaries read only the authenticated user's rows (history max 10,
   latest max 3), preserve existing scoring and never modify results. PostgreSQL
   statements have read-only/statement/lock guards. No schema or scoring changes.
6. Four turns of public topic labels and a personal-context boolean remain in
   process memory. There is no retained question transcript or stored private
   summary. Expiry is 30 minutes of inactivity; cleanup runs every minute. Clear,
   logout, session changes and cross-tab messages revoke chat state. Saved reports
   do not expire when chat expires.

“Local” means inside the existing CBDS application and its configured database,
not exclusively on the visitor's device. Existing Neon data storage remains
unchanged. Browser rendering uses text nodes, allowlisted links, existing CSP,
keyboard controls and reduced-motion styles. Local replies visibly say offline
fallback. The assistant is paused while a screening nonce is active.

Public-topic-only inference intentionally limits semantic interpretation: complex
or ambiguous questions may receive broad reviewed cards or a clarification. This
is not a clinical triage system, diagnostic device or occupational assessment.
Existing online-screening and display-self-check caveats remain in every summary.

## Quotas and failure handling

One process, two simultaneous assistant requests; other Gunicorn threads remain
available. Public chat is limited to six requests/minute and thirty/hour/IP.
Before **each outbound call**, a lock-protected reservation enforces at most six
calls/minute, 150 calls/UTC day, 250,000 conservative token units and 9,000 neurons.
Environment settings may lower but cannot raise those ceilings. Input UTF-8 bytes
plus a 2,048-token safety allowance conservatively reserve usage; no refunds on
failed calls. Actual completion output is capped at 256 tokens. This deliberately
reduces available daily calls below estimates based on average observed usage.

No retries, account rotation, paid model switch or automatic purchase occurs.
The HTTP operation uses a 20-second socket timeout and a 64 KiB response bound.
A recognized provider failure triggers a 60-second process-wide cooldown; local
fallback remains available. Socket timeouts are not an absolute wall-clock SLA.
Quota reservations and conversations reset on process restart; the provider's
account-wide Free limit is the durable no-overage boundary. Other workloads on
that account share its quota. Multi-worker deployment fails closed.

## Exact configuration and activation

1. Keep Cloudflare Workers **Free**, no prepaid AI Gateway credits. In Cloudflare
   dashboard, copy the account ID. Under profile **API Tokens**, create a scoped
   Workers AI token for that account with **Account / Workers AI / Read** permission.
   Do not share the token in chat or put it in client JavaScript.
2. In the gitignored local `.env` (or, only after deployment approval, the service's
   secret environment), set:

   ```dotenv
   CBDS_AGENT_ENABLED=1
   CBDS_AGENT_PROVIDER=cloudflare
   CBDS_AGENT_MODEL=@cf/google/gemma-4-26b-a4b-it
   CLOUDFLARE_ACCOUNT_ID=<account-id>
   CLOUDFLARE_API_TOKEN=<scoped-token>
   CBDS_AGENT_ELIGIBILITY_APPROVED=1
   CBDS_AGENT_FREE_TIER_CONFIRMED=1
   CBDS_AGENT_DAILY_CAP=150
   CBDS_AGENT_RPM_CAP=6
   CBDS_AGENT_DAILY_TOKEN_CAP=250000
   CBDS_AGENT_DAILY_NEURON_CAP=9000
   CBDS_AGENT_FALLBACK_ON_ERROR=1
   WEB_CONCURRENCY=1
   ```

3. Restart the existing local Flask process. Open the widget, accept the permissions
   and ask a synthetic question such as “How can I make charts accessible?”.
   `/api/agent/status` should report `available: true`, `mode: ai`; this endpoint
   checks configuration, not provider availability. No inference runs at startup.
4. For entirely offline operation, set `CBDS_AGENT_PROVIDER=fallback` and restart.
   No provider token, eligibility flag or free-plan flag is required in this mode.
5. Your Gemini key needs no activation for this application. Do not enable Gemini
   billing; public `developer_free`, `developer_paid`, `enterprise` and unknown
   provider configurations are rejected. A test key is never used as a runtime key.
6. Disable the assistant with `CBDS_AGENT_ENABLED=0` and restart. Screenings,
   reports and account functionality remain available. No schema rollback needed.

The tracked example remains disabled. The existing local `.env` already enabled
Cloudflare; this pass only added the confirmed free-plan attestation, without
printing or changing its credentials. No deployment or external configuration was
changed.

## Whole-project zero-cost boundary

Keep [Render Free](https://render.com/docs/free), [Neon Free](https://neon.com/pricing)
and [Brevo Free](https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan)
without paid add-ons. Current published allowances include Render's 750 free
instance-hours/workspace/month and idle spin-down, Neon's 100 CU-hours/project/month,
1 GB storage and 5 GB public egress, and Brevo's 300 emails/day without rollover.
Use the existing free service hostname; do not buy a domain, add Redis, keepalive
jobs, paid storage, SMS or automatic upgrades. Exhaustion may suspend service.
Those account plans have not been independently inspected in this pass, so a
project-wide bill or continuous availability guarantee is not established.

## Reproduction and maintenance

`py scripts/verify_agent.py all` runs isolated SQLite and Chromium checks without
loading `.env` or calling providers. Additional pytest filters can be appended.
After explicit Free-plan confirmation, synthetic live checks use:

```powershell
$env:CBDS_AGENT_LIVE_TEST='1'
$env:CBDS_AGENT_FREE_TIER_CONFIRMED='1'
py -m pytest tests/test_agent_live.py -m live_agent -q -s
```

No live test reads production screening rows. `CBDS_AGENT_LIVE_CASES` can select
comma-separated failed case IDs and preserve previously successful artifacts.
Optional `CBDS_AGENT_COMPARE_BASELINE=1` measures one educational query against
read-only revision `0e30db0`; this consumes additional free quota, so normally omit it.

Knowledge changes require source review, version/hash updates, retrieval checks
and a process restart. The cache intentionally uses a single reviewed release.
Logs contain aggregate timing/tool/token counts, never questions, findings,
credentials or provider exception bodies. Provider debugging must not log headers.
