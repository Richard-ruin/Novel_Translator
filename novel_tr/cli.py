"""Antarmuka baris perintah."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import SERIES_DIR, Settings
from .epub import describe_book
from .glossary import Glossary
from .pipeline import Pipeline, parse_selection, say
from .style import Style


def _book_row(p, code: str):
    code = str(code)
    m = code.lower().lstrip("v")
    try:
        volume = int(m)
    except ValueError:
        raise SystemExit(f"Kode volume tidak dikenal: {code} (contoh: v01 atau 1)")
    row = p.db.one("SELECT * FROM books WHERE series_id=? AND volume=?", (p.sid, volume))
    if row is None:
        raise SystemExit(f"Volume {code} belum di-ingest. Jalankan: ingest")
    return row


def _fmt_idr(value: float) -> str:
    return f"Rp{value:,.0f}".replace(",", ".")


def cmd_init(args) -> int:
    paths = SERIES_DIR / args.series
    from .style import scaffold_series
    created = scaffold_series(paths / "style.yaml", paths / "characters.yaml",
                              paths / "glossary.yaml", args.series)
    p = Pipeline(Settings.load(), args.series)
    for f in created:
        say(f"dibuat: {f}")
    if not created:
        say(f"konfigurasi {args.series} sudah ada di {paths}")
    say(p.status())
    return 0


def cmd_ingest(args) -> int:
    p = Pipeline(Settings.load(), args.series)
    targets: list[Path] = []
    for item in args.path:
        path = Path(item)
        if path.is_dir():
            targets.extend(sorted(path.glob("*.epub")))
        elif path.exists():
            targets.append(path)
        else:
            say(f"! tidak ditemukan: {path}")
    if not targets:
        raise SystemExit("Tidak ada EPUB untuk diproses.")
    for path in targets:
        info = p.ingest(path, args.volume, force=args.force)
        say(f"{info['code']}: {info['chapters']} bab baru, {info['reused']} sudah ada — "
            f"{info['title']}")
    say("")
    say(p.status())
    return 0


def cmd_inspect(args) -> int:
    say(f"Struktur teks: {args.path}")
    say(describe_book(Path(args.path)))
    return 0


def cmd_translate(args) -> int:
    settings = Settings.load()
    if not args.dry_run:
        settings.require_key()
    p = Pipeline(settings, args.series)

    if args.book:
        books = [_book_row(p, args.book)]
    else:
        books = p.db.q("SELECT * FROM books WHERE series_id=? ORDER BY volume", (p.sid,))
        if not books:
            raise SystemExit("Belum ada volume. Jalankan ingest dulu.")
        if args.volume_last:
            books = books[-1:]

    selection = parse_selection(args.chapters)
    grand = {"ok": 0, "cached": 0, "failed": 0, "retried": 0, "cost": 0.0,
             "tok_in": 0, "tok_out": 0, "est_usd": 0.0, "est_idr": 0.0}

    say(f"Seri {args.series} · model {settings.model_translate} · "
        f"{'DRY-RUN (tanpa panggilan API)' if args.dry_run else 'terjemahan nyata'}")
    try:
        for book in books:
            say(f"\n== {book['volume_code']} — {book['title']}")
            chapters = p.db.chapters(int(book["id"]))
            if selection:
                chapters = [c for c in chapters
                            if int(c["order_in_book"]) in selection]
            if not chapters:
                say("  (tidak ada bab yang dipilih)")
                continue
            for chapter in chapters:
                say(f"  [{chapter['label']}] {chapter['title_src'] or ''}"
                    f" · {chapter['chars_src']:,} karakter")
                stats = p.translate_chapter(
                    chapter, dry_run=args.dry_run, force=args.force,
                    retry_failed=args.retry_failed, limit=args.limit,
                    use_knowledge=not args.no_knowledge)
                if args.dry_run:
                    est = stats.get("estimate") or {}
                    grand["est_usd"] += est.get("cost_usd", 0.0)
                    grand["est_idr"] += est.get("cost_idr", 0.0)
                    grand["tok_in"] += est.get("tokens_in", 0)
                    grand["tok_out"] += est.get("tokens_out", 0)
                    say(f"    {stats['segments']} paragraf/{stats['chunks']} potongan · "
                        f"±{est.get('tokens_in', 0):,} token masuk · "
                        f"±{est.get('tokens_out', 0):,} keluar · "
                        f"${est.get('cost_usd', 0):.4f} "
                        f"({_fmt_idr(est.get('cost_idr', 0))})"
                        + (f" · {stats['cached']} sudah tersimpan" if stats["cached"] else ""))
                else:
                    grand["ok"] += stats["ok"]
                    grand["cached"] += stats["cached"]
                    grand["failed"] += stats["failed"]
                    grand["retried"] += stats["retried"]
                    grand["cost"] += stats["cost"]
                    grand["tok_in"] += stats["tokens_in"]
                    grand["tok_out"] += stats["tokens_out"]
                    say(f"    ok {stats['ok']} · tersimpan {stats['cached']} · "
                        f"gagal {stats['failed']} · ulang {stats['retried']} · "
                        f"${stats['cost']:.4f}")

            if not args.dry_run and not args.no_export:
                out = p.export_book(book)
                say(f"  EPUB: {out}")
                rev = p.write_review(book)
                say(f"  tinjauan: {rev}")
    except KeyboardInterrupt:
        say("\nDihentikan. Progres per paragraf sudah tersimpan — jalankan perintah yang "
            "sama untuk melanjutkan.")
        return 130

    say("")
    if args.dry_run:
        say(f"Perkiraan total: {grand['tok_in']:,} token masuk + "
            f"{grand['tok_out']:,} keluar · ${grand['est_usd']:.4f} "
            f"({_fmt_idr(grand['est_idr'])})")
        say(f"Tarif: {settings.price_label()}")
        say("Catatan: perkiraan ±15%, belum termasuk biaya ekstraksi memori, "
            "ringkasan bab, dan percobaan ulang.")
    else:
        say(f"Ringkas: {grand['ok']} paragraf baru, {grand['cached']} tersimpan, "
            f"{grand['failed']} gagal, {grand['retried']} diulang · "
            f"${grand['cost']:.4f} ({_fmt_idr(grand['cost'] * settings.usd_idr)})")
    say(p.status())
    return 0


def cmd_export(args) -> int:
    p = Pipeline(Settings.load(), args.series)
    books = [_book_row(p, args.book)] if args.book else p.db.q(
        "SELECT * FROM books WHERE series_id=? ORDER BY volume", (p.sid,))
    for book in books:
        out = p.export_book(book)
        rev = p.write_review(book)
        say(f"{book['volume_code']}: {out}\n           {rev}")
    return 0


def cmd_status(args) -> int:
    p = Pipeline(Settings.load(), args.series)
    say(p.status())
    rows = p.db.q("SELECT * FROM knowledge WHERE series_id=? ORDER BY chapter_order", (p.sid,))
    if rows:
        say(f"\nMemori cerita: {len(rows)} catatan, "
            f"{sum(1 for r in rows if r['valid_to'])} sudah digantikan")
    return 0


def cmd_knowledge(args) -> int:
    p = Pipeline(Settings.load(), args.series)
    upto = args.upto if args.upto is not None else 10 ** 6
    rows = p.db.q(
        "SELECT * FROM knowledge WHERE series_id=? AND chapter_order<=? ORDER BY chapter_order",
        (p.sid, upto))
    if not rows:
        say("Belum ada catatan. Jalankan translate (ekstraksi berjalan otomatis).")
        return 0
    cur = None
    for r in rows:
        if r["chapter_order"] != cur:
            cur = r["chapter_order"]
            say(f"\n[{r['chapter_label'] or cur}]")
        flag = " (diganti)" if r["valid_to"] else ""
        say(f"  {r['category']:<9} {r['subject']} · {r['attribute']}: {r['value']}{flag}")
    return 0


def cmd_glossary(args) -> int:
    p = Pipeline(Settings.load(), args.series)
    gl: Glossary = p.glossary
    if args.action == "list":
        if not gl.terms:
            say("Glosarium kosong. Jalankan translate dulu, atau edit glossary.yaml manual.")
            return 0
        for t in sorted(gl.terms, key=lambda x: x.en.lower()):
            alias = f" (alias: {', '.join(t.aliases)})" if t.aliases else ""
            lock = "" if t.locked else "  [tidak dipaksa]"
            reveal = f"  [muncul bab {t.reveal_chapter}]" if t.reveal_chapter else ""
            say(f"{t.en} → {t.id_text}{alias}{lock}{reveal}")
        say(f"\n{len(gl.terms)} istilah · {gl.source_path}")
        return 0
    if args.action == "merge":
        rows = p.db.proposals(p.sid)
        if not rows:
            say("Tidak ada usulan baru.")
            return 0
        payload = [{"en": r["en"], "id_text": r["id_text"], "kind": r["kind"],
                    "aliases": json.loads(r["aliases"] or "[]")} for r in rows]
        added, skipped = gl.merge_candidates(payload)
        gl.save(p.paths.glossary)
        for r in rows:
            p.db.mark_proposal(int(r["id"]), "merged")
        say(f"{added} istilah digabung ke {p.paths.glossary} ({skipped} dilewati karena "
            f"sudah ada).")
        say("Perubahan berlaku untuk bab berikutnya saat translate dijalankan lagi.")
        return 0
    if args.action == "check":
        problems = 0
        seen: dict[str, str] = {}
        for t in gl.terms:
            for form in t.forms:
                key = form.lower()
                if key in seen and seen[key] != t.id_text:
                    say(f"! “{form}” dipetakan ke dua terjemahan berbeda: "
                        f"“{seen[key]}” dan “{t.id_text}”")
                    problems += 1
                seen[key] = t.id_text
            if not t.id_text.strip():
                say(f"! “{t.en}” tidak punya terjemahan")
                problems += 1
        say(f"{len(gl.terms)} istilah, {problems} masalah." if problems
            else f"{len(gl.terms)} istilah, tidak ada konflik.")
        return 0
    raise SystemExit("aksi tidak dikenal")


def cmd_profiles(args) -> int:
    p = Pipeline(Settings.load(), args.series)
    if args.action == "sync":
        added = p.sync_profiles(args.upto)
        if added:
            say(f"{len(added)} tokoh ditambahkan ke {p.paths.characters}:")
            say("  " + ", ".join(added))
            say("Edit kata ganti, sapaan, dan tingkat kesopanannya di file itu.")
        else:
            say("Tidak ada tokoh baru.")
        return 0
    if args.action == "list":
        for name, prof in sorted(p.style.characters.items()):
            say(f"{name}: {prof.first_person}/{prof.second_person} ({prof.politeness}) "
                f"{'— ' + prof.voice if prof.voice else ''}")
        say(f"\n{len(p.style.characters)} profil · {p.paths.characters}")
        return 0
    if args.action == "show":
        say(p.style.style_block())
        say("")
        say(p.style.honorific_block())
        return 0
    raise SystemExit("aksi tidak dikenal")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="novel-tr",
        description="Penerjemah novel EN→ID dengan glosarium terkunci, memori cerita "
                    "berbatas spoiler, dan pemeriksaan otomatis.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def series_arg(sp):
        sp.add_argument("--series", required=True, help="nama seri, mis. Overlord")

    ap_init = sub.add_parser("init", help="buat berkas konfigurasi seri")
    series_arg(ap_init)
    ap_init.set_defaults(func=cmd_init)

    ap_in = sub.add_parser("ingest", help="daftarkan EPUB ke basis data")
    series_arg(ap_in)
    ap_in.add_argument("path", nargs="+", help="satu atau beberapa .epub, atau folder")
    ap_in.add_argument("--volume", type=int, default=None, help="nomor volume paksa")
    ap_in.add_argument("--force", action="store_true", help="ingest ulang meski sudah ada")
    ap_in.set_defaults(func=cmd_ingest)

    ap_tr = sub.add_parser("translate", help="terjemahkan (bisa dilanjutkan)")
    series_arg(ap_tr)
    ap_tr.add_argument("--book", help="kode volume, mis. v01")
    ap_tr.add_argument("--chapters", help="pilihan bab di dalam volume, mis. 1-3,5")
    ap_tr.add_argument("--dry-run", action="store_true", help="perkirakan token & biaya saja")
    ap_tr.add_argument("--force", action="store_true", help="abaikan cache, terjemahkan ulang")
    ap_tr.add_argument("--retry-failed", action="store_true",
                       help="coba lagi paragraf yang sebelumnya gagal")
    ap_tr.add_argument("--limit", type=int, default=None,
                       help="batasi jumlah paragraf per bab (untuk uji coba murah)")
    ap_tr.add_argument("--no-knowledge", action="store_true",
                       help="lewati ekstraksi memori cerita")
    ap_tr.add_argument("--no-export", action="store_true", help="jangan bikin EPUB di akhir")
    ap_tr.add_argument("--volume-last", action="store_true", help="hanya volume terakhir")
    ap_tr.set_defaults(func=cmd_translate)

    ap_ex = sub.add_parser("export", help="bangun ulang EPUB dari hasil tersimpan")
    series_arg(ap_ex)
    ap_ex.add_argument("--book", default=None)
    ap_ex.set_defaults(func=cmd_export)

    ap_st = sub.add_parser("status", help="progres terjemahan")
    series_arg(ap_st)
    ap_st.set_defaults(func=cmd_status)

    ap_kn = sub.add_parser("knowledge", help="lihat memori cerita")
    series_arg(ap_kn)
    ap_kn.add_argument("--upto", type=int, default=None,
                       help="hanya fakta yang terlihat sampai bab global ini")
    ap_kn.set_defaults(func=cmd_knowledge)

    ap_gl = sub.add_parser("glossary", help="kelola glosarium")
    series_arg(ap_gl)
    ap_gl.add_argument("action", choices=["list", "merge", "check"])
    ap_gl.set_defaults(func=cmd_glossary)

    ap_pr = sub.add_parser("profiles", help="profil gaya bicara tokoh")
    series_arg(ap_pr)
    ap_pr.add_argument("action", choices=["sync", "list", "show"])
    ap_pr.add_argument("--upto", type=int, default=None)
    ap_pr.set_defaults(func=cmd_profiles)

    ap_isp = sub.add_parser("inspect", help="lihat struktur teks sebuah EPUB")
    ap_isp.add_argument("path")
    ap_isp.set_defaults(func=cmd_inspect)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except SystemExit:
        raise
    except KeyboardInterrupt:
        say("\nDibatalkan. Progres yang sudah tersimpan tetap aman.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
