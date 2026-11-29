"""Hitung ulang kunci cache (`translations.prompt_hash`) tanpa memanggil API.

Dipakai hanya ketika skema kunci berubah: teks sumber tidak diubah, jadi hasil lama
tetap sah dan tidak perlu dibayar ulang. Kunci baru mengikuti aturan per paragraf
(teks + gaya seri + istilah glosarium yang muncul di paragraf itu + susunan potongan).

Jalankan: .venv/Scripts/python.exe scripts/rehash.py --series Overlord
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novel_tr.config import Settings
from novel_tr.pipeline import Pipeline
from novel_tr.prompts import segment_hash


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--series", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    s = Settings.load()
    p = Pipeline(s, args.series)
    style_h = p.style.hash()
    budget = int(p.style.tokens.get("chunk_chars", s.chunk_chars))
    updated = 0
    for book in p.db.q("SELECT * FROM books WHERE series_id=? ORDER BY volume", (p.sid,)):
        for ch in p.db.chapters(int(book["id"])):
            segs = p.db.segments(int(ch["id"]))
            for chunk in p.chunk_segments(segs, budget):
                ids = [int(x["id"]) for x in chunk]
                for seg in chunk:
                    row = p.db.translation(int(seg["id"]))
                    if row is None:
                        continue
                    terms = [[t.en, t.id_text, sorted(t.aliases)]
                             for t in p.glossary.matches(str(seg["src_text"])) if t.locked]
                    h = segment_hash(str(seg["src_text"]), style_h, terms, ids)
                    if h != row["prompt_hash"]:
                        updated += 1
                        if not args.dry_run:
                            p.db.conn.execute(
                                "UPDATE translations SET prompt_hash=? WHERE segment_id=?",
                                (h, int(seg["id"])))
            p.db.commit()
        print(f"  {book['volume_code']}: selesai")
    print(f"{updated} kunci diperbarui" + (" (dry-run, tidak ditulis)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
