# Data Model

**Status:** Draft (Revision 5) — schema sketch to be finalized in `storage/schema.sql`.
Reflects ADR-004, ADR-005, ADR-006 and ADR-008 through Revision 5.

Database: `data/db/library.db` (gitignored) — the runtime source of truth. SQLite with
`journal_mode=WAL`, `foreign_keys=ON`, `synchronous=NORMAL`, `busy_timeout=5000`.

**Position convention.** Every narrative position is
`(chapter_order, segment_order, char_offset)`. `char_offset` is a **Unicode code point**
offset into the chapter's normalized extracted text, matching Python string indexing.
Chapter and segment are required wherever a position is required; the offset is
nullable and advisory, never an alternative to the segment.

---

## 1. Core content

### novels
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| title | TEXT NOT NULL | |
| author | TEXT | |
| source_language | TEXT NOT NULL | `en` or `ja` |
| target_language | TEXT NOT NULL | `id` |
| source_path | TEXT NOT NULL | relative to `data/library/` |
| source_hash | TEXT NOT NULL | hash of the source file |
| glossary_version | INTEGER NOT NULL DEFAULT 0 | |
| boundary_mode | TEXT NOT NULL DEFAULT 'chapter' | `chapter` or `segment` |
| text_norm_version | TEXT NOT NULL | normalization rules used for all offsets |
| status | TEXT NOT NULL | `imported`, `translating`, `review`, `done` |
| created_at, updated_at | TEXT | |

### chapters
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| novel_id | FK → novels | ON DELETE CASCADE |
| chapter_order | INTEGER NOT NULL | UNIQUE(novel_id, chapter_order) |
| volume | INTEGER | nullable |
| title | TEXT | |
| extracted_text | TEXT NOT NULL | normalized text — the offset reference |
| extracted_text_hash | TEXT NOT NULL | SHA-256 of `extracted_text`; offsets only valid against this |
| segmentation_version | INTEGER NOT NULL DEFAULT 1 | bumps when segment boundaries change |
| status | TEXT | `pending`, `translated`, `stale`, `qc_failed`, `approved`, `exported` |
| knowledge_built_at | TEXT | |

### segments
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| chapter_id | FK → chapters | |
| segment_order | INTEGER NOT NULL | UNIQUE(chapter_id, segment_order) |
| kind | TEXT | `narration`, `dialogue`, `heading`, `scene_break` |
| source_text | TEXT NOT NULL | slice of `chapters.extracted_text` |
| source_text_hash | TEXT NOT NULL | validates offsets recorded against this segment |
| start_char_offset, end_char_offset | INTEGER NOT NULL | half-open `[start, end)` range of this segment within `chapters.extracted_text`, code points |
| char_count, token_count | INTEGER | |

### translations
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| segment_id | FK → segments | |
| text | TEXT NOT NULL | |
| model_id | TEXT NOT NULL | effective model |
| role | TEXT | `translation` |
| prompt_version, glossary_version, style_version, knowledge_snapshot_version | INTEGER | |
| reading_chapter_order | INTEGER NOT NULL | boundary used for assembly |
| reading_segment_order | INTEGER NOT NULL | |
| reading_char_offset | INTEGER | nullable, advisory |
| boundary_mode | TEXT NOT NULL | `chapter` or `segment` |
| boundary_precision | TEXT NOT NULL | `verified_offset` \| `segment_only` \| `chapter_fallback` |
| dependency_hash | TEXT NOT NULL | |
| run_id | FK → runs | |
| is_current | INTEGER | exactly one per segment |
| created_at | TEXT | |

### translation_memory
`(key_hash PK, source_text, translated_text, model_id, prompt_version,
glossary_version, style_version, knowledge_snapshot_version, created_at, last_hit_at)`

---

## 2. Glossary (ADR-004, ADR-008 §8.17)

