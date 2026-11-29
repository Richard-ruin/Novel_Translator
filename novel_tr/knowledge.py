"""Memori cerita: ekstraksi fakta per bab, ringkasan bab, ringkasan berjalan seri.

Semua catatan membawa nomor bab asal. Penyuntikan ke prompt memakai batas bab
(fakta hanya bila chapter_order <= bab yang sedang diterjemahkan).
"""

from __future__ import annotations

import json
import re

from .db import Db, now
from .glossary import Glossary
from .llm import Llm, LlmError
from .prompts import (SYSTEM_DIGEST, SYSTEM_EXTRACT, SYSTEM_SUMMARY, build_digest_prompt,
                      build_extract_prompt, build_summary_prompt)
from .style import Style, VoiceProfile

CATEGORY_ALIAS = {
    "character": "character", "tokoh": "character",
    "place": "place", "location": "place", "tempat": "place",
    "org": "org", "organization": "org", "organisasi": "org", "guild": "org",
    "power": "power", "ability": "power", "kekuatan": "power", "skill": "power",
    "item": "item", "barang": "item",
    "world": "world", "worldbuilding": "world", "lore": "world",
    "relation": "relation", "relationship": "relation", "hubungan": "relation",
    "fact": "fact", "event": "fact",
}


def _norm_category(value: str) -> str:
    key = str(value or "").strip().lower().replace(" ", "")
    return CATEGORY_ALIAS.get(key, "fact")


def plausible_term(en: str, text: str) -> bool:
    """Saring usulan istilah: buang kata umum yang tidak layak masuk glosarium."""
    en = en.strip()
    if len(en) < 3:
        return False
    if re.search(r"[A-Z]{2,}|\d", en):
        return True
    if en[0].isupper() and re.search(r"(?<![A-Za-z])" + re.escape(en) + r"(?![A-Za-z])", text):
        return True
    words = en.split()
    if len(words) >= 2 and any(w[:1].isupper() for w in words):
        return True
    return False


def _already_known(glossary: Glossary, en: str) -> bool:
    low = en.lower()
    return any(low == f.lower() for t in glossary.terms for f in t.forms)


def chapter_source_text(db: Db, chapter_id: int) -> str:
    rows = db.segments(chapter_id)
    return "\n\n".join(str(r["src_text"]) for r in rows)


def knowledge_count(db: Db, series_id: int, chapter_order: int) -> int:
    row = db.one(
        "SELECT COUNT(*) n FROM knowledge WHERE series_id=? AND chapter_order=?",
        (series_id, chapter_order))
    return int(row["n"]) if row else 0


def build_knowledge(llm: Llm, db: Db, series_id: int, chapter, text: str,
                    force: bool = False, glossary: Glossary | None = None) -> dict:
    """Satu panggilan ekstraksi per bab. Menulis knowledge + usulan glosarium."""
    order = int(chapter["global_order"])
    if not force and knowledge_count(db, series_id, order) > 0:
        return {"skipped": True, "facts": 0, "terms": 0, "superseded": 0}

    title = chapter["title_src"] or chapter["label"] or f"bab {order}"
    data = llm.complete_json(SYSTEM_EXTRACT, build_extract_prompt(title, text),
                             model=llm.s.model_knowledge, temperature=0.1,
                             max_tokens=3000, role="knowledge", ref=str(chapter["href"]))

    facts = data.get("facts") or []
    added = superseded = 0
    before = db.one(
        "SELECT COUNT(*) n FROM knowledge WHERE series_id=? AND valid_to IS NOT NULL",
        (series_id,))["n"]
    with db.tx() as conn:
        for f in facts:
            if not isinstance(f, dict):
                continue
            subject = str(f.get("subject") or "").strip()
            attribute = str(f.get("attribute") or "").strip()
            value = str(f.get("value") or "").strip()
            if not subject or not attribute or not value:
                continue
            db.add_knowledge(series_id, order, chapter["label"] or "", _norm_category(f.get("category")),
                             subject, attribute, value, str(f.get("evidence") or "")[:200])
            added += 1
    after = db.one(
        "SELECT COUNT(*) n FROM knowledge WHERE series_id=? AND valid_to IS NOT NULL",
        (series_id,))["n"]
    superseded = int(after) - int(before)

    term_count = 0
    for t in data.get("terms") or []:
        if not isinstance(t, dict):
            continue
        en = str(t.get("en") or "").strip()
        ident = str(t.get("id") or t.get("id_text") or "").strip()
        if not en or not ident or not plausible_term(en, text):
            continue
        if glossary is not None and _already_known(glossary, en):
            continue
        aliases = [str(a) for a in (t.get("aliases") or []) if str(a).strip()]
        db.add_proposal(series_id, en, ident, str(t.get("kind") or ""), aliases, order)
        term_count += 1
    db.commit()
    return {"skipped": False, "facts": added, "terms": term_count, "superseded": superseded}


