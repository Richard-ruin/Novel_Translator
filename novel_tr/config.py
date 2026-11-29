"""Konfigurasi global: .env, path, peran model, tarif token."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
DEFAULT_INPUT = ROOT / "input"
DEFAULT_OUTPUT = ROOT / "output"
SERIES_DIR = ROOT / "series"
DB_PATH = ROOT / "novel_translator.sqlite3"
USAGE_LOG_PATH = ROOT / "usage_log.jsonl"


def load_env(path: Path = ENV_PATH, base: dict | None = None) -> dict:
    """Baca .env tanpa menimpa variabel lingkungan yang sudah ada."""
    data = dict(base if base is not None else os.environ)
    if not path.exists():
        return data
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        data.setdefault(key, val)
    return data


def _f(env: dict, key: str, default: float) -> float:
    try:
        return float(env.get(key, "") or default)
    except ValueError:
        return default


def _i(env: dict, key: str, default: int) -> int:
    try:
        return int(float(env.get(key, "") or default))
    except ValueError:
        return default


def _b(env: dict, key: str, default: bool = False) -> bool:
    raw = str(env.get(key, "") or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "y", "on")


def _opt_f(env: dict, key: str) -> float | None:
    raw = str(env.get(key, "") or "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


@dataclass
class Settings:
    api_key: str
    base_url: str
    model_translate: str
    model_knowledge: str
    model_summary: str
    temperature: float
    chunk_chars: int
    qc_retries: int
    request_timeout: float
    price_in: float          # USD per 1 juta token masukan
    price_out: float         # USD per 1 juta token keluaran
    usd_idr: float
    db_path: Path = DB_PATH
    input_dir: Path = DEFAULT_INPUT
    output_dir: Path = DEFAULT_OUTPUT
    series_dir: Path = SERIES_DIR
    # -- kendali panggilan API & pencatatan usage (lihat docs/usage-audit.md) --
    llm_max_retries: int = 2          # percobaan ulang manual (0 = tanpa ulang)
    llm_retry_base_delay: float = 2.0
    llm_retry_max_delay: float = 30.0
    llm_stream: bool = False          # streaming + stream_options.include_usage
    max_prompt_tokens: int = 12000    # batas konteks yang dikirim per panggilan
    price_cached_in: float | None = None   # tarif token cache; None = ikut price_in
    usage_log_path: Path = USAGE_LOG_PATH

    @classmethod
    def load(cls, env: dict | None = None) -> "Settings":
        env = load_env() if env is None else env
        model = env.get("GRIPHUB_MODEL", "deepseek-v4.1-flash")
        return cls(
            api_key=env.get("GRIPHUB_API_KEY", ""),
            base_url=env.get("GRIPHUB_BASE_URL", "https://griphubrouter.web.id/v1"),
            model_translate=env.get("MODEL_TRANSLATE", model),
            model_knowledge=env.get("MODEL_KNOWLEDGE", model),
            model_summary=env.get("MODEL_SUMMARY", model),
            temperature=_f(env, "TRANSLATE_TEMPERATURE", 0.35),
            chunk_chars=_i(env, "CHUNK_CHARS", 3500),
            qc_retries=_i(env, "QC_RETRIES", 2),
            request_timeout=_f(env, "REQUEST_TIMEOUT", 180.0),
            price_in=_f(env, "PRICE_INPUT_PER_MTOK", 0.28),
            price_out=_f(env, "PRICE_OUTPUT_PER_MTOK", 0.42),
            usd_idr=_f(env, "USD_TO_IDR", 16500.0),
            llm_max_retries=_i(env, "LLM_MAX_RETRIES", 2),
            llm_retry_base_delay=_f(env, "LLM_RETRY_BASE_DELAY", 2.0),
            llm_retry_max_delay=_f(env, "LLM_RETRY_MAX_DELAY", 30.0),
            llm_stream=_b(env, "LLM_STREAM", False),
            max_prompt_tokens=_i(env, "MAX_PROMPT_TOKENS", 12000),
            price_cached_in=_opt_f(env, "PRICE_CACHED_INPUT_PER_MTOK"),
            usage_log_path=Path(env.get("USAGE_LOG_PATH") or USAGE_LOG_PATH),
        )

    # -- tarif ---------------------------------------------------------
    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return tokens_in / 1_000_000 * self.price_in + tokens_out / 1_000_000 * self.price_out

    def price_label(self) -> str:
        extra = ("" if self.price_cached_in is None
                 else f", ${self.price_cached_in}/juta cache")
        return (
            f"asumsi ${self.price_in}/juta masuk, ${self.price_out}/juta keluar"
            f"{extra} (kurs Rp{self.usd_idr:,.0f})"
        )

    def series_paths(self, series: str) -> "SeriesPaths":
        return SeriesPaths(SERIES_DIR / series)

    def output_paths(self, series: str, volume: str) -> "OutputPaths":
        return OutputPaths(self.output_dir / series / volume)

    def require_key(self) -> None:
        if not self.api_key or self.api_key.startswith("***"):
            raise SystemExit(
                "GRIPHUB_API_KEY kosong atau masih placeholder di .env — isi dulu."
            )


@dataclass
class SeriesPaths:
    root: Path

    def __post_init__(self) -> None:
        self.root = Path(self.root)

    @property
    def glossary(self) -> Path:
        return self.root / "glossary.yaml"

    @property
    def candidates(self) -> Path:
        return self.root / "glossary_candidates.yaml"

    @property
    def style(self) -> Path:
        return self.root / "style.yaml"

    @property
    def characters(self) -> Path:
        return self.root / "characters.yaml"

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)


@dataclass
class OutputPaths:
    root: Path

    def __post_init__(self) -> None:
        self.root = Path(self.root)

    @property
    def epub(self) -> Path:
        return self.root  # resolved by caller

    def out_epub(self, stem: str) -> Path:
        return self.root / f"{stem} (ID).epub"

    @property
    def review(self) -> Path:
        return self.root / "review.md"

    @property
    def report(self) -> Path:
        return self.root / "report.json"

    @property
    def text_dir(self) -> Path:
        return self.root / "text"

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
