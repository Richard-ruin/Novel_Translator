"""Klien model: satu gateway (OpenAI-compatible), retry, pencatatan token & biaya."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from openai import OpenAI

from .config import Settings


class LlmError(RuntimeError):
    pass


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0

    def add(self, tin: int, tout: int, cost: float) -> None:
        self.tokens_in += tin
        self.tokens_out += tout
        self.cost += cost


class Llm:
    def __init__(self, settings: Settings, db=None):
        self.s = settings
        self.db = db
        self.client = OpenAI(
            api_key=settings.api_key or "missing",
            base_url=settings.base_url,
            timeout=settings.request_timeout,
            max_retries=0,
        )
        self.usage = Usage()

    # -- panggilan dasar --------------------------------------------------
    def chat(self, system: str, user: str, model: str, temperature: float = 0.2,
             max_tokens: int = 4096, json_mode: bool = False, role: str = "translate",
             ref: str = "") -> str:
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": user}]
        kwargs: dict = dict(model=model, messages=messages, temperature=temperature,
                            max_tokens=max_tokens)
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        last: Exception | None = None
        for attempt in range(4):
            try:
                resp = self.client.chat.completions.create(**kwargs)
                text = (resp.choices[0].message.content or "").strip()
                u = getattr(resp, "usage", None)
                tin = int(getattr(u, "prompt_tokens", 0) or 0) if u else 0
                tout = int(getattr(u, "completion_tokens", 0) or 0) if u else 0
                if not tin:  # sebagian router tidak melaporkan usage
                    tin = max(1, len(system + user) // 4)
                    tout = max(1, len(text) // 4)
                cost = self.s.cost(tin, tout)
                self.usage.add(tin, tout, cost)
                if self.db is not None:
                    self.db.log_usage(role, model, ref, tin, tout, cost)
                return text
            except KeyboardInterrupt:
                raise
            except Exception as exc:  # noqa: BLE001 - semua error jaringan/HTTP
                last = exc
                msg = str(exc)
                if attempt >= 3:
                    break
                delay = 2 ** attempt * 2
                if "429" in msg or "rate" in msg.lower():
                    delay = max(delay, 8)
                time.sleep(delay)
        raise LlmError(f"Gagal memanggil model setelah 4 percobaan: {last}")

    # -- pembantu ---------------------------------------------------------
    def complete_json(self, system: str, user: str, model: str, temperature: float = 0.1,
                      max_tokens: int = 4096, role: str = "knowledge",
                      ref: str = "") -> dict:
        text = self.chat(system, user, model, temperature=temperature,
                         max_tokens=max_tokens, json_mode=True, role=role, ref=ref)
        return parse_json_loose(text)


def parse_json_loose(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"```\s*$", "", text).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {"data": data}
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        chunk = text[start:end + 1]
        try:
            return json.loads(chunk)
        except json.JSONDecodeError:
            try:
                return json.loads(re.sub(r",\s*([}\]])", r"\1", chunk))
            except json.JSONDecodeError:
                pass
    raise LlmError(f"Keluaran model bukan JSON yang bisa dibaca: {text[:200]}")


def estimate_tokens(text: str, ratio: float = 3.6) -> int:
    """Perkiraan kasar tanpa tokenizer (hemat: tidak menarik dependensi tambahan)."""
    return max(1, int(len(text) / ratio))