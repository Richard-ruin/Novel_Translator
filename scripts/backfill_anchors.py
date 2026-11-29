"""Isi ulang kolom `segments.anchors` untuk basis data yang dibuat sebelum
penanda halaman didukung. Tidak menyentuh terjemahan yang sudah ada.

Jalankan: .venv/Scripts/python.exe scripts/backfill_anchors.py --series Overlord
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novel_tr.config import Settings
from novel_tr.db import Db
from novel_tr.epub import EpubBook


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--series", required=True)
    args = ap.parse_args()
    s = Settings.load()
    db = Db(s.db_path)
    sid = db.series_id(args.series, create=False)
    if sid is None:
        raise SystemExit("seri belum terdaftar")
    updated = 0
    for book in db.q("SELECT * FROM books WHERE series_id=?", (sid,)):
        with EpubBook(book["source_path"]) as epub:
            for ch in db.chapters(int(book["id"])):
                doc = epub.parse_doc(ch["href"])
                segs = db.segments(int(ch["id"]))
                if len(segs) != len(doc.paragraphs):
                    print(f"  ! {ch['label']}: jumlah paragraf berbeda "
                          f"({len(segs)} vs {len(doc.paragraphs)}), dilewati")
                    continue
                for seg, para in zip(segs, doc.paragraphs):
                    payload = json.dumps([list(a) for a in para.anchors])
                    if payload != (seg["anchors"] or "[]"):
                        db.conn.execute("UPDATE segments SET anchors=? WHERE id=?",
                                        (payload, int(seg["id"])))
                        updated += 1
        db.commit()
        print(f"  {book['volume_code']}: selesai")
    print(f"{updated} paragraf diperbarui")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