def summarize_chapter(llm: Llm, db: Db, chapter, text: str, words: int = 120,
                      force: bool = False) -> str | None:
    if chapter["summary"] and not force:
        return chapter["summary"]
    if len(text.strip()) < 200:
        return None
    title = chapter["title_src"] or chapter["label"] or ""
    data = llm.complete_json(
        SYSTEM_SUMMARY, build_summary_prompt(title, text, words),
        model=llm.s.model_summary, temperature=0.2, max_tokens=800,
        role="summary", ref=str(chapter["href"]))
    summary = str(data.get("summary") or "").strip()
    if not summary:
        return None
    db.conn.execute("UPDATE chapters SET summary=? WHERE id=?", (summary, chapter["id"]))
    db.commit()
    return summary


def update_digest(llm: Llm, db: Db, series_id: int, upto: int, summary: str,
                  words: int = 300) -> str | None:
    old = db.digest(series_id)
    old_text = old["text"] if old else ""
    data = llm.complete_json(SYSTEM_DIGEST, build_digest_prompt(old_text, summary, words),
                             model=llm.s.model_summary, temperature=0.2, max_tokens=1200,
                             role="digest", ref=f"upto:{upto}")
    text = str(data.get("digest") or "").strip()
    if text:
        db.save_digest(series_id, upto, text)
        return text
    return None


NAME_STOP = {"the", "a", "an", "of", "guild", "grup", "tim", "kelompok"}


def sync_profiles(db: Db, style: Style, series_id: int, upto: int,
                  max_new: int = 40) -> list[str]:
    """Tambahkan tokoh yang belum punya profil ke characters.yaml (kerangka default).

    Profil yang sudah ada tidak diubah — pengeditan manual tetap berlaku.
    """
    rows = db.facts_visible(series_id, upto)
    known = {k.lower() for k in style.characters}
    known |= {a.lower() for p in style.characters.values() for a in p.aliases}
    added: list[str] = []
    for row in rows:
        if row["category"] not in ("character", "relation"):
            continue
        for raw in re.split(r"[,&/]|\bdan\b|\bdengan\b", str(row["subject"])):
            name = raw.strip().strip(".").strip()
            if len(name) < 3 or name.lower() in NAME_STOP or name.lower() in known:
                continue
            if not name[:1].isupper():
                continue
            style.characters[name] = VoiceProfile(
                name=name, first_person="aku", second_person="kamu",
                politeness="netral",
                voice="", notes=f"({row['chapter_label'] or ''}) {row['value']}"[:160])
            known.add(name.lower())
            added.append(name)
            if len(added) >= max_new:
                break
        if len(added) >= max_new:
            break
    if added:
        style.save()
    return added


def fact_lines_text(rows) -> str:
    return json.dumps(
        [{"bab": r["chapter_order"], "kategori": r["category"], "subjek": r["subject"],
          "aspek": r["attribute"], "nilai": r["value"],
          "sejak": r["chapter_label"], "sampai": r["valid_to"]} for r in rows],
        ensure_ascii=False, indent=1)
