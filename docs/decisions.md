# Architecture Decision Records

Decisions taken before implementation. Each record states the decision, the reason,
and what it constrains in the code. New decisions are appended, never rewritten;
supersede by adding a new record. Amendments to an existing record are appended
inside that record and dated by revision.

**Revision 2** — refinements from architecture review. ADR-004, ADR-005 and ADR-006
revised; ADR-008 added; ADR-001, ADR-002 and ADR-007 amended; ADR-003 unchanged.

**Revision 3** — final architecture review. No prior decision is rewritten; each
change below is an appended amendment to ADR-004, ADR-005, ADR-006 or ADR-008.
Two contradictory phrases in earlier text were corrected, and are called out where
they occur.

**Revision 5.1** — technical patch. Evidence offsets are renamed, pinned to a
chapter-relative coordinate system and given segment containment (§8.20); narrator
`pov_voice_key` is made mandatory and keyed structurally (§8.21); sample-read rows are
identified by `(novel_id, volume)` with chapter ids (§8.22). No architectural decision
changes.

**Revision 5** — final amendment. Provenance naming disambiguated and narrator
origins pinned to narrative voice (§8.15); offsets defined as Unicode code points over
a versioned normalized reference text, with a null-aware comparator and text-change
invalidation (§8.16); glossary visibility no longer assumes "no boundary = visible"
(§8.17); the remaining open questions are closed with audited defaults (§8.18).

**Revision 4** — consistency review of Revision 3. Amendments only: evidence
provenance is rebuilt around information origin rather than source-and-scene
(ADR-008 §8.10), positions are unified to `(chapter_order, segment_order, char_offset)`
across mentions, reveals and reading positions (§8.11), glossary renderings gain their
own reveal boundary (§8.12), and the open questions from Revision 3 are closed with
recorded defaults (§8.13). ADR-004 gains a note about revealing renderings.

| Revision | Change |
|---|---|
| 1 | ADR-001 … ADR-007 accepted |
| 2 | Glossary status/locked separation and review history (ADR-004); strict SQLite runtime truth with validated YAML import (ADR-005); selective, dependency-scoped cache invalidation (ADR-006); evidence-based story knowledge with spoiler boundary (ADR-008); cross-references updated in ADR-001, ADR-002, ADR-007 |
| 3 | Split mention vs. reveal positions and add a segment-level reading boundary (ADR-008); evidence provenance and source independence (ADR-008); `approved` vs. `locked` redefined as rendering authority vs. exact-enforcement (ADR-004); `--force` scope narrowed to the version guard only (ADR-005); model configuration scope and its invalidation semantics (ADR-006); documented limits of spoiler QC (ADR-008) |
| 4 | Provenance-origin independence instead of source+scene hashing (ADR-008 §8.10); unified `(chapter_order, segment_order, char_offset)` positions for mention, reveal and reading position (§8.11); reveal boundary for glossary renderings (§8.12); Revision 3 open questions closed with recorded defaults (§8.13) |
| 5 | Disambiguated origin identity (`origin_source_item_id`), narrator origin per POV/voice, explicit-attribution resolution rule (§8.15); code-point offsets over versioned normalized text, null-aware comparison, text/segmentation invalidation (§8.16); glossary `visibility_status` with suspect-spoiler hiding (§8.17); remaining questions closed with audited defaults (§8.18) |
| 5.1 | Chapter-relative evidence offsets with segment containment (§8.20); mandatory structural `pov_voice_key` for narrator origins (§8.21); stable `(novel_id, volume)` sample-read identity with chapter-id junction (§8.22) |

---

## ADR-001 — OpenRouter as the only model gateway, with configurable model selection

**Status:** Accepted · **Amended by** ADR-008 (role responsibilities)

**Decision.** All model calls go through OpenRouter. Model choice is configuration,
never a literal in source code. The architecture distinguishes three model *roles*:

| Role | Used for | Typical tier |
|---|---|---|
| `translation` | Chapter prose translation, the bulk of token spend | quality-per-dollar |
| `reasoning` | Context analysis, chapter/arc summarisation, glossary disambiguation, knowledge synthesis | strongest available |
| `extraction` | Glossary candidate extraction, knowledge candidate mining, QC review, cheap classification | cheapest capable |

Initially a single model may fill all three roles. Any role may be pointed at a
different model id without touching code.

**Reason.** Translation quality dominates cost, while context and extraction run at
low volume and benefit disproportionately from a stronger or cheaper model
respectively. Separating roles lets the budget be spent where it changes output, and
prevents a model migration from becoming a code change.

**Consequences.**
- `config.py` exposes `models.translation`, `models.reasoning`, `models.extraction`,
  each a model id string; no defaults are hardcoded in modules.
- Prompt templates are selected by language pair and task, not by model id.
- Every `api_calls` row records its role and model, so cost can be attributed per
  role.
- Swapping models is a config edit plus a cache-invalidating version bump.

**Amendment (Revision 2).** ADR-008 assigns work to these same roles without adding
new ones: `extraction` mines evidence spans for knowledge items, `reasoning`
synthesises relationships and resolves contradictions, `translation` consumes
knowledge that is visible at the current chapter boundary. No task may be sent to a
role not listed here without a new ADR.

---

## ADR-002 — Natural Indonesian target style with per-book style policy

**Status:** Accepted · **Amended by** ADR-008 (speech-pattern source)

**Decision.** Output targets natural, idiomatic Indonesian — not literal calque.
Within that constraint, a **style policy** is stored per book and injected into every
translation call. It governs:

- **Narration register** — first-person pronoun set (*aku* vs *saya*), address forms
  (*kamu* vs *Anda* vs *kau*), contraction and formality level.
- **Dialogue voice** — per-character speech habits preserved across chapters, so a
  crude character stays crude and a formal one stays formal.
- **Narrative tone** — comedic, solemn, clinical, lyrical; carried into the prompt as
  an explicit instruction rather than inferred per chapter.
- **Honorific handling** — Japanese honorifics (*-san*, *-kun*, *-sama*, *-chan*,
  *-senpai*) are resolved contextually, not transliterated by default. The policy
  decides per book whether they are dropped into natural Indonesian address, mapped
  to an Indonesian equivalent, or retained as-is for genre convention.
- **Terminology consistency** — enforced through the evolving glossary (ADR-004), not
  through repeated prompt instructions alone.

**Reason.** "Natural Indonesian" alone is not actionable: Indonesian has a wide
register range and the wrong choice makes an entire book feel off, regardless of
sentence-level accuracy. Making the policy explicit per book keeps the choice
reviewable, consistent, and diffable instead of emergent from prompt wording.

**Consequences.**
- A `style_policies` table per novel, versioned like the glossary; changing it bumps
  a style version that participates in cache keys.
- Character voice notes live alongside glossary terms (same authoring surface).
- QC checks must not "correct" deliberate stylistic choices; style rules are
  informational, not blocking.

**Amendment (Revision 2).** Per-character speech patterns are no longer authoring
notes duplicated in two places. They are knowledge items (`kind = speech_pattern`,
ADR-008) with evidence spans, and the style policy references them by id. The policy
therefore carries a *knowledge snapshot version*, and a speech-pattern change
invalidates only the chapters in which that character speaks — not the whole book.

---

## ADR-003 — Python 3.12 as the target floor

**Status:** Accepted · unchanged in Revision 2

**Decision.** The project targets **Python 3.12**. The existing Python 3.14.9
installation on this machine is left untouched. No additional interpreter and no
dependencies are installed at this stage.

**Reason.** 3.12 is the widest-supported version for the libraries this project
needs — EPUB handling, HTML/XML parsing, tokenizers, and HTTP clients — while 3.14
is new enough that some of those may not yet publish wheels or may have untested
binary dependencies.

**Consequences.**
- `pyproject.toml` will declare `requires-python = ">=3.12,<3.14"` (exact upper bound
  to be confirmed once dependencies are verified).
- Creating the 3.12 environment is an explicit, later step; this repository does not
  do it.
- **Dependency compatibility must be verified before implementation begins** — see
  [development.md](development.md) for the verification gate and the list of
  candidate dependencies to check.
