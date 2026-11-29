# Quality Control Rules

**Status:** Draft (Revision 2). Thresholds are starting points, to be tuned against
real books.

QC answers one question per chapter: *is this safe to export, or does a human need to
look?* It is not a style judge. Rules are pure functions:

```
rule(source_segment, translation, glossary, style_policy, knowledge_visible, pair)
    -> Finding[]
```

Severity: `info` (recorded), `warn` (visible in review), `block` (chapter not eligible
for export).

---

## 1. Rules

| Rule id | Detects | Default severity |
|---|---|---|
| `leftover_source` | Japanese characters or kana surviving in Indonesian output | `block` |
| `placeholder` | Missing, duplicated, or reordered protected tokens | `block` |
| `truncation` | Output ends mid-sentence; paragraph count short by >15% | `block` |
| `glossary_violation` | Approved rendering absent where the source term occurs, or a forbidden variant present | `block` if term locked, else `warn` |
| `spoiler_leak` | Output names or asserts something whose earliest evidence is later than this chapter | `block` |
| `length_ratio` | Translation outside the expected character ratio for the pair | `warn` |
| `repetition` | Same sentence or paragraph emitted twice within a chapter | `warn` |
| `quote_balance` | Unbalanced quotation marks / dialogue markers | `warn` |
| `untranslated_english` | Whole English sentences in a Japanese-source translation | `warn` |
| `name_variant` | One character rendered with two different spellings | `warn` |
| `knowledge_contradiction` | Output states something that contradicts a confirmed knowledge item | `warn` |
| `honorific_leak` | Japanese honorifics present when policy is `naturalize` | `info` |
| `register_break` | Pronoun / address form inconsistent with the book policy | `info` |

---

## 2. The two new rules

### `spoiler_leak` — block

Inputs: translation, the set of knowledge items and glossary terms with
`first_reveal_position` later than the current reading position.

Checks:
- any such name appears in the output;
- any relationship (`sibling_of`, `betrothed_to`, …) revealed later is stated;
- any later-revealed attribute (true name, identity, allegiance) is asserted.

Why it is not redundant with the assembly-time filter: the filter stops the prompt
from containing a later reveal, but a model can still produce a name or an inference
from its own training data, or generalise from a partial clue. This rule is the only
check that looks at the *output*.

False positives are possible when a name legitimately exists in common vocabulary
(the same word can be a later-revealed proper noun). Resolution is a review
decision, not an automatic pass: the finding names the item and the chapter where it
is revealed, so the reviewer can judge in seconds.

**Default human procedure.** Before bulk translation of a volume, a human reads its
**first three chapters** after translation; if the volume has fewer than three
chapters, all of them. Each read is recorded in `spoiler_sample_reads` with reviewer,
timestamp, volume and the chapter list checked.

This is not advisory: the pipeline refuses to start a bulk run for a volume without a
`passed` row, or a bypass row carrying an explicit written reason. The bypass is
audited like any other override — there is no silent path around the sample read.

The sample read is where semantic spoilers — paraphrase, description-based
identification, implication through register — are actually caught, because the
automated rules demonstrably cannot catch them.

**Known limits — a clean result means "no detectable leak", not "no leak":**

| Undetectable by this rule | Why |
|---|---|
| Paraphrased reveals | no canonical string to match |
| Pronoun-only leakage | looks like ordinary grammar |
| Description-based identification | a scar, a uniform, a dialect can identify without naming |
| Model prior knowledge of a famous title | original wording the knowledge base never recorded |
| Implication via honorific or register choice | correct-looking language can still hint |
| Leaks spread across several innocuous sentences | each sentence is individually clean |

Conservative handling: an item whose reveal position cannot be placed is treated as
end-of-chapter; a possible match on an `unknown`-status item sends the chapter to
review rather than export; books known to have strong model priors of the source work
carry a manual sample-read flag. A `spoiler_leak` block is always human-overridable
and the override is recorded.

**Visibility inputs.** `spoiler_leak` evaluates glossary terms by
`visibility_status`: `suspect_spoiler` terms are treated as hidden regardless of
position, and `unreviewed` terms are only checked once their source form has appeared.

**Contradiction rule inputs.** `knowledge_contradiction` compares output against
`confirmed` items only. An item resting on a single origin, or on origins whose
reliability is still `unknown`, does not justify a warning — the system's own
confidence is too low to accuse the translation of being wrong (ADR-008 §8.10).

### `knowledge_contradiction` — warn

Inputs: translation, confirmed knowledge items visible at this chapter.

Checks: an attribute or relationship asserted in the output conflicts with a
`confirmed` item that has no open conflict of its own.

Deliberately a `warn`, not a `block`: the source text may itself be depicting a lie,
a disguise, or an unreliable narrator, and the knowledge base is not omniscient. A
`block` here would punish correct translations of deceptive scenes. When the item
carries an open `knowledge_conflicts` row, the rule is suppressed — the system
already knows it is unsure.

---

## 3. Thresholds

- **Length ratio.** Per language pair, not global: Indonesian typically expands
  English by 10–25% in characters; Japanese → Indonesian contracts character counts
  because kana are information-dense.
- **Repetition.** Normalised match of 40+ characters appearing twice.
- **Truncation.** Final character is not terminal punctuation while the chunk was
  marked complete.
- **Glossary.** Uses the same matcher as translation, so a QC miss and a prompt miss
  share one cause and one fix.

---

## 4. Scoring

```
score = 100
      - 25 per block finding (capped at 3)
      -  5 per warn finding  (capped at 10)
      -  1 per info finding  (capped at 10)

verdict = pass   (score >= 85 and no blocks)
          review (blocks present, or 60 <= score < 85)
          fail   (score < 60)
```

Scores order the human review queue, lowest first.

---

## 5. Model-assisted review

`reviewer.py` optionally sends **only flagged segments** to the `extraction` role model
with a critique prompt, asking for a corrected rendering and a reason. Bounded by
design: never the whole chapter, never automatic acceptance. Corrections become a new
translation version and are re-scored. The reviewer has its own per-run token cap,
independent of the translation budget.

---

## 6. Policy

- `block` never destroys work: it clears export eligibility and queues the chapter.
- Overrides are explicit, recorded in `run_events` with a reason, and survive re-runs.
- A rule may be disabled per book only through configuration, and the disabled state
  appears in every QC report.
- Style rules stay `info`; they may not "correct" a deliberate authorial choice.
