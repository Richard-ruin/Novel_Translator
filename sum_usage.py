"""Jumlahkan usage_log.jsonl per model, router, dan peran.

Contoh:
  python sum_usage.py
  python sum_usage.py --log usage_log.jsonl --json
  python sum_usage.py --since 2026-11-20
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from novel_tr.config import Settings  # noqa: E402
from novel_tr.usage_log import aggregate, format_table, read_records  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default="", help="path usage_log.jsonl")
    ap.add_argument("--db", default="", help="bandingkan dengan tabel usage di SQLite")
    ap.add_argument("--since", default="", help="hanya record dengan ts >= nilai ini")
    ap.add_argument("--json", action="store_true", help="keluarkan JSON")
    args = ap.parse_args()

    settings = Settings.load()
    log_path = Path(args.log or settings.usage_log_path)
    records = read_records(log_path)
    if args.since:
        records = [r for r in records if str(r.get("ts", "")) >= args.since]

    if not records:
        print(f"belum ada catatan di {log_path}")
        return 1

    agg = aggregate(records)
    if args.json:
        print(json.dumps(agg, ensure_ascii=False, indent=1))
        return 0

    print(f"log: {log_path} ({len(records):,} baris percobaan)")
    print()
    print(format_table("ringkasan total", {"total": agg["total"]}))
    print()
    print(format_table("per model", agg["by_model"]))
    print()
    print(format_table("per router", agg["by_router"]))
    print()
    print(format_table("per peran", agg["by_role"]))

    total = agg["total"]
    print()
    print(f"percobaan ulang (hidden retries): {total['retried_calls']:,} panggilan "
          f"punya >1 percobaan; {total['failed_attempts']:,} percobaan gagal")
    if total["estimated_attempts"]:
        print(f"percobaan tanpa usage dari router (estimasi lokal): "
              f"{total['estimated_attempts']:,}")
    if total["usage_mismatch_attempts"]:
        print(f"percobaan dengan total_tokens != prompt+completion: "
              f"{total['usage_mismatch_attempts']:,}")

    db_path = Path(args.db or settings.db_path)
    if db_path.exists():
        try:
            conn = sqlite3.connect(str(db_path))
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(tokens_in),0), COALESCE(SUM(tokens_out),0),"
                " COALESCE(SUM(cost),0) FROM usage").fetchone()
        except sqlite3.Error:
            row = None
        if row:
            print()
            print(f"pembanding DB ({db_path.name}) — hanya percobaan sukses yang dicatat:")
            print(f"  baris {row[0]:,} · masuk {int(row[1]):,} · keluar {int(row[2]):,} · "
                  f"${float(row[3]):.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