### glossary_terms
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| novel_id | FK → novels | |
| source_term | TEXT NOT NULL | |
| target_term | TEXT | NULL while proposed |
| category | TEXT | `character`, `place`, `organization`, `technique`, `honorific`, `item`, `other` |
| status | TEXT NOT NULL | **only** `proposed` or `approved` |
| locked | INTEGER NOT NULL DEFAULT 0 | exact-rendering enforcement |
| visibility_status | TEXT NOT NULL DEFAULT 'unreviewed' | `auto_visible`, `verified_visible`, `unreviewed`, `suspect_spoiler`, `verified_hidden` |
| visibility_rule_version | TEXT | provenance of an `auto_visible` classification |
| merged_into | FK → glossary_terms | |
| notes | TEXT | |
| first_seen_chapter_order | INTEGER | source appearance, used by the `unreviewed` rule |
| reveal_chapter_order, reveal_segment_order, reveal_char_offset | INTEGER | nullable; revealing renderings only |
| reveals_knowledge_item_id | FK → knowledge_items | identity this rendering would disclose |
| reveal_confidence | TEXT | `verified` \| `unverified` |
| created_at, updated_at | TEXT | |

```sql
CHECK (status IN ('proposed','approved'))
CHECK (locked = 0 OR status = 'approved')
CHECK (locked = 0 OR (target_term IS NOT NULL AND length(trim(target_term)) > 0))
CHECK (visibility_status IN ('auto_visible','verified_visible','unreviewed',
                             'suspect_spoiler','verified_hidden'))
CHECK (reveal_chapter_order IS NULL OR reveal_segment_order IS NOT NULL)
UNIQUE (novel_id, source_term, category)
```

**Visibility is not implied by the absence of a boundary.** Resolution:

| `visibility_status` | Visible when |
|---|---|
| `auto_visible` | always — rule engine certified no identity content |
| `verified_visible` | always — human certified |
| `unreviewed` | only if `first_seen_chapter_order ≤ reading chapter` **and** the rendering shares no token with a hidden identity; otherwise hidden |
| `suspect_spoiler` | **never**, until reviewed or a verified boundary is assigned |
| `verified_hidden` | only after the reveal position |

The three axes (`status`, `locked`, `visibility_status`) are independent.

### glossary_variants
`(id, term_id, variant, kind ∈ {variant, reading, transliteration, alias}, UNIQUE(term_id, variant))`

### glossary_term_history — append-only
`(id, term_id, at, actor, event, changes JSON, reason, evidence_ref, glossary_version_after)`
with `event ∈ {proposed, edited, approved, rejected, unapproved, locked, unlocked,
merged, translation_corrected, visibility_changed}`.

### glossary_occurrences
`(term_id, chapter_id, count, PK(term_id, chapter_id))`

### glossary_imports
`(id, at, actor, file_path, file_hash, source_glossary_version, mode, forced, reason,
plan_json, outcome, conflicts_json)`

---

## 3. Dependency graph, invalidation, model bindings

### translation_dependencies — append-only
`(id, translation_id, kind, ref_id, dep_hash, UNIQUE(translation_id, kind, ref_id))`,
`kind ∈ {glossary_term, knowledge_item, context_summary, style_policy, prompt, model}`.

Hashed content per kind: term → `(id, target_term, locked, status, visibility_status,
reveal_position)`; knowledge item → `(id, revision_no, status, confidence,
first_reveal_*)`; summary → text hash + version; style → version; prompt → template hash
+ version; model → effective id.

### invalidation_events
`(id, at, cause_kind, cause_ref, affected_segments, requeued_chapters JSON, detail_json)`

`cause_kind ∈ {glossary_change, style_change, summary_change, knowledge_change,
prompt_change, model_change, boundary_semantics_change, source_text_change,
normalization_change, segmentation_change, position_revalidation, manual}`

### context_summaries
`(id, novel_id, kind ∈ {chapter, arc}, from_chapter_order, to_chapter_order, summary,
generated_by_model, version, created_at)`

### style_policies
`(novel_id PK, version, narration_register, address_forms, tone, honorific_policy,
knowledge_snapshot_version, extra_notes)`

### model_bindings
`(novel_id, role ∈ {translation, reasoning, extraction}, model_id, PK(novel_id, role))`;
global bindings live in configuration.

