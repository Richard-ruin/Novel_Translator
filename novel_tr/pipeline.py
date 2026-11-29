"""Orkestrasi: ingest EPUB → memori cerita → terjemahan per paragraf → QC → ekspor."""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import qc
from .config import Settings
from .db import Db, now
from .epub import EpubBook, pack_epub, render_doc
from .epub import _norm_title
from .glossary import Glossary
from .knowledge import (build_knowledge, summarize_chapter, sync_profiles, update_digest)
from .llm import Llm, LlmError, parse_json_loose
from .prompts import (build_translate_prompt, prompt_hash, render_facts,
                      render_summaries, segment_hash, select_facts)
from .style import Style, scaffold_series

VOLUME_RE = re.compile(r"\bv(?:ol(?:ume)?)?[\s._-]*(\d{1,2})\b", re.IGNORECASE)
CHAPTER_NO_RE = re.compile(r"chapter\s+(\d+)", re.IGNORECASE)
FLAT_RE = re.compile(r"<[^>]+>")


def say(msg: str = "") -> None:
    print(msg, flush=True)


def detect_kind(href: str, title: str) -> str:
    low = (href + " " + title).lower()
    if "prologue" in low:
        return "prologue"
    if "epilogue" in low:
        return "epilogue"
    if "afterword" in low:
        return "afterword"
    if "appendix" in low:
        return "appendix"
    return "chapter"


def short_label(kind: str, title: str) -> str:
    if kind == "prologue":
        return "Prolog"
    if kind == "epilogue":
        return "Epilog"
    if kind == "afterword":
        return "Kata Penutup"
    m = CHAPTER_NO_RE.search(title or "")
    if m:
        return f"Bab {m.group(1)}"
    return (title or "Bab")[:28]


def parse_selection(spec):
    if not spec:
        return None
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return sorted(set(out))


