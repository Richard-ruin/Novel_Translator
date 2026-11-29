# Glossary Specification

**Status:** Draft (Revision 2) — implements [ADR-004](decisions.md), with storage rules
from [ADR-005](decisions.md).

The glossary keeps a character, place, or technique rendered the same way in chapter 1
and chapter 400. It is per book, versioned, and enforced on every translation call.

Scope boundary with [ADR-008](decisions.md): the glossary owns **rendering** (how a
name is written in Indonesian); story knowledge owns **meaning** (who the character
is, how they relate to others). A name's Indonesian form is a glossary decision; the
fact that two characters are siblings is a knowledge decision.

---

## 1. Record shape

| Field | Meaning |
|---|---|
| `source_term` | Canonical source form (Japanese characters, or English name) |
| `target_term` | Indonesian rendering; empty while proposed |
| `category` | `character`, `place`, `organization`, `technique`, `honorific`, `item`, `other` |
| `status` | **`proposed` or `approved`** — lifecycle only |
| `locked` | **Boolean**, independent of status. Locked = the model may not override it |
| `merged_into` | Points at the surviving row after deduplication |
| `notes` | Disambiguation hints |

**Visibility fields (Revision 4).** A rendering can disclose an identity the source
withholds — a family name that names a sibling, a true name revealed late, an
honorific that concedes rank. Such a term carries its own reveal boundary:

| Field | Meaning |
|---|---|
| `reveal_chapter_order`, `reveal_segment_order`, `reveal_char_offset` | Where this rendering becomes safe to use. NULL means no boundary is recorded — it does **not** imply visibility; `visibility_status` decides |
| `reveals_knowledge_item_id` | Knowledge item whose identity this rendering would disclose |
| `reveal_confidence` | `verified` or `unverified`; unverified is treated as end-of-chapter |

Effective visibility is the **later** of the term's own boundary and the linked item's
reveal — but the absence of a boundary no longer implies visibility. A term also
carries `visibility_status`:

| Status | Visible when | Set by |
|---|---|---|
| `auto_visible` | always — certified to carry no identity content | rule engine, at approval |
| `verified_visible` | always | human |
| `unreviewed` | only if its source form has already appeared at or before the reading position | default |
| `suspect_spoiler` | **never**, until reviewed or a verified boundary exists | rule detection or human flag |
| `verified_hidden` | only after its reveal position | human + boundary |

A newly added character name therefore starts hidden-ish (`unreviewed`), not
visible-by-default, and a suspected spoiler fails closed. `approved`, `locked` and
`visibility_status` are independent axes (ADR-008 §8.17).

**Variants** attach to a term: alternate spellings, kana/kanji forms, romaji,
nicknames. Japanese names appear in several written forms across a book; without
variants the matcher misses matches it should catch.

`locked` is deliberately *not* a third status. Lifecycle (proposed → approved) and
enforcement (soft → locked) change for different reasons: a term is approved once its
rendering is decided, and locked when the reviewer wants it immune to model
variation. An approved-but-unlocked term may still be inflected or adjusted for
grammar; a locked term may not change at all.

---

## 2. Enforcement matrix

| status | locked | How it reaches the model | QC on deviation |
|---|---|---|---|
| `proposed` | must be false | Offered as an explicit suggestion, marked unconfirmed | `info` |
| `approved` | false | Required terminology | `warn` |
| `approved` | true | Mandatory list with *do not alter* instruction | `block` |

Only `locked` terms can block a chapter. `approved` fixes *which* rendering is
authoritative; `locked` fixes *that it may not vary at all* (ADR-004, Revision 3).

---

## 3. Lifecycle and history

```
proposed ──approve──► approved ──lock──► approved+locked
    ▲                    │                      │
    └────unapprove───────┘◄─────unlock──────────┘
```

Every transition and every field edit appends a `glossary_term_history` row:

| event | When | Requires |
|---|---|---|
| `proposed` | extraction proposes a candidate | evidence ref |
| `edited` | a human or model changes `target_term`, variants, category, notes | diff recorded; reason required on locked terms |
| `approved` | reviewer accepts the rendering | actor |
| `rejected` | reviewer declines the candidate | reason + evidence hash (suppresses re-proposal) |
| `locked` / `unlocked` | enforcement strength changes | reason for `unlocked` |
| `unapproved` | approval withdrawn (must unlock first) | reason |
| `merged` | duplicate folded into a survivor | target term id |
| `translation_corrected` | a fix in translated prose promoted to the glossary | translation id |

