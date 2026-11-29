# Project Structure Proposal

**Status:** Accepted — the directory tree described below has been created.
Only directories and `.gitkeep` placeholders exist: no application code, no
dependencies installed, no commits made.

Decisions that shaped this layout are recorded in [decisions.md](decisions.md)
(Revision 2 added the `knowledge/` package and the dependency-tracking storage layer);
stage and data flow detail is in [architecture.md](architecture.md), with the schema
in [data-model.md](data-model.md).

Target: English → Indonesian and Japanese → Indonesian novel translation, EPUB in
and out, OpenRouter as the model gateway, automatic glossary and context management,
quality control, SQLite persistence, automated tests.

---

## 1. Requirements → design consequences

| Requirement | Consequence for the layout |
|---|---|
| EN → ID and JA → ID | Two language adapters behind one interface. Japanese needs its own sentence splitting (`。！？…` and nested `」`), honorific handling, and different prompt scaffolding than English. |
| EPUB import / export | Reading and writing are separate packages, and neither leaks into the translation core. Both operate on a neutral Novel → Chapter → Paragraph model, so a future PDF or HTML source changes only `ingest/`. |
| OpenRouter integration | One provider adapter today, but behind a `Translator` protocol so model choice is configuration, not code. Retry, rate-limit, and cost accounting are separate concerns, not inline `try` blocks. |
| Automatic glossary management | Glossary needs both a *store* (SQLite) and a *matcher* (language-aware term matching). Extraction is an LLM job and lives apart from matching, which must be deterministic. |
| Automatic context management | Rolling summaries must persist across process restarts and be attributable to specific chapter ranges — so `context/` is its own package with its own table. |
| Quality control | QC is a set of independent, individually testable rules plus a policy layer that decides whether a finding blocks a chapter or merely warns. |
| SQLite | All persistence behind `storage/repositories/`. No raw SQL strings anywhere else in the codebase. |
| Automated testing | Fake provider, fixtures per source language, golden outputs. The pipeline must run end to end with zero network access. |
| Long books, resumable | Every stage writes state to SQLite as it goes. A run is a first-class row, not a Python process that has to stay alive. |

---

## 2. Proposed tree

