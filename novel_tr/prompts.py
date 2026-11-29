"""Penyusunan prompt: hemat token, berbatas spoiler, dan bisa direproduksi (hash)."""

from __future__ import annotations

import hashlib
import json
import re

from .glossary import Glossary
from .style import Style

SYSTEM_TRANSLATE = """Anda penerjemah novel profesional untuk pasangan bahasa Inggris → Indonesia.
Anda menerjemahkan satu potongan novel, paragraf demi paragraf.

ATURAN WAJIB
1. Balas HANYA dengan JSON: {"translations":[{"id":<angka>,"text":"<terjemahan>"}]}
   Sertakan SEMUA id yang diminta, berurutan, tanpa komentar dan tanpa teks lain.
2. Jumlah paragraf harus sama persis. Jangan menggabung, memecah, menambah, atau
   menghilangkan paragraf — termasuk paragraf yang hanya berisi satu kalimat pendek.
3. Pertahankan tag inline XML apa adanya: <em>…</em>, <i>, <b>, <span class="…">,
   <img …/>, <a href="…">…</a>. Jumlah dan jenis tag harus sama dengan sumber.
   Jangan menerjemahkan isi atribut.
4. Istilah yang tercantum di GLOSARIUM WAJIB memakai terjemahan baku itu, persis,
   di narasi maupun dialog. Alias (ejaan varian) memakai terjemahan yang sama.
5. Narasi = bahasa tulis yang luwes. Dialog = bahasa lisan yang sesuai profil tokoh
   dan situasinya. Monolog batin lebih pendek dan lebih pribadi daripada narasi.
6. Efek suara, onomatope, dan idiom diterjemahkan menurut maknanya, bukan kata per kata.
7. Jangan menambah penjelasan, catatan penerjemah, atau kalimat yang tidak ada di sumber.
8. Jangan memakai nama, gelar, atau fakta yang tidak tercantum di konteks bawah —
   lebih baik mengulang sebutan yang dipakai sumber daripada menebak.
9. Terjemahkan seluruh teks; jangan meninggalkan kalimat dalam bahasa Inggris."""

SYSTEM_EXTRACT = """Anda analis teks fiksi. Baca satu bab novel dan catat pengetahuan cerita
yang benar-benar dinyatakan di teks itu, untuk dipakai penerjemah bab-bab berikutnya.

Balas HANYA JSON dengan bentuk:
{"facts":[{"category":"character|place|org|power|item|world|relation|fact",
           "subject":"nama entitas",
           "attribute":"aspek yang dijelaskan, singkat, huruf kecil",
           "value":"isinya, satu kalimat pendek bahasa Indonesia",
           "evidence":"kutipan pendek dari teks sumber (maks 12 kata)"}],
 "terms":[{"en":"istilah/nama dalam bahasa Inggris","id":"usulan terjemahan Indonesia",
           "kind":"character|place|org|power|item|term","aliases":["ejaan varian"]}]}

Aturan:
- Hanya fakta yang tertulis eksplisit. Jangan menyimpulkan, jangan menebak masa depan.
- Satu fakta = satu atribut. Jangan menumpuk beberapa sifat dalam satu value.
- Hubungan antar tokoh: category "relation", subject "Tokoh A", attribute
  "hubungan dengan Tokoh B", value "jenis hubungannya".
- Kekuatan/sihir/item penting: category "power"/"item", attribute "efek"/"pemilik"/"syarat".
- terms: hanya nama diri dan istilah khusus yang perlu konsisten. JANGAN memasukkan
  kata umum atau kata sifat (mis. knight, raven-black, absolute) — hanya nama tokoh,
  tempat, organisasi, gelar/jabatan khas, nama sihir/item, atau akronim.
- Maksimal 25 fakta dan 15 istilah. Ringkas. Tanpa basa-basi."""

SYSTEM_SUMMARY = """Anda perangkum bab novel untuk memori penerjemah.
Balas HANYA JSON: {"summary":"<ringkasan>"}
Ringkasan memakai bahasa Indonesia, padat, menyebut tokoh dengan namanya, dan hanya
memuat peristiwa yang terjadi di bab ini. Jangan menyebut kejadian yang belum terjadi.
Jangan menambahkan tafsiran."""