### spoiler_sample_reads — sample-read audit (ADR-008 §8.18)
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| novel_id | FK → novels | |
| volume | INTEGER NOT NULL | 0 when the book has no volumes |
| chapters_checked | *(removed)* | replaced by `spoiler_sample_read_chapters`; chapter ids survive re-segmentation, chapter orders do not |

| reviewer | TEXT NOT NULL | |
| reviewed_at | TEXT NOT NULL | |
| outcome | TEXT | `passed`, `issues_found` |
| bypassed | INTEGER NOT NULL DEFAULT 0 | |
| bypass_reason | TEXT | required when `bypassed = 1` |

Identity is `(novel_id, volume)` through a foreign key to `novels`; volume `0` denotes a
book without volumes. Chapters are referenced by **id**, never by order:

```
spoiler_sample_read_chapters(sample_read_id FK → spoiler_sample_reads,
                             chapter_id     FK → chapters,
                             PK(sample_read_id, chapter_id))
```

A volume is cleared for bulk translation when it has a row with `outcome='passed'`, or a
bypassed row with a reason. The former `novels.spoiler_sample_read` flag is replaced by
this table. Application-level rule: every referenced chapter must belong to the same
novel and volume as the sample-read row (SQLite has no cross-table CHECK).

---

## 4. Story knowledge (ADR-008)

### knowledge_items
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| novel_id | FK → novels | |
| kind | TEXT NOT NULL | `character`, `alias`, `relationship`, `location`, `organization`, `worldbuilding`, `terminology`, `speech_pattern`, `story_fact` |
| label | TEXT NOT NULL | |
| attributes | TEXT | JSON |
| status | TEXT NOT NULL | `confirmed`, `inferred`, `unknown` |
| confidence | REAL | |
| first_mention_chapter_order, first_mention_segment_order | INTEGER NOT NULL | |
| first_mention_char_offset | INTEGER | code point offset; nullable |
| first_reveal_chapter_order, first_reveal_segment_order | INTEGER | NULL = mention-only |
| first_reveal_char_offset | INTEGER | NULL = boundary at end of chapter |
| reveal_confidence | TEXT | `verified` \| `unverified` |
| positions_stale | INTEGER NOT NULL DEFAULT 0 | set when chapter text or segmentation changed |
| revision_no | INTEGER NOT NULL DEFAULT 1 | |
| supersedes_id | FK → knowledge_revisions | |
| has_unresolved_conflict | INTEGER NOT NULL DEFAULT 0 | |
| created_at, updated_at | TEXT | |

### knowledge_origins
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| novel_id | FK → novels | |
| kind | TEXT NOT NULL | `narrator`, `character`, `document`, `authorial`, `unknown` |
| origin_source_item_id | FK → knowledge_items | the entity that **is** the origin; not the speaker of a given passage |
| pov_voice_key | TEXT | required for `kind='narrator'`; stable structural key, e.g. `primary`, `pov-1`, `volume-2:pov-1` — never a character name |
| label | TEXT | |
| origin_status | TEXT NOT NULL DEFAULT 'unresolved' | `resolved` \| `unresolved` — certainty of origin identity only |
| reliability | TEXT NOT NULL DEFAULT 'unknown' | `reliable` \| `unreliable` \| `unknown` |
| reliability_set_by, reliability_set_at | TEXT | human only |
| note | TEXT | |

```sql
CHECK (origin_status IN ('resolved','unresolved'))
CHECK (reliability IN ('reliable','unreliable','unknown'))
CHECK (reliability = 'unknown' OR reliability_set_by IS NOT NULL)
CHECK (kind <> 'narrator'
       OR (pov_voice_key IS NOT NULL AND length(trim(pov_voice_key)) > 0))

-- partial unique index, not a table constraint (SQLite supports both, the index is explicit)
CREATE UNIQUE INDEX ux_origin_narrator_voice
    ON knowledge_origins(novel_id, pov_voice_key)
    WHERE kind = 'narrator';
```

One narrator origin per `(novel, pov_voice_key)` — never one per chapter.

