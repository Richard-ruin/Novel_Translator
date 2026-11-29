"""SQLite sebagai sumber kebenaran runtime (ADR-005).

Isi: konten (series/books/chapters/segments), cache terjemahan per paragraf,
memori cerita (knowledge) berbatas bab, ringkasan, usulan glosarium, dan usage.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS series (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS books (
    id           INTEGER PRIMARY KEY,
    series_id    INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    volume       INTEGER NOT NULL,
    volume_code  TEXT NOT NULL,
    title        TEXT,
    source_path  TEXT NOT NULL,
    ingested_at  TEXT NOT NULL,
    UNIQUE(series_id, volume)
);

CREATE TABLE IF NOT EXISTS chapters (
    id            INTEGER PRIMARY KEY,
    book_id       INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    global_order  INTEGER NOT NULL,
    order_in_book INTEGER NOT NULL,
    href          TEXT NOT NULL,
    title_src     TEXT,
    title_id      TEXT,
    label         TEXT,
    kind          TEXT NOT NULL,            -- prologue|chapter|epilogue|afterword|appendix
    chars_src     INTEGER NOT NULL DEFAULT 0,
    summary       TEXT,
    created_at    TEXT NOT NULL,
    UNIQUE(book_id, href)
);
CREATE INDEX IF NOT EXISTS idx_chapters_order ON chapters(global_order);
CREATE INDEX IF NOT EXISTS idx_chapters_book ON chapters(book_id, order_in_book);

CREATE TABLE IF NOT EXISTS segments (
    id          INTEGER PRIMARY KEY,
    chapter_id  INTEGER NOT NULL REFERENCES chapters(id) ON DELETE CASCADE,
    ord         INTEGER NOT NULL,
    path        TEXT NOT NULL,             -- jalur indeks elemen di dalam <body>
    tag         TEXT NOT NULL,
    cls         TEXT,
    kind        TEXT NOT NULL,             -- p|h1|h2|h3|li
    src_text    TEXT NOT NULL,             -- teks sumber dengan tag inline XML
    tag_sig     TEXT NOT NULL,             -- tanda tangan tag inline (urut)
    anchors     TEXT NOT NULL DEFAULT '[]',-- penanda halaman yang dibuang dari teks
    chars_src   INTEGER NOT NULL,
    UNIQUE(chapter_id, ord)
);

CREATE TABLE IF NOT EXISTS translations (
    id          INTEGER PRIMARY KEY,
    segment_id  INTEGER NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
    prompt_hash TEXT NOT NULL,
    dst_text    TEXT NOT NULL,
    status      TEXT NOT NULL,             -- ok|failed|skipped
    qc_json     TEXT,
    model       TEXT,
    attempts    INTEGER NOT NULL DEFAULT 1,
    tokens_in   INTEGER NOT NULL DEFAULT 0,
    tokens_out  INTEGER NOT NULL DEFAULT 0,
    cost        REAL NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE(segment_id)
);
CREATE INDEX IF NOT EXISTS idx_translations_status ON translations(status);

CREATE TABLE IF NOT EXISTS knowledge (
    id            INTEGER PRIMARY KEY,
    series_id     INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    chapter_order INTEGER NOT NULL,        -- bab (global) tempat fakta ini mulai berlaku
    chapter_label TEXT,
    category      TEXT NOT NULL,           -- character|place|org|power|item|world|relation|fact
    subject       TEXT NOT NULL,
    attribute     TEXT NOT NULL,
    value         TEXT NOT NULL,
    evidence      TEXT,
    valid_to      INTEGER,                 -- NULL = masih berlaku; diisi saat fakta digantikan
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_knowledge_series ON knowledge(series_id, chapter_order);
CREATE INDEX IF NOT EXISTS idx_knowledge_subject ON knowledge(series_id, subject, attribute);

CREATE TABLE IF NOT EXISTS glossary_proposals (
    id            INTEGER PRIMARY KEY,
    series_id     INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    en            TEXT NOT NULL,
    id_text       TEXT NOT NULL,
    kind          TEXT,
    aliases       TEXT,
    chapter_order INTEGER NOT NULL,
    status        TEXT NOT NULL DEFAULT 'proposed',   -- proposed|merged|rejected
    created_at    TEXT NOT NULL,
    UNIQUE(series_id, en)
);

CREATE TABLE IF NOT EXISTS usage (
    id         INTEGER PRIMARY KEY,
    role       TEXT NOT NULL,
    model      TEXT,
    ref        TEXT,
    tokens_in  INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost       REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS series_digest (
    series_id    INTEGER PRIMARY KEY REFERENCES series(id) ON DELETE CASCADE,
    upto_chapter INTEGER NOT NULL,
    text         TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Db:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    def _migrate(self) -> None:
        """Tambahkan kolom yang belum ada pada basis data lama."""
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(segments)")}
        if "anchors" not in cols:
            self.conn.execute("ALTER TABLE segments ADD COLUMN anchors TEXT NOT NULL DEFAULT '[]'")
            self.conn.commit()

    # -- util ----------------------------------------------------------
    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Db":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        return list(self.conn.execute(sql, args))

    def one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, args).fetchone()

    def commit(self) -> None:
        self.conn.commit()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # -- series / books -------------------------------------------------
    def series_id(self, name: str, create: bool = True) -> int | None:
        row = self.one("SELECT id FROM series WHERE name=?", (name,))
        if row:
            return int(row["id"])
        if not create:
            return None
        cur = self.conn.execute(
            "INSERT INTO series(name, created_at) VALUES(?,?)", (name, now())
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def upsert_book(self, series_id: int, volume: int, code: str, title: str | None,
                    source_path: str) -> int:
        row = self.one(
            "SELECT id FROM books WHERE series_id=? AND volume=?", (series_id, volume)
        )
        if row:
            self.conn.execute(
                "UPDATE books SET volume_code=?, title=?, source_path=?, ingested_at=? WHERE id=?",
                (code, title, source_path, now(), row["id"]),
            )
            self.conn.commit()
            return int(row["id"])
        cur = self.conn.execute(
            "INSERT INTO books(series_id, volume, volume_code, title, source_path, ingested_at)"
            " VALUES(?,?,?,?,?,?)",
            (series_id, volume, code, title, source_path, now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def next_global_order(self) -> int:
        row = self.one("SELECT COALESCE(MAX(global_order),0) AS m FROM chapters")
        return int(row["m"]) + 1

    def add_chapter(self, **kw) -> int:
        cur = self.conn.execute(
            "INSERT INTO chapters(book_id, global_order, order_in_book, href, title_src,"
            " kind, chars_src, created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                kw["book_id"], kw["global_order"], kw["order_in_book"], kw["href"],
                kw.get("title_src"), kw["kind"], kw.get("chars_src", 0), now(),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def chapters(self, book_id: int | None = None) -> list[sqlite3.Row]:
        if book_id is None:
            return self.q("SELECT * FROM chapters ORDER BY global_order")
        return self.q(
            "SELECT * FROM chapters WHERE book_id=? ORDER BY order_in_book", (book_id,)
        )

    # -- segments / translations ----------------------------------------
    def add_segment(self, **kw) -> int:
        cur = self.conn.execute(
            "INSERT INTO segments(chapter_id, ord, path, tag, cls, kind, src_text,"
            " tag_sig, anchors, chars_src) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                kw["chapter_id"], kw["ord"], kw["path"], kw["tag"], kw.get("cls"),
                kw["kind"], kw["src_text"], kw["tag_sig"], kw.get("anchors", "[]"),
                kw["chars_src"],
            ),
        )
        return int(cur.lastrowid)

    def segments(self, chapter_id: int) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM segments WHERE chapter_id=? ORDER BY ord", (chapter_id,))

    def translation(self, segment_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM translations WHERE segment_id=?", (segment_id,))

    def save_translation(self, segment_id: int, prompt_hash: str, dst_text: str,
                         status: str, qc: list | None, model: str, attempts: int,
                         tokens_in: int, tokens_out: int, cost: float) -> None:
        ts = now()
        self.conn.execute(
            "INSERT INTO translations(segment_id, prompt_hash, dst_text, status, qc_json,"
            " model, attempts, tokens_in, tokens_out, cost, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(segment_id) DO UPDATE SET prompt_hash=excluded.prompt_hash,"
            " dst_text=excluded.dst_text, status=excluded.status, qc_json=excluded.qc_json,"
            " model=excluded.model, attempts=excluded.attempts, tokens_in=excluded.tokens_in,"
            " tokens_out=excluded.tokens_out, cost=excluded.cost, updated_at=excluded.updated_at",
            (segment_id, prompt_hash, dst_text, status, json.dumps(qc or [], ensure_ascii=False),
             model, attempts, tokens_in, tokens_out, cost, ts, ts),
        )
        self.conn.commit()

    # -- knowledge -------------------------------------------------------
    def add_knowledge(self, series_id: int, chapter_order: int, chapter_label: str,
                      category: str, subject: str, attribute: str, value: str,
                      evidence: str | None = None) -> int | None:
        """Simpan fakta; fakta lama dengan (subject, attribute) ditutup di bab ini."""
        subject_n = subject.strip()
        attribute_n = attribute.strip().lower()
        value_n = value.strip()
        if not subject_n or not value_n:
            return None
        prev = self.one(
            "SELECT id, value FROM knowledge WHERE series_id=? AND subject=? AND attribute=?"
            " AND valid_to IS NULL ORDER BY chapter_order DESC LIMIT 1",
            (series_id, subject_n, attribute_n),
        )
        if prev:
            if prev["value"].strip().lower() == value_n.lower():
                return None  # tidak ada perubahan
            self.conn.execute(
                "UPDATE knowledge SET valid_to=? WHERE id=?", (chapter_order, prev["id"])
            )
        cur = self.conn.execute(
            "INSERT INTO knowledge(series_id, chapter_order, chapter_label, category, subject,"
            " attribute, value, evidence, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (series_id, chapter_order, chapter_label, category, subject_n, attribute_n,
             value_n, evidence, now()),
        )
        return int(cur.lastrowid)

    def facts_visible(self, series_id: int, upto: int) -> list[sqlite3.Row]:
        """Hanya fakta yang berlaku pada bab <= upto (batas spoiler)."""
        return self.q(
            "SELECT * FROM knowledge WHERE series_id=? AND chapter_order<=?"
            " AND (valid_to IS NULL OR valid_to>?) ORDER BY chapter_order, category",
            (series_id, upto, upto),
        )

    def summaries_before(self, global_order: int, limit: int = 3) -> list[sqlite3.Row]:
        return self.q(
            "SELECT c.global_order, c.label, c.summary FROM chapters c"
            " WHERE c.global_order<? AND c.summary IS NOT NULL"
            " ORDER BY c.global_order DESC LIMIT ?",
            (global_order, limit),
        )

    def digest(self, series_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM series_digest WHERE series_id=?", (series_id,))

    def save_digest(self, series_id: int, upto: int, text: str) -> None:
        self.conn.execute(
            "INSERT INTO series_digest(series_id, upto_chapter, text, updated_at)"
            " VALUES(?,?,?,?) ON CONFLICT(series_id) DO UPDATE SET"
            " upto_chapter=excluded.upto_chapter, text=excluded.text,"
            " updated_at=excluded.updated_at",
            (series_id, upto, text, now()),
        )
        self.conn.commit()

    def add_proposal(self, series_id: int, en: str, id_text: str, kind: str | None,
                     aliases: list[str], chapter_order: int) -> None:
        self.conn.execute(
            "INSERT INTO glossary_proposals(series_id, en, id_text, kind, aliases,"
            " chapter_order, created_at) VALUES(?,?,?,?,?,?,?)"
            " ON CONFLICT(series_id, en) DO NOTHING",
            (series_id, en, id_text, kind, json.dumps(aliases, ensure_ascii=False),
             chapter_order, now()),
        )

    def proposals(self, series_id: int) -> list[sqlite3.Row]:
        return self.q(
            "SELECT * FROM glossary_proposals WHERE series_id=? AND status='proposed'"
            " ORDER BY chapter_order, en",
            (series_id,),
        )

    def mark_proposal(self, pid: int, status: str) -> None:
        self.conn.execute("UPDATE glossary_proposals SET status=? WHERE id=?", (status, pid))
        self.conn.commit()

    # -- usage -----------------------------------------------------------
    def log_usage(self, role: str, model: str, ref: str, tin: int, tout: int,
                  cost: float) -> None:
        self.conn.execute(
            "INSERT INTO usage(role, model, ref, tokens_in, tokens_out, cost, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (role, model, ref, tin, tout, cost, now()),
        )
        self.conn.commit()

    def usage_total(self) -> sqlite3.Row:
        return self.one(
            "SELECT COALESCE(SUM(tokens_in),0) tin, COALESCE(SUM(tokens_out),0) tout,"
            " COALESCE(SUM(cost),0) cost FROM usage"
        )