```
AwalMula/
├── README.md
├── .gitignore
├── .env.example                     # documented env vars, no secrets
├── pyproject.toml                   # metadata, deps, pytest/ruff/mypy config
│
├── docs/
│   ├── project-structure.md         # this file
│   ├── architecture.md              # stage-by-stage data flow
│   ├── data-model.md                # SQLite schema, table by table
│   ├── glossary-spec.md             # term/variant format, matching order
│   ├── qc-rules.md                  # each rule, threshold, severity
│   └── openrouter.md                # model ids, pricing, budget caps
│
├── src/
│   └── novel_translator/
│       ├── __init__.py
│       ├── __main__.py              # python -m novel_translator
│       ├── cli.py                   # import / translate / qc / export / status
│       ├── config.py                # settings load + validation
│       ├── errors.py                # exception hierarchy
│       │
│       ├── domain/                  # pure data types, zero I/O
│       │   ├── entities.py          # Novel, Chapter, Paragraph, Segment
│       │   ├── value_objects.py     # LanguagePair, TermRef, Money, TokenBudget
│       │   └── enums.py             # SourceLang, JobState, Severity
│       │
│       ├── ingest/
│       │   ├── base.py              # Loader protocol
│       │   ├── epub_reader.py       # EPUB → Novel (spine order, TOC titles)
│       │   ├── text_reader.py       # .txt with heading heuristics
│       │   ├── sanitizer.py         # strip junk, normalize whitespace/quotes
│       │   └── metadata.py          # title, author, language, identifiers
│       │
│       ├── segmentation/
│       │   ├── chapters.py          # chapter boundary detection
│       │   ├── paragraphs.py        # paragraph recovery, ruby/rt handling
│       │   └── scenes.py            # scene-break separators
│       │
│       ├── languages/
│       │   ├── base.py              # LanguageAdapter protocol
│       │   ├── en_id.py             # English adapter
│       │   ├── ja_id.py             # Japanese adapter
│       │   ├── honorifics.py        # san/-kun/-sama → Bung/Kak/Pak mapping
│       │   └── rules.py             # sentence terminators, quotation marks
│       │
│       ├── chunking/
│       │   ├── splitter.py          # token-budgeted, boundary-respecting
│       │   ├── budget.py            # token counting per model
│       │   └── overlap.py           # carry-in context for continuity
│       │
│       ├── providers/
│       │   ├── base.py              # Translator protocol: complete() -> Result
│       │   ├── openrouter.py        # OpenRouter chat completions adapter
│       │   ├── retry.py             # exponential backoff, jitter, retry budget
│       │   ├── rate_limit.py        # concurrency + RPM/TPM gating
│       │   ├── cost.py              # per-call token & price accounting
│       │   └── fake.py              # deterministic stub: tests never hit network
│       │
│       ├── prompts/
│       │   ├── loader.py            # versioned template loading
│       │   └── templates/
│       │       ├── translate_ja_id.md
│       │       ├── translate_en_id.md
│       │       ├── glossary_extract.md
│       │       ├── chapter_summary.md
│       │       └── qc_review.md
│       │
│       ├── glossary/
│       │   ├── extract.py           # LLM candidate extraction from source
│       │   ├── store.py             # CRUD + version counter
│       │   ├── matcher.py           # longest-first, language-aware matching
│       │   ├── visibility.py        # visibility_status classification + reveal rules
│       │   ├── variants.py          # readings, kana/kanji, aliases
│       │   └── apply.py             # prompt injection + post-translation check
│       │
│       ├── knowledge/               # story knowledge base (ADR-008)
│       │   ├── mine.py              # evidence mining from source chapters
│       │   ├── verify.py            # passage-exists check; drops unverifiable claims
│       │   ├── reconcile.py          # merge new evidence, detect contradictions
│       │   ├── origins.py           # provenance origins, relay resolution
│       │   ├── provenance.py        # independence rule engine + rule version
│       │   ├── visibility.py        # reading-position (spoiler) filter
│       │   └── history.py           # revisions, conflicts, promotion rules
│       │
│       ├── context/
│       │   ├── summarizer.py        # chapter/arc summary generation
│       │   ├── rolling.py           # what to carry into the next chunk
│       │   └── resolver.py          # pronoun/antecedent hints for prompts
│       │
│       ├── qc/
│       │   ├── pipeline.py          # runs all enabled rules on a chapter
│       │   ├── rules/
│       │   │   ├── leftover_source.py   # CJK chars left in Indonesian output
│       │   │   ├── length_ratio.py      # expansion/contraction outliers
│       │   │   ├── placeholder.py       # missing placeholder tokens
│       │   │   ├── glossary.py          # forbidden renderings present
│       │   │   ├── repetition.py        # duplicated sentences/paragraphs
│       │   │   └── formatting.py        # paragraph count, quote balance
│       │   ├── scorer.py            # aggregate findings → segment score
│       │   └── reviewer.py          # optional LLM second-pass review
│       │
│       ├── pipeline/
│       │   ├── runner.py            # orchestration + resume
│       │   ├── stages.py            # one class per stage, idempotent
│       │   ├── state.py             # job state transitions
│       │   └── review_queue.py      # chapters awaiting human approval
│       │
│       ├── storage/
│       │   ├── database.py          # connection, WAL, transactions
│       │   ├── schema.sql           # DDL, committed and versioned
│       │   ├── migrations/          # numbered forward migrations
│       │   └── repositories/
│       │       ├── novels.py
│       │       ├── chapters.py
│       │       ├── segments.py
│       │       ├── glossary.py
│       │       ├── context.py
│       │       ├── knowledge.py
│       │       ├── dependencies.py   # translation dependency edges
│       │       ├── qc.py
│       │       └── runs.py
│       │
│       ├── export/
│       │   ├── epub_writer.py       # EPUB 3 build: nav, metadata, CSS
│       │   ├── markdown.py
│       │   └── plaintext.py
│       │
│       ├── resources/               # non-Python assets, packaged
│       │   ├── epub/                # stylesheet, chapter template, cover
│       │   └── stopwords/           # language-specific extraction stoplists
│       │
│       └── utils/
│           ├── text.py              # normalization helpers
│           ├── hashing.py           # cache keys
│           └── logging.py
│
├── tests/
│   ├── conftest.py                  # temp DB, fake provider, sample novels
│   ├── unit/                        # segmentation, matcher, rules, chunking
│   ├── integration/                 # fake provider → full pipeline → EPUB
│   ├── fixtures/
│   │   ├── ja/                      # Japanese sample chapters
│   │   ├── en/                      # English sample chapters
│   │   └── epub/                    # small valid and malformed EPUBs
│   ├── golden/                      # expected outputs for regression tests
│   └── data/                        # throwaway paths, gitignored
│
├── scripts/
│   ├── init_db.py                   # create/migrate the database
│   ├── import_glossary.py           # YAML → SQLite
│   ├── export_glossary.py           # SQLite → YAML for review/diff
│   └── cost_report.py               # token and spend summary per run
│
├── glossaries/                      # committed seed glossaries (YAML)
│   └── example.yaml
│
├── data/                            # gitignored working area
│   ├── library/                     # imported source books
│   ├── work/                        # per-chapter intermediate state
│   ├── cache/                       # translation memory cache
│   └── db/                          # library.db
│
└── output/                          # gitignored exports (EPUB/MD/TXT)
```