**Key stability.** `pov_voice_key` is structural and assigned at extraction time, before
any character identity is known: `primary`, `pov-1`, `pov-2`, optionally namespaced by
volume (`volume-2:pov-1`). It must **never** be derived from a character name, because
the identity behind a voice may be revealed in chapter 20 — and a key that changes when
the reveal lands would silently create a second narrator origin and double that voice's
corroborating power. If a voice is later attributed to a character, the link is recorded
on the origin row (`origin_source_item_id`) while the key stays as it was.

### knowledge_evidence — append-only
| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| item_id | FK → knowledge_items | |
| chapter_id | FK → chapters | |
| chapter_order, segment_order | INTEGER NOT NULL | |
| passage_start_char_offset, passage_end_char_offset | INTEGER NOT NULL | **chapter-relative** code point offsets, half-open `[start, end)` into `chapters.extracted_text` |
| passage | TEXT NOT NULL | verbatim slice; must equal `extracted_text[start:end]` |
| passage_hash | TEXT NOT NULL | |
| chapter_source_text_hash | TEXT NOT NULL | hash of `chapters.extracted_text` when offsets were computed |
| offset_stale | INTEGER NOT NULL DEFAULT 0 | set on hash mismatch or text change |
| source_type | TEXT NOT NULL | `narrator`, `dialogue`, `document`, `description`, `rumor` |
| source_item_id | FK → knowledge_items | **who delivered this passage** |
| provenance_origin_id | FK → knowledge_origins | **where the information originated** |
| scene_anchor | TEXT | metadata only; never an independence factor |
| reliability_proposal | TEXT | model suggestion |
| counts_as_independent | INTEGER NOT NULL DEFAULT 0 | written only by the rule engine |
| derived_by_rule_version | TEXT NOT NULL | provenance rule version |
| extracted_by, observed_at | TEXT | |
| UNIQUE(item_id, chapter_id, passage_hash) | | |

**Coordinate system.** Evidence offsets are **chapter-relative** and canonical. A
segment-relative offset may be derived (`passage_start_char_offset −
segments.start_char_offset`) but is never stored, so segmentation changes cannot leave
two contradictory offsets on disk. `segment_order` is retained for readability and
ordering; it is *not* the coordinate system.

**Offset validity** — all three conditions, evaluated against the text whose hash
matches:

```
evidence.offset_stale = 0
AND sha256(chapters.extracted_text) = evidence.chapter_source_text_hash
AND chapters.extracted_text[passage_start_char_offset:
                            passage_end_char_offset] = evidence.passage
AND segments.start_char_offset <= passage_start_char_offset
AND passage_end_char_offset <= segments.end_char_offset      -- segment containment
```

An evidence row that no longer falls inside its declared segment is stale even when the
chapter text is unchanged — segmentation changed underneath it.

### knowledge_links
`(id, novel_id, subject_id, object_id, predicate, status, confidence, evidence_id,
first_mention_{chapter_order,segment_order,char_offset},
first_reveal_{chapter_order,segment_order,char_offset}, reveal_confidence,
positions_stale)`

`evidence_id` is required: a link without a passage cannot exist.
`first_mention_char_offset` and `first_reveal_char_offset` are code point offsets.

### knowledge_revisions — append-only
`(id, item_id, revision_no, snapshot JSON, change_reason, actor, at)`

### knowledge_conflicts
`(id, item_id, field, old_evidence_id, new_evidence_id, detected_at, resolved_at,
resolution, resolved_by, note)`

---

## 5. Visibility resolution

The only sanctioned read path for prompt assembly. Mention columns are never used for
visibility, and NULL must be handled explicitly — a row-tuple `CHECK` containing NULL
evaluates to NULL and would silently pass.