- Code must not use 3.13+ only syntax or stdlib features.

---

## ADR-004 — Two-state glossary with an orthogonal `locked` flag and full review history

**Status:** Accepted · **Revised in Revision 2**

**Decision.** A glossary term has exactly two states and one independent flag:

```
status  ∈ { proposed, approved }     -- lifecycle
locked  ∈ { true, false }            -- enforcement strength, not a state
```

`locked` is meaningful only for `approved` terms and is constrained in the schema:
`CHECK (locked = 0 OR status = 'approved')`. A locked term is a hard constraint: the
translation model may not override it, and any deviation found in output is a
blocking QC finding.

**Enforcement matrix**

| status | locked | How it reaches the model | QC on deviation |
|---|---|---|---|
| `proposed` | false | Introduced as a *suggestion* only, clearly marked unconfirmed | `info` — recorded, never blocking |
| `approved` | false | Supplied as required terminology | `warn` — visible in review |
| `approved` | true | Mandatory list with an explicit *do not alter* instruction | `block` — chapter not exportable |

Locking is a separate act from approval: an approved term may be soft (the model can
inflect it for grammar) or locked (never varied), and the difference is visible in
every prompt assembly and QC report.

**History and manual correction.** No term field is ever updated in place without a
record. Every mutation appends to `glossary_term_history`:

| Field | Meaning |
|---|---|
| `term_id` | term affected |
| `at` | ISO-8601 UTC timestamp |
| `actor` | `human:<name>` or `model:<role>` — who made the change |
| `event` | `proposed`, `edited`, `approved`, `unapproved`, `locked`, `unlocked`, `merged`, `translation_corrected` |
| `changes` | JSON `{field: {from, to}}` — the exact diff |
| `reason` | free text, required for `unapproved`, `unlocked`, and any edit on a locked term |
| `evidence_ref` | chapter id or knowledge evidence id that justifies the change |
| `glossary_version_after` | the version number the change produced |

Rules that follow from this:

1. **Manual corrections are first-class.** When a reviewer edits `target_term` or
   adds a variant, that is an `edited` event with the old value preserved in
   `changes`, a version bump, and a targeted re-translation (ADR-006) — not a silent
   UPDATE.
2. **Approval history is queryable.** For any term: who proposed it, who approved it,
   when, on what evidence, and every subsequent change with its reason.
3. **Un-approval returns a term to `proposed`** rather than deleting it; the previous
   approval stays in history, and locked must be cleared first (recorded as
   `unlocked` before `unapproved`).
4. **Rejection is an event, not a state.** A rejected candidate stays `proposed` with
   a `rejected` review event recording the actor, reason and evidence hash. Extraction
   suppresses re-proposal while the evidence hash is unchanged, and re-proposes only
   when genuinely new evidence appears. This keeps the lifecycle to two states without
   losing the decision.
5. **Terms are never hard-deleted.** Duplicates are resolved by merging: the losing
   row keeps `merged_into` pointing at the survivor, with a `merged` history event.
   A locked term may not be merged without first unlocking it.
6. **Corrections made during translation review are attributed.** If a reviewer fixes
   a rendering inside a translated chapter and promotes it to the glossary, the event
   is `translation_corrected` and references the translation id, so terminology drift
   that originated in prose is traceable back to the segment.

**Reason.** The first draft conflated "how much do we trust this term" with "how
strongly is it enforced": `locked` was a third status alongside `proposed` and
`approved`, which made "approved but not locked" inexpressible and forced an awkward
vocabulary onto the UI. Lifecycle (proposed → approved) and enforcement (soft →
locked) are independent axes and each changes for different reasons. Separately, a
glossary is edited dozens of times during a book; without append-only history, a bad
correction is indistinguishable from the original decision and cannot be reversed
with confidence.

**Consequences.**
- Schema: `status` and `locked` columns with the check constraint above;
  `glossary_term_history` append-only; `merged_into` for deduplication.
- Every mutation bumps `glossary_version` and records the event, so any translation
  can be traced to the exact glossary state that produced it.
- Import from YAML produces `proposed`/`approved` states and history events; it never
  silently mutates an approved or locked term (ADR-005).