---

## 3. Purpose of each top-level directory

| Directory | Purpose |
|---|---|
| `docs/` | Technical documentation as decision records: architecture, schema, glossary spec, QC thresholds, OpenRouter model and pricing notes. Read before code. |
| `src/novel_translator/` | All application code, in a `src/` layout so tests import the installed package rather than the working tree. |
| `tests/` | Unit, integration, fixtures, and golden outputs. Runs fully offline via the fake provider. |
| `scripts/` | Developer and maintenance utilities that are not part of the library API: DB init, glossary import/export, cost reporting. |
| `glossaries/` | Human-editable YAML seeds. The glossary is authored content like source text, so it belongs in version control; the authoritative copy lives in SQLite at runtime. |
| `data/` | Everything copyrighted or disposable: imported books, intermediate state, cache, database. Gitignored in full. |
| `output/` | Generated deliverables. Never committed; reproducible from data + glossary + model id. |

### Purpose of each package under `src/novel_translator/`

| Package | Purpose |
|---|---|
| `domain/` | Framework-free entities and value objects. Defines what a Novel, Chapter, Segment, and LanguagePair are. No I/O, no imports from other packages; everything else may depend on it. |
| `ingest/` | Turns files into Novel objects: EPUB spine parsing, TOC titles, metadata, text cleanup. The only place that knows EPUB exists on the read side. |
| `segmentation/` | Decides what a chapter, paragraph, and scene break are. Separate from ingest because malformed XML and missing chapter headings are different failure modes. |
| `languages/` | Per-direction behavior: sentence terminators, quotation conventions, honorific mapping, register guidance. This is what makes JA → ID more than EN → ID with a different prompt. |
| `chunking/` | Splits text to fit the model token budget without breaking sentences, paragraphs, or scenes. The largest single driver of output quality, so it gets its own fixtures. |
| `providers/` | The OpenRouter adapter plus everything around the network call: retries, rate limits, token and cost accounting, and a deterministic fake for tests. Nothing else in the codebase calls an HTTP client directly. |
| `prompts/` | Versioned prompt templates as files, not string literals. Prompt version participates in cache keys, so editing a template invalidates only affected translations. |
| `glossary/` | Candidate extraction, storage, language-aware matching, and enforcement. Terminology consistency is the core value of the product, so it is not a helper buried in the pipeline. |
| `knowledge/` | The story knowledge base: mines evidence, verifies that every claim quotes the source, reconciles contradictions without overwriting, and filters by chapter boundary so later reveals never leak into an earlier translation. |
| `context/` | Rolling summaries and antecedent hints, persisted per chapter range so a resumed run reconstructs the same context. |
| `qc/` | Independent rule modules, an aggregator, an optional LLM reviewer, and scoring. Rules are pure functions over source, translation, and glossary, so they are trivially testable. |
| `pipeline/` | Stage orchestration and resume logic. Each stage is idempotent and records its state, so a crash mid-book loses at most one chunk of work. |
| `storage/` | SQLite engine setup, schema, forward migrations, and one repository per aggregate. The only package allowed to contain SQL. |
| `export/` | EPUB 3 and Markdown/TXT writers. Operates on translated segments plus metadata; never calls a provider. |
| `resources/` | Packaged non-code assets: EPUB stylesheet, chapter template, stopword lists. |
| `utils/` | Small pure helpers: text normalization, hashing for cache keys, logging setup. Deliberately thin; a growing utils package is a sign of a missing module. |

