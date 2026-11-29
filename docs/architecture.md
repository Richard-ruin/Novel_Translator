# Architecture

**Status:** Draft (Revision 2) — reflects [ADR-004](decisions.md),
[ADR-005](decisions.md), [ADR-006](decisions.md) and [ADR-008](decisions.md).
Expected to change during implementation; the stage boundaries and data flow are the
parts worth keeping stable.

---

## 1. Pipeline at a glance

```
EPUB / TXT
    │
    ▼
[1] INGEST ───────────► novels, chapters, segments
    │
    ▼
[2] SEGMENT ──────────► ordered segments, token counts, glossary occurrences
    │
    ▼
[3] KNOWLEDGE BUILD ──► knowledge items, evidence, links, conflicts   (ADR-008)
    │                    extraction (mine) → reasoning (reconcile)
    ▼
[4] GLOSSARY BOOTSTRAP ► proposed terms from source + knowledge aliases
    │
    ▼
[5] CONTEXT ASSEMBLE ──► bounded by chapter N: summaries ≤ N-1,
    │                    knowledge with first_reveal_position < reading position
    ▼
[6] CHUNK ────────────► token-budgeted, boundary-safe chunks
    │
    ▼
[7] TRANSLATE ────────► translations + dependency edges (ADR-006)
    │
    ▼
[8] QC ───────────────► findings, scores, spoiler_leak, contradictions
    │
    ▼
[9] REVIEW ───────────► human approval per chapter
    │
    ▼
[10] EXPORT ──────────► EPUB 3 / Markdown / TXT
```

Stage 3 is the significant addition in Revision 2. It runs before context assembly
because context now consumes knowledge, and knowledge must exist for the current
chapter before any prompt is built. It is skipped cheaply when
`chapters.knowledge_built_at` shows the chapter already mined and unchanged.

Every stage writes to SQLite before the next begins, and every stage is re-runnable.
Progress is a row, not a Python object.

---

## 2. Stage contracts

| Stage | Reads | Writes | Idempotency rule |
|---|---|---|---|
| Ingest | EPUB/TXT file | `novels`, `chapters`, `segments` | Replace rows only when the source hash changed |
| Segment | `segments` | `segments`, `glossary_occurrences` | Deterministic given identical text |
| Knowledge build | `segments` (≤ N), existing knowledge | `knowledge_*`, `knowledge_conflicts` | Re-mining chapter N yields the same evidence hashes; duplicates are ignored |
| Glossary bootstrap | `segments`, knowledge aliases | `glossary_terms` (`proposed`) | Approved terms are never downgraded |
| Context assemble | summaries, knowledge, style | transient prompt context | Pure given (N, versions) |
| Chunk | `segments`, model budget | transient, keyed by chapter+index | Same segments in, same chunks out |
| Translate | chunks, glossary, style, knowledge | `translations`, `translation_dependencies`, `translation_memory`, `api_calls` | Cache hit returns identical text |
| QC | source, translation, glossary, style, knowledge | `qc_findings`, `qc_scores` | Pure function of its inputs |
| Review | `qc_scores`, `translations` | chapter `status` | Forward transitions only |
| Export | approved translations, metadata | EPUB/MD/TXT | Same inputs yield byte-identical output |

---

## 3. The spoiler boundary (ADR-008 §8.5)

Two independent enforcement points, deliberately redundant:

1. **Assembly-time filter.** The context assembler resolves a reading position
   `(chapter_order, segment_order, char_offset)` and queries knowledge by **reveal**
   position, never by mention position:

   ```sql
   -- NULL-safe; a row-tuple CHECK containing NULL would silently pass
   WHERE first_reveal_chapter_order IS NOT NULL
     AND ( first_reveal_chapter_order < :reading_chapter
        OR (first_reveal_chapter_order = :reading_chapter
            AND coalesce(first_reveal_segment_order, MAX) < :reading_segment)
        OR (first_reveal_chapter_order = :reading_chapter
            AND coalesce(first_reveal_segment_order, MAX) = :reading_segment
            AND coalesce(first_reveal_char_offset, MAX) < :reading_offset) )
   ```

   `char_offset` is a Unicode code point offset into the chapter's normalized
   `extracted_text`, validated against `extracted_text_hash`. Evidence offsets use the
   same chapter-relative coordinate system and must additionally fall inside their
   segment's `[start_char_offset, end_char_offset)`. An offset that fails validation
   falls back to the end of its chapter, and in `segment` mode the whole chapter falls
   back to the chapter boundary.

   Summaries are bounded to `to_chapter_order <= chapter_order - 1`. Glossary terms
   that would disclose an identity carry their own reveal triple and are filtered the
   same way (ADR-008 §8.11–8.12).

   Boundary mode is per book: `chapter` (default — nothing from the current chapter)
   or `segment` (opt-in — reveals earlier in the same chapter become visible from the
   next segment onward).
2. **QC-time check.** `spoiler_leak` scans translated output for names and claims
   whose earliest evidence is later than the chapter being translated, and blocks.