SYSTEM_DIGEST = """Anda memelihara ringkasan berjalan sebuah seri novel.
Balas HANYA JSON: {"digest":"<ringkasan gabungan>"}
Gabungkan ringkasan lama dengan ringkasan bab baru menjadi satu ringkasan utuh yang
padat, urut kronologis, maksimal sesuai jumlah kata yang diminta. Sebut tokoh dengan
nama. Hanya peristiwa yang sudah terjadi. Jangan menambah tafsiran."""


def _rough_tokens(text: str) -> int:
    return max(1, int(len(text or "") / 3.6)) if text else 0


def _drop_lines(block: str, keep_ratio: float) -> str:
    """Sisakan sebagian baris terakhir (yang paling baru) dari satu blok konteks."""
    lines = [ln for ln in block.splitlines() if ln.strip()]
    if len(lines) <= 1:
        return ""
    keep = max(1, int(len(lines) * keep_ratio))
    return "\n".join(lines[-keep:])


def _trim_blocks(blocks: dict, fixed: int, max_tokens: int) -> list[str]:
    """Pangkas konteks sampai di bawah batas token. Isi paragraf yang diterjemahkan
    tidak pernah dipangkas — hanya blok konteks tambahan.

    Urutan buang: paragraf sebelumnya, ringkasan berjalan, ringkasan bab, fakta cerita.
    """
    if max_tokens <= 0:
        return []
    order = ("prev", "digest", "summaries", "facts")
    trimmed: list[str] = []
    total = fixed + sum(_rough_tokens(v) for v in blocks.values())
    for key in order:
        if total <= max_tokens:
            break
        value = blocks.get(key) or ""
        if not value:
            continue
        total -= _rough_tokens(value)
        blocks[key] = ""
        trimmed.append(key)
    if total > max_tokens and blocks.get("facts"):
        for ratio in (0.5, 0.25):
            value = blocks["facts"]
            total -= _rough_tokens(value)
            blocks["facts"] = _drop_lines(value, ratio)
            total += _rough_tokens(blocks["facts"])
            if total <= max_tokens:
                trimmed.append("facts:sebagian")
                break
    return trimmed


def build_translate_prompt(style: Style, glossary: Glossary, chunk: list[dict],
                           facts_block: str, summaries_block: str, digest_block: str,
                           prev_block: str, chapter_order: int,
                           feedback: str = "", budget: dict | None = None,
                           max_prompt_tokens: int | None = None) -> tuple[str, str]:
    budget = budget or style.tokens
    text_all = "\n".join(c["text"] for c in chunk)

    head = [style.style_block(), style.honorific_block(), style.voice_block(text_all)]
    gl = glossary.prompt_block(text_all, budget.get("max_glossary_lines", 40),
                               chapter_order=chapter_order)
    head.append("[GLOSARIUM WAJIB — pakai persis]\n"
                + (gl or "- (tidak ada istilah khusus di teks ini)"))

    blocks = {
        "facts": ("[FAKTA CERITA YANG SUDAH DIKETAHUI SAMPAI BAB INI]\n"
                  + (facts_block or "- (belum ada)")),
        "summaries": ("[RINGKASAN BAB SEBELUMNYA]\n" + summaries_block
                      if summaries_block else ""),
        "digest": ("[RINGKASAN BERJALAN SERI]\n" + digest_block if digest_block else ""),
        "prev": ("[KONTEKS — PARAGRAF SEBELUMNYA, SUDAH DITERJEMAHKAN]"
                 " (jangan diterjemahkan ulang, hanya untuk menyambung kata ganti)\n"
                 + prev_block if prev_block else ""),
    }
    tail = ["[PARAGRAF YANG HARUS DITERJEMAHKAN]\n" + json.dumps(chunk, ensure_ascii=False),
            'Balas JSON: {"translations":[{"id":1,"text":"…"}]}']
    if feedback:
        tail.insert(0, "[PERBAIKAN WAJIB DARI PERCOBAAN SEBELUMNYA]\n" + feedback)

    limit = max_prompt_tokens if max_prompt_tokens is not None else budget.get("max_prompt_tokens")
    if limit:
        fixed = (_rough_tokens(SYSTEM_TRANSLATE) + sum(_rough_tokens(p) for p in head)
                 + sum(_rough_tokens(p) for p in tail))
        _trim_blocks(blocks, fixed, int(limit))

    parts = head + [blocks["facts"]] + [blocks[k] for k in ("summaries", "digest", "prev")] + tail
    return SYSTEM_TRANSLATE, "\n\n".join(p for p in parts if p and p.strip())


