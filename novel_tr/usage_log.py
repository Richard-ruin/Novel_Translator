"""Ledger penggunaan token: satu baris JSON per percobaan panggilan model.

Modul ini sengaja tidak mengimpor `openai` supaya bisa dipakai ulang oleh skrip
verifikasi (`test_usage.py`, `sum_usage.py`) dan oleh uji unit tanpa jaringan.

Aturan hitung yang dipakai (lihat docs/usage-audit.md):
  * `prompt_tokens` / `completion_tokens` / `total_tokens` dibaca apa adanya dari respons.
  * `reasoning_tokens` ikut ditagih. Bila router melaporkan `total_tokens` yang sama
    dengan prompt + completion + reasoning, berarti reasoning TIDAK termasuk di dalam
    `completion_tokens` dan harus ditambahkan sendiri. Bila tidak, reasoning sudah
    termasuk dan tidak boleh ditambahkan lagi (kalau tidak, jadi dobel).
  * `cached_tokens` (prompt cache) dan `cache_write_tokens` dicatat terpisah; kalau
    router punya tarif cache, biaya dihitung dengan tarif itu, jika tidak sama dengan
    tarif masukan biasa.
  * Bila router sama sekali tidak mengirim usage, angka lokal dihitung dari panjang
    teks dan diberi tanda `estimated: true`.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

CHAR_PER_TOKEN = 3.6  # rasio kasar Inggris/Indonesia; sama dengan estimasi lama
_SECRET_RE = re.compile(r"\b(sk|pk|xoxb|gsk|ghp)[-_A-Za-z0-9]{8,}\b")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_call_id() -> str:
    """ID logis satu panggilan; semua percobaan ulangnya memakai ID yang sama."""
    import uuid

    return uuid.uuid4().hex[:16]


def estimate_tokens(text: str, ratio: float = CHAR_PER_TOKEN) -> int:
    text = text or ""
    if not text:
        return 0
    return max(1, int(len(text) / ratio))


def _as_int(value, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _detail(obj, name: str) -> int:
    """Ambil field dari objek detail (pydantic) atau dict, tanpa meledak."""
    if obj is None:
        return 0
    if isinstance(obj, dict):
        return _as_int(obj.get(name))
    return _as_int(getattr(obj, name, None))


def prompt_fingerprint(system: str, user: str) -> str:
    """Sidik jari 12 karakter untuk mencocokkan percobaan ulang tanpa menyimpan isi pesan."""
    data = (system or "") + "\x00" + (user or "")
    return hashlib.sha256(data.encode("utf-8", "replace")).hexdigest()[:12]


def scrub(text: str, limit: int = 300) -> str:
    """Buang kemungkinan API key dari pesan error sebelum masuk log."""
    clean = _SECRET_RE.sub("[redacted]", str(text or ""))
    return clean[:limit]


@dataclass
class TokenReport:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    total_tokens: int = 0
    usage_reported: bool = False
    estimated: bool = False
    reasoning_billed_separately: bool = False
    mismatch: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def billed_prompt(self) -> int:
        return max(0, self.prompt_tokens)

    @property
    def billed_completion(self) -> int:
        if self.reasoning_billed_separately:
            return max(0, self.completion_tokens) + max(0, self.reasoning_tokens)
        return max(0, self.completion_tokens)

    @property
    def billed_total(self) -> int:
        """Total yang harusnya ditagih router (dasar pembanding dengan dashboard)."""
        return max(self.total_tokens or 0, self.billed_prompt + self.billed_completion)

    def log_fields(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cached_tokens": self.cached_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "total_tokens": self.total_tokens,
            "billed_completion_tokens": self.billed_completion,
            "billed_total_tokens": self.billed_total,
            "usage_reported": self.usage_reported,
            "estimated": self.estimated,
            "reasoning_billed_separately": self.reasoning_billed_separately,
            "usage_mismatch": self.mismatch,
            "notes": self.notes,
        }


def from_response_usage(usage) -> TokenReport:
    """Baca objek usage dari respons (pydantic atau dict) menjadi TokenReport."""
    if usage is None:
        return TokenReport(estimated=True, notes=["router tidak mengirim usage"])

    prompt = _as_int(getattr(usage, "prompt_tokens", None)
                     if not isinstance(usage, dict) else usage.get("prompt_tokens"))
    completion = _as_int(getattr(usage, "completion_tokens", None)
                         if not isinstance(usage, dict) else usage.get("completion_tokens"))
    total = _as_int(getattr(usage, "total_tokens", None)
                    if not isinstance(usage, dict) else usage.get("total_tokens"))
    pdet = getattr(usage, "prompt_tokens_details", None) if not isinstance(usage, dict) \
        else usage.get("prompt_tokens_details")
    cdet = getattr(usage, "completion_tokens_details", None) if not isinstance(usage, dict) \
        else usage.get("completion_tokens_details")
    cached = _detail(pdet, "cached_tokens")
    cache_write = _detail(pdet, "cache_write_tokens")
    reasoning = _detail(cdet, "reasoning_tokens")

    report = TokenReport(
        prompt_tokens=prompt,
        completion_tokens=completion,
        reasoning_tokens=reasoning,
        cached_tokens=cached,
        cache_write_tokens=cache_write,
        total_tokens=total,
        usage_reported=bool(prompt or completion or total),
    )
    if not report.usage_reported:
        return TokenReport(estimated=True, notes=["usage kosong di respons"])

    if reasoning:
        report.reasoning_billed_separately = total >= prompt + completion + reasoning
        if not report.reasoning_billed_separately:
            report.notes.append("reasoning_tokens sudah termasuk completion_tokens")

    expected = prompt + report.billed_completion
    if total and total != expected:
        report.mismatch = True
        report.notes.append(
            f"total_tokens={total} != prompt+completion={expected} (selisih {total - expected})")
    return report


def estimate_report(system: str, user: str, text: str, history=None,
                    tools=None) -> TokenReport:
    """Hitung perkiraan lokal saat router tidak memberi usage. Ditandai `estimated`."""
    prompt_chars = len(system or "") + len(user or "")
    if history:
        prompt_chars += sum(len(str(m.get("content") or "")) for m in history
                            if isinstance(m, dict))
    if tools:
        try:
            prompt_chars += len(json.dumps(tools, ensure_ascii=False))
        except (TypeError, ValueError):
            pass
    prompt = estimate_tokens("x" * prompt_chars, CHAR_PER_TOKEN) if prompt_chars else 0
    completion = estimate_tokens(text or "")
    return TokenReport(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=prompt + completion,
        usage_reported=False,
        estimated=True,
        notes=["perkiraan lokal: router tidak mengirim usage"],
    )


def cost_of(report: TokenReport, price_in: float, price_out: float,
            price_cached_in: float | None = None) -> float:
    cached = max(0, min(report.cached_tokens, report.billed_prompt))
    cached_rate = price_in if price_cached_in is None else price_cached_in
    fresh = report.billed_prompt - cached
    return (fresh * price_in + cached * cached_rate
            + report.billed_completion * price_out) / 1_000_000.0


class UsageLog:
    """Penulis `usage_log.jsonl` (append-only, aman untuk beberapa proses)."""

    def __init__(self, path, base_url: str = "", router: str = ""):
        self.path = Path(path)
        self.base_url = base_url
        self.router = router or base_url
        self._lock = threading.Lock()

    def write(self, **fields) -> dict:
        record = {"ts": utc_now(), "router": self.router,
                  "base_url": self.base_url}
        record.update(fields)
        if "error_message" in record:
            record["error_message"] = scrub(record["error_message"])
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return record


def read_records(path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            out.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return out


def _blank() -> dict:
    return {
        "calls": 0, "attempts": 0, "failed_attempts": 0, "retried_calls": 0,
        "estimated_attempts": 0, "usage_mismatch_attempts": 0,
        "prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0,
        "cached_tokens": 0, "total_tokens": 0, "billed_total_tokens": 0,
        "cost_usd": 0.0,
    }


def aggregate(records) -> dict:
    """Jumlahkan per model, per router, dan per peran (role)."""
    per_model: dict = {}
    per_router: dict = {}
    per_role: dict = {}
    seen: dict = {}

    def bucket(store: dict, key: str) -> dict:
        row = store.setdefault(key, _blank())
        row.setdefault("_calls", set())
        return row

    totals = _blank()
    total_calls: set = set()

    for rec in records:
        model = str(rec.get("model") or "?")
        router = str(rec.get("router") or rec.get("base_url") or "?")
        role = str(rec.get("role") or "?")
        call_id = str(rec.get("call_id") or f"anon-{id(rec)}")
        ok = rec.get("status") == "ok"

        for store, key in ((per_model, model), (per_router, router), (per_role, role)):
            row = bucket(store, key)
            row["_calls"].add(call_id)
            row["attempts"] += 1
            if not ok:
                row["failed_attempts"] += 1
            if rec.get("estimated"):
                row["estimated_attempts"] += 1
            if rec.get("usage_mismatch"):
                row["usage_mismatch_attempts"] += 1
            for key_name in ("prompt_tokens", "completion_tokens", "reasoning_tokens",
                             "cached_tokens", "total_tokens", "billed_total_tokens"):
                row[key_name] += _as_int(rec.get(key_name))
            row["cost_usd"] += float(rec.get("cost_usd") or 0.0)

        totals["attempts"] += 1
        if not ok:
            totals["failed_attempts"] += 1
        if rec.get("estimated"):
            totals["estimated_attempts"] += 1
        if rec.get("usage_mismatch"):
            totals["usage_mismatch_attempts"] += 1
        for key_name in ("prompt_tokens", "completion_tokens", "reasoning_tokens",
                         "cached_tokens", "total_tokens", "billed_total_tokens"):
            totals[key_name] += _as_int(rec.get(key_name))
        totals["cost_usd"] += float(rec.get("cost_usd") or 0.0)
        total_calls.add(call_id)

    for store in (per_model, per_router, per_role):
        for row in store.values():
            row["calls"] = len(row.pop("_calls"))
            row["retried_calls"] = row["attempts"] - row["calls"]
    totals["calls"] = len(total_calls)
    totals["retried_calls"] = totals["attempts"] - totals["calls"]
    return {"total": totals, "by_model": per_model, "by_router": per_router,
            "by_role": per_role}


def format_table(title: str, rows: dict) -> str:
    if not rows:
        return f"{title}: (kosong)"
    head = (f"{title}\n"
            f"  {'nama':<28}{'panggilan':>10}{'percobaan':>10}{'gagal':>7}"
            f"{'masuk':>12}{'keluar':>10}{'reason':>9}{'cache':>9}{'total':>12}{'USD':>10}")
    lines = [head]
    for name, row in sorted(rows.items(), key=lambda kv: -kv[1]["billed_total_tokens"]):
        lines.append(
            f"  {name[:28]:<28}{row['calls']:>10,}{row['attempts']:>10,}"
            f"{row['failed_attempts']:>7,}{row['prompt_tokens']:>12,}"
            f"{row['completion_tokens']:>10,}{row['reasoning_tokens']:>9,}"
            f"{row['cached_tokens']:>9,}{row['billed_total_tokens']:>12,}"
            f"{row['cost_usd']:>10.4f}")
    return "\n".join(lines)
