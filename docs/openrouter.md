# OpenRouter Integration

**Status:** Draft — implements [ADR-001](decisions.md).

---

## 1. Non-negotiables

- Model ids come from configuration. No model string appears in source code.
- Exactly one place makes HTTP calls: `providers/openrouter.py`.
- Every call is retried, rate-limited, costed, and logged.
- The fake provider is the default in tests; a missing API key must never break the
  test suite.

## 2. Configuration shape

```toml
# config example (values supplied via .env / config file, not hardcoded)
[models]
translation = "<model-id>"    # bulk chapter prose
reasoning   = "<model-id>"    # summaries, context analysis
extraction  = "<model-id>"    # glossary extraction, QC review
# A single id may be reused for all three roles.

[provider]
base_url    = "https://openrouter.ai/api/v1"
timeout_s   = 120
max_retries = 5

[budget]
max_usd_per_run = 0.0          # 0 = unlimited
max_tokens_per_chunk = 0       # 0 = derive from model context window
```

Environment: `OPENROUTER_API_KEY`, plus optional `OPENROUTER_HTTP_REFERER` and
`OPENROUTER_APP_TITLE` for attribution headers.

## 3. Request contract

OpenAI-compatible chat completions. Requests specify model, messages, temperature,
max tokens, and a deterministic `seed` where supported. Responses are parsed for
content, finish reason, and usage. A response is rejected as failed when:

- `finish_reason` indicates truncation,
- content is empty,
- content contains no target-language characters at all,
- the request exceeded the retry budget.

## 4. Retry and rate limiting

| Condition | Action |
|---|---|
| 429 | Backoff from 2s, exponential with jitter, honour `Retry-After` |
| 5xx, timeout | Same backoff, max 5 attempts |
| 4xx auth/validation | Fail fast — retrying cannot help |
| Repeated truncation | Split chunk smaller and retry once |

Concurrency is bounded by config (default: 3 in-flight calls) and gated by a
token-per-minute budget so a long run does not trip provider limits.

## 5. Cost accounting

Every call writes to `api_calls`: role, model, prompt and completion tokens, computed
cost, latency, status. `scripts/cost_report.py` summarises per run, per role, per
chapter. The per-run budget cap is checked before each chapter starts, so a run stops
at a clean boundary rather than mid-chapter.

## 6. Model-role strategy

| Role | Called | Why it can be cheap | Why it might need to be strong |
|---|---|---|---|
| translation | once per chunk | most of the spend, quality dominates | prose quality is the product |
| reasoning | 1–2× per chapter | low volume | summaries drive downstream context accuracy |
| extraction | per chapter, per QC pass | tolerant of noise | miscategorised glossary terms and knowledge evidence persist |

Start with one model for all three; split when cost or quality data justifies it.

**Scope (ADR-006, Revision 3).** Model bindings are global by default and may be
overridden per book:

```
effective_model(novel, role) = per-book binding ?? global binding
```

- Global bindings live in configuration; per-book overrides live in `model_bindings`.
- A global `translation` change invalidates every book whose *effective* model
  changed — books with a per-book override are untouched.
- A per-book change invalidates only that book.
- `reasoning` and `extraction` model changes invalidate no translations; they change
  provenance recorded on knowledge evidence and glossary terms.
- The effective model id is part of the cache key, so two books on different models
  never share cache entries.

Knowledge work is split across two roles rather than added as a fourth (ADR-008):
`extraction` mines candidate facts and evidence spans from each chapter, `reasoning`
reconciles them into relationships and resolves contradictions. Budget them
separately from translation — one mining call per chapter plus a batched
reconciliation call per few chapters — so a knowledge-heavy book does not silently
consume the translation budget.

## 7. What must be verified before implementation

- Which models are available on OpenRouter at the time of build, and their context
  windows and per-token prices. Record in this document then, not in code.
- JSON-mode or structured-output support for glossary extraction.
- Determinism/seed support — affects regression test strategy.
- Real-world rate limits for the account tier in use.