class Pipeline:
    def __init__(self, settings: Settings, series: str):
        self.s = settings
        self.series = series
        self.db = Db(settings.db_path)
        sid = self.db.series_id(series)
        assert sid is not None
        self.sid = sid
        self.paths = settings.series_paths(series)
        scaffold_series(self.paths.style, self.paths.characters, self.paths.glossary, series)
        self.glossary = Glossary.load(self.paths.glossary, series)
        self.style = Style.load(self.paths.style, self.paths.characters, series)
        self.llm = Llm(settings, self.db)

    # ==================================================================
    # 1. Ingest
    # ==================================================================
    def ingest(self, epub_path: Path, volume=None, force: bool = False) -> dict:
        epub_path = Path(epub_path)
        if volume is None:
            m = VOLUME_RE.search(epub_path.stem)
            volume = int(m.group(1)) if m else 1
        code = f"v{int(volume):02d}"
        with EpubBook(epub_path) as book:
            title = book.meta.get("title") or epub_path.stem
            book_id = self.db.upsert_book(self.sid, volume, code, title, str(epub_path))
            added = reused = order = 0
            for doc in book.spine_docs():
                if doc["skip"]:
                    continue
                parsed = book.parse_doc(doc["href"])
                if parsed.chars < 200:
                    continue
                existing = self.db.one(
                    "SELECT id FROM chapters WHERE book_id=? AND href=?",
                    (book_id, doc["href"]))
                if existing and not force:
                    order += 1
                    reused += 1
                    continue
                kind = detect_kind(doc["href"], doc["title"])
                heading = next((p.plain for p in parsed.paragraphs if p.kind == "heading"),
                               doc["title"] or doc["href"])
                order += 1
                gorder = self.db.next_global_order()
                cid = self.db.add_chapter(
                    book_id=book_id, global_order=gorder, order_in_book=order,
                    href=doc["href"], title_src=heading, kind=kind,
                    chars_src=parsed.chars)
                self.db.conn.execute(
                    "UPDATE chapters SET label=? WHERE id=?",
                    (f"{code}-{short_label(kind, heading)}", cid))
                for i, para in enumerate(parsed.paragraphs, start=1):
                    self.db.add_segment(
                        chapter_id=cid, ord=i, path=json.dumps(list(para.path)),
                        tag=para.tag, cls=para.cls, kind=para.kind,
                        src_text=para.src_text, tag_sig=json.dumps(list(para.tag_sig)),
                        anchors=json.dumps([list(a) for a in para.anchors]),
                        chars_src=len(para.plain))
                self.db.commit()
                added += 1
            return {"volume": int(volume), "book_id": book_id, "code": code,
                    "chapters": added, "reused": reused, "title": title}

    # ==================================================================
    # 2. Pemotongan & konteks
    # ==================================================================
    @staticmethod
    def chunk_segments(segments, budget_chars: int):
        chunks = []
        cur = []
        size = 0
        for seg in segments:
            n = len(str(seg["src_text"]))
            if cur and size + n > budget_chars:
                chunks.append(cur)
                cur, size = [], 0
            cur.append(seg)
            size += n
        if cur:
            chunks.append(cur)
        return chunks

    def _context(self, segments, start: int, chapter, chunk_text: str):
        budget = self.style.tokens
        facts = self.db.facts_visible(self.sid, int(chapter["global_order"]))
        rows = select_facts(facts, chunk_text, int(budget.get("max_fact_lines", 60)))
        sums = self.db.summaries_before(int(chapter["global_order"]),
                                        int(budget.get("prev_paragraphs", 2)) + 1)
        digest_row = self.db.digest(self.sid)
        digest = ""
        if digest_row and int(digest_row["upto_chapter"]) < int(chapter["global_order"]):
            digest = str(digest_row["text"])
        prev_n = int(budget.get("prev_paragraphs", 2))
        prev_lines = []
        for seg in segments[max(0, start - prev_n):start]:
            row = self.db.translation(int(seg["id"]))
            if row and row["dst_text"]:
                prev_lines.append(FLAT_RE.sub("", str(row["dst_text"])).strip())
        return render_facts(rows), render_summaries(sums), digest, "\n".join(prev_lines)

    # ==================================================================
    # 3. Panggilan model
    # ==================================================================
    def _call(self, system: str, user: str, expected: int, ref: str = ""):
        try:
            raw = self.llm.chat(
                system, user, model=self.s.model_translate,
                temperature=self.s.temperature,
                max_tokens=max(1200, int(len(user) / 2)), json_mode=True,
                role="translate", ref=ref)
        except LlmError as exc:
            say(f"    ! panggilan gagal: {exc}")
            return {}
        try:
            data = parse_json_loose(raw)
        except LlmError:
            if expected == 1:
                return {1: re.sub(r"^```\w*\s*|```$", "", raw).strip()}
            say("    ! keluaran bukan JSON; potongan ini diulang")
            return {}
        items = data.get("translations")
        if not isinstance(items, list):
            items = data.get("data") if isinstance(data.get("data"), list) else []
        out = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                out[int(item.get("id"))] = str(item.get("text") or "")
            except (TypeError, ValueError):
                continue
        return out

    def _chunk_hashes(self, chunk) -> list[str]:
        style_h = self.style.hash()
        ids = [int(s["id"]) for s in chunk]
        out = []
        for seg in chunk:
            terms = [[t.en, t.id_text, sorted(t.aliases)]
                     for t in self.glossary.matches(str(seg["src_text"])) if t.locked]
            out.append(segment_hash(str(seg["src_text"]), style_h, terms, ids))
        return out

    def _check(self, seg, dst: str, order: int):
        terms = self.glossary.required_terms(str(seg["src_text"]), order)
        src_sig = json.loads(seg["tag_sig"] or "[]")
        return qc.check_paragraph(int(seg["ord"]), str(seg["src_text"]), dst, terms,
                                  src_sig, order, self.glossary,
                                  is_heading=(seg["kind"] == "heading"))

    # ==================================================================
    # 4. Terjemahan satu bab
    # ==================================================================
    def translate_chapter(self, chapter, dry_run: bool = False, force: bool = False,
                          retry_failed: bool = False, limit=None,
                          use_knowledge: bool = True) -> dict:
        cid = int(chapter["id"])
        order = int(chapter["global_order"])
        label = chapter["label"] or f"bab {order}"
        segments = self.db.segments(cid)
        if limit:
            segments = segments[:limit]
        if not segments:
            return {"label": label, "segments": 0, "ok": 0, "cached": 0, "failed": 0,
                    "cost": 0.0, "skipped": True}
        if dry_run and use_knowledge:
            pending = [s for s in segments if self.db.translation(int(s["id"])) is None]
            if pending:
                say("  (dry-run: memori cerita belum dibangun untuk bab ini, "
                    "jadi perkiraan belum termasuk fakta baru)")

        src_text = "\n\n".join(str(s["src_text"]) for s in segments)
        if use_knowledge and not dry_run:
            try:
                info = build_knowledge(self.llm, self.db, self.sid, chapter, src_text,
                                       glossary=self.glossary)
                if not info["skipped"]:
                    say(f"  memori: +{info['facts']} fakta, {info['superseded']} fakta "
                        f"diganti, {info['terms']} usulan istilah")
            except LlmError as exc:
                say(f"  ! ekstraksi memori gagal ({exc}); lanjut tanpa fakta baru")

        budget = int(self.style.tokens.get("chunk_chars", self.s.chunk_chars))
        chunks = self.chunk_segments(segments, budget)
        stats = {"label": label, "segments": len(segments), "chunks": len(chunks),
                 "ok": 0, "cached": 0, "failed": 0, "retried": 0, "skipped": False,
                 "tokens_in": 0, "tokens_out": 0, "cost": 0.0, "estimate": None}
        u0 = (self.llm.usage.tokens_in, self.llm.usage.tokens_out, self.llm.usage.cost)
        est_in = est_out = 0
        pos = 0

        for chunk in chunks:
            start = pos
            pos += len(chunk)
            chunk_text = "\n".join(str(s["src_text"]) for s in chunk)
            facts_block, sums_block, digest_block, prev_block = self._context(
                segments, start, chapter, chunk_text)

            def build(subset, feedback=""):
                payload = [{"id": i + 1, "text": s["src_text"]} for i, s in enumerate(subset)]
                system, user = build_translate_prompt(
                    self.style, self.glossary, payload, facts_block, sums_block,
                    digest_block, prev_block, order, feedback, self.style.tokens,
                    max_prompt_tokens=int(self.style.tokens.get(
                        "max_prompt_tokens", self.s.max_prompt_tokens)))
                return system, user, payload

            system, user, payload = build(chunk)
            hashes = self._chunk_hashes(chunk)

            rows = [self.db.translation(int(s["id"])) for s in chunk]
            done = all(
                r is not None and r["prompt_hash"] == hashes[i] and
                (r["status"] == "ok" or r["status"] == "skipped" or
                 (r["status"] == "failed" and not retry_failed))
                for i, r in enumerate(rows)) and not force

            if dry_run:
                est_in += int(len(system + user) / 3.6)
                est_out += int(sum(len(str(s["src_text"])) for s in chunk) / 3.4)
                stats["cached"] += sum(
                    1 for i, r in enumerate(rows)
                    if r is not None and r["prompt_hash"] == hashes[i])
                continue
            if done:
                stats["cached"] += len(chunk)
                continue

            texts = self._call(system, user, len(chunk), ref=f"{label}#{start + 1}")
            remaining = list(chunk)
            attempt = 0
            while True:
                keep, redo = [], []
                for i, seg in enumerate(remaining):
                    dst = texts.get(i + 1, "")
                    findings = self._check(seg, dst, order)
                    blocked = [f for f in findings if f["severity"] == "block"]
                    if blocked and attempt < self.s.qc_retries:
                        redo.append((seg, findings))
                    else:
                        keep.append((seg, dst, findings, bool(blocked)))
                for seg, dst, findings, is_fail in keep:
                    self.db.save_translation(
                        int(seg["id"]), hashes[chunk.index(seg)],
                        str(seg["src_text"]) if is_fail else dst,
                        "failed" if is_fail else "ok", findings, self.s.model_translate,
                        attempt + 1, 0, 0, 0.0)
                    stats["failed" if is_fail else "ok"] += 1
                if not redo:
                    break
                attempt += 1
                stats["retried"] += len(redo)
                remaining = [seg for seg, _ in redo]
                feedback = qc.feedback_text(
                    [f for _, fs in redo for f in fs if f["severity"] == "block"])
                say("    ulang %d paragraf (percobaan %d): %s"
                    % (len(remaining), attempt + 1,
                       ", ".join(str(s["ord"]) for s in remaining)[:80]))
                system, user, payload = build(remaining, feedback)
                texts = self._call(system, user, len(remaining),
                                   ref=f"{label}#{start + 1}r{attempt}")
                if not texts:
                    for seg in remaining:
                        self.db.save_translation(
                            int(seg["id"]), hashes[chunk.index(seg)], str(seg["src_text"]),
                            "failed",
                            [qc.finding("api", "block", "panggilan model gagal")],
                            self.s.model_translate, attempt + 1, 0, 0, 0.0)
                        stats["failed"] += 1
                    break

            self._refresh_chapter_title(chapter)

        if dry_run:
            tin, tout = est_in, est_out
            stats["estimate"] = {"tokens_in": tin, "tokens_out": tout,
                                 "cost_usd": self.s.cost(tin, tout),
                                 "cost_idr": self.s.cost(tin, tout) * self.s.usd_idr}
            return stats

        try:
            words = int(self.style.tokens.get("summary_words", 120))
            summary = summarize_chapter(self.llm, self.db, chapter, src_text, words,
                                        force=force)
            if summary and order % 5 == 0:
                update_digest(self.llm, self.db, self.sid, order, summary,
                              int(self.style.tokens.get("digest_words", 300)))
        except LlmError as exc:
            say(f"  ! ringkasan gagal: {exc}")

        stats["tokens_in"] = self.llm.usage.tokens_in - u0[0]
        stats["tokens_out"] = self.llm.usage.tokens_out - u0[1]
        stats["cost"] = self.llm.usage.cost - u0[2]
        return stats

    def _refresh_chapter_title(self, chapter) -> None:
        row = self.db.one(
            "SELECT s.id, t.dst_text FROM segments s JOIN translations t ON t.segment_id=s.id"
            " WHERE s.chapter_id=? AND s.kind='heading' ORDER BY s.ord LIMIT 1",
            (int(chapter["id"]),))
        if row and row["dst_text"]:
            title = FLAT_RE.sub("", str(row["dst_text"])).strip()
            if title:
                self.db.conn.execute("UPDATE chapters SET title_id=? WHERE id=?",
                                     (title, int(chapter["id"])))
                self.db.commit()

    # ==================================================================
    # 5. Ekspor EPUB + review.md
    # ==================================================================
    def export_book(self, book) -> Path:
        code = book["volume_code"]
        out = self.s.output_paths(self.series, code)
        out.ensure()
        out.text_dir.mkdir(parents=True, exist_ok=True)
        src = EpubBook(book["source_path"])
        replacements = {}
        toc_map = {}
        outfile = None
        try:
            for ch in self.db.chapters(int(book["id"])):
                updates, plains, heading_id = {}, set(), None
                anchors_map: dict = {}
                for seg in self.db.segments(int(ch["id"])):
                    tr = self.db.translation(int(seg["id"]))
                    if not tr or not str(tr["dst_text"]).strip():
                        continue
                    path = tuple(json.loads(seg["path"]))
                    updates[path] = str(tr["dst_text"])
                    anchors = json.loads(seg["anchors"] or "[]")
                    if anchors:
                        anchors_map[path] = anchors
                    if seg["kind"] == "heading":
                        plains.add(path)
                        if heading_id is None:
                            heading_id = FLAT_RE.sub("", str(tr["dst_text"])).strip()
                if not updates:
                    continue
                new_bytes = render_doc(src.read(ch["href"]), updates, plains, anchors_map)
                replacements[ch["href"]] = new_bytes
                target = out.text_dir / Path(ch["href"]).name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(new_bytes)
                nav = src.nav_titles.get(ch["href"])
                if not nav:
                    norm = _norm_title(ch["title_src"] or "")
                    nav = next((t for t in src.nav_titles.values()
                                if norm and _norm_title(t) == norm), None)
                if nav and heading_id:
                    toc_map[nav] = heading_id
            stem = re.sub(r'[<>:"/\\|?*]', "_", (book["title"] or f"{self.series} {code}"))
            outfile = out.out_epub(stem)
            pack_epub(src, outfile, replacements, toc_map)
        finally:
            src.close()
        return outfile

    def write_review(self, book) -> Path:
        out = self.s.output_paths(self.series, book["volume_code"])
        out.ensure()
        head = [f"# Tinjauan terjemahan — {book['title'] or self.series}", ""]
        body = []
        total = ok = failed = 0
        failed_rows = []
        for ch in self.db.chapters(int(book["id"])):
            segs = self.db.segments(int(ch["id"]))
            if not segs:
                continue
            c_ok = c_fail = c_pending = 0
            for seg in segs:
                tr = self.db.translation(int(seg["id"]))
                total += 1
                if tr is None:
                    c_pending += 1
                elif tr["status"] == "ok":
                    c_ok += 1
                    ok += 1
                else:
                    c_fail += 1
                    failed += 1
                    failed_rows.append((ch, seg, tr))
            line = (f"- **{ch['label']}** — {c_ok}/{len(segs)} paragraf selesai"
                    + (f", {c_fail} gagal" if c_fail else "")
                    + (f", {c_pending} belum" if c_pending else ""))
            if ch["title_id"]:
                line += f" · _«{ch['title_id']}»_"
            body.append(line)
        lines = head + [f"Total paragraf: {total} · selesai: {ok} · gagal: {failed} · "
                        f"belum: {max(0, total - ok - failed)}", ""] + body

        if failed_rows:
            lines += ["", "## Paragraf yang dibiarkan berbahasa Inggris", ""]
            for ch, seg, tr in failed_rows:
                findings = json.loads(tr["qc_json"] or "[]")
                lines.append(f"### {ch['label']} · paragraf {seg['ord']} ({ch['href']})")
                lines.append("")
                lines.append("> " + str(seg["src_text"])[:600].replace("\n", " "))
                lines.append("")
                for f in findings:
                    lines.append(f"- `{f['rule']}` — {f['msg']}")
                lines.append("")

        proposals = self.db.proposals(self.sid)
        if proposals:
            lines += ["", "## Usulan istilah baru (belum berlaku)", "",
                      "Tambahkan ke `glossary.yaml` lalu jalankan ulang untuk memakainya.", ""]
            for p in proposals:
                lines.append(f"- `{p['en']}` → `{p['id_text']}` "
                             f"({p['kind'] or 'term'}, sejak {p['chapter_order']})")

        u = self.db.usage_total()
        lines += ["", "## Biaya", "",
                  f"- Token masuk: {int(u['tin']):,} · keluar: {int(u['tout']):,}",
                  f"- Tercatat: ${float(u['cost']):.4f} "
                  f"(≈ Rp{float(u['cost']) * self.s.usd_idr:,.0f}) — {self.s.price_label()}",
                  ""]
        out.review.write_text("\n".join(lines), encoding="utf-8")
        return out.review

    # ==================================================================
    # 6. Status & utilitas
    # ==================================================================
    def status(self) -> str:
        rows = self.db.q(
            "SELECT b.volume_code, b.title, b.id,"
            " (SELECT COUNT(*) FROM chapters c WHERE c.book_id=b.id) ch,"
            " (SELECT COUNT(*) FROM segments s JOIN chapters c ON s.chapter_id=c.id"
            "   WHERE c.book_id=b.id) seg,"
            " (SELECT COUNT(*) FROM translations t JOIN segments s ON t.segment_id=s.id"
            "   JOIN chapters c ON s.chapter_id=c.id WHERE c.book_id=b.id"
            "   AND t.status='ok') ok,"
            " (SELECT COUNT(*) FROM translations t JOIN segments s ON t.segment_id=s.id"
            "   JOIN chapters c ON s.chapter_id=c.id WHERE c.book_id=b.id"
            "   AND t.status='failed') failed,"
            " (SELECT COALESCE(SUM(t.cost),0) FROM translations t JOIN segments s"
            "   ON t.segment_id=s.id JOIN chapters c ON s.chapter_id=c.id WHERE c.book_id=b.id) cost"
            " FROM books b WHERE b.series_id=? ORDER BY b.volume", (self.sid,))
        lines = [f"{self.series}: {len(rows)} volume terdaftar "
                 f"({len(self.glossary.terms)} istilah glosarium)"]
        for r in rows:
            pct = (r["ok"] / r["seg"] * 100) if r["seg"] else 0
            lines.append(
                f"  {r['volume_code']}  {r['ch']:>2} bab · {r['ok']:>5}/{r['seg']:<5} paragraf "
                f"({pct:5.1f}%) · gagal {r['failed']:>3} · {r['title'] or ''}")
        u = self.db.usage_total()
        lines.append(f"  token: {int(u['tin']):,} masuk / {int(u['tout']):,} keluar · "
                     f"${float(u['cost']):.4f} ≈ Rp{float(u['cost']) * self.s.usd_idr:,.0f}")
        return "\n".join(lines)

    def sync_profiles(self, upto=None):
        order = upto
        if order is None:
            row = self.db.one("SELECT COALESCE(MAX(global_order),1) m FROM chapters")
            order = int(row["m"])
        return sync_profiles(self.db, self.style, self.sid, order)
