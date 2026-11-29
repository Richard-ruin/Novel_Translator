"""Perbaikan terarah pada bab tertentu: terjemahkan ulang sebagian paragraf, atau
mode edit yang HANYA menyunting kata ganti kami/kita.

Contoh:
  # terjemahkan ulang hanya paragraf 52 dan 53
  python scripts/retranslate_pronouns.py --series Overlord --chapter "v01-Bab 2" --paragraphs 52

  # mode edit pronomina saja (tanpa menerjemahkan ulang utuh)
  python scripts/retranslate_pronouns.py --series Overlord --chapter "v01-Bab 4" --mode edit

Seleksi bawaan (tanpa --paragraphs): paragraf yang sumbernya memuat
we/us/our/ours/let's DAN terjemahannya memuat "kami".
Hanya paragraf sasaran yang pernah ditulis; paragraf lain dalam potongan hanya konteks.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novel_tr import qc  # noqa: E402
from novel_tr.config import Settings  # noqa: E402
from novel_tr.epub import tag_signature  # noqa: E402
from novel_tr.llm import parse_json_loose  # noqa: E402
from novel_tr.pipeline import Pipeline  # noqa: E402
from novel_tr.prompts import build_translate_prompt  # noqa: E402
from novel_tr.style import PRONOUN_RULE  # noqa: E402

WE = re.compile(r"\b(we|us|our|ours|let's)\b", re.IGNORECASE)
KAMI = re.compile(r"\bkami\b", re.IGNORECASE)
KITA = re.compile(r"\bkita\b", re.IGNORECASE)
PRONOUN = re.compile(r"\b(kita|kami)\b", re.IGNORECASE)
MARK = "\u0001PRON\u0001"

SYSTEM_EDIT = """Anda editor terjemahan novel Inggris → Indonesia.
Tugas Anda HANYA membetulkan kata ganti orang pertama jamak: "kami" (lawan bicara TIDAK
termasuk) versus "kita" (lawan bicara termasuk). Tidak ada tugas lain.

""" + PRONOUN_RULE + """

KELUARAN
Balas HANYA JSON: {"text":"<paragraf hasil sunting>"}
- Kembalikan paragraf PERSIS sama, karakter demi karakter, kecuali kata kami/kita yang salah.
- Jangan mengubah ejaan, pilihan kata, tanda baca, tag inline (<em>, <span>, <a href>,
  <img/>), urutan kalimat, atau jumlah paragraf.
