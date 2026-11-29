"""Uji tagihan: bandingkan usage dari respons router dengan yang tercatat di usage_log.jsonl.

Tiga tes dengan prompt sederhana:
  1. non-streaming, tanpa tools, tanpa history
  2. streaming (stream_options={"include_usage": True})
  3. dengan history + tools

Untuk tiap tes skrip mencetak: usage dari respons, total dari log lokal, perkiraan biaya,
lalu meminta pengurangan kredit dari dashboard router untuk dibandingkan.

Jalankan:  python test_usage.py            (butuh GRIPHUB_API_KEY di .env)
           python test_usage.py --no-input (tanpa tanya-jawab, untuk otomasi)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from novel_tr.config import Settings  # noqa: E402
from novel_tr.llm import Llm  # noqa: E402
from novel_tr.usage_log import estimate_tokens, read_records  # noqa: E402

SRC = ("The old lighthouse keeper counted the ships one by one, as he had done "
       "every evening for thirty years.")
SYSTEM_T = "Anda penerjemah Inggris → Indonesia. Balas hanya terjemahannya."

TOOLS = [{
    "type": "function",
    "function": {
        "name": "lookup_glossary",
        "description": "Cari padanan istilah yang sudah dibakukan.",
        "parameters": {
            "type": "object",
            "properties": {"term": {"type": "string", "description": "istilah Inggris"}},
            "required": ["term"],
        },
    },
}]

HISTORY = [
    {"role": "user", "content": "Terjemahkan: The ship arrived at dawn."},
    {"role": "assistant", "content": "Kapal itu tiba saat fajar."},
    {"role": "user", "content": "Bagus. Pertahankan gaya yang sama untuk kalimat berikutnya."},
    {"role": "assistant", "content": "Baik, saya lanjutkan dengan gaya yang sama."},
]

CASES = [
    ("1 non-stream, tanpa tools, tanpa history", dict(stream=False, use_tools=False,
                                                      use_history=False)),
    ("2 streaming", dict(stream=True, use_tools=False, use_history=False)),
    ("3 history + tools", dict(stream=False, use_tools=True, use_history=True)),
]


def _sum_for_ref(records, ref: str) -> dict:
    rows = [r for r in records if r.get("ref") == ref]
    out = {"attempts": len(rows), "prompt": 0, "completion": 0, "reasoning": 0,
           "cached": 0, "total": 0, "billed": 0, "failed": 0, "estimated": 0}
    for r in rows:
        out["prompt"] += int(r.get("prompt_tokens") or 0)
        out["completion"] += int(r.get("completion_tokens") or 0)
        out["reasoning"] += int(r.get("reasoning_tokens") or 0)
        out["cached"] += int(r.get("cached_tokens") or 0)
        out["total"] += int(r.get("total_tokens") or 0)
        out["billed"] += int(r.get("billed_total_tokens") or 0)
        if r.get("status") != "ok":
            out["failed"] += 1
        if r.get("estimated"):
            out["estimated"] += 1
    return out


def _local_prompt_estimate(system: str, user: str, history, tools) -> int:
    chars = len(system) + len(user)
    chars += sum(len(str(m.get("content") or "")) for m in history)
    if tools:
        chars += len(json.dumps(tools, ensure_ascii=False))
    return estimate_tokens("x" * chars)


def run_case(llm: Llm, settings: Settings, title: str, opts: dict, no_input: bool) -> dict:
    ref = f"test:{uuid.uuid4().hex[:8]}"
    history = HISTORY if opts["use_history"] else None
    tools = TOOLS if opts["use_tools"] else None
    user = f'Terjemahkan ke bahasa Indonesia:\n"{SRC}"'

    before = len(read_records(settings.usage_log_path))
    started = time.time()
    text, error = "", ""
    try:
        text = llm.chat(SYSTEM_T, user, model=settings.model_translate, temperature=0.0,
                        max_tokens=300, role="test", ref=ref, stream=opts["stream"],
                        history=history, tools=tools)
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    elapsed = round(time.time() - started, 2)

    records = read_records(settings.usage_log_path)[before:]
    logged = _sum_for_ref(records, ref)
    local_prompt = _local_prompt_estimate(SYSTEM_T, user, history or [], tools or [])
    overhead = logged["prompt"] - local_prompt
    cached_rate = (settings.price_cached_in if settings.price_cached_in is not None
                   else settings.price_in)
    expected_usd = ((logged["prompt"] - logged["cached"]) * settings.price_in
                    + logged["cached"] * cached_rate
                    + logged["completion"] * settings.price_out) / 1_000_000

    print(f"\n=== {title} ===")
    print(f"  ref log          : {ref}")
    print(f"  keluaran model   : {(text[:90] + ' …') if len(text) > 90 else repr(text)}")
    print(f"  waktu            : {elapsed}s")
    if not text and not error:
        print("  catatan          : konten kosong (model memilih memanggil tools)")
    if error:
        print(f"  ERROR            : {error}")
    print("  --- usage yang dilaporkan router (dibaca dari usage_log.jsonl) ---")
    print(f"  percobaan        : {logged['attempts']} (gagal {logged['failed']}, "
          f"estimasi lokal {logged['estimated']})")
    print(f"  prompt_tokens    : {logged['prompt']:,}")
    print(f"  completion_tokens: {logged['completion']:,}")
    print(f"  reasoning_tokens : {logged['reasoning']:,}")
    print(f"  cached_tokens    : {logged['cached']:,}")
    print(f"  total_tokens     : {logged['total']:,}  (dasar tagihan: {logged['billed']:,})")
    print(f"  estimator lokal  : {local_prompt:,} token untuk teks yang sama")
    if overhead > 200:
        print(f"  !! selisih prompt vs teks lokal: {overhead:+,} token "
              f"({overhead / max(1, local_prompt):.1f}x teks asli) — ada tambahan "
              f"prompt/awalan dari sisi router")
    elif opts["stream"]:
        print("  !! streaming: router MELAPORKAN usage tanpa awalan ±2.000 token yang "
              "muncul di respons non-streaming untuk prompt yang sama — angka usage "
              "streaming tidak bisa dipakai untuk rekonsiliasi")
    print(f"  biaya tarif lokal: ${expected_usd:.6f}")

    actual = None
    if not no_input:
        try:
            raw = input("  pengurangan kredit dari dashboard (USD, kosongkan untuk lewati): ")
            raw = (raw or "").strip().replace("$", "").replace(",", ".")
            actual = float(raw) if raw else None
        except (EOFError, ValueError):
            actual = None

    ratio = None
    if actual is not None and expected_usd > 0:
        ratio = actual / expected_usd
        print(f"  dashboard        : ${actual:.6f} → {ratio:.2f}x dari hitungan lokal")
        if ratio > 1.15:
            print("  !! dashboard menagih lebih besar daripada usage yang dilaporkan router")
        elif ratio < 0.85:
            print("  .. dashboard menagih lebih kecil (cache/promo/kuota?)")
        else:
            print("  ok: selisih < 15%")

    return {"case": title, "ref": ref, "error": error, "logged": logged,
            "local_prompt_tokens": local_prompt, "prompt_overhead": overhead,
            "expected_usd": expected_usd, "actual_usd": actual, "ratio": ratio,
            "output": text[:200]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-input", action="store_true", help="jangan tanya dashboard")
    ap.add_argument("--out", default="usage_test_result.json")
    args = ap.parse_args()

    settings = Settings.load()
    settings.require_key()
    llm = Llm(settings)
    print(f"model     : {settings.model_translate}")
    print(f"router    : {settings.base_url}")
    print(f"log usage : {settings.usage_log_path}")
    print(f"tarif     : {settings.price_label()}")

    results = []
    for title, opts in CASES:
        results.append(run_case(llm, settings, title, opts, args.no_input))

    print("\n=== ringkasan ===")
    print(f"  {'tes':<30}{'prompt':>9}{'compl':>8}{'total':>9}{'overhead':>10}"
          f"{'USD':>11}{'dash/lokal':>12}")
    for r in results:
        lg = r["logged"]
        ratio = f"{r['ratio']:.2f}x" if r["ratio"] else "-"
        print(f"  {r['case'][:29]:<30}{lg['prompt']:>9,}{lg['completion']:>8,}"
              f"{lg['total']:>9,}{r['prompt_overhead']:>+10,}"
              f"{r['expected_usd']:>11.6f}{ratio:>12}")
    total_usd = sum(r["expected_usd"] for r in results)
    print(f"  {'TOTAL':<34}{'':>10}{'':>9}{'':>10}{'':>10}{total_usd:>11.6f}")
    print(f"\n  total percobaan tercatat: {llm.usage.attempts} · gagal: {llm.usage.failed} · "
          f"estimasi: {llm.usage.estimated}")

    Path(args.out).write_text(json.dumps({"settings": {
        "model": settings.model_translate, "base_url": settings.base_url,
        "price_in": settings.price_in, "price_out": settings.price_out},
        "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  rincian: {Path(args.out).resolve()}")
    print(f"  log mentah: {Path(settings.usage_log_path).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
