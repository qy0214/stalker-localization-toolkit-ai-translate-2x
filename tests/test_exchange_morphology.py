# -*- coding: utf-8 -*-
"""TBX/TMX、可选词形与上下文术语提示回归。"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(ROOT / "tools"))
from stalker_translate_core.exchange import (  # noqa: E402
    export_csv,
    export_tbx,
    export_tmx,
    import_csv,
    import_tbx,
    import_tmx,
)
from stalker_translate_core.glossary import glossary_hint_block  # noqa: E402
from stalker_translate_core.morphology import (  # noqa: E402
    MorphologyNormalizer,
    conservative_stem,
)
from termbase_exchange import main as exchange_main  # noqa: E402


class ExchangeMorphologyTests(unittest.TestCase):
    def test_tbx_roundtrip_preserves_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "terms.tbx"
            export_tbx({"Zone": "禁区"}, path,
                       {"Zone": {"status": "translate", "provenance": "test"}})
            rows = import_tbx(path)
            self.assertEqual(rows[0]["source"], "Zone")
            self.assertEqual(rows[0]["target"], "禁区")
            self.assertEqual(rows[0]["status"], "translate")
            self.assertEqual(rows[0]["provenance"], "test")

    def test_tmx_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "terms.tmx"
            export_tmx({"Привет": "你好"}, path)
            rows = import_tmx(path)
            self.assertEqual(rows[0]["source"], "Привет")
            self.assertEqual(rows[0]["target"], "你好")

    def test_tmx_roundtrip_preserves_context_terms_and_provenance(self):
        rows = [
            {
                "id": "dialog-17",
                "source": "Зона",
                "target": "禁区",
                "context": "Иди в Зону.\nОсторожно, мутанты.",
                "terms": ["Зона", "мутанты", "禁区"],
                "provenance": "human:reviewer-7; glossary:v3",
                "status": "approved",
            },
            {
                "id": "dialog-18",
                "source": "Зона",
                "target": "区域（语境二）",
                "context": "Вторичный контекст",
                "terms": {"preferred": "区域", "forbidden": ["Zone"]},
                "provenance": "import:legacy.csv",
                "status": "contextual",
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "terms.tmx"
            export_tmx(rows, path)
            root = ET.parse(path).getroot()
            self.assertEqual([prop.get("type") for prop in root.findall(
                "./body/tu/prop")], [
                    "context", "terms", "provenance", "status",
                    "context", "terms", "provenance", "status",
                ])
            imported = import_tmx(path)
        self.assertEqual(imported, rows)

    def test_tmx_mapping_details_and_standard_notes_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "terms.tmx"
            export_tmx({"Boar": "野猪"}, path, details={
                "Boar": {
                    "id": "term-boar",
                    "context": "A boar attacked the stalker.",
                    "terms": ["boar", "wild boar"],
                    "provenance": "curated-2026-11-26",
                    "status": "translate",
                },
            })
            imported = import_tmx(path)
            self.assertEqual(imported[0]["source"], "Boar")
            self.assertEqual(imported[0]["target"], "野猪")
            self.assertEqual(imported[0]["id"], "term-boar")
            self.assertEqual(imported[0]["context"],
                             "A boar attacked the stalker.")
            self.assertEqual(imported[0]["terms"], ["boar", "wild boar"])
            self.assertEqual(imported[0]["provenance"], "curated-2026-11-26")
            self.assertEqual(imported[0]["status"], "translate")

            external = Path(tmp) / "external.tmx"
            external.write_text(
                '<tmx version="1.4"><body><tu id="external-1">'
                '<prop type="context">Outside context</prop>'
                '<prop type="terms">["external term"]</prop>'
                '<note type="provenance">vendor:catalog-v2</note>'
                '<tuv xml:lang="ru"><seg>Привет</seg></tuv>'
                '<tuv xml:lang="zh-Hans"><seg>你好</seg></tuv>'
                '</tu></body></tmx>', encoding="utf-8")
            row = import_tmx(external)[0]
            self.assertEqual(row["context"], "Outside context")
            self.assertEqual(row["terms"], ["external term"])
            self.assertEqual(row["provenance"], "vendor:catalog-v2")

    def test_tmx_roundtrip_uses_declared_language_codes(self):
        rows = [{"id": "eng-chs", "source": "Hello", "target": "你好",
                 "source_lang": "eng", "target_lang": "chs"}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "languages.tmx"
            export_tmx(rows, path)
            imported = import_tmx(path)
        self.assertEqual(imported, rows)

    def test_csv_roundtrip_preserves_context_terms_and_provenance(self):
        rows = [
            {
                "id": "csv-7",
                "source": "Zone, East",
                "target": "禁区，东部",
                "context": 'First line\nSecond "quoted" line',
                "terms": ["Zone", "East Zone", "禁区"],
                "provenance": "human:reviewer-2",
                "status": "approved",
                "source_lang": "eng",
                "target_lang": "chs",
            },
            {
                "id": "csv-8",
                "source": "Boar",
                "target": "野猪",
                "context": "A boar attacked.",
                "terms": {"preferred": "野猪", "forbidden": ["猪"]},
                "provenance": "glossary:v3",
                "status": "translate",
                "source_lang": "eng",
                "target_lang": "chs",
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "terms.csv"
            export_csv(rows, path)
            self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))
            imported = import_csv(path)
        self.assertEqual(imported, rows)

    def test_csv_mapping_details_remain_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "terms.csv"
            export_csv({"Zone": "禁区"}, path, details={
                "Zone": {"context": "The Zone", "terms": ["Zone"],
                         "provenance": "test", "status": "translate"},
            })
            row = import_csv(path)[0]
        self.assertEqual(row["source"], "Zone")
        self.assertEqual(row["target"], "禁区")
        self.assertEqual(row["context"], "The Zone")
        self.assertEqual(row["terms"], ["Zone"])
        self.assertEqual(row["provenance"], "test")
        self.assertEqual(row["status"], "translate")
        self.assertEqual(row["source_lang"], "ru")
        self.assertEqual(row["target_lang"], "zh-Hans")

    def test_exchange_cli_preserves_duplicate_sources_and_metadata(self):
        rows = [
            {"id": "one", "source": "Zone", "target": "禁区",
             "context": "first", "terms": ["Zone"],
             "provenance": "first-source", "status": "translate"},
            {"id": "two", "source": "Zone", "target": "区域",
             "context": "second", "terms": ["Zone"],
             "provenance": "second-source", "status": "contextual"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "rows.json"
            source.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            for kind in ("tmx", "csv"):
                output = root / ("terms." + kind)
                imported = root / (kind + "-import.json")
                with patch.object(sys, "argv", [
                    "termbase_exchange.py", kind + "-export",
                    "--in", str(source), "--out", str(output),
                ]), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(exchange_main(), 0)
                with patch.object(sys, "argv", [
                    "termbase_exchange.py", kind + "-import",
                    "--in", str(output), "--out", str(imported),
                ]), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(exchange_main(), 0)
                restored = json.loads(imported.read_text(encoding="utf-8"))
                self.assertEqual(len(restored), 2)
                self.assertEqual([row["id"] for row in restored], ["one", "two"])
                self.assertEqual([row["context"] for row in restored],
                                 ["first", "second"])
                self.assertEqual([row["terms"] for row in restored],
                                 [["Zone"], ["Zone"]])
                self.assertEqual([row["provenance"] for row in restored],
                                 ["first-source", "second-source"])

    def test_morphology_is_optional_and_conservative(self):
        normalizer = MorphologyNormalizer(enabled=False)
        self.assertFalse(normalizer.available)
        self.assertEqual(normalizer.normalize("ЗОНА"), "зона")
        self.assertEqual(conservative_stem("Зоной"), "зон")

    def test_context_prioritizes_relevant_terms(self):
        block, _cost = glossary_hint_block(
            [("Boar", "野猪"), ("Zone", "禁区")], context="The Zone is dangerous.")
        self.assertLess(block.index("Zone"), block.index("Boar"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