---

## 4. SQLite data model (proposal)

Single file `data/db/library.db`, WAL mode, foreign keys on.

| Table | Holds | Why it exists |
|---|---|---|
| `novels` | Title, author, source lang, target lang, source path, status | One row per book; everything else hangs off it. |
| `chapters` | Index, title, source hash, translation status, QC verdict | The unit of work and the unit of review. |
| `segments` | Ordered paragraphs within a chapter, token counts | The atom that gets translated; needed for reassembly and per-segment QC. |
| `translations` | One row per segment version: text, model id, prompt version, glossary version, created_at | Enables A/B comparison and rollback without losing prior output. |
| `translation_memory` | Content-addressed cache: key hash → translation | Avoids re-paying for unchanged text after a prompt or model change elsewhere. |
| `glossary_terms` | Canonical source term, target rendering, category, notes, locked flag | The enforced terminology list; locked means the model may not override it. |
| `glossary_variants` | Alternate spellings and readings per term (kana, kanji, romaji, aliases) | Japanese names have several written forms; matching must catch all of them. |
| `glossary_occurrences` | Where each term appears, per chapter | Powers consistency reports and targeted re-translation. |
| `context_summaries` | Chapter-range summaries with kind (chapter or arc) | Carried into prompts and must survive restarts. |
| `qc_findings` | Rule id, severity, segment ref, evidence snippet | Machine-readable QC output, not log lines. |
| `qc_scores` | Per-chapter aggregate score and pass/fail | The gate for marking a chapter final. |
| `runs` | Run id, model, prompt version, glossary version, timings, cost | Reproducibility and spend tracking. |
| `run_events` | Append-only log of stage transitions and errors | Debugging a 400-chapter run after the fact. |
| `api_calls` | Provider, model, tokens in and out, latency, cost | Cost attribution and rate-limit forensics. |
| `schema_migrations` | Applied migration ids | Safe forward migration. |

Three deliberate choices: a **glossary version counter** (any glossary edit bumps it
and invalidates exactly the cache entries that depend on it), **translations kept as
versions rather than overwritten**, and **JSON columns only for genuinely free-form
metadata**, never for anything that gets queried.

---

## 5. OpenRouter integration

- `providers/openrouter.py` speaks the OpenAI-compatible chat-completions shape that
  OpenRouter exposes, so adding a direct provider later is a small adapter, not a rewrite.
- Model ids live in config and `.env`, never hard-coded in modules.
- Every call is wrapped by `retry.py` (exponential backoff with jitter on 429 and 5xx)
  and `rate_limit.py` (bounded concurrency), and recorded to `api_calls` by `cost.py`.
