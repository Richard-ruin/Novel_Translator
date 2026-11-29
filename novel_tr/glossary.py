"""Glosarium terkunci: YAML yang bisa diedit manual, alias, pencocokan, hash versi."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

KINDS = ("character", "place", "org", "power", "item", "term", "honorific")


@dataclass
class Term:
    en: str
    id_text: str
    kind: str = "term"
    aliases: list[str] = field(default_factory=list)
    locked: bool = True
    notes: str = ""
    reveal_chapter: int | None = None

    @property
    def forms(self) -> list[str]:
        out = [self.en] + list(self.aliases)
        return [f for f in dict.fromkeys(out) if f]

    def patterns(self) -> list[re.Pattern]:
        """Satu pola per ejaan. Ejaan berhuruf kapital awal dicocokkan peka huruf besar.

        Ini mencegah nama tokoh seperti "Aura" ikut menangkap kata biasa "aura".
        """
        out: list[re.Pattern] = []
        for form in self.forms:
            flags = 0 if form[:1].isupper() else re.IGNORECASE
            out.append(re.compile(r"(?<![\w-])" + re.escape(form) + r"(?![\w-])", flags))
        return out


@dataclass
class Glossary:
    series: str
    terms: list[Term] = field(default_factory=list)
    source_path: Path | None = None
    _compiled: list = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        self._compiled = [(t, t.patterns()) for t in self.terms]

    # -- I/O ------------------------------------------------------------
    @classmethod
    def load(cls, path: Path, series: str = "") -> "Glossary":
        if not path.exists():
            return cls(series=series, source_path=path)
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        terms: list[Term] = []
        for item in raw.get("terms") or []:
            if not isinstance(item, dict) or not item.get("en"):
                continue
            terms.append(Term(
                en=str(item["en"]).strip(),
                id_text=str(item.get("id") or item["en"]).strip(),
                kind=str(item.get("kind") or "term"),
                aliases=[str(a) for a in (item.get("aliases") or [])],
                locked=bool(item.get("locked", True)),
                notes=str(item.get("notes") or ""),
                reveal_chapter=item.get("reveal_chapter"),
            ))
        return cls(series=raw.get("series") or series, terms=terms, source_path=path)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "series": self.series,
            "catatan": "id = terjemahan baku yang selalu dipakai. aliases = ejaan varian "
                       "yang mengarah ke terjemahan yang sama. locked=false berarti hanya "
                       "saran, tidak dipaksa.",
            "terms": [
                {k: v for k, v in {
                    "en": t.en, "id": t.id_text, "kind": t.kind,
                    "aliases": t.aliases or None, "locked": t.locked,
                    "reveal_chapter": t.reveal_chapter,
                    "notes": t.notes or None,
                }.items() if v not in (None, [], "")}
                for t in sorted(self.terms, key=lambda x: (x.kind, x.en.lower()))
            ],
        }
        path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100),
            encoding="utf-8",
        )

    # -- pencocokan ------------------------------------------------------
    def hash(self) -> str:
        payload = json.dumps(
            [[t.en, t.id_text, sorted(t.aliases), t.locked, t.reveal_chapter]
             for t in sorted(self.terms, key=lambda x: x.en.lower())],
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def matches(self, text: str) -> list[Term]:
        found: list[Term] = []
        for term, pats in self._compiled:
            if any(p.search(text) for p in pats):
                found.append(term)
        return found

    def found_forms(self, text: str, term: Term) -> list[str]:
        hits = []
        for form, pat in zip(term.forms, term.patterns()):
            if pat.search(text):
                hits.append(form)
        return hits

    def prompt_block(self, text: str, budget_lines: int = 40,
                     chapter_order: int | None = None) -> str:
        """Blok glosarium untuk teks tertentu, hemat token (hanya istilah yang muncul)."""
        lines: list[str] = []
        for term in self.matches(text):
            if not term.locked:
                continue
            if chapter_order is not None and term.reveal_chapter is not None:
                if term.reveal_chapter > chapter_order:
                    continue  # jangan bocorkan istilah yang belum muncul
            line = f"- {term.en} → {term.id_text}"
            if term.aliases:
                line += f"  (alias: {', '.join(term.aliases)})"
            if term.notes:
                line += f"  # {term.notes}"
            lines.append(line)
        if not lines:
            return ""
        if len(lines) > budget_lines:
            lines = lines[:budget_lines]
            lines.append(f"- … ({len(lines)}+ istilah lain, pakai yang sudah ada di atas)")
        return "\n".join(lines)

    def required_terms(self, text: str, chapter_order: int | None = None) -> list[tuple[str, str]]:
        """(bentuk_sumber, terjemahan_wajib) untuk QC paragraf.

        Hanya bentuk kanonik — dan varian kapitalisasi darinya — yang menuntut
        terjemahan baku. Alias berupa sebutan pendek ("Gazef" untuk "Gazef Stronoff",
        "Nazarick" untuk "Great Tomb of Nazarick") tidak menuntut bentuk panjang;
        memaksanya membuat model mengarang nama yang tidak ada di sumber teks.
        """
        out = []
        for term in self.matches(text):
            if not term.locked:
                continue
            if chapter_order is not None and term.reveal_chapter is not None:
                if term.reveal_chapter > chapter_order:
                    continue
            canonical = term.en.lower()
            if any(form.lower() == canonical and pat.search(text)
                   for form, pat in zip(term.forms, term.patterns())):
                out.append((term.en, term.id_text))
        return out

    def spoiler_hits(self, text: str, chapter_order: int) -> list[str]:
        """Istilah yang belum boleh muncul pada bab ini tapi ada di hasil terjemahan."""
        hits = []
        for term in self.terms:
            if term.reveal_chapter is None or term.reveal_chapter <= chapter_order:
                continue
            if re.search(r"(?<![\w-])" + re.escape(term.id_text) + r"(?![\w-])", text):
                hits.append(term.id_text)
        return hits

    # -- kandidat --------------------------------------------------------
    def merge_candidates(self, rows: list[dict], only_new: bool = True) -> tuple[int, int]:
        """Gabungkan usulan otomatis ke glosarium. Kembalikan (ditambah, dilewati)."""
        existing = {t.en.lower() for t in self.terms}
        existing |= {a.lower() for t in self.terms for a in t.aliases}
        added = skipped = 0
        for row in rows:
            en = str(row.get("en") or "").strip()
            id_text = str(row.get("id_text") or row.get("id") or "").strip()
            if not en or not id_text:
                continue
            if only_new and en.lower() in existing:
                skipped += 1
                continue
            self.terms.append(Term(
                en=en, id_text=id_text, kind=str(row.get("kind") or "term"),
                aliases=[str(a) for a in (row.get("aliases") or [])],
                locked=True,
            ))
            existing.add(en.lower())
            added += 1
        return added, skipped