- Only `locked` terms are hard constraints; `proposed` terms can never block a
  chapter. *(Corrected in Revision 3 — this line previously read "only `approved`
  terms are hard constraints", which contradicted the enforcement matrix above.)*

**Amendment (Revision 3) — `approved` and `locked` are different kinds of authority.**

The two flags answer different questions, and the phrase "hard constraint" belongs to
exactly one of them:

| | `approved` | `locked` |
|---|---|---|
| Question answered | *Which rendering is authoritative for this term?* | *May the model vary this rendering at all?* |
| Meaning | The preferred, reviewer-endorsed rendering. Canonical. | Exact-rendering enforcement. Character-for-character. |
| Model latitude | May inflect, add clitics, adapt case, naturalise an honorific, adjust word order to fit Indonesian grammar — provided the rendering remains recognisably the same term. | None. The string must appear as given, in every position, in every chapter. |
| QC on deviation | `warn` — inconsistency is visible and reviewable, not fatal. | `block` — chapter is not exportable. |
| Typical use | Ordinary vocabulary, names the translator may need to decline or pluralise. | Proper nouns, coined techniques, titles, anything whose exact form is a plot or branding requirement. |

Precise wording, replacing looser earlier phrasing:

- **`approved`** = *the authoritative rendering*. It is a constraint on vocabulary
  choice, not on surface form.
- **`locked`** = *exact-rendering enforcement*, and the **only** status that
  constitutes a hard constraint.
- Nothing else is a hard constraint. A `proposed` term is a suggestion; an `approved`
  but unlocked term is required vocabulary with grammatical latitude.

"Hard constraint" is therefore reserved, everywhere in this document set, for locked
terms. Where earlier text used it of approved terms, that text is corrected above and
in [glossary-spec.md](glossary-spec.md).

Two practical consequences follow. First, a reviewer who wants a name never to change
must lock it; approving it only fixes the choice of words. Second, QC must not treat
an unlocked term's inflection as an error — `Tanaka Taro` becoming `Tanaka Taro-san`
in a vocative, or an Indonesian suffix on a place name, is a `warn` condition worth
reviewing, not a block.

**Note (Revision 4) — a rendering can itself be a spoiler.** A glossary term may carry
its own reveal boundary when the Indonesian rendering discloses an identity that the
source withholds (a true name, a title, a family name that gives away a relation). The
term then behaves like any other piece of knowledge under the chapter/segment
boundary: hidden until its reveal position, and checked by `spoiler_leak` afterwards.
See ADR-008 §8.12. This does not alter the approved/locked distinction above — it is
a visibility property, orthogonal to both.

**Note (Revision 5).** Visibility gained explicit states (§8.17): a term is not assumed
visible merely because it has no reveal boundary. `approved`, `locked` and
`visibility_status` are three independent axes — vocabulary authority, rendering
enforcement, and narrative safety — and a term may be approved and locked yet hidden
until its reveal, or visible and unlocked.



---

## ADR-005 — SQLite is the runtime source of truth; YAML is a validated, non-authoritative exchange format

**Status:** Accepted · **Revised in Revision 2**

**Decision.**

1. **SQLite is the runtime source of truth.** All state the system acts on — novels,
   chapters, segments, translations, glossary terms and their history, style
   policies, context summaries, knowledge items, QC results, run history — lives in
   one database at `data/db/library.db`, accessed only through `storage/`. If the
   database and a file disagree, the database wins.
2. **YAML is an import/export and review format only.** Files in `glossaries/` (and
   exported knowledge bundles) exist so terminology can be read, reviewed, and
   diffed in Git. They are never read at runtime by translation or QC, and editing
   one has no effect until it is imported.
3. **Imports are validated before SQLite is touched.** The pipeline is strictly
   staged and aborts on the first failure:

   ```
   read file → parse → schema validate → semantic validate → conflict analysis
            → build plan → user-visible dry run → transaction → commit
   ```

   | Stage | Rejects |
   |---|---|
   | Parse | Malformed YAML, unknown top-level keys, wrong types |
   | Schema validate | Missing required fields, invalid category, `locked` on a non-approved term, duplicate `(novel, source_term, category)` inside the file |
   | Semantic validate | Two approved terms sharing a target rendering without being declared aliases; empty `target_term` on a locked term; variant attached to a term that does not exist |
   | Conflict analysis | Incoming value differs from an existing approved or locked term |
   | Plan | Produces an explicit `insert` / `update` / `no-op` / `conflict` list, printable and reviewable |

   Nothing is written until the whole plan validates. The write itself is a single
   transaction: partial application is impossible.

4. **Conflicts are never resolved silently.** A difference against an approved term
   is reported as a conflict with old and new values, and requires either an explicit
   override flag or an interactive decision. A difference against a *locked* term
   fails the import unless the file explicitly unlocks it first.
5. **History is preserved by construction.** Import is append-only in effect: new
   rows insert, changed rows update *and* append a `glossary_term_history` event
   carrying old and new values, unchanged rows are no-ops. A full `glossary_imports`
   row (file hash, mode, plan, outcome, actor, timestamp) makes every import
   auditable and re-runnable.
6. **Accidental overwrite is designed out.** Export is deterministic and
   round-trippable, so a stale file can be detected by comparing its recorded source
   version with the current `glossary_version` — an import from a stale file is
   refused with the version numbers in the error. Deletions are never implied by a
   file's absence of a term; retiring a term is an explicit, recorded action.
7. **Backups before any destructive operation.** Schema migrations and bulk imports
   write a timestamped copy of the database next to it before proceeding.

**Reason.** Two writable copies of the same truth is the classic source of a lost
afternoon: someone edits YAML, someone else edits the database, and neither knows
which is current. Making SQLite unambiguously authoritative removes the ambiguity;
making the import path staged, validated and transactional removes the remaining path
to corrupt state. YAML stays because reviewing 400 terminology decisions in a diff is
far better than reviewing them in a SQLite browser.

**Consequences.**
- `storage/` remains the only package containing SQL; import/export logic lives in
  `glossary/` and `scripts/`.
- An import must be idempotent: running the same file twice yields the same database
  state and a second import with zero updates.
- Every export records the `glossary_version` it came from; every import refuses
  files whose recorded version is older than the current one unless `--force` is
  explicit and justified in the audit row.
- No runtime code path reads YAML for behaviour. Tests may construct fixtures from
  YAML through the same validated import path.

**Amendment (Revision 3) — `--force` has exactly one power.**

`--force` bypasses **the stale-version guard and nothing else**. It exists for one
situation: a reviewer has looked at a file exported from an older `glossary_version`,
understood which changes landed since, and decided the file is still the intended
authority for the terms it contains.

| Stage | `--force` effect |
|---|---|
| Stale version guard | **Bypassed** — only with an explicit flag, a written justification, and the reviewer's identity recorded in `glossary_imports.reason` |
| Parse | Never bypassed |
| Schema validation | Never bypassed |
| Semantic validation | Never bypassed |
| Conflict analysis | Never bypassed — conflicts are still surfaced and still require a decision |
| Locked-term protection | Never bypassed — a locked term cannot be altered by an import under any flag |
| Transactional atomicity | Never bypassed — one transaction, all or nothing |
| History and audit writes | Never bypassed — a forced import is *more* heavily recorded, not less |

There is deliberately no `--skip-validation`, `--force-all`, or `--yolo` flag. The
validation pipeline has no bypass code path to reach: the version check is a guard
*before* validation, not part of it. A file that fails syntax, semantics, or a locked
term is rejected even when forced, and the rejection is recorded with
`outcome = 'rejected'`.

Forced imports are marked in `glossary_imports` (`forced = 1`, `reason` required) and
are listed by any consistency report, so a reviewer can see later that a guard was
overridden and by whom.

---

## ADR-006 — Selective, dependency-scoped cache invalidation

**Status:** Accepted · **Revised in Revision 2**

**Decision.** Re-translation is driven by an explicit dependency graph, never by a
global version bump. A translation is invalidated only when an input it actually
consumed has changed.

**Dependency recording.** Each translated segment (not chapter, not book) records the
inputs it used:

```
translation_dependencies(translation_id, kind, ref_id, dep_hash)
    kind ∈ { glossary_term, knowledge_item, context_summary, style_policy, prompt, model }
```

`dep_hash` is a hash of that input's *relevant* content only — for a glossary term,
`(term_id, target_term, locked, status)`; for a context summary, its text hash; for a
prompt, its template hash and version. A segment's effective dependency fingerprint
is the ordered hash of all its edges.

**What each change invalidates**

| Change | Invalidates | Does not invalidate |
|---|---|---|
| New `proposed` term | Nothing (proposals are not enforced) | Everything else |
| Term approved | Segments whose `dep_hash` for that term changes (i.e. those that matched it) | Chapters where the term never occurs |
| Term edited / re-locked | Same, via the dependency edge | Unrelated chapters |
| Term merged | Segments depending on either row | Untouched segments |
| Style policy edit (register, tone) | All segments in the affected book | Other books |
| Speech pattern for one character | Segments where that character speaks (knowledge edge) | Chapters where they are absent |
| Chapter summary regenerated for ch. N | Translations that *consumed* that summary — i.e. ch. N+1 onward | ch. 1..N |
| Prompt template edit | Segments produced with that template version | Segments from other templates |
| Model id change for `translation` | Every translated segment of that book | Chapters not yet translated |

**Matching is precise, not lexical-guess.** A glossary change first resolves to the
affected segments through `glossary_occurrences` (already maintained at ingest) and
then confirms against each segment's dependency edges. A term that appears only in
chapter 37 re-queues chapter 37, not 1–36.

**Propagation.** Invalidation is a graph walk, not a sweep: change → affected
dependency edges → affected translations → their chapters marked `stale` only if they
contain at least one stale segment. A chapter with no affected segments is untouched
and never re-sent to the model.

**Unchanged inputs stay cached.** Because the cache key is the dependency
fingerprint, an unaffected segment hits `translation_memory` and costs nothing. A
glossary correction in chapter 3 does not burn tokens on chapters 4–400.

**Auditing.** Each invalidation writes an `invalidation_events` row (cause kind, cause
ref, dependency hash, affected segment count, requeued chapters), so "why did this
chapter get re-translated" is answerable after the fact.

**Reason.** The first draft's version-counter scheme was correct but blunt: bumping
`glossary_version` invalidated the entire book, so a one-character typo fix in the
glossary re-billed a 400-chapter novel. It also could not express the subtler case
where a *summary* changes: only later chapters should be affected, because earlier
chapters were translated before that summary existed. Precision here is a direct cost
control, and an incorrect invalidation rule is invisible until the bill arrives.

**Consequences.**
- `translations` and `translation_memory` grow more rows (dependency edges per
  segment) in exchange for far less re-translation.
- Dependency recording must happen at translation time or the graph is incomplete;
  a segment with no recorded edges is treated as fully dependent and is re-translated
  conservatively.
- Deleting or rewriting a dependency edge is never done in place — edges are
  immutable rows, replaced by new translation versions.
- A `--force-retranslate` flag remains available for the cases the graph cannot see
  (a human simply wants different prose).

**Amendment (Revision 3) — model configuration scope is global *and* per book.**

Model selection is resolved through two layers, with per-book overriding global:

```
effective_model(novel, role) =
    per-book binding, if one exists for that role
    else global binding for that role
```

| Scope | Stored in | Applies to |
|---|---|---|
| Global | Configuration file (not the database) — `models.translation`, `models.reasoning`, `models.extraction` | Every book with no override for that role |
| Per book | Database, `model_bindings(novel_id, role, model_id)` | Only that book, only that role |

Per-book overrides exist because translation quality varies sharply by genre and by
source language: a book with dense classical Japanese may warrant a stronger model
than the rest of the library, and one experimental book should not force a global
upgrade.

**Invalidation follows the effective binding, not the scope of the edit:**

| Change | Invalidates |
|---|---|
| Global `translation` model changes | Every book whose *effective* translation model actually changed — i.e. all books without a per-book override. Books overriding that role keep their cache. |
| Global `reasoning` or `extraction` model changes | No translations directly. Knowledge and glossary get new provenance (`api_calls.model_id`, `knowledge_evidence.extracted_by`), but translated text is unchanged. |
| Per-book `translation` override added or changed | Only the segments of that book. |
| Per-book override removed (falls back to global) | That book, if the effective model differs after fallback. |

Because the cache key already contains the **effective** model id, a per-book
override can never be served a cache entry produced by a different model, and two
books with different models never share entries. A global change is deliberately
broad — it means "re-translate the library" — so it requires confirmation and reports
the affected book count before starting.

---

## ADR-007 — Offline-capable test suite via a fake provider

**Status:** Accepted · **Amended in Revision 2**

**Decision.** The full pipeline runs against `providers/fake.py`, which returns
deterministic, language-aware stub output. No test requires network access or an API
key.

**Reason.** Prompt and pipeline logic must be verifiable in CI and on a plane. Real
model quality is validated separately by human reading of sample chapters.

**Consequences.**
- Every provider implements one protocol, so the fake is a first-class citizen.
- Golden outputs are pinned per language pair.
- Any test that needs the real API is marked and excluded by default.

**Amendment (Revision 2).** The fake provider must also cover the knowledge and
invalidation paths, which are deterministic and therefore testable without a model:

- evidence validation rejects quotes that do not occur in the source text;
- contradiction detection surfaces a conflict without overwriting a confirmed item;
- the spoiler boundary filters knowledge whose `revealed_in_chapter` exceeds the
  chapter being translated, and the `spoiler_leak` QC rule fires when it does not;
- a glossary edit invalidates exactly the expected segment set and no others;
- a style or summary change propagates to the correct chapter range.

These are regression tests for the guarantees, not for prose quality.

---

## ADR-008 — Evidence-based context and story knowledge management

**Status:** Accepted · new in Revision 2

**Decision.** The system builds and maintains a **story knowledge base** from the
source text itself, incrementally, with every record traceable to a verbatim passage.
Knowledge is never asserted without evidence, never invented, and never allowed to
cross the reader's current position in the story.

### 8.1 What is tracked

| Kind | Examples | Notes |
|---|---|---|
| `character` | "Tanaka Taro, 17, student council treasurer" | one item per character, aliases attached |
| `alias` | nickname, title, epithet, alternate reading | links to a character item; also feeds glossary variants |
| `relationship` | sibling, mentor, rival, secret engagement | subject → predicate → object, directional |
| `location` | city, school, dungeon floor | may later become a glossary term if named consistently |
| `organization` | guild, clan, academy | membership links to characters |
| `worldbuilding` | magic system rules, politics, calendar, currency | the facts that make later chapters make sense |
| `terminology` | technique names, ranks, titles | rendering is glossary-owned; meaning is knowledge-owned |
| `speech_pattern` | pronoun set, register, verbal tic, honorific habits | feeds ADR-002 style injection |
| `story_fact` | "the letter was written by her father" | the general case for anything else |

### 8.2 Required fields on every record

| Field | Purpose |
|---|---|
| `status` | `confirmed` · `inferred` · `unknown` |
| `confidence` | 0.0–1.0 for `inferred`; null for `confirmed` (human-backed) and `unknown` |
| `source_book`, `volume`, `chapter_id` | where the evidence sits |
| `passage` | the **verbatim** source span, stored and re-checkable |
| `first_revealed_chapter` | earliest chapter in which the evidence appears — the spoiler boundary |
| `evidence_count` | independent passages supporting the item |
| `has_unresolved_conflict` | derived from `knowledge_conflicts` |

**Status semantics**

- `confirmed` — either approved by a human, or supported by two or more independent
  in-text passages consistent with each other. Treated as fact for prompting.
- `inferred` — derived by the model from a single passage, or implied rather than
  stated ("she flinched when he mentioned the fire" ⇒ inferred shared history).
  Usable in prompts, explicitly labelled as unconfirmed, and never used to assert a
  new identity.
- `unknown` — the text refers to something the system cannot attribute ("the man in
  the grey coat"). Recorded so occurrences can be linked later; never described.

### 8.3 Evidence rules (the anti-invention guarantees)

1. **No evidence, no record.** An extraction candidate without a verbatim passage is
   discarded. `passage` must be a substring of the chapter's source text; it is
   verified programmatically before insert, not trusted from the model.
2. **Identity is never invented.** A character item requires a name or a stable
   textual identifier plus at least one attributed action or description. Pronouns
   alone never create a character. Two items are merged only when evidence shows they
   are the same person — never on model assertion without a passage.
3. **Relationships are never assumed.** A relationship requires a passage that
   expresses it. Co-occurrence in a scene is not a relationship. Kinship terms
   (*aniki*, *imouto*, *sensei*) are strong evidence; shared screen time is not.
4. **Contradictions are surfaced, not silently resolved.** When new evidence conflicts
   with an existing item (eye colour, age, relationship, who did what), a
   `knowledge_conflicts` row is written with both passages, and
   `has_unresolved_conflict` is set. A confirmed item is never overwritten by a single
   contradicting passage; promotion back to confirmed requires human adjudication.
   Conflicts are often deliberate plot (a lie, a disguise, an unreliable narrator), so
   "resolving" them automatically would damage the translation.
5. **Every change is versioned.** Records are append-only revisions: an update inserts
   a new revision and keeps the previous one, with `supersedes_id` chaining them.
   The history answers "what did we believe at chapter 12, and on what evidence".

### 8.4 Evolution without manual setup

- **No pre-translation briefing required.** Knowledge begins empty and accumulates as
  chapters are processed. The user never has to explain the novel first.
- **Incremental by default.** When chapter N is translated, extraction mines evidence
  from chapter N (and from earlier chapters if they were skipped), then `reasoning`
  reconciles new evidence with existing items — adding, refining, or contradicting.
- **Backfill on demand.** Later chapters can be mined ahead of translation if the user
  asks, but that knowledge is gated by `first_revealed_chapter` and cannot leak
  backwards.
- **Confidence grows with corroboration.** Repeated independent evidence promotes
  `inferred` → `confirmed`; a contradiction blocks promotion until resolved.
- **Human corrections are permitted at any time** and are recorded as revisions with
  actor and reason, so autonomy and oversight coexist.

### 8.5 The spoiler boundary

**Rule: when translating chapter N, only knowledge with `first_revealed_chapter <= N`
may be injected.** This is enforced in two independent places:

1. **Injection filter** — the context assembler queries with the boundary applied, so
   the prompt physically cannot contain a later reveal.
2. **QC check** — `spoiler_leak` scans the translated output for names, terms, and
   relationship claims whose earliest evidence is later than N, and raises a
   `block` finding.

Why both: the filter prevents most leaks, but a model can hallucinate a name it saw
in its own training data, and the QC pass is the only thing that catches that.

Corollaries:

- A relationship revealed in chapter 20 is invisible while translating chapter 12
  ("they are siblings" must not surface early), even if both characters appear in
  chapter 3.
- A character's true name revealed at a climax is filtered until that chapter, so the
  translation does not spoil it in dialogue tags.
- Chapter summaries are also bounded: a summary given to chapter N describes chapters
  ≤ N−1 only.
- Extraction may read ahead; **injection may not**. The boundary is a property of
  consumption, which is what keeps backfill safe.

**Reason.** Machine translation of a novel without story memory produces the
"stranger in every chapter" failure: names drift, relationships are re-guessed every
scene, speech registers reset, and callbacks read as non sequiturs. But naive memory
is worse than none if it invents facts, silently overwrites earlier evidence, or lets
a summariser mention a plot twist three hundred pages early. Grounding every record
in a verbatim passage makes invention detectable; append-only revisions make revision
honest; the chapter boundary makes memory safe for the reader.

**Consequences.**
- New tables: `knowledge_items`, `knowledge_evidence`, `knowledge_links`,
  `knowledge_revisions`, `knowledge_conflicts` (see
  [data-model.md](data-model.md)).
- New pipeline stage between ingest and chunking: **knowledge build**, which runs
  extraction then reconciliation for the current chapter.
- The `reasoning` role performs reconciliation; the `extraction` role performs
  candidate mining. Both are required for the system to work, and both can initially
  map to one model id (ADR-001).
- Cost: one extra model call per chapter for mining, one batched call per few
  chapters for reconciliation. Budgeted separately from translation.
- Prompt assembly gains a token budget for knowledge context; it is selected by
  relevance to the current chunk (characters present, terms matched), not dumped
  wholesale.
- QC gains `spoiler_leak` (block) and `knowledge_contradiction` (warn) rules.
- Translation of chapter N never depends on knowledge from N+1, which keeps the
  dependency graph of ADR-006 acyclic and cacheable.


---

### ADR-008 amendments (Revision 3)

Four amendments. They do not replace §8.1–8.5; they refine the boundary rule, the
evidence model, and the honesty of the QC claim. Where an earlier field name or rule
is superseded, the supersession is stated explicitly.

#### 8.6 Mention is not revelation

§8.2 defined `first_revealed_chapter` as "the earliest chapter in which evidence
appears". That is wrong in a way that leaks spoilers, because evidence of a *fact*
and evidence of a *mention* are different events, often chapters apart.

Two positions are now tracked separately:

| Field | Definition |
|---|---|
| `first_mentioned_position` | Where the entity, character, or concept first **appears on the page** — the grey-coated man walks in, an unnamed "teacher" is addressed, a sealed letter is described. |
| `first_revealed_position` | Where the specific identity, relationship, or fact is **disclosed to the reader** — the coat comes off, the teacher is named, the letter's author is stated. |

Both are stored as `(chapter_index, segment_index, char_offset)`, not as a chapter
number alone.

**The invariant this creates:**

```
first_mentioned_position  ≤  first_revealed_position      (always)
```

and, critically:

> **A reveal never backdates.** When chapter 20 establishes that the grey-coated man
> in chapter 3 was the duke, the system links the chapter-3 mention to the character
> item but leaves that item's `first_revealed_position` in chapter 20. The earlier
> chapter remains ignorant.

Worked example:

| Chapter | Text | Knowledge state | Visible to translator of ch. 3? |
|---|---|---|---|
| 3 | "A man in a grey coat entered." | item `unknown`, mention at 3:0 → later linked | — |
| 3 | "He said nothing." | mention only | — |
| 20 | "The duke removed his coat. It was him." | identity revealed at 20:4; identity linked retroactively to the ch. 3 mention | **No** — reveal is at 20 |
| 21 | — | — | Yes |

The retroactive link is a *linkage*, not a *visibility grant*. Implementation
consequence: `knowledge_links` and `knowledge_evidence` may point backwards, but
visibility is always computed from `first_revealed_position`, and any downstream
query that filters on "earliest chapter where this item was seen" is a bug.

A related case the split also fixes: a character can be named in chapter 2 (mention
and identity both early) while a *relationship* between two characters is revealed in
chapter 30. Because relationships are their own items with their own reveal
position, the name is freely usable from chapter 2 while the relationship stays
hidden until chapter 30.

#### 8.7 The reading boundary is a position, not a chapter

A chapter-level boundary is too coarse in the other direction: a revelation in the
last paragraph of chapter 5 must not shape the translation of chapter 5's opening
scene. The boundary is therefore a **reading position**:

```
reading_position = (chapter_index, segment_index)
```

with a per-book mode:

| Mode | Rule | Use |
|---|---|---|
| `chapter` (default) | While translating chapter N, only knowledge whose `first_revealed_position.chapter_index ≤ N − 1` may be injected. Nothing from chapter N itself. | Safe, simple, and the only defensible default: it cannot leak a same-chapter twist. |
| `segment` (opt-in) | While translating segment S of chapter N, knowledge is visible when `first_revealed_position ≤ S`. Knowledge revealed at 5:120 is invisible at 5:3 and visible at 5:121 onward. | Better continuity for long chapters, at the cost of relying on accurate reveal offsets. |

Both modes share the same comparison operator; only the resolution of the boundary
differs. The `chapter` mode is the conservative special case of the segment mode with
the boundary pinned to the chapter's first segment minus one.

**Granularity of reveal offsets.** A reveal is recorded at segment granularity by
default, with a character offset where the extraction pass can locate the exact
sentence. Offsets are advisory: when a reveal cannot be placed precisely within a
chapter, it is recorded at the *end* of the chapter (`segment_index = last`), which
makes it invisible for that entire chapter in both modes. Uncertainty always moves
the boundary later, never earlier.

**Prompt assembly** therefore takes `(chapter, segment)` and returns only knowledge
with `first_revealed_position < boundary(chapter, segment, mode)`. The dependency
edge records the resolved boundary, so re-running with a different mode is visible in
the invalidation log rather than silently changing output.

#### 8.8 Evidence provenance, and what `confirmed` actually means

§8.2 treated evidence count as corroboration. Two statements by the same narrator, in
the same scene, saying the same unreliable thing are not independent confirmation.

Every `knowledge_evidence` row now records:

| Field | Meaning |
|---|---|
| `source_type` | `narrator` · `dialogue` · `document` · `description` · `rumor` |
| `source_item_id` | The speaker or author as a knowledge item, when identifiable (`dialogue` → speaker; `document` → author or issuing body) |
| `source_reliability` | `reliable` · `unreliable` · `unknown` — an assessment recorded by a human, defaulting to `unknown` |
| `independence_key` | Hash of `(source_type, source_item_id, scene_anchor)` — statements sharing this key are the **same source** |
| `counts_as_independent` | Derived: true only when this row's `independence_key` is unique among the item's supporting evidence |

Corroboration is then counted over **distinct `independence_key` values**, never over
row count:

| Situation | Counts as |
|---|---|
| Narration states it once, dialogue confirms it in another scene | 2 independent |
| Same narrator states it twice in adjacent paragraphs | 1 — same source, same scene |
| Two characters repeat a rumour they both heard from one person | 1 — shared origin, and `source_type = rumor` downgrades it |
| A document restates what the narration already said | 2, unless the document is shown to derive from the narration |
| Same dialogue speaker says it in chapters 4 and 40 | 1 — same `source_item_id` |

**Redefinition of `confirmed`.** It previously read "supported by two or more
independent in-text passages consistent with each other", which implied truth.
It now means exactly:

> **`confirmed` = textually corroborated by independent sources, or approved by a
> human.** It asserts what the text says, not what is true in the story.

This matters because unreliable narrators, in-world propaganda, and deliberate lies
are normal in fiction. A `confirmed` item can be factually false inside the story and
still be correct knowledge — it is what the reader has been told. Prompting should
reflect the text's claims, and a translator should not "correct" a character's
mistake. Consequences: a `rumor` from an `unreliable` source can reach `confirmed`
if two independent sources report it; the label describes corroboration, not truth.
Only a human can mark something as objectively established, and even then the field
records the source of that judgement.

Promotion rules are therefore:

1. `inferred` → `confirmed` requires **2 distinct `independence_key`s** in agreement,
   or a human approval.
2. Any open `knowledge_conflicts` row blocks promotion regardless of count.
3. Evidence from a single `source_item_id` never promotes an item on its own, no
   matter how many times it repeats.

#### 8.9 The spoiler QC check is a net, not a proof

`spoiler_leak` (§8.5, [qc-rules.md](qc-rules.md)) catches only what it can recognise.
It is a second defensive layer against model-origin leaks, not a guarantee, and the
documentation must not imply otherwise.

**What it can detect**, given current design:

- an exact name or term whose reveal position is later than the reading position;
- a later-revealed relationship stated with an identifiable entity pair;
- a later-revealed attribute asserted with a recognisable canonical label;
- a source-language string left untranslated that corresponds to a hidden entity.

**What it cannot reliably detect:**

- **Paraphrase.** "the man who would one day rule the province" leaks a reveal with
  no name to match.
- **Pronoun-only leakage.** A sentence whose antecedent is a hidden identity looks
  like ordinary grammar.
- **Description-based identification.** Describing the grey-coated man's scar can
  reveal his identity to a reader without naming him.
- **Model prior knowledge.** A model that knows the source work can spoil a plot beat
  with original wording the knowledge base never recorded, especially for famous
  titles.
- **Implication through grammar.** Honorific choice, pronoun register, or a
  translation that is *too* consistent with a hidden relationship can hint at it.
- **Semantic drift below the threshold.** A leak spread across several sentences,
  each individually innocuous.

**Conservative handling.** Because the check is incomplete, uncertainty resolves
toward hiding and toward review, never toward release:

| Situation | Handling |
|---|---|
| Reveal position uncertain or unplaceable | Treated as end-of-chapter (invisible for the whole chapter) |
| Item status `unknown` but a possible name match in output | Review queue, chapter not auto-exported |
| Suspicion without a locatable entity | `warn` with evidence snippet; never silently passed |
| Model known to have strong prior knowledge of the title | Book-level flag raises review: sample the first chapters manually before bulk translation |
| Any `spoiler_leak` block | Chapter not exportable until a human clears it; the override is recorded |

Stated plainly in the QC documentation: **a clean `spoiler_leak` result means "no
detectable leak", not "no leak".** Human review of translated opening chapters
remains the only reliable defence against semantic spoilers, and the system should
present it as a normal step rather than an exception.

#### 8.10 Evidence origin is not the same as the person who said it

§8.8 defined `independence_key = hash(source_type, source_item_id, scene_anchor)`.
That definition contradicts its own examples and is withdrawn. Two failures:

1. **Same source, different scene counted as independent.** A narrator who asserts
   something in chapter 4 and repeats it in chapter 12 produces two different scene
   anchors, so the rule counted two independent confirmations from one voice.
2. **Different speakers, same origin counted as independent.** Three characters
   relaying a rumour they all heard from the same guard produce three different
   `source_item_id`s, so the rule counted three confirmations for a single origin.
   That is precisely the case the earlier text claimed to handle.

**The corrected model separates two identities per evidence row:**

| Concept | Field | Answers |
|---|---|---|
| Who said it *here* | `source_item_id` | Which character, narrator, or document produced this passage |
| Where the information *originated* | `provenance_origin_id` → `knowledge_origins` | Who or what is the ultimate source of the claim |

A new table holds origins:

```
knowledge_origins(id, novel_id, kind, source_item_id, label,
                  origin_status, reliability, reliability_set_by,
                  reliability_set_at, note)
    kind            ∈ narrator | character | document | authorial | unknown
    origin_status   ∈ resolved | unresolved
    reliability     ∈ reliable | unreliable | unknown        (default unknown)
```

Resolution rules for `provenance_origin_id`:

| Passage | `source_item_id` | `provenance_origin_id` |
|---|---|---|
| Narration states a fact directly | narrator | narrator origin |
| Character A says "I saw it" | A | A (origin = A) |
| Character A says "B told me" | A | B |
| Character A relays an unattributed rumour | A | an origin of kind `unknown` for that rumour |
| Document quotes a named author | document | that author |
| Document restates what narration already said | document | the narrator origin it derives from |
| Passage ambiguous about its origin | the speaker | `origin_status = unresolved` |

**Independence is now defined over origins only:**

```
independent_origins(item) = COUNT(DISTINCT provenance_origin_id)
                            WHERE origin_status = 'resolved'
```

Scene is retained as evidence metadata (`scene_anchor`) for retrieval and review. It
is **not** an independence differentiator: two passages in different scenes from one
origin count once.

| Situation | Independent origins | Rationale |
|---|---|---|
| Narration once, dialogue in another scene, different speakers | 2 | distinct origins |
| Same narrator in chapters 4 and 12 | 1 | one voice |
| Three characters repeating one guard's rumour | 1 | one origin, three relays |
| Two witnesses who each saw the event | 2 | distinct experiences |
| A document quoting the narration | 1 | derived, not independent |
| Evidence whose origin is unresolved | 0 (excluded) | uncertainty blocks corroboration |

`counts_as_independent` remains a stored, materialised boolean, but it is **derived by
the provenance rule engine** (`knowledge/provenance.py`) on evidence insert and on
origin re-resolution. It is never supplied by a model, never editable through the
API, and carries `derived_by_rule_version` so a rule change can trigger recomputation.

**Reliability is a separate axis, and it is human-controlled.**

- Independence answers *"are these the same source?"* Reliability answers *"is this
  source trustworthy?"* Merging them would let a liar corroborate themselves twice, or
  let a reliable source's single statement count double.
- `reliability` defaults to `unknown` for every new origin.
- A model may submit `reliability_proposal` on an evidence row — it is stored as a
  proposal only. Promoting an origin to `reliable` or `unreliable` requires a human
  action, recorded with actor and timestamp in `reliability_set_by` /
  `reliability_set_at`.
- `unknown` is **not sufficient for automatic promotion**. An item whose contributing
  origins are all `unknown` stays `inferred` until a human approves it.
- Because requiring per-origin approval would stall every book, a human may mark an
  origin class reliable once — typically "the third-person narrator" — which unlocks
  automatic corroboration for every item resting on that origin.

**Promotion to `confirmed`** therefore requires all of:

1. at least **2 distinct resolved origins** in agreement;
2. no contributing origin marked `unreliable`;
3. every contributing origin human-marked `reliable`;
4. no open `knowledge_conflicts` row —

**or** an explicit human approval of the item. The definition of `confirmed` is
unchanged from Revision 3 and deliberately not strengthened here: it means
**textually corroborated by independent sources, or human-approved — not objectively
true.** A confirmed item may be false inside the story; it records what the reader has
credibly been told. Unreliable narrators, in-world propaganda, and deliberate lies
remain representable, and the translator must not silently "correct" them.

#### 8.11 One position model everywhere

Mentions, reveals, reading positions and glossary visibility now use a single triple,
so comparisons are mechanical and no query can mix units. This supersedes the looser
naming introduced in §8.6–8.7 (`first_mentioned_position`, `chapter_index`,
`segment_index`): where those sections say "position", the canonical form is the triple
below, and the schema column names are the ones listed here.

```
(chapter_order, segment_order, char_offset)
```

| Where | Fields | Nullability |
|---|---|---|
| `knowledge_items` | `first_mention_{chapter_order,segment_order,char_offset}` | chapter and segment required; offset nullable |
| `knowledge_items` | `first_reveal_{chapter_order,segment_order,char_offset}` | all three nullable |
| `knowledge_links` | `first_mention_*` and `first_reveal_*` (same six fields) | as above |
| `glossary_terms` | `reveal_{chapter_order,segment_order,char_offset}` | all three nullable |
| `translations` | `reading_{chapter_order,segment_order,char_offset}` | chapter and segment required; offset advisory, nullable |

Rules:

1. **Segment granularity is mandatory.** A position without a segment is invalid.
2. **Offset is used only when reliable.** It sharpens an intra-segment comparison; when
   the extraction pass cannot place the reveal confidently, `char_offset` is left NULL
   and the position is recorded at the **end of the chapter** (last segment, NULL
   offset). Uncertainty therefore always moves the boundary later.
3. **NULL reveal means mention-only.** An item with no reveal triple is never available
   as knowledge: it may appear in prompts only as an unidentified presence the text
   itself establishes, never with an identity, name, or relationship attached.
4. **Reading offset is advisory.** `reading_char_offset` records where the boundary fell
   for auditability; the segment boundary is what governs visibility in `segment` mode,
   and it is ignored entirely in `chapter` mode.
5. **Tuple comparison, not chapter arithmetic:** a position is visible when
   `(reveal.chapter_order, reveal.segment_order, reveal.char_offset_or_max)`
   `< (reading.chapter_order, reading.segment_order, reading.char_offset_or_0)` in
   `segment` mode, and when `reveal.chapter_order < reading.chapter_order` in `chapter`
   mode.
6. **Retroactive linkage never writes an earlier reveal.** Linking a later disclosure
   back to an earlier mention updates `first_mention_*` on the target and creates
   `knowledge_links` edges; `first_reveal_*` is set only by the passage that actually
   discloses. Re-linking is a **knowledge-only pass** over earlier chapters: it never
   re-translates them automatically (closing Revision 3 question 5).

#### 8.12 Glossary renderings need their own reveal boundary

A rendering can spoil what the source withholds: a family name that reveals a
sibling, a true name disclosed late, an honorific that concedes a rank, a title that
gives away an identity. Such a term must not appear in a prompt — or in output —
before the corresponding reveal.

- `glossary_terms` gains `reveal_{chapter_order,segment_order,char_offset}` (nullable)
  and `reveals_knowledge_item_id` (nullable FK to `knowledge_items`).
- If `reveals_knowledge_item_id` is set, the term inherits that item's reveal position
  unless its own explicit boundary is later; effective visibility is the **later** of
  the two.
- Terms with NULL reveal are always visible *(superseded by §8.17 — absence of a
  boundary no longer implies visibility; `visibility_status` governs)*; only
  spoiler-bearing renderings carry a boundary.
- Enforcement is identical to knowledge: filtered at prompt assembly, checked by
  `spoiler_leak` on output.
- Who sets it: automatically when a term is linked to a knowledge item whose
  `first_reveal_*` is later than the term's first use; manually otherwise. A guessed
  boundary is recorded as `unverified` and treated as end-of-chapter.

#### 8.13 Revision 3 open questions — resolved defaults

| Question | Decision |
|---|---|
| Boundary mode | `chapter` is the default; `segment` is opt-in per book (not per chapter) |
| Reliability authority | Human-controlled. Model may propose; only a human sets `reliable` / `unreliable` |
| Corroboration threshold | Two independent origins, or human approval |
| Position precision | Segment required; offset used when reliable, otherwise end of chapter |
| Retroactive linkage | Knowledge-only pass; earlier chapters are not re-translated automatically |
| Model scope | Global in configuration, per-book override in `model_bindings` |
| Spoiler QC procedure | Manual sample-read of the **first three chapters** before bulk translation *(scope refined in §8.18: per volume, audited)* |
| Glossary spoilers | A rendering that can disclose identity carries its own reveal boundary |

Consequences of each are recorded in the sections above; the QC procedure is
elaborated in [qc-rules.md](qc-rules.md) and the model-scope rule in ADR-006.

#### 8.14 Why the independence rule matters more than it looks

Corroboration is the only mechanism that can promote a fact without a human reading
every chapter, so its error mode is silent and compounding: a single unreliable claim
promoted to `confirmed` becomes the context for the next four hundred chapters, and
every downstream translation inherits the mistake. Counting *origins* rather than
*utterances* is the difference between "three people agree" and "three people repeated
the same person". Counting *reliability* separately is the difference between "the
text says so twice" and "the text says so twice, in the voice of a narrator who is
established as a liar", which is a distinction fiction requires and a naive
corroboration rule cannot express.

#### 8.15 Provenance schema — who spoke, versus where it came from

Two identifiers per evidence row, deliberately named so they cannot be confused:

| Field | Table | Meaning |
|---|---|---|
| `source_type` | `knowledge_evidence` | The channel: `narrator`, `dialogue`, `document`, `description`, `rumor` |
| `source_item_id` | `knowledge_evidence` | **Who delivered this passage** — the speaker, narrator, or document |
| `provenance_origin_id` | `knowledge_evidence` | **Where the information originated** — FK to `knowledge_origins` |
| `origin_source_item_id` | `knowledge_origins` | The entity that *is* the origin, when it is an entity rather than a voice |

`provenance_origin_id` identifies the origin of the claim **and nothing else**. It is
never a pointer to the person who happened to say it in this chapter: A relaying B's
account has `source_item_id = A` and `provenance_origin_id → B`. Renaming the column in
`knowledge_origins` to `origin_source_item_id` removes the last place where "source"
could be read as "speaker".

**Narrator origins are stable per narrative voice, not per chapter.** Exactly one
narrator origin exists per `(novel, pov_voice_key)` — a third-person limited novel with
two viewpoint characters has two narrator origins, each carrying its own voice key.
Creating a narrator origin per chapter would silently multiply the independent-origin
count and let a single voice corroborate itself. Voices are therefore an explicit
dimension of the origin row:

```
knowledge_origins(id, novel_id, kind, origin_source_item_id, pov_voice_key, ...)
UNIQUE (novel_id, kind, pov_voice_key) WHERE kind = 'narrator'
pov_voice_key ∈ e.g. 'primary', 'third-limited:tanaka', 'first:protagonist'
```

**Resolution rule.** Attribution that the text states explicitly is enough to resolve
an origin without human review:

| Text | Origin | Status |
|---|---|---|
| "B told me the bridge was out." | B | `resolved` |
| The narrator states it directly | narrator voice | `resolved` |
| A document signed by a named author | that author | `resolved` |
| "I heard it somewhere." / "People say…" | unknown-origin row for that claim | `unresolved` |
| Conflicting attributions in the same passage | none assigned | `unresolved` |

Ambiguous attribution stays `unresolved` and requires review; until then it
contributes zero independent origins.

**`origin_status` means one thing only:** how certain we are about *who or what the
information came from*. It says nothing about reliability, and nothing about whether
the claim is true. Those are separate fields with separate rules (§8.10), and conflating
them is how a well-corroborated rumour gets mistaken for a fact.

**Promotion gate, restated:** an origin whose `reliability` is `unknown` never
qualifies its evidence for automatic promotion to `confirmed`. `unknown` is the default
for every origin, including backfilled ones, so silence means "not yet vetted", not
"probably fine".

**Derived flags exist in the schema and only the rule engine writes them.**
`knowledge_evidence.counts_as_independent` and
`knowledge_evidence.derived_by_rule_version` are both columns, both NOT NULL, and both
written exclusively by `knowledge/provenance.py`. No model response, import path, or
migration backfill may set the boolean directly; a backfill writes the *inputs* and
lets the engine recompute.

#### 8.16 Offsets: code points over a versioned reference text

**Unit.** `char_offset` is a **Unicode code point offset**, matching Python string
indexing (`text[offset:offset+len(passage)]`). Not UTF-16 code units, not bytes — a
Japanese chapter with combining marks or emoji must not shift positions depending on
which language runtime computed them.

**Reference text.** Offsets are relative to the chapter's **normalized extracted text**,
produced by a deterministic, versioned function:

1. decode to Unicode;
2. normalize line endings (`\r\n`, `\r` → `\n`);
3. apply Unicode NFC;
4. strip control characters that never carry meaning;
5. **do not** collapse whitespace, trim paragraphs, convert quotation marks, or
   reflow text.

The normalization version is recorded (`text_norm_version`). Changing normalization
invalidates every offset, so it is a schema-level version, not a code constant.

**Validation.** Each chapter stores `extracted_text_hash` (SHA-256 of the normalized
text); each segment stores its own `source_text_hash`; each evidence row stores
`chapter_source_text_hash` as of extraction. An offset is only trusted when:

```
sha256(chapter.extracted_text) == evidence.chapter_source_text_hash
AND chapter.extracted_text[start:end] == evidence.passage
```

Failure sets `offset_stale = 1`, drops the row's contribution to independent origins,
and queues it for re-extraction. A passage that cannot be verified is never silently
re-anchored.

**Null-aware comparison.** SQLite treats NULL comparisons as unknown, so tuple
comparison silently drops rows. Visibility must use explicit COALESCE logic:

```sql
-- chapter mode
(first_reveal_chapter_order IS NOT NULL
 AND first_reveal_chapter_order < :reading_chapter_order)

-- segment mode
(first_reveal_chapter_order IS NOT NULL
 AND ( first_reveal_chapter_order < :reading_chapter_order
    OR (first_reveal_chapter_order = :reading_chapter_order
        AND coalesce(first_reveal_segment_order, 2147483647) < :reading_segment_order)
    OR (first_reveal_chapter_order = :reading_chapter_order
        AND coalesce(first_reveal_segment_order, 2147483647) = :reading_segment_order
        AND coalesce(first_reveal_char_offset, 2147483647) < :reading_char_offset)))
```

`schema.sql` must not express these as `CHECK` constraints over row tuples: a CHECK
containing NULL evaluates to NULL, which SQLite accepts, so the constraint would pass
exactly when it should fail. Row-tuple guards belong in the rule engine and in
generated queries.

**Conservative fallback.** When an offset cannot be trusted, the position is recorded at
the **end of the chapter** (`segment_order` = last segment, `char_offset` NULL,
`reveal_confidence = unverified`). In `segment` mode, any boundary that depends on an
unverified offset falls back to the chapter boundary for that chapter.

**Invalidation on text or segmentation change.** If a chapter's `extracted_text_hash`
changes, or segmentation changes such that `segment_order` values shift, then every
position stored against that chapter is suspect. The pipeline writes an
`invalidation_events` row with `cause_kind = 'source_text_change'` or
`'segmentation_change'`, marks the chapter's knowledge positions `offset_stale`, and
re-queues translations of that chapter. Positions are re-derived, never patched in
place.

#### 8.17 Glossary visibility states

The earlier assumption — "a term with no reveal boundary is always visible" — is
withdrawn. It made the most dangerous case (a rendering that spoils an identity nobody
has recorded yet) indistinguishable from ordinary vocabulary.

`glossary_terms.visibility_status` is an explicit state, independent of `approved` and
`locked`:

| `visibility_status` | Meaning | Injected when | How it is set |
|---|---|---|---|
| `auto_visible` | Rule-engine classified as carrying no identity information (generic vocabulary, techniques, items) | Always | Derived at approval time |
| `verified_visible` | A human confirmed the rendering discloses nothing hidden | Always | Human review |
| `unreviewed` | Default for a new term; classification not possible yet | Only if the term's source form already appears at or before the reading position **and** the rendering shares no token with a hidden identity | Default |
| `suspect_spoiler` | Flagged as possibly disclosing a hidden identity | **Never** until reviewed or a verified boundary is set | Rule detection or human flag |
| `verified_hidden` | Reviewed as spoiler-bearing, with a reveal boundary | Only after its reveal position | Human review + boundary |

Consequences:

- A new character name starts `unreviewed`, not visible-by-default. It becomes usable
  once reviewed, or automatically once its source form has legitimately appeared.
- A term flagged `suspect_spoiler` is **hidden from prompts and from QC's approved
  vocabulary until a human clears it or assigns a boundary** — fail-closed, not
  fail-open.
- `auto_visible` is a rule judgement and is recorded with the rule version, so a rule
  change can re-classify terms rather than leaving stale decisions.
- The three axes stay independent: `approved` (vocabulary authority), `locked` (exact
  enforcement), `visibility_status` (narrative safety). A term can be approved and
  locked yet hidden; a term can be visible and unlocked.

#### 8.18 Remaining questions closed

These outcomes supersede the corresponding rows of §8.13 where they are more specific:
sample-read scope becomes per volume and audited, glossary default becomes
`unreviewed` rather than visible.

| Question | Resolution |
|---|---|
| Narrator origin granularity | One origin per narrative POV/voice (`pov_voice_key`), never per chapter |
| Who resolves model-proposed origins | Explicit in-text attribution resolves automatically; ambiguous attribution stays `unresolved` and enters review |
| All origins `unknown` | Item stays `inferred` until human approval of the item, or a human marks the origins reliable |
| Knowledge-only pass timing | Incremental after each chapter completes, plus a targeted retroactive pass when a later reveal links back to earlier mentions |
| Sample-read scope | First three chapters **per volume**; if a volume has fewer than three chapters, all of them |
| Sample-read audit | Recorded in `spoiler_sample_reads`: reviewer, timestamp, volume, chapters checked, outcome |
| Sample-read bypass | Permitted only with an explicit written reason, recorded as an audited bypass row |
| Glossary term without a boundary | Manual review when it may disclose identity; `suspect_spoiler` keeps it hidden meanwhile |
| Segment-mode sensitive boundaries | Require a verified offset; otherwise fall back to the chapter boundary for that chapter |

#### 8.19 Residual risk this design does not remove

Stated so it is not mistaken for a guarantee: a rendering can spoil without any token
overlap the rule engine can see (a nickname that implies a relation, a dialect choice,
an honorific that concedes rank). `suspect_spoiler` catches what review catches, and
the sample-read procedure exists because nothing automated replaces reading the opening
chapters. The system's claim is narrower than "no spoilers": it is that no *recorded*
identity is exposed before its recorded reveal, and that unknown cases fail toward
hiding.

#### 8.20 Evidence offsets: chapter-relative, half-open, containment-checked

Evidence stored a start/end pair without stating what it was relative to, which is the
kind of ambiguity that survives review and fails in production. The patch fixes all four
points.

**Naming.** `char_start` / `char_end` become `passage_start_char_offset` /
`passage_end_char_offset`, so the column name carries both the anchor (passage) and the
kind (offset).

**Coordinate system: chapter-relative, canonically.** Offsets index into
`chapters.extracted_text`, half-open: the passage is
`extracted_text[passage_start:passage_end]`, `end` exclusive. Segment-relative values
may be *derived* by subtracting `segments.start_char_offset`, but are never stored —
two stored coordinate systems are two things that can disagree after segmentation
changes.

**Validation, all against the text whose hash matches:**

```
sha256(chapters.extracted_text) == evidence.chapter_source_text_hash
AND extracted_text[passage_start_char_offset:passage_end_char_offset] == evidence.passage
```

If the hash does not match, the slice is not even attempted: a mismatch means the
reference text changed, not that the offsets are slightly off.

**Relationship to `segment_order`.** `segment_order` is an ordering and readability
field, not a coordinate system. Segments gain `start_char_offset` and `end_char_offset`
covering the same chapter text, and evidence must satisfy:

```
segments.start_char_offset <= passage_start_char_offset
passage_end_char_offset     <= segments.end_char_offset
```

A passage that no longer falls inside the segment it claims is stale — segmentation
changed underneath it, even though the chapter text did not.

**Staleness.** Text change, normalization change, or segmentation change all invalidate
evidence: `offset_stale = 1`, the row stops contributing independent origins, and it is
re-validated from source. Offsets are never nudged or re-anchored by heuristic; a
passage that cannot be located at its recorded coordinates is re-extracted.

#### 8.21 `pov_voice_key` is mandatory and structural

`pov_voice_key` was declared with a default, which allowed a narrator origin to exist
without a voice — and therefore allowed the unique narrator index to be bypassed by
omission. It is now required for `kind='narrator'`:

```sql
CHECK (kind <> 'narrator'
       OR (pov_voice_key IS NOT NULL AND length(trim(pov_voice_key)) > 0))

CREATE UNIQUE INDEX ux_origin_narrator_voice
    ON knowledge_origins(novel_id, pov_voice_key)
    WHERE kind = 'narrator';
```

The key is **structural, assigned before identity is known**: `primary`, `pov-1`,
`pov-2`, optionally volume-namespaced (`volume-2:pov-1`). It must never be derived from
a character name. A key built from an identity that is later revealed would change at
the reveal, creating a second narrator origin and silently doubling that voice's
corroborating weight — the exact failure the origin model exists to prevent. When a
voice is eventually attributed to a character, `origin_source_item_id` records the
link; the key does not move.

#### 8.22 Sample-read identity

`spoiler_sample_reads` now identifies its subject through `(novel_id, volume)` — a
foreign key to `novels` plus a `volume` integer where `0` means "book without volumes" —
and records the chapters it covered as **chapter ids**, not chapter orders:

```
spoiler_sample_read_chapters(sample_read_id FK, chapter_id FK → chapters,
                             PK(sample_read_id, chapter_id))
```

Chapter ids survive re-segmentation and re-extraction; chapter orders do not, and a
sample read whose evidence evaporates on the next import is not an audit record. The
application enforces that referenced chapters belong to the same novel and volume, since
SQLite has no cross-table CHECK.