**Rejection is an event, not a state.** A rejected candidate stays `proposed`; the
`rejected` event records who, why, and the hash of the evidence that prompted it.
Extraction will not re-propose it while that evidence is unchanged, and will propose
again only when new, different evidence appears. This preserves the decision without
inventing a third status.

**Manual corrections** follow the same path: edit → history event with old and new
values → version bump → targeted re-translation of the segments that actually used
the term ([ADR-006](decisions.md)). No field is ever updated anonymously.

**Deletion** does not exist. Duplicates merge, bad terms are unapproved.

---

## 4. Matching order

1. Longest source form first, so `田中さん` resolves to the character term plus
   honorific rather than two unrelated matches.
2. Variant forms before base forms when longer.
3. Case-insensitive for Latin script; exact for Japanese.
4. Word-boundary aware for English (`Al` must not match inside `Also`).
5. No overlapping matches: a consumed span is not re-matched.
6. Matching runs against source text only, never against previously translated output.

---

## 5. Automatic evolution

- **Extraction** runs over untranslated chapters with the `extraction` role model and
  proposes terms with category, suggested rendering, and a verbatim evidence passage.
- **Deduplication** compares against existing terms and variants; near-duplicates
  attach as variants rather than new rows, and true duplicates merge with `merged_into`.
- **Approval** is human, per term or in bulk, and is recorded.
- **Drift detection** compares translated output against approved renderings and
  reports per-chapter inconsistencies, which feed targeted re-translation.
- **Knowledge handoff**: when the knowledge base (ADR-008) learns that two names refer
  to the same character, it proposes a variant merge — it does not edit the glossary
  directly.

---

## 6. YAML exchange format

```yaml
glossary_version: 3          # version this file was exported from
novel: "Example Light Novel"
source_language: ja
target_language: id
terms:
  - source: "田中太郎"
    target: "Tanaka Taro"
    category: character
    status: approved
    locked: true
    variants: ["タナカ", "Tanaka"]
    notes: "Protagonist. Speaks bluntly, uses ore."
  - source: "魔法"
    target: "sihir"
    category: technique
    status: proposed
    locked: false
    variants: ["マホウ"]
  - source: "黒川"
    target: "Kurokawa"
    category: character
    status: approved
    locked: true
    reveal_chapter_order: 20
    reveal_segment_order: 41
    reveal_char_offset: 812
    reveal_confidence: verified
    reveals_knowledge_item_id: 17
    visibility_status: verified_hidden
    notes: "Surname withheld until the reveal in chapter 20." 
```

### Import rules (ADR-005)

1. **Validation before any write.** Parse → schema validate → semantic validate →
   conflict analysis → plan → dry run → single transaction. A failure at any stage
   aborts with no changes.
2. **Version check.** An import whose `glossary_version` is older than the database's
   is refused; `--force` is explicit and recorded.
3. **Conflicts are surfaced.** A difference against an approved term requires an
   explicit decision; against a locked term it fails unless the file unlocks it first.
4. **Idempotent.** Importing the same file twice produces zero updates the second time.
5. **History preserved.** Each applied change writes a `glossary_term_history` row with
   old and new values; the import itself is recorded in `glossary_imports`.
6. **Absence is not deletion.** A term missing from the file is left untouched.

---

## 7. Invariants

1. `locked = 1` implies `status = 'approved'` and a non-empty `target_term`.
2. Two approved terms in one novel may not share a `target_term` unless one is marked
   as an alias of the other.
3. Every term mutation has a history row and bumps `glossary_version`.
4. A locked term cannot be merged, unapproved, or re-rendered without an explicit
   unlock event first.
5. Only `approved` terms appear in prompts as constraints; `proposed` terms are
   suggestions and never block.
6. `approved` means authoritative rendering, not exact form: grammatical inflection is
   allowed and produces a `warn` when inconsistent. `locked` means exact rendering,
   and is the only hard constraint in the system.
7. Visibility is never inferred from the absence of a reveal boundary;
   `suspect_spoiler` terms are never injected.
8. `char_offset` values are Unicode code point offsets into the chapter's normalized
   extracted text, validated against `extracted_text_hash`.
7. `--force` on import bypasses the stale-version guard only; it never bypasses
   validation, locked-term protection, transactional atomicity, or history (ADR-005,
   Revision 3).