- Bila kata gantinya sudah benar, kembalikan paragraf apa adanya tanpa perubahan."""


def flat(text: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(text)).split())


def mask_pronouns(text: str) -> str:
    """Ganti semua kami/kita dengan penanda, supaya bisa dibandingkan murni."""
    return PRONOUN.sub(MARK, str(text))


def pronouns(text: str) -> list[str]:
    return [m.lower() for m in PRONOUN.findall(str(text))]


def pick_chapter(p, args):
    book = p.db.one("SELECT * FROM books WHERE series_id=? AND volume=1", (p.sid,))
    for ch in p.db.chapters(int(book["id"])):
        if args.chapter == ch["label"] or args.chapter == str(ch["order_in_book"]):
            return ch
    raise SystemExit(f"bab tidak ditemukan: {args.chapter}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--series", required=True)
    ap.add_argument("--chapter", required=True,
                    help="label bab (mis. v01-Bab 2) atau urutan dalam volume (mis. 3)")
    ap.add_argument("--mode", choices=["retranslate", "edit"], default="retranslate")
    ap.add_argument("--paragraphs", default="",
                    help="daftar nomor paragraf (ord), mis. 52 atau 52,53")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    p = Pipeline(Settings.load(), args.series)
    chapter = pick_chapter(p, args)
    order = int(chapter["global_order"])
    segs = p.db.segments(int(chapter["id"]))
    budget = int(p.style.tokens.get("chunk_chars", p.s.chunk_chars))

    wanted = {int(x) for x in re.findall(r"\d+", args.paragraphs)}
    if wanted:
        targets = [s for s in segs if int(s["ord"]) in wanted]
        absent = wanted - {int(s["ord"]) for s in targets}
        if absent:
            raise SystemExit(f"paragraf tidak ada di bab ini: {sorted(absent)}")
    else:
        targets = []
        for s in segs:
            tr = p.db.translation(int(s["id"]))
            if tr is None or tr["status"] != "ok":
                continue
            if WE.search(flat(s["src_text"])) and KAMI.search(flat(tr["dst_text"])):
                targets.append(s)
    if not targets:
        print("tidak ada paragraf sasaran")
        return 0
    target_ids = {int(s["id"]) for s in targets}
    print(f"{chapter['label']}: {len(targets)} paragraf sasaran dari {len(segs)} paragraf "
          f"(mode {args.mode})")

    rows_out: list[dict] = []
    est_in = est_out = 0
    calls = 0

    if args.mode == "edit":
        position = {int(s["id"]): i for i, s in enumerate(segs)}
        for seg in targets:
            i = position[int(seg["id"])]
            old = str(p.db.translation(int(seg["id"]))["dst_text"])
            ctx = []
            for prev in segs[max(0, i - 2):i]:
                ptr = p.db.translation(int(prev["id"]))
                if ptr and ptr["dst_text"]:
                    ctx.append(f"EN: {prev['src_text']}\nID: {ptr['dst_text']}")
            user = ("[KONTEKS SEBELUMNYA]\n" + ("\n\n".join(ctx) if ctx else "(awal bab)")
                    + f"\n\n[PARAGRAF SUMBER]\n{seg['src_text']}"
                    + f"\n\n[TERJEMAHAN SEKARANG]\n{old}"
                    + '\n\nBalas JSON: {"text":"…"}')
            est_in += int(len(SYSTEM_EDIT + user) / 3.6)
            est_out += int(len(old) / 3.4)
            calls += 1
            if args.dry_run:
                continue
            raw = p.llm.chat(SYSTEM_EDIT, user, model=p.s.model_translate,
                             temperature=0.0, max_tokens=max(600, int(len(old) / 2)),
                             json_mode=True, role="edit", ref=f"{chapter['label']}#{seg['ord']}")
            try:
                new = str(parse_json_loose(raw).get("text") or "")
            except Exception:
                new = ""
            status = "ditolak: keluaran bukan JSON"
            if new.strip():
                if mask_pronouns(new) != mask_pronouns(old):
                    status = "ditolak: ada perubahan selain kami/kita"
                elif tag_signature(new) != tag_signature(old):
                    status = "ditolak: tag inline berubah"
                elif new == old:
                    status = "tidak berubah"
                else:
                    p.db.save_translation(int(seg["id"]), p.db.translation(int(seg["id"]))["prompt_hash"],
                                          new, "ok", [], p.s.model_translate, 1, 0, 0, 0.0)
                    status = "diterima"
            rows_out.append({"ord": int(seg["ord"]), "src": flat(seg["src_text"]),
                             "old": old, "new": new if status == "diterima" or status == "tidak berubah" else old,
                             "raw_new": new, "status": status,
                             "pron_before": pronouns(old), "pron_after": pronouns(new)})
            print(f"  par {seg['ord']}: {status}")
    else:
        pos = 0
        for chunk in p.chunk_segments(segs, budget):
            start, pos = pos, pos + len(chunk)
            in_chunk = [s for s in chunk if int(s["id"]) in target_ids]
            if not in_chunk:
                continue
            text = "\n".join(str(s["src_text"]) for s in chunk)
            facts, sums, dig, prev = p._context(segs, start, chapter, text)
            payload = [{"id": i + 1, "text": s["src_text"]} for i, s in enumerate(chunk)]
            system, user = build_translate_prompt(p.style, p.glossary, payload, facts, sums,
                                                  dig, prev, order, "", p.style.tokens,
                                                  max_prompt_tokens=int(p.style.tokens.get(
                                                      "max_prompt_tokens", p.s.max_prompt_tokens)))
            hashes = {int(s["id"]): h for s, h in zip(chunk, p._chunk_hashes(chunk))}
            est_in += int(len(system + user) / 3.6)
            est_out += int(sum(len(str(s["src_text"])) for s in chunk) / 3.4)
            print(f"  potongan {start + 1}-{start + len(chunk)}: {len(in_chunk)} sasaran, "
                  f"{len(chunk) - len(in_chunk)} paragraf konteks")
            if args.dry_run:
                continue
            calls += 1
            texts = p._call(system, user, len(chunk), ref=f"{chapter['label']}#r{start + 1}")
            attempt = 0
            while True:
                done, redo = [], []
                for i, seg in enumerate(chunk):
                    if int(seg["id"]) not in target_ids:
                        continue
                    dst = texts.get(i + 1, "")
                    findings = p._check(seg, dst, order)
                    blocked = [f for f in findings if f["severity"] == "block"]
                    if blocked and attempt < p.s.qc_retries:
                        redo.append((seg, findings))
                    else:
                        done.append((seg, dst, findings, bool(blocked)))
                for seg, dst, findings, is_fail in done:
                    old = p.db.translation(int(seg["id"]))["dst_text"]
                    if is_fail or not dst.strip():
                        rows_out.append({"ord": int(seg["ord"]), "src": flat(seg["src_text"]),
                                         "old": old, "new": old, "raw_new": dst,
                                         "status": "ditolak: gagal QC",
                                         "pron_before": pronouns(old), "pron_after": pronouns(old)})
                        continue
                    p.db.save_translation(int(seg["id"]), hashes[int(seg["id"])], dst, "ok",
                                          findings, p.s.model_translate, attempt + 1, 0, 0, 0.0)
                    rows_out.append({"ord": int(seg["ord"]), "src": flat(seg["src_text"]),
                                     "old": old, "new": dst, "raw_new": dst,
                                     "status": "diterima" if dst != old else "tidak berubah",
                                     "pron_before": pronouns(old), "pron_after": pronouns(dst)})
                if not redo:
                    break
                attempt += 1
                feedback = qc.feedback_text([f for _, fs in redo for f in fs
                                             if f["severity"] == "block"])
                system, user = build_translate_prompt(p.style, p.glossary, payload, facts, sums,
                                                      dig, prev, order, feedback, p.style.tokens,
                                                      max_prompt_tokens=int(p.style.tokens.get(
                                                          "max_prompt_tokens", p.s.max_prompt_tokens)))
                calls += 1
                texts = p._call(system, user, len(chunk),
                                ref=f"{chapter['label']}#r{start + 1}x{attempt}")

    cost = p.s.cost(est_in, est_out)
    if args.dry_run:
        print(f"\nperkiraan: {calls} panggilan · {est_in:,} token masuk + {est_out:,} keluar "
              f"= ${cost:.4f} (≈ Rp{cost * p.s.usd_idr:,.0f})")
        return 0

    accepted = [r for r in rows_out if r["status"] == "diterima"]
    same = [r for r in rows_out if r["status"] == "tidak berubah"]
    rejected = [r for r in rows_out if r["status"].startswith("ditolak")]
    flipped = [r for r in accepted if "kami" in r["pron_before"] and "kami" not in r["pron_after"]]
    print(f"\n{len(rows_out)} sasaran · diterima {len(accepted)} · tidak berubah {len(same)} · "
          f"ditolak {len(rejected)} · kami→kita {len(flipped)}")
    if args.out:
        Path(args.out).write_text(json.dumps(rows_out, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
        print(f"rincian: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