- A per-run budget cap in config aborts the run cleanly instead of surprising you at
  chapter 300.
- `providers/fake.py` implements the same protocol and returns deterministic,
  language-aware stub text, so the whole pipeline and test suite run offline.

---

## 6. Quality control design

Rules are pure: source segment, translation, glossary, language pair → findings.
Severity is `info`, `warn`, or `block`. A chapter policy decides what `block` means;
the default is "not eligible for final export", never "work is lost".

Planned rules: leftover source characters (CJK left in Indonesian output),
length-ratio outliers, unresolved placeholders, glossary violations,
sentence/paragraph duplication, quote and paragraph-count drift. `reviewer.py`
optionally re-asks the model to critique flagged segments only, which keeps cost
bounded.

---

## 7. Automated testing strategy

| Layer | Approach |
|---|---|
| Unit | Pure functions: segmentation, chunker, matcher, each QC rule. No DB, no network. |
| Repository | Real SQLite in a temp directory, migrations applied, CRUD round-trips. |
| Integration | Fake provider; sample chapter → chunks → translation → QC → EPUB, asserted against golden files. |
| Regression | Golden outputs pinned per source language; a diff means an intentional change, reviewed before updating. |
| Manual QA | Two or three real chapters per language, once per model, read by a human. Prompt changes cannot be validated by tests alone. |

---

## 8. Resolved decisions

The seven open questions raised in the first draft are now decided. Full reasoning in
[decisions.md](decisions.md).

| Question | Decision |
|---|---|
| Model tier on OpenRouter | OpenRouter only, model selection fully configurable. Three model roles — `translation`, `reasoning`, `extraction` — may each point at a different id, and one model may serve all three initially. No model ids in source code. ([ADR-001](decisions.md)) |
| Prompt enforcement vs. post-replacement for names | Prompt enforcement for approved terms, plus QC verification. Deterministic replacement is reserved for unambiguous `locked` terms. |
| Review granularity | Per chapter. Chapters enter the review queue ordered by QC score. |
| Register policy | Natural, idiomatic Indonesian that preserves character voice, dialogue style, narrative tone, and contextual meaning. Honorifics resolved contextually. A configurable style policy is stored per book and versioned. ([ADR-002](decisions.md), [style-policy.md](style-policy.md)) |
| EPUB fidelity | Rebuild clean EPUB 3 output with our own stylesheet; do not attempt to replicate original book styling. |
| Python floor | Target Python 3.12. The existing 3.14.9 installation stays untouched. No interpreter or dependency installed now. Dependency compatibility must be verified before implementation starts. ([ADR-003](decisions.md), [development.md](development.md)) |
| Distribution | Local-only tool for now; PyPI packaging deferred and not designed for yet. |

Additional decisions taken at the same time: glossary evolves automatically but
entries require approval before they constrain rendering, and a separate lock before they become hard constraints ([ADR-004](decisions.md));
SQLite is the single source of truth with YAML as an import/export surface
([ADR-005](decisions.md)); the pipeline is resumable and idempotent
([ADR-006](decisions.md)); tests run offline against a fake provider
([ADR-007](decisions.md)).

---

## 9. Suggested build order

1. `domain/` and `storage/` (schema, migrations, repositories) — everything else
   needs somewhere to write.
2. `ingest/epub_reader.py` and `segmentation/` — get a real chapter list out of a
   real book.
3. `chunking/` with fixtures asserting no mid-sentence or mid-paragraph splits.
4. `providers/base.py`, `providers/fake.py`, and `pipeline/` — end to end on stub
   translations, resumable and tested offline.
5. `glossary/` — the first feature that improves quality rather than enabling it.
6. `providers/openrouter.py` and `prompts/` — real translations for one short book.
7. `context/` — rolling summaries across chapters.
8. `qc/` rules, then `reviewer.py`.
9. `export/epub_writer.py` and `cli.py`.