def build_extract_prompt(chapter_title: str, text: str, max_chars: int = 14000) -> str:
    if len(text) > max_chars:
        head = int(max_chars * 0.7)
        text = text[:head] + "\n[…]\n" + text[-(max_chars - head):]
    return (f"Judul bab: {chapter_title}\n\nTEKS BAB (bahasa Inggris):\n\"\"\"\n{text}\n\"\"\"\n\n"
            'Balas JSON sesuai format.')


def build_summary_prompt(chapter_title: str, text: str, words: int = 120,
                         max_chars: int = 14000) -> str:
    if len(text) > max_chars:
        head = int(max_chars * 0.7)
        text = text[:head] + "\n[…]\n" + text[-(max_chars - head):]
    return (f"Judul bab: {chapter_title}\nMaksimal {words} kata.\n\n"
            f"TEKS BAB:\n\"\"\"\n{text}\n\"\"\"")


def build_digest_prompt(old: str, summary: str, words: int = 300) -> str:
    return (f"Ringkasan berkala sebelumnya:\n{old or '(belum ada)'}\n\n"
            f"Ringkasan bab terbaru:\n{summary}\n\nMaksimal {words} kata. Balas JSON.")


def prompt_hash(system: str, user: str) -> str:
    return hashlib.sha256((system + "\x00" + user).encode("utf-8")).hexdigest()[:20]


def segment_hash(src_text: str, style_hash: str, glossary_terms: list,
                 chunk_ids: list[int]) -> str:
    """Kunci cache per paragraf.

    Hanya bergantung pada hal yang mengubah hasil paragraf ini: teks sumber, gaya seri,
    istilah glosarium yang benar-benar muncul di paragraf itu, dan susunan potongan.
    Fakta/ringkasan yang bertambah belakangan tidak membatalkan terjemahan lama —
    jadi memperbaiki satu istilah hanya mengulang potongan yang memuat istilah itu.
    """
    payload = json.dumps([src_text, style_hash, glossary_terms, chunk_ids],
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


# -- pemilihan fakta yang relevan (hemat token) -----------------------------

_STOP = {"the", "and", "with", "from", "yang", "untuk", "dengan", "dalam"}


def select_facts(facts, text: str, limit: int = 60) -> list:
    """Hanya fakta yang entitasnya muncul di teks; utamakan yang terbaru."""
    low = text.lower()
    picked = []
    for row in facts:
        subject = str(row["subject"])
        names = [n.strip() for n in re.split(r"[,&/]| dan | dengan ", subject) if n.strip()]
        hit = any(n.lower() in low for n in names if len(n) > 2)
        if not hit:
            value = str(row["value"]).lower()
            key = subject.lower()
            hit = key in low or (key and key in _STOP)
        if hit:
            picked.append(row)
    if len(picked) > limit:
        picked = sorted(picked, key=lambda r: int(r["chapter_order"]), reverse=True)[:limit]
        picked.sort(key=lambda r: int(r["chapter_order"]))
    return picked


def render_facts(rows) -> str:
    lines = []
    for r in rows:
        label = r["chapter_label"] or f"bab {r['chapter_order']}"
        lines.append(f"- {r['subject']} · {r['attribute']}: {r['value']} [{label}]")
    return "\n".join(lines)


def render_summaries(rows) -> str:
    lines = []
    for r in reversed(list(rows)):
        lines.append(f"- {r['label'] or ('bab ' + str(r['global_order']))}: {r['summary']}")
    return "\n".join(lines)
