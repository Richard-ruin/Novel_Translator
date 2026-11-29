# Style Policy

**Status:** Draft — implements [ADR-002](decisions.md).

One policy per book, stored in `style_policies`, versioned, and injected into every
translation call. It exists because "translate naturally" is not a specification:
Indonesian has a wide register range, and an inconsistent choice is more damaging
than a mediocre consistent one.

---

## 1. What the policy controls

| Dimension | Effect on output |
|---|---|
| Narration pronoun set | `aku/kamu` (intimate, common in YA and web novels) vs `saya/Anda` (formal, neutral) vs `aku/Anda` (mixed, often used for adult first-person) |
| Dialogue address forms | `kau`, `kamu`, `Anda`, `Bung`, `Kak`, titles; per-character overrides for status and relationship |
| Formality and contractions | Whether to use `tidak`/`nggak`/`gak`, `sudah`/`udah` — this alone decides whether prose reads as literary or casual |
| Narrative tone | Comedic, solemn, clinical, lyrical, melodramatic — stated explicitly, not inferred per chapter |
| Honorific policy | How *-san*, *-kun*, *-sama*, *-chan*, *-senpai*, *-dono* surface in Indonesian |
| Profanity and crude speech | Whether to soften, match, or intensify, and which Indonesian register to use |
| Names | Retain romanised Japanese order (Family Given) or localize to Given Family |

## 2. Honorific handling

Default is **naturalize**: honorifics become Indonesian address conventions
(`-san` → *Pak*/*Bu*/*Kak* or dropped, `-sama` → *Tuan*/*Yang Mulia* depending on
register, `-chan` → diminutive or dropped), because literal retention reads as
translated text. The policy can instead choose:

- `retain` — keep Japanese honorifics verbatim; common in fan-translation genre
  convention and preferred by some readers.
- `map` — use a fixed table from the glossary, applied consistently per character
  relationship.
- `naturalize` (default) — resolve contextually, guided by relationship notes.

Whatever is chosen, it is applied to the whole book, not per scene.

## 3. Character voice

Speech habits are **knowledge items**, not free-text notes duplicated in two places
(ADR-002 amendment). A `speech_pattern` record holds a character's pronoun set,
register, verbal tic, sentence length, and honorific habits, with a verbatim source
passage as evidence and a chapter boundary attached. The style policy references
those items by id and carries a knowledge snapshot version.

Practical effect: the pattern is injected only when that character speaks, only for
chapters where it has been established, and only after it appears in the text. A
character whose formal register is revealed in chapter 30 is not transcribed as
formal in chapter 2 — the same boundary that prevents spoilers prevents premature
voice characterization.

Changing one character's speech pattern invalidates the chapters in which they speak,
not the whole book ([ADR-006](decisions.md)).

## 4. Example policy

```yaml
novel: "Example Light Novel"
narration_register: aku-kamu
tone: comedic-light
honorific_policy: naturalize
profanity: match-source
name_order: family-first
extra_notes: |
  Protagonist is a sarcastic teenager; keep his internal monologue clipped and dry.
  The princess speaks in formal Indonesian throughout, even when angry.
  Never translate attack names literally; use the approved glossary rendering.
```

## 5. Constraints

- A policy change bumps `style_version` and invalidates affected cache entries.
- QC treats style as informational: a rule may flag a possible register break but may
  not block a chapter for deviating from a stated stylistic choice.
- Style policies are per book. Cross-book defaults live in config, not in the DB.
