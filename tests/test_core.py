"""Uji unit tanpa API: pemotongan, glosarium, QC, batas spoiler, dan tulis-ulang XHTML."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from novel_tr import qc  # noqa: E402
from novel_tr.db import Db  # noqa: E402
from novel_tr.epub import render_doc, tag_signature  # noqa: E402
from novel_tr.glossary import Glossary, Term  # noqa: E402
from novel_tr.pipeline import Pipeline  # noqa: E402

chunk_segments = Pipeline.chunk_segments
from novel_tr.style import VoiceProfile  # noqa: E402


def make_glossary() -> Glossary:
    return Glossary(series="T", terms=[
        Term(en="Yggdrasil", id_text="Yggdrasil", kind="term", aliases=["YGGDRASIL"]),
        Term(en="Momonga", id_text="Momonga", kind="character", aliases=["Momon"]),
        Term(en="elder lich", id_text="lich kuno", kind="term"),
        Term(en="Momon", id_text="Momonga", kind="character"),
        Term(en="Nazarick", id_text="Nazarick", kind="place", reveal_chapter=40),
        # kasus nyata dari Overlord: sebutan pendek vs nama panjang
        Term(en="Gazef Stronoff", id_text="Gazef Stronoff", kind="character",
             aliases=["Gazef"]),
        Term(en="Great Tomb of Nazarick", id_text="Makam Agung Nazarick", kind="place",
             aliases=["Nazarick Short", "the Great Tomb"]),
    ])


class TestChunking(unittest.TestCase):
    def test_budget_respected_and_order_kept(self):
        segs = [{"id": i, "src_text": "x" * 100} for i in range(1, 11)]
        chunks = chunk_segments(segs, 350)
        self.assertEqual([s["id"] for c in chunks for s in c], list(range(1, 11)))
        for c in chunks:
            self.assertLessEqual(sum(len(s["src_text"]) for s in c), 350)

    def test_oversized_paragraph_gets_own_chunk(self):
        segs = [{"id": 1, "src_text": "a" * 50}, {"id": 2, "src_text": "b" * 900},
                {"id": 3, "src_text": "c" * 50}]
        chunks = chunk_segments(segs, 300)
        self.assertEqual([[s["id"] for s in c] for c in chunks], [[1], [2], [3]])


class TestGlossary(unittest.TestCase):
    def setUp(self):
        self.gl = make_glossary()

    def test_alias_resolves_to_same_rendering(self):
        text = "YGGDRASIL is where Momon logged in."
        required = dict(self.gl.required_terms(text))
        self.assertEqual(required["Yggdrasil"], "Yggdrasil")

    def test_word_boundary(self):
        self.assertEqual(self.gl.matches("Momongas are not Momonga"), [
            t for t in self.gl.terms if t.en == "Momonga"][:1])

    def test_prompt_block_skips_unmentioned_terms(self):
        block = self.gl.prompt_block("The elder lich waited in silence.")
        self.assertIn("elder lich → lich kuno", block)
        self.assertNotIn("Yggdrasil", block)

    def test_prompt_block_hides_term_before_reveal_chapter(self):
        self.assertNotIn("Nazarick", self.gl.prompt_block("Nazarick stands.", chapter_order=20))
        self.assertIn("Nazarick", self.gl.prompt_block("Nazarick stands.", chapter_order=41))

    def test_alias_only_does_not_demand_canonical_form(self):
        # paragraf hanya menyebut "Gazef"; jangan tuntut "Gazef Stronoff"
        self.assertEqual(self.gl.required_terms("Gazef maintained a steady speed."), [])
        # hanya alias "the Great Tomb", bukan nama panjangnya
        self.assertEqual(self.gl.required_terms("The Great Tomb was quiet."), [])

    def test_canonical_form_demands_glossary_rendering(self):
        req = dict(self.gl.required_terms(
            "The Great Tomb of Nazarick stood silent."))
        self.assertEqual(req["Great Tomb of Nazarick"], "Makam Agung Nazarick")

    def test_capitalisation_variant_still_demands_rendering(self):
        req = dict(self.gl.required_terms("YGGDRASIL is where Momon logged in."))
        self.assertEqual(req["Yggdrasil"], "Yggdrasil")

    def test_alias_still_injected_into_prompt(self):
        block = self.gl.prompt_block("Nazarick Short was quiet.")
        self.assertIn("Great Tomb of Nazarick → Makam Agung Nazarick", block)

    def test_spoiler_hits_detects_early_use(self):
        self.assertEqual(self.gl.spoiler_hits("Mereka menuju Nazarick.", 20), ["Nazarick"])
        self.assertEqual(self.gl.spoiler_hits("Mereka menuju Nazarick.", 45), [])

    def test_hash_changes_when_rendering_edited(self):
        before = self.gl.hash()
        self.gl.terms[0].id_text = "Yggdrasil Dunia"
        self.assertNotEqual(before, self.gl.hash())


class TestQc(unittest.TestCase):
    def setUp(self):
        self.gl = make_glossary()

    def test_flags_missing_glossary_term(self):
        fs = qc.check_paragraph(1, "The elder lich spoke.", "Sosok itu berbicara.",
                                [("elder lich", "lich kuno")], [], 5, self.gl)
        self.assertIn("glossary", [f["rule"] for f in fs])

    def test_flags_lost_inline_tag(self):
        fs = qc.check_paragraph(1, "It was <em>Yggdrasil</em> after all.",
                                "Itu adalah Yggdrasil.", [], ["em"], 5, self.gl)
        self.assertIn("tags", [f["rule"] for f in fs])

    def test_glossary_check_ignores_capitalisation_only(self):
        # "overlord" vs judul "Overlord": pilihan istilah benar, kapitalisasi beda
        fs = qc.check_paragraph(1, "This book is a version of the <em>Overlord</em> I wrote.",
                                "Buku ini adalah versi <em>Overlord</em> yang saya tulis.",
                                [("overlord", "overlord")], ["em"], 5, self.gl)
        self.assertEqual([f for f in fs if f["severity"] == "block"], [])

    def test_missing_em_tags_still_fail_qc(self):
        # paragraf Indonesia yang kehilangan seluruh <em> harus tetap ditolak
        fs = qc.check_paragraph(
            1, "Mare asked <em>him</em> about <em>his</em> getup.",
            "Mare yang bertanya kepadanya soal pakaiannya.", [], ["em", "em"], 5, self.gl)
        blocked = [f for f in fs if f["severity"] == "block"]
        self.assertTrue(any(f["rule"] == "tags" for f in blocked), fs)

    def test_flags_english_leftover(self):
        fs = qc.check_paragraph(1, "He was not there and she would not come.",
                                "He was not there and she would not come.",
                                [], [], 5, self.gl)
        rules = [f["rule"] for f in fs]
        self.assertIn("untranslated", rules)

    def test_flags_too_short(self):
        fs = qc.check_paragraph(1, "This sentence is quite long and needs a real translation.",
                                "Ya.", [], [], 5, self.gl)
        self.assertIn("length", [f["rule"] for f in fs])

    def test_clean_translation_has_no_block(self):
        fs = qc.check_paragraph(
            1, "The elder lich watched the two girls in silence.",
            "Lich kuno itu mengawasi kedua gadis dalam diam.", [], [], 5, self.gl)
        self.assertEqual([f for f in fs if f["severity"] == "block"], [])

    def test_dialogue_quotes_preserved(self):
        fs = qc.check_paragraph(1, "“Where are you going?” he asked.",
                                "Dia bertanya, mau ke mana.", [], [], 5, self.gl)
        self.assertIn("quotes", [f["rule"] for f in fs])


class TestKnowledgeBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Db(Path(self.tmp.name) / "t.sqlite3")
        self.sid = self.db.series_id("Uji")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_fact_visible_only_from_its_chapter(self):
        self.db.add_knowledge(self.sid, 5, "v01-Bab 5", "relation", "A", "hubungan dengan B",
                              "sekutu")
        self.db.commit()
        self.assertEqual(len(self.db.facts_visible(self.sid, 4)), 0)
        self.assertEqual(len(self.db.facts_visible(self.sid, 5)), 1)

    def test_superseded_fact_keeps_old_version_until_change(self):
        self.db.add_knowledge(self.sid, 5, "v01-Bab 5", "relation", "A", "hubungan dengan B",
                              "sekutu")
        self.db.add_knowledge(self.sid, 40, "v02-Bab 3", "relation", "A", "hubungan dengan B",
                              "pengkhianat")
        self.db.commit()
        at20 = self.db.facts_visible(self.sid, 20)
        at45 = self.db.facts_visible(self.sid, 45)
        self.assertEqual([r["value"] for r in at20], ["sekutu"])
        self.assertEqual([r["value"] for r in at45], ["pengkhianat"])

    def test_duplicate_fact_is_ignored(self):
        self.db.add_knowledge(self.sid, 3, "v01-Bab 3", "character", "A", "kelas", "pendekar")
        self.db.add_knowledge(self.sid, 9, "v01-Bab 9", "character", "A", "kelas", "pendekar")
        self.db.commit()
        rows = self.db.q("SELECT * FROM knowledge WHERE subject='A'")
        self.assertEqual(len(rows), 1)


class TestRenderDoc(unittest.TestCase):
    SRC = (
        b'<?xml version="1.0" encoding="utf-8"?>\n'
        b'<html xmlns="http://www.w3.org/1999/xhtml"><body>'
        b'<section><h1 class="chapter-title"><a href="../Text/toc.xhtml#x">'
        b'<span class="red">Chapter 1 | The End</span></a></h1>'
        b'<p class="noindent">First <em>Yggdrasil</em> line.</p>'
        b'<p>Second line with an anchor <a id="page-010"></a>inside.</p>'
        b'<p class="orn"><img alt="image" src="../Images/a.jpg"/></p>'
        b'</section></body></html>'
    )

    def test_replaces_text_keeps_markup_and_structure(self):
        out = render_doc(self.SRC, {(0, 0, 0, 0): "Bab 1 | Akhir",
                                    (0, 1): "Baris pertama <em>Yggdrasil</em>.",
                                    (0, 2): "Baris kedua dengan jangkar di dalamnya."},
                         {(0, 0, 0, 0)}, {(0, 2): [[0.5, "page-010"]]})
        text = out.decode("utf-8")
        self.assertIn("Bab 1 | Akhir", text)
        self.assertIn('<span class="red">', text)
        self.assertIn("<em>Yggdrasil</em>", text)
        self.assertIn("Baris kedua dengan jangkar", text)
        self.assertIn("page-010", text)
        self.assertIn('class="orn"', text)
        self.assertNotIn("First", text)
        self.assertTrue(text.lstrip().startswith("<?xml"))

    def test_tag_signature_counts_inline_tags(self):
        sig = tag_signature("Ini <em>satu</em> dan <span class=\"x\">dua</span>.")
        self.assertEqual(sig, ["em", "span[class=x]"])


class TestPronounRule(unittest.TestCase):
    """Aturan we → kita/kami harus benar-benar sampai ke prompt."""

    def _style(self):
        from novel_tr.style import Style, _deep_merge, DEFAULT_STYLE
        return Style(data=_deep_merge(DEFAULT_STYLE, {"series": "Uji"}))

    def test_rule_present_in_style_block(self):
        block = self._style().style_block()
        self.assertIn("kita vs kami", block)
        self.assertIn("KITA bila lawan bicara ikut termasuk", block)
        self.assertIn("KAMI bila lawan bicara TIDAK termasuk", block)

    def test_rule_present_in_prompt_sent_to_model(self):
        from novel_tr.glossary import Glossary
        from novel_tr.prompts import build_translate_prompt
        style = self._style()
        system, user = build_translate_prompt(
            style, Glossary(series="Uji"), [{"id": 1, "text": "We will handle it."}],
            "", "", "", "", 1)
        self.assertIn("KITA bila lawan bicara ikut termasuk", user)
        self.assertIn("KAMI bila lawan bicara TIDAK termasuk", user)
        self.assertIn("our/ours/us", user)


def _load_script_module(name: str, rel: str):
    import importlib.util
    path = Path(__file__).resolve().parent.parent / rel
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestPronounEditGuard(unittest.TestCase):
    """Mode edit hanya boleh mengubah kami/kita; selain itu harus ditolak."""

    @classmethod
    def setUpClass(cls):
        cls.mod = _load_script_module("rtp", "scripts/retranslate_pronouns.py")

    def test_pronoun_swap_accepted(self):
        old = "“Ya, kami baik-baik saja! Akhir-akhir ini membosankan.”"
        new = "“Ya, kita baik-baik saja! Akhir-akhir ini membosankan.”"
        self.assertEqual(self.mod.mask_pronouns(old), self.mod.mask_pronouns(new))

    def test_other_word_change_rejected(self):
        old = "“Ya, kami baik-baik saja!”"
        new = "“Ya, kami sehat-sehat saja!”"
        self.assertNotEqual(self.mod.mask_pronouns(old), self.mod.mask_pronouns(new))

    def test_punctuation_change_rejected(self):
        old = "Kami tidak akan pergi."
        new = "Kami tidak akan pergi!"
        self.assertNotEqual(self.mod.mask_pronouns(old), self.mod.mask_pronouns(new))

    def test_added_pronoun_rejected(self):
        old = "Kami berangkat sekarang."
        new = "Kami dan kita berangkat sekarang."
        self.assertNotEqual(self.mod.mask_pronouns(old), self.mod.mask_pronouns(new))

    def test_tag_change_rejected(self):
        from novel_tr.epub import tag_signature
        old = "Itu <em>Yggdrasil</em> yang kita kenal."
        new = "Itu Yggdrasil yang kita kenal."
        # tag yang hilang ikut mengubah teks, jadi tertangkap dua lapis:
        self.assertNotEqual(self.mod.mask_pronouns(old), self.mod.mask_pronouns(new))
        self.assertNotEqual(tag_signature(old), tag_signature(new))


class TestStyleVoice(unittest.TestCase):
    def test_profile_block_mentions_first_and_second_person(self):
        from novel_tr.style import Style
        st = Style(data={"register": {}, "honorifics": {"policy": "localize", "map": {"san": "Kak"}},
                         "rules": {}, "extra_instructions": []},
                   characters={"HeroHero": VoiceProfile("HeroHero", "gue", "lu", "santai",
                                                       "banyak mengeluh",
                                                       aliases=["HeroHero"])})
        block = st.voice_block("HeroHero logged in.")
        self.assertIn("gue", block)
        self.assertIn("lu", block)

    def test_honorific_policy_localize_uses_map(self):
        from novel_tr.style import Style
        st = Style(data={"register": {}, "rules": {}, "extra_instructions": [],
                         "honorifics": {"policy": "localize", "map": {"san": "Kak"}}})
        self.assertIn("Kak", st.honorific_block())


if __name__ == "__main__":
    unittest.main(verbosity=2)