The second exists because a model can introduce a name from its own training data
that the filter never had a chance to suppress. It is a **net, not a proof**: it
matches names, canonical labels and identified pairs, and cannot catch paraphrase,
pronoun-only leakage, description-based identification, or implication through
honorific/register choice (ADR-008 §8.9). Uncertainty always resolves toward hiding
knowledge and flagging the chapter for review.

Consequence for correctness: **translation of chapter N depends only on data with
chapter index ≤ N**, which is what keeps the dependency graph acyclic and the cache
reusable.

---

## 4. Dependency graph and selective invalidation (ADR-006)

Each translated segment records the inputs it consumed as immutable edges:

```
translations ──< translation_dependencies(kind, ref_id, dep_hash)
                 kind ∈ glossary_term | knowledge_item | context_summary
                      | style_policy | prompt | model
```

A change walks the graph in one direction only:

```
changed input → matching dependency edges → affected segments
             → chapters containing them marked `stale`
             → only those segments re-queued
```

| Change | Re-queues |
|---|---|
| New `proposed` term | nothing |
| Term approved, edited, locked, merged | segments that matched that term |
| Speech pattern of one character | segments in which that character speaks |
| Chapter summary for ch. N regenerated | chapters N+1 … (those that consumed it) |
| Style policy edit | all segments of that book only |
| Prompt template edit | segments produced with that template version |
| Translation model change | all translated segments of the book |

Because the cache key *is* the dependency fingerprint, unaffected segments hit
`translation_memory` and cost nothing. A one-word glossary correction in chapter 3
does not re-translate chapters 4–400.

`invalidation_events` records every walk: cause, affected segment count, re-queued
chapters. `--force-retranslate` exists for changes the graph cannot model.

---

## 5. Model roles

Three roles, all through OpenRouter, all configurable (ADR-001):

| Role | Work |
|---|---|
| `translation` | one call per chunk; the dominant cost |
| `reasoning` | chapter/arc summaries, knowledge reconciliation, contradiction explanation, glossary disambiguation |
| `extraction` | glossary candidates, knowledge evidence mining, QC review, classification |

A single model id may serve all three initially. Role separation exists so the split
can happen as a configuration change when cost or quality data justifies it.

---

## 6. Knowledge build in detail

```
for chapter N:
    mine   → candidate items + evidence passages   (extraction role)
    verify → passage must be a verbatim substring of the chapter source
    link   → attach aliases, resolve pronouns against existing items
    reconcile → add / refine / contradict          (reasoning role)
    persist → items, evidence, links, conflicts, revisions
```

Guards, in order of application:

1. **Evidence required.** A candidate without a verified passage is dropped.
2. **No identity invention.** Characters need a name plus an attributed action; a
   pronoun never creates an item.
3. **Relationships need a stating passage.** Co-occurrence is not evidence.
4. **Contradiction, not overwrite.** Conflicting evidence creates a conflict row,
   blocks promotion to `confirmed`, and never deletes the older passage.
5. **Revision, not update.** Changes append a `knowledge_revisions` snapshot.
6. **Origin, not speaker.** Each evidence row resolves both who said it
   (`source_item_id`) and where the claim originated (`provenance_origin_id` →
   `knowledge_origins.origin_source_item_id`). Independence counts distinct resolved
   origins; scene is metadata only. A rumour relayed by three characters is one
   origin, not three. Narrator origins are keyed by `pov_voice_key`, one per narrative
   voice, never one per chapter (ADR-008 §8.10, §8.15).
7. **Reliability is human.** The model may attach `reliability_proposal`; only a human
   moves an origin out of `unknown`, and `unknown` never auto-promotes an item.
8. **Derived flags are derived.** `counts_as_independent` is written by
   `knowledge/provenance.py` with a rule version, never by a model.

---

## 7. Failure handling

| Failure | Behaviour |
|---|---|
| 429 / 5xx from provider | Exponential backoff with jitter, bounded retries, park the chunk, continue other chapters |
| Empty or truncated response | Retry once with a smaller chunk, then flag the segment |
| Evidence passage fails verification | Drop the candidate, log it, never store an unverifiable claim |
| Contradiction detected | Record conflict, keep both passages, flag item, continue |
| `spoiler_leak` finding | Chapter blocked from export and queued for review |
| QC `block` finding | Chapter not eligible for export; run continues |
| Budget cap reached | Run halts at a chapter boundary; state saved; resumable |
| Process killed | Resume from state; only the in-flight chunk is redone |
| Chapter text, normalization, or segmentation changed | Positions and evidence marked stale, `source_text_change` / `normalization_change` / `segmentation_change` raised, chapter re-queued, offsets re-derived and re-validated (never patched) |
| Bulk translation requested before the volume's sample read | Blocked until `spoiler_sample_reads` holds a `passed` row for that volume, or an audited bypass with a written reason |

---

## 8. Boundaries that must not erode

- `domain/` never imports another internal package.
- Only `storage/` contains SQL.
- Only `providers/` performs network I/O.
- Only `ingest/` knows EPUB on the way in; only `export/` writes it.
- `qc/` rules are pure functions; only `reviewer.py` may call a provider.
- Prompt templates live in files, never inline strings.
- Knowledge is never injected without a chapter boundary check.
- Nothing outside `storage/` reads or writes YAML for behaviour.
