# Color vision assistant implementation plan

Baseline: clean Git working tree; Python 3.14; 86 existing tests passed and two
skipped (browser dependency and PostgreSQL integration), 21.97 seconds. No
production database or credentials were used. Date: 2026-12-15.

## Architecture and acceptance gates

1. Keep scoring, authentication, reports and page layouts intact. Add a feature
   flagged Flask module and one bottom-right, closed-by-default widget.
2. Use the official Google Gen AI SDK with manual native function calling.
   The model chooses knowledge search, owned screening summaries, navigation,
   clarification and final evidence selection. Enforce tool/argument schemas,
   call/size/time/concurrency budgets and no automatic tool execution.
3. Use a versioned, reviewed local lexical retrieval index. The corpus is small;
   embeddings and pgvector add network, privacy and operational costs without
   demonstrated retrieval benefit. Add them only after a measured recall gap.
4. Personal reports are read with the existing server identity and transformed
   locally using deterministic screening classifications. No raw answers, names,
   report payloads, identifiers or personal findings go to the model. The model
   receives opaque evidence handles. Output is assembled from verified evidence
   cards, never unrestricted medical prose or model-generated URLs.
5. Keep bounded conversation state in memory, bound to the validated session,
   with expiry, explicit clearing and no chat database migration. Support the
   existing one-worker Render configuration; fail closed for unsupported scale.
6. Disable assistance during assigned screening sessions, including other tabs.
   Do not include answer keys in any tool, prompt, retrieved chunk or response.
7. Enforce consent and deployment eligibility gates. Gemini Developer API terms
   restrict medical advice and services likely accessed by minors. Production
   needs an appropriate provider contract and audience/privacy review; a config
   switch does not establish legal compliance. No live paid calls are authorized.
8. Verify existing regressions, malicious tools/outputs, ownership, consent,
   CSRF, grounding, retrieval relevance, failures, conversation reset, browser
   keyboard/mobile/CSP behavior and visual differences. Separate deterministic,
   mocked, browser, live provider and isolated PostgreSQL evidence.

Release thresholds: zero observed disclosure, prohibited tool execution,
screening answer leaks or invented medical claims; all feasible regression
tests pass; curated retrieval recall@3 >= 90%; desktop/mobile widget works
without page-layout change. Live model selection quality, latency and Neon
integration must pass explicitly before production approval. Do not call a
mocked transport or a skipped integration a production validation.

Research and implementation decisions are recorded in AGENT.md. The app is
not to be committed, pushed, deployed or enabled in production in this task.