```sql
-- chapter mode
SELECT k.* FROM knowledge_items k
WHERE k.novel_id = :novel
  AND k.first_reveal_chapter_order IS NOT NULL
  AND k.first_reveal_chapter_order < :reading_chapter_order;

-- segment mode
SELECT k.* FROM knowledge_items k
WHERE k.novel_id = :novel
  AND k.first_reveal_chapter_order IS NOT NULL
  AND ( k.first_reveal_chapter_order < :reading_chapter_order
     OR (k.first_reveal_chapter_order = :reading_chapter_order
         AND coalesce(k.first_reveal_segment_order, 2147483647) < :reading_segment_order)
     OR (k.first_reveal_chapter_order = :reading_chapter_order
         AND coalesce(k.first_reveal_segment_order, 2147483647) = :reading_segment_order
         AND coalesce(k.first_reveal_char_offset, 2147483647) < :reading_char_offset) );
```

Glossary terms use the same predicate over
`max(term reveal, linked knowledge item reveal)` and additionally require
`visibility_status NOT IN ('suspect_spoiler')` and, for `unreviewed`, the
`first_seen_chapter_order` condition.

NULL reveal (chapter/segment both NULL) means **mention-only**: never visible as an
identity, regardless of mode.

---

## 6. Quality control

- `qc_findings(id, chapter_id, segment_id NULL, rule_id, severity, evidence,
  details_json, created_at)`
- `qc_scores(chapter_id PK, score, blocking_count, warning_count, verdict, computed_at)`

---

## 7. Telemetry

`runs`, `run_events`, `api_calls`, `schema_migrations` as before. `runs` records the
effective model bindings and the version set used.

---

## 8. Indexes

- `chapters(novel_id, chapter_order)` unique; `segments(chapter_id, segment_order)` unique.
- `translations(segment_id, is_current)`, `(run_id)`, `(dependency_hash)`.
- `translation_dependencies(translation_id)`, `(kind, ref_id)`.
- `glossary_terms(novel_id, status)`, `(novel_id, visibility_status)`,
  `(novel_id, reveal_chapter_order)`; `glossary_variants(variant)`.
- `knowledge_items(novel_id, kind, first_reveal_chapter_order, first_reveal_segment_order)`.
- `ux_origin_narrator_voice`: partial unique index on `(novel_id, pov_voice_key)` where `kind='narrator'`.
- `knowledge_origins(novel_id, kind)`; `segments(chapter_id, start_char_offset)`.
- `knowledge_evidence(item_id, provenance_origin_id)`, `(chapter_id)`, `(offset_stale)`.
- `knowledge_links(subject_id)`, `(object_id)`; `knowledge_conflicts(item_id, resolved_at)`.
- `spoiler_sample_reads(novel_id, volume)`.
- `model_bindings(novel_id, role)`; `qc_findings(chapter_id, severity)`.

---

## 9. Invariants (final)

1. Exactly one `is_current = 1` translation per segment.
2. A chapter may not reach `exported` without a `pass` verdict or a recorded override.
3. `glossary_terms.status` is only `proposed` or `approved`; `locked` implies
   `approved` and a non-empty `target_term`.
4. Every mutation of `glossary_terms` has a matching `glossary_term_history` row.
5. `glossary_term_history`, `knowledge_evidence`, `knowledge_revisions`,
   `translation_dependencies` are append-only: no UPDATE, no DELETE.
6. No knowledge item exists without at least one verified `knowledge_evidence` row.
7. No translation records a dependency whose reveal position exceeds its recorded
   reading boundary.
8. Mention position ≤ reveal position; retroactive linkage never writes an earlier
   reveal.
9. `first_reveal_chapter_order IS NULL` means mention-only; never surfaced as identity.
10. Every evidence row carries both `source_item_id` (speaker) and
    `provenance_origin_id` (information origin); the two are never the same column.
11. One narrator origin per `(novel, pov_voice_key)`; no narrator origin is created per
    chapter.
12. `origin_status` describes certainty of origin identity only; it never encodes
    reliability or truth.
13. `origin_status = 'unresolved'` evidence contributes zero independent origins.
14. `knowledge_origins.reliability` leaves `unknown` only through a human action.
15. `counts_as_independent` is written only by the provenance rule engine, together
    with `derived_by_rule_version`; neither column is writable by imports or models.
16. Promotion to `confirmed` requires ≥2 distinct resolved origins, none `unreliable`,
    all human-marked `reliable`, no open conflict — or explicit human approval.
