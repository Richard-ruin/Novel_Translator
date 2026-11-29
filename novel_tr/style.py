"""Style guide per seri + profil gaya bicara tokoh (keduanya YAML, bisa diedit manual)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PRONOUN_RULE = """\"We\", \"us\", \"our\", \"ours\" → pilih \"kita\" atau \"kami\" menurut siapa yang dimaksud:
- KITA bila lawan bicara ikut termasuk dalam kelompok itu. Contoh: ajakan (\u201cLet's go,
  we'll be late\u201d), rencana bersama, pembicara bersama rekan setimnya yang sedang diajak
  bicara, dan \u201ckita\u201d dalam arti umum (manusia pada umumnya, \u201cwe all\u201d).
- KAMI bila lawan bicara TIDAK termasuk. Contoh: pembicara mewakili kelompoknya kepada orang
  luar (\u201cWe will handle it\u201d diucapkan kepada pihak luar), atau pembicara membedakan \u201ckami\u201d
  dengan \u201ckalian/kamu\u201d.
- Dalam narasi sudut pandang orang pertama, \u201cwe\u201d berarti narator dan kelompoknya: pakai
  \u201ckami\u201d bila pembaca bukan bagian kelompok itu, dan \u201ckita\u201d bila narator menyapa pembaca
  atau bicara secara umum.
- Tentukan dari siapa berbicara kepada siapa di adegan itu. Jangan menyamaratakan satu kata
  untuk semua \u201cwe\u201d. Bila benar-benar ambigu, pilih \u201ckita\u201d untuk dialog antar rekan dan
  \u201ckami\u201d untuk pernyataan kepada pihak luar.
- Berlaku juga untuk \u201cour/ours/us\u201d (kita/kami, milik kita/kami, bagi kita/kami)."""

DEFAULT_STYLE: dict = {
    "series": "",
    "target_language": "id",
    "register": {
        "narration": "bahasa tulis yang luwes dan mengalir; kalimat bervariasi panjangnya; "
                     "hindari struktur kaku terjemahan harfiah",
        "dialogue": "bahasa lisan natural sesuai tokoh dan situasi; boleh memakai partikel "
                    "(sih, kok, deh, nih) bila cocok dengan profil tokoh",
        "inner_thought": "monolog batin; kalimat lebih pendek, lebih pribadi daripada narasi",
        "action": "tempo cepat, kalimat pendek, kata kerja konkret",
    },
    "honorifics": {
        "policy": "keep",          # keep | localize | mixed
        "map": {"san": "Kak", "kun": "", "chan": "Kak", "sama": "", "dono": "Tuan",
                "sensei": "Sensei"},
        "address_notes": "Sapaan menyesuaikan hubungan dan tingkat kesopanan di profil tokoh.",
    },
    "rules": {
        "sfx": "Efek suara dan onomatope diterjemahkan menurut maknanya (mis. “Ba-ding!” → "
               "“Ting!”); jangan dibiarkan dalam bahasa Inggris.",
        "idioms": "Idiom dan kiasan diterjemahkan maknanya, bukan kata per katanya.",
        "numbers": "Angka, satuan, dan istilah game/statistik dipertahankan apa adanya.",
        "punctuation": "Pertahankan tanda kutip dialog dan tanda pisah; jangan menambah "
                       "penjelasan di dalam teks.",
        "names": "Nama diri memakai glosarium; jangan mengubah ejaan nama.",
        "pronouns": PRONOUN_RULE,
    },
    "extra_instructions": [],
    "tokens": {
        "chunk_chars": 3500,
        "prev_paragraphs": 2,
        "max_glossary_lines": 40,
        "max_fact_lines": 60,
        "summary_words": 120,
        "digest_words": 300,
    },
}

DEFAULT_CHARACTERS: dict = {
    "series": "",
    "catatan": "Profil gaya bicara. first_person: aku|gue|saya. second_person: kamu|lu|Anda. "
               "politeness: kasar|santai|netral|sopan|formal. Silakan edit manual.",
    "characters": {},
}


@dataclass
class VoiceProfile:
    name: str
    first_person: str = "aku"
    second_person: str = "kamu"
    politeness: str = "netral"
    voice: str = ""
    aliases: list[str] = field(default_factory=list)
    notes: str = ""

    @property
    def forms(self) -> list[str]:
        return [f for f in dict.fromkeys([self.name] + self.aliases) if f]

    def render(self) -> str:
        parts = [f"- {self.name}: kata ganti diri “{self.first_person}”, menyapa lawan "
                 f"bicara “{self.second_person}”, tingkat kesopanan {self.politeness}"]
        if self.voice:
            parts.append(f"; gaya: {self.voice}")
        if self.notes:
            parts.append(f"; catatan: {self.notes}")
        return "".join(parts)


@dataclass
class Style:
    data: dict
    characters: dict[str, VoiceProfile] = field(default_factory=dict)
    style_path: Path | None = None
    char_path: Path | None = None

    # -- akses -----------------------------------------------------------
    @property
    def tokens(self) -> dict:
        return {**DEFAULT_STYLE["tokens"], **(self.data.get("tokens") or {})}

    @property
    def honorific_policy(self) -> str:
        return str((self.data.get("honorifics") or {}).get("policy", "keep")).lower()

    def hash(self) -> str:
        # Aturan pronomina (we → kita/kami) sengaja tidak ikut di-hash: aturan itu
        # mengubah hasil terjemahan berikutnya, tetapi tidak boleh membatalkan cache
        # yang sudah ada. Tanpa ini, menambah aturan gaya berarti membayar ulang
        # seluruh buku; penerapan ke bab lama diputuskan terpisah lewat --force.
        data = json.loads(json.dumps(self.data, ensure_ascii=False))
        rules = data.get("rules") or {}
        rules.pop("pronouns", None)
        payload = json.dumps(
            [data, {k: vars(v) for k, v in sorted(self.characters.items())}],
            ensure_ascii=False, sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    # -- I/O -------------------------------------------------------------
    @classmethod
    def load(cls, style_path: Path, char_path: Path, series: str = "") -> "Style":
        data = dict(DEFAULT_STYLE)
        if style_path.exists():
            raw = yaml.safe_load(style_path.read_text(encoding="utf-8")) or {}
            data = _deep_merge(DEFAULT_STYLE, raw)
        chars: dict[str, VoiceProfile] = {}
        if char_path.exists():
            raw = yaml.safe_load(char_path.read_text(encoding="utf-8")) or {}
            for name, val in (raw.get("characters") or {}).items():
                val = val or {}
                chars[str(name)] = VoiceProfile(
                    name=str(name),
                    first_person=str(val.get("first_person") or "aku"),
                    second_person=str(val.get("second_person") or "kamu"),
                    politeness=str(val.get("politeness") or "netral"),
                    voice=str(val.get("voice") or ""),
                    aliases=[str(a) for a in (val.get("aliases") or [])],
                    notes=str(val.get("notes") or ""),
                )
        if not data.get("series"):
            data["series"] = series
        return cls(data=data, characters=chars, style_path=style_path, char_path=char_path)

    def save(self) -> None:
        if self.style_path:
            self.style_path.parent.mkdir(parents=True, exist_ok=True)
            self.style_path.write_text(
                yaml.safe_dump(self.data, allow_unicode=True, sort_keys=False, width=100),
                encoding="utf-8",
            )
        if self.char_path:
            out = {
                "series": self.data.get("series", ""),
                "catatan": DEFAULT_CHARACTERS["catatan"],
                "characters": {
                    name: {k: v for k, v in {
                        "aliases": p.aliases or None,
                        "first_person": p.first_person,
                        "second_person": p.second_person,
                        "politeness": p.politeness,
                        "voice": p.voice or None,
                        "notes": p.notes or None,
                    }.items() if v not in (None, [], "")}
                    for name, p in sorted(self.characters.items())
                },
            }
            self.char_path.parent.mkdir(parents=True, exist_ok=True)
            self.char_path.write_text(
                yaml.safe_dump(out, allow_unicode=True, sort_keys=False, width=100),
                encoding="utf-8",
            )

    # -- penyusunan prompt ------------------------------------------------
    def present_characters(self, text: str) -> list[VoiceProfile]:
        found = []
        for prof in self.characters.values():
            for form in prof.forms:
                if re.search(r"(?<![\w-])" + re.escape(form) + r"(?![\w-])", text,
                             re.IGNORECASE):
                    found.append(prof)
                    break
        return found

    def style_block(self) -> str:
        reg = self.data.get("register") or {}
        rules = self.data.get("rules") or {}
        lines = ["[GAYA]"]
        for key in ("narration", "dialogue", "inner_thought", "action"):
            if reg.get(key):
                lines.append(f"- {key}: {reg[key]}")
        for key in ("sfx", "idioms", "numbers", "punctuation", "names"):
            if rules.get(key):
                lines.append(f"- {key}: {rules[key]}")
        pronouns = (rules.get("pronouns") or "").strip()
        if pronouns:
            lines.append("")
            lines.append("[KATA GANTI KELOMPOK — kita vs kami]")
            lines.append(pronouns)
        for extra in self.data.get("extra_instructions") or []:
            lines.append(f"- {extra}")
        return "\n".join(lines)

    def honorific_block(self) -> str:
        hon = self.data.get("honorifics") or {}
        policy = str(hon.get("policy", "keep")).lower()
        mapping = hon.get("map") or {}
        if policy == "keep":
            body = ("- Pertahankan honorifik Jepang apa adanya (-san, -kun, -chan, -sama, "
                    "-dono, -sensei). Jangan diganti padanan Indonesia.")
        elif policy == "localize":
            pairs = ", ".join(f"{k} → {v or '(dihilangkan)'}" for k, v in mapping.items())
            body = f"- Ganti honorifik dengan padanan Indonesia: {pairs}."
        else:
            pairs = ", ".join(f"{k} → {v or '(dihilangkan)'}" for k, v in mapping.items())
            body = (f"- Campuran: pertahankan gelar/honorifik yang terasa asing bagi pembaca, "
                    f"tapi pakai padanan Indonesia bila hubungan tokoh sudah akrab: {pairs}.")
        note = hon.get("address_notes")
        return "[HONORIFIK]\n" + body + (f"\n- {note}" if note else "")

    def voice_block(self, text: str) -> str:
        profs = self.present_characters(text)
        if not profs:
            return ""
        lines = ["[PROFIL SUARA TOKOH DI TEKS INI]"]
        lines.extend(p.render() for p in profs)
        lines.append("- Tokoh di luar daftar ini: pilih register paling wajar untuk situasinya, "
                     "dan pastikan konsisten dalam satu bab.")
        return "\n".join(lines)


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = val
    return out


def scaffold_series(style_path: Path, char_path: Path, glossary_path: Path,
                    series: str) -> list[Path]:
    """Buat file YAML awal bila belum ada. Tidak menimpa yang sudah ada."""
    created: list[Path] = []
    style_path.parent.mkdir(parents=True, exist_ok=True)
    if not style_path.exists():
        data = dict(DEFAULT_STYLE)
        data["series"] = series
        style_path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100),
            encoding="utf-8")
        created.append(style_path)
    if not char_path.exists():
        data = dict(DEFAULT_CHARACTERS)
        data["series"] = series
        char_path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100),
            encoding="utf-8")
        created.append(char_path)
    if not glossary_path.exists():
        data = {
            "series": series,
            "catatan": "id = terjemahan baku. aliases = ejaan varian → terjemahan yang sama. "
                       "locked=false = saran saja. reveal_chapter = jangan dipakai sebelum bab itu.",
            "terms": [],
        }
        glossary_path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100),
            encoding="utf-8")
        created.append(glossary_path)
    return created
