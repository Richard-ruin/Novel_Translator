"""Uji unit pencatatan usage: tanpa jaringan, tanpa API."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novel_tr.usage_log import (TokenReport, UsageLog, aggregate, cost_of,  # noqa: E402
                                estimate_report, from_response_usage, read_records)


def usage(prompt=100, completion=50, total=150, reasoning=None, cached=0, cache_write=None):
    return SimpleNamespace(
        prompt_tokens=prompt, completion_tokens=completion, total_tokens=total,
        prompt_tokens_details=SimpleNamespace(cached_tokens=cached,
                                              cache_write_tokens=cache_write),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=reasoning or 0),
    )


class TestUsageAccounting(unittest.TestCase):
    def test_plain_usage(self):
        rep = from_response_usage(usage())
        self.assertFalse(rep.estimated)
        self.assertEqual(rep.billed_prompt, 100)
        self.assertEqual(rep.billed_completion, 50)
        self.assertEqual(rep.billed_total, 150)
        self.assertFalse(rep.mismatch)

    def test_reasoning_separate_from_completion(self):
        # total = prompt + completion + reasoning  -> reasoning belum termasuk
        rep = from_response_usage(usage(prompt=100, completion=50, total=200, reasoning=50))
        self.assertTrue(rep.reasoning_billed_separately)
        self.assertEqual(rep.billed_completion, 100)
        self.assertEqual(rep.billed_total, 200)
        self.assertFalse(rep.mismatch)

    def test_reasoning_already_inside_completion(self):
        # total = prompt + completion -> reasoning sudah termasuk, jangan dobel
        rep = from_response_usage(usage(prompt=100, completion=120, total=220, reasoning=70))
        self.assertFalse(rep.reasoning_billed_separately)
        self.assertEqual(rep.billed_completion, 120)
        self.assertEqual(rep.billed_total, 220)
        self.assertFalse(rep.mismatch)

    def test_total_larger_than_parts_is_flagged(self):
        rep = from_response_usage(usage(prompt=100, completion=50, total=180))
        self.assertTrue(rep.mismatch)
        self.assertEqual(rep.billed_total, 180)

    def test_missing_usage_falls_back_to_estimate(self):
        rep = from_response_usage(None)
        self.assertTrue(rep.estimated)
        est = estimate_report("sys", "user" * 100, "hasil" * 50)
        self.assertTrue(est.estimated)
        self.assertEqual(est.total_tokens, est.billed_total)
        self.assertGreater(est.billed_prompt, 0)

    def test_cost_uses_cached_rate(self):
        rep = from_response_usage(usage(prompt=1_000_000, completion=1_000_000,
                                        total=2_000_000, cached=400_000))
        plain = cost_of(rep, 0.28, 0.42)
        cached_rate = cost_of(rep, 0.28, 0.42, price_cached_in=0.028)
        self.assertAlmostEqual(plain, 0.7, places=6)
        self.assertAlmostEqual(cached_rate, 0.28 * 0.6 + 0.028 * 0.4 + 0.42, places=6)

    def test_zero_usage_is_marked_estimated(self):
        rep = from_response_usage(usage(prompt=0, completion=0, total=0))
        self.assertTrue(rep.estimated)


class TestUsageLog(unittest.TestCase):
    def test_write_read_aggregate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "usage_log.jsonl"
            log = UsageLog(path, base_url="http://router/v1")
            common = dict(model="m1", role="translate", ref="r", prompt_tokens=100,
                          completion_tokens=20, billed_total_tokens=120, total_tokens=120,
                          cost_usd=0.0001, prompt_chars=400, estimated=False)
            log.write(call_id="a", attempt=1, status="failed", **common)
            log.write(call_id="a", attempt=2, status="ok", **common)
            log.write(call_id="b", attempt=1, status="ok", **common)

            records = read_records(path)
            self.assertEqual(len(records), 3)
            self.assertTrue(all(r["router"] == "http://router/v1" for r in records))
            agg = aggregate(records)
            self.assertEqual(agg["total"]["attempts"], 3)
            self.assertEqual(agg["total"]["calls"], 2)
            self.assertEqual(agg["total"]["retried_calls"], 1)
            self.assertEqual(agg["total"]["failed_attempts"], 1)
            self.assertEqual(agg["by_model"]["m1"]["billed_total_tokens"], 360)

    def test_error_message_scrubbed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "usage_log.jsonl"
            UsageLog(path).write(call_id="x", attempt=1, status="failed",
                                 model="m", error_message="bad key sk-abcdef1234567890abcdef")
            rec = read_records(path)[0]
            self.assertNotIn("sk-abcdef1234567890abcdef", rec["error_message"])


class TestPromptBudget(unittest.TestCase):
    def _style(self, extra=None):
        from novel_tr.style import DEFAULT_STYLE, Style, _deep_merge
        data = _deep_merge(DEFAULT_STYLE, {"series": "Uji"})
        if extra:
            data = _deep_merge(data, extra)
        return Style(data=data)

    def test_context_trimmed_but_paragraphs_kept(self):
        from novel_tr.glossary import Glossary
        from novel_tr.prompts import build_translate_prompt
        chunk = [{"id": 1, "text": "We will handle it."}]
        prev = "\n".join(f"paragraf sebelumnya {i} " + "x" * 200 for i in range(20))
        facts = "\n".join(f"- Tokoh{i} · peran: sesuatu yang panjang " + "y" * 120
                          for i in range(40))
        system, user = build_translate_prompt(
            self._style(), Glossary(series="Uji"), chunk, facts, "", "", prev, 1, "",
            {"max_prompt_tokens": 1200, "max_glossary_lines": 40})
        self.assertIn("We will handle it.", user)
        self.assertNotIn("paragraf sebelumnya 0", user)
        self.assertLess(len(user) // 3.6, 1400)

    def test_no_trim_without_limit(self):
        from novel_tr.glossary import Glossary
        from novel_tr.prompts import build_translate_prompt
        prev = "paragraf sebelumnya " * 100
        system, user = build_translate_prompt(
            self._style(), Glossary(series="Uji"), [{"id": 1, "text": "Hi"}],
            "", "", "", prev, 1, "", {"max_glossary_lines": 40})
        self.assertIn("paragraf sebelumnya", user)


if __name__ == "__main__":
    unittest.main()