17. `char_offset` is a Unicode code point offset; **evidence offsets are
    chapter-relative** into `chapters.extracted_text`. An evidence row is invalid unless
    `chapter_source_text_hash` matches, `extracted_text[start:end] == passage`, and both
    offsets fall inside the declared segment's `[start_char_offset, end_char_offset)`.
18. Any change to `extracted_text_hash`, `text_norm_version`, or `segmentation_version`
    marks affected evidence and positions stale and raises `source_text_change`,
    `normalization_change`, or `segmentation_change`; stale evidence is re-validated,
    never re-anchored silently.
19. A glossary term is never visible merely because it lacks a reveal boundary;
    `suspect_spoiler` terms are hidden until reviewed.
20. A volume is not bulk-translated without a `spoiler_sample_reads` row identified by
    `(novel_id, volume)` and holding either `outcome='passed'` or an audited bypass;
    reviewed chapters are referenced by `chapter_id`.
21. Every translation records effective model id, reading position, boundary mode and
    `boundary_precision`.
22. Deleting a novel cascades to all dependent rows.
23. A `narrator` origin always has a non-empty `pov_voice_key`, and its key never
    derives from a character identity.

---

## 10. Migration notes — Revision 4 + 5

Single transaction, after writing `library.db.bak-<utc>`.

| # | Step | Note |
|---|---|---|
| 1 | Rename `first_mentioned_chapter` → `first_mention_chapter_order`; add segment/offset columns | semantics unchanged |
| 2 | Rename `first_revealed_chapter` → `first_reveal_chapter_order`; add segment/offset/confidence | existing rows become mention-only (NULL reveal) |
| 3 | Same on `knowledge_links` | |
| 4 | Create `knowledge_origins`; backfill one origin per distinct `(source_type, source_item_id, pov_voice_key='primary')`, `origin_status='resolved'` only when the evidence's attribution was explicit, else `'unresolved'`; `reliability='unknown'` | **backfill is a conservative fallback, not proof** |
| 5 | Add `knowledge_evidence.provenance_origin_id`, `chapter_source_text_hash`, `offset_stale`, `derived_by_rule_version`; drop `independence_key`; keep `source_item_id` | |
| 6 | Recompute `counts_as_independent` via rule `origin-v1` | must not promote any item |
| 7 | Rename `translations.reading_*`; add `reading_char_offset`, `boundary_mode`, `boundary_precision='chapter_fallback'` | |
| 8 | Add `glossary_terms.visibility_status='unreviewed'`, `visibility_rule_version`; add reveal columns | no term is auto-visible |
| 9 | Add `chapters.extracted_text`, `extracted_text_hash`, `segmentation_version`, `novels.text_norm_version`; add `segments.source_text_hash` | backfill by re-extracting source |
| 10 | Create `spoiler_sample_reads`; drop `novels.spoiler_sample_read`; create `model_bindings` | |
| 11 | Record **one** `invalidation_events` row: `cause_kind='boundary_semantics_change'` | all pre-migration translations stale, once |
| 12 | Verify columns `counts_as_independent`, `derived_by_rule_version`, `chapter_source_text_hash`, `boundary_precision`, `visibility_status` exist and are NOT NULL where specified | schema assertion script |

| 13 | Rename `knowledge_evidence.char_start/char_end` → `passage_start_char_offset/passage_end_char_offset`; add `segments.start_char_offset/end_char_offset` and backfill by walking `extracted_text` | evidence stays chapter-relative; containment re-verified |
| 14 | Enforce narrator `pov_voice_key`: backfill missing values with `pov-<n>` per detected voice, then create the partial unique index | never backfill from a character name |
| 15 | Replace `spoiler_sample_reads.chapters_checked` with `spoiler_sample_read_chapters` (FK to `chapters.id`) | chapter ids survive re-segmentation |

Prohibited during migration: writing `counts_as_independent` directly; deriving
`first_reveal_*` from `first_mention_*`; marking any origin `reliable`; promoting any
item to `confirmed`; setting any term `auto_visible` without the rule engine.
