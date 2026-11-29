"""Pemeriksaan otomatis hasil terjemahan (QC), dengan temuan yang bisa dipakai
sebagai umpan balik untuk percobaan ulang."""

from __future__ import annotations

import re
from collections import Counter

from .epub import tag_signature

EN_MARKERS = {
    "the", "and", "of", "to", "was", "were", "is", "are", "his", "her", "that", "with",
    "had", "would", "could", "you", "she", "they", "at", "on", "for", "from", "but",
    "what", "this", "there", "been", "have", "has", "not", "him", "them", "their",
    "about", "into", "than", "then", "when", "which", "who", "will", "just", "like",
}
ID_MARKERS = {
    "yang", "dan", "di", "ke", "dari", "tidak", "itu", "ini", "dengan", "untuk", "aku",
    "kamu", "saya", "dia", "mereka", "adalah", "akan", "sudah", "bisa", "ada", "pada",
    "dalam", "juga", "karena", "tapi", "jika", "saat", "lalu", "sangat", "lebih", "atau",
    "seperti", "hanya", "masih", "sudah", "bagai", "pun", "lah", "nya", "ku", "mu",
}

TAG_RE = re.compile(r"<[^>]+>")


def plain(text: str) -> str:
    return " ".join(TAG_RE.sub(" ", text).split())


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z']+", text.lower())


def finding(rule: str, severity: str, msg: str) -> dict:
    return {"rule": rule, "severity": severity, "msg": msg}


def check_paragraph(idx: int, src: str, dst: str, required_terms: list[tuple[str, str]],
                    src_sig: list[str], chapter_order: int, glossary,
                    is_heading: bool = False) -> list[dict]:
    """Kembalikan daftar temuan. severity: block | warn."""
    out: list[dict] = []
    if not dst.strip():
        return [finding("empty", "block", f"paragraf {idx}: kosong")]
    dst_plain = plain(dst)
    src_plain = plain(src)

    # 1. panjang wajar
    if len(src_plain) > 40:
        ratio = len(dst_plain) / max(1, len(src_plain))
        if ratio < 0.55:
            out.append(finding("length", "block",
                               f"paragraf {idx}: terlalu pendek ({ratio:.2f}× sumber)"))
        elif ratio > 2.0:
            out.append(finding("length", "block",
                               f"paragraf {idx}: terlalu panjang ({ratio:.2f}× sumber)"))

    # 2. tag utuh
    if src_sig and not is_heading:
        sig_dst = tag_signature(dst)
        if Counter(src_sig) != Counter(sig_dst):
            missing = Counter(src_sig) - Counter(sig_dst)
            extra = Counter(sig_dst) - Counter(src_sig)
            bits = []
            if missing:
                bits.append("hilang: " + ", ".join(f"{k}×{v}" for k, v in missing.items()))
            if extra:
                bits.append("berlebih: " + ", ".join(f"{k}×{v}" for k, v in extra.items()))
            out.append(finding("tags", "block",
                               f"paragraf {idx}: tag inline tidak utuh ({'; '.join(bits)})"))

    # 3. glosarium dipakai
    for en, id_text in required_terms:
        if not id_text:
            continue
        # Peka huruf besar hanya akan menghukum kapitalisasi (mis. "Overlord" sebagai
        # judul vs istilah "overlord"), bukan pilihan istilah. Yang diperiksa: istilah
        # baku itu dipakai, bukan bagaimana huruf pertamanya ditulis.
        if re.search(r"(?<![\w-])" + re.escape(id_text) + r"(?![\w-])", dst_plain,
                     re.IGNORECASE):
            continue
        out.append(finding("glossary", "block",
                           f"paragraf {idx}: istilah “{en}” wajib menjadi “{id_text}”, "
                           f"tidak ditemukan di hasil"))

    # 4. sisa bahasa Inggris
    toks = _tokens(dst_plain)
    en_hits = sum(1 for t in toks if t in EN_MARKERS)
    id_hits = sum(1 for t in toks if t in ID_MARKERS)
    if dst_plain.strip() == src_plain.strip() and len(src_plain) > 30:
        out.append(finding("untranslated", "block", f"paragraf {idx}: tidak berubah"))
    elif len(toks) >= 8 and en_hits >= 3 and en_hits > id_hits:
        out.append(finding("untranslated", "block",
                           f"paragraf {idx}: masih berbahasa Inggris "
                           f"({en_hits} kata fungsi Inggris vs {id_hits} Indonesia)"))

    # 5. tanda kutip dialog
    q_src = src_plain.count("“") + src_plain.count('"')
    q_dst = dst_plain.count("“") + dst_plain.count('"')
    if q_src and not q_dst:
        out.append(finding("quotes", "warn", f"paragraf {idx}: tanda kutip dialog hilang"))

    # 6. bocor istilah yang belum boleh muncul
    if glossary is not None:
        leaks = glossary.spoiler_hits(dst_plain, chapter_order)
        if leaks:
            out.append(finding("spoiler", "block",
                               f"paragraf {idx}: memakai istilah yang belum muncul di bab ini "
                               f"({', '.join(leaks)})"))
    return out


def feedback_text(findings: list[dict]) -> str:
    lines = [f"- {f['msg']}" for f in findings]
    lines.append("- Perbaiki tepat pada butir di atas. Jangan mengubah paragraf yang sudah benar.")
    return "\n".join(lines)


def summarize(findings: list[dict]) -> dict:
    return {
        "block": sum(1 for f in findings if f["severity"] == "block"),
        "warn": sum(1 for f in findings if f["severity"] == "warn"),
        "rules": sorted({f["rule"] for f in findings}),
    }
