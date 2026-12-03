"""Contract, fidelity and malformed-input tests for all localization adapters."""

from __future__ import annotations

import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

from stalker_translate_core.formats import (
    ASSAdapter,
    Document,
    Entry,
    FormatError,
    FormatRegistry,
    JSONLocalizationAdapter,
    LocresAdapter,
    POAdapter,
    RenPyAdapter,
    SRTAdapter,
    VDFAdapter,
    XLIFFAdapter,
    detect_format,
    extract_entries,
    extract_placeholders,
    parse_document,
    registry,
    render_document,
    translate_file,
    validate_document_data,
)

FIXTURES = ROOT / "tests" / "fixtures" / "formats"
CASES = (
    (
        "catalog.po",
        "po",
        ("hud.enter\x00Press {key} to enter the Zone", "Artifact detected"),
    ),
    ("dialogue.xlf", "xliff", ("hud.enter", "hud.health")),
    ("dialogue.srt", "srt", ("1", "2")),
    ("dialogue.ass", "ass", ("event:0", "event:1")),
    ("en.json", "json", ("/language", "/hud/enter")),
    ("localization.vdf", "vdf", ("Localization\x00Tokens\x00enter_zone",)),
    ("scene.rpy", "renpy", ("start:0", "start:1")),
    ("Game.locres", "locres", ("UI\x00enter_zone", "UI\x00artifact_count")),
)


class FixtureContractTests(unittest.TestCase):
    def test_registry_contains_exactly_eight_builtin_formats(self):
        self.assertEqual(
            set(registry.names()),
            {"po", "xliff", "srt", "ass", "json", "vdf", "renpy", "locres"},
        )
        for name in registry.names():
            self.assertIs(registry.get(name).name, name)

    def test_detects_every_realistic_fixture(self):
        for filename, expected, _ in CASES:
            with self.subTest(format=expected):
                path = FIXTURES / filename
                self.assertEqual(detect_format(path.read_bytes(), path.name), expected)
                self.assertEqual(
                    parse_document(path.read_bytes(), path.name).format, expected
                )

    def test_parse_extract_render_validate_contract_for_every_fixture(self):
        for filename, format_name, expected_ids in CASES:
            with self.subTest(format=format_name):
                path = FIXTURES / filename
                data = path.read_bytes()
                adapter = registry.get(format_name)
                document = adapter.parse(data, path.name)
                self.assertIsInstance(document, Document)
                self.assertGreater(len(document.entries), 0)
                self.assertEqual(
                    tuple(entry.id for entry in document.entries)[: len(expected_ids)],
                    expected_ids,
                )
                self.assertEqual(extract_entries(document), document.entries)
                self.assertEqual(adapter.validate(document), ())
                self.assertEqual(validate_document_data(document), ())
                rendered = adapter.render(document)
                reparsed = adapter.parse(rendered, path.name)
                self.assertEqual(
                    [
                        (entry.id, entry.source, entry.placeholders)
                        for entry in reparsed.entries
                    ],
                    [
                        (entry.id, entry.source, entry.placeholders)
                        for entry in document.entries
                    ],
                )
                for entry in document.entries:
                    self.assertEqual(dict(entry.provenance)["format"], format_name)
                    self.assertTrue(entry.id)
                    self.assertEqual(
                        entry.placeholders, extract_placeholders(entry.source)
                    )

    def test_translation_pipeline_preserves_ids_order_and_placeholders_for_all_formats(
        self,
    ):
        for filename, format_name, _ in CASES:
            with self.subTest(format=format_name):
                path = FIXTURES / filename
                document = parse_document(path.read_bytes(), path.name)
                entry = next(item for item in document.entries if item.placeholders)
                translation = "译文：" + entry.source
                translated_document = registry.get(format_name).extract(
                    document, {entry.id: translation}
                )
                translated = translated_document.entries
                self.assertEqual(
                    [item.id for item in translated],
                    [item.id for item in document.entries],
                )
                self.assertEqual(
                    translated[document.entries.index(entry)].target, translation
                )
                rendered = render_document(translated_document)
                reparsed = parse_document(rendered, path.name)
                roundtrip = next(
                    item for item in reparsed.entries if item.id == entry.id
                )
                self.assertEqual(roundtrip.target, translation)
                self.assertEqual(roundtrip.placeholders, entry.placeholders)
                self.assertEqual(validate_document_data(reparsed), ())

    def test_text_renderers_without_changes_are_byte_stable(self):
        for filename in (
            "catalog.po",
            "dialogue.srt",
            "dialogue.ass",
            "localization.vdf",
            "scene.rpy",
        ):
            with self.subTest(filename=filename):
                path = FIXTURES / filename
                data = path.read_bytes()
                self.assertEqual(
                    render_document(parse_document(data, path.name)),
                    data.decode("utf-8"),
                )

    def test_locres_unchanged_roundtrip_is_byte_identical(self):
        path = FIXTURES / "Game.locres"
        data = path.read_bytes()
        self.assertEqual(render_document(parse_document(data, path.name)), data)


class SharedModelTests(unittest.TestCase):
    def test_entry_rejects_incorrect_placeholder_snapshot(self):
        with self.assertRaises(FormatError):
            Entry("x", "Hello {name}", placeholders=("{other}",))

    def test_extract_rejects_unknown_ids_and_non_string_translation(self):
        document = Document("json", (Entry("x", "Hello"),))
        with self.assertRaisesRegex(FormatError, "unknown entry ids"):
            document.extract({"missing": "world"})
        with self.assertRaisesRegex(FormatError, "must be a string"):
            document.extract({"x": 3})  # type: ignore[dict-item]

    def test_placeholder_validation_checks_multiplicity_not_just_presence(self):
        document = Document("json", (Entry("x", "{a} {a} {b}"),))
        with self.assertRaisesRegex(FormatError, "placeholder"):
            document.extract({"x": "{a} {b}"})
        with self.assertRaisesRegex(FormatError, "placeholder"):
            document.extract({"x": "{a} {a} {b} {c}"})
        translated = document.extract({"x": "{b} {a} {a}"})
        self.assertEqual(translated.entries[0].placeholders, ("{a}", "{a}", "{b}"))

    def test_placeholder_extractor_covers_supported_syntaxes(self):
        text = "%s %d {name} {0} ${value} [player] <b>x</b> {\\i1}"
        self.assertEqual(
            extract_placeholders(text),
            (
                "%s",
                "%d",
                "{name}",
                "{0}",
                "${value}",
                "[player]",
                "<b>",
                "</b>",
                "{\\i1}",
            ),
        )

    def test_document_rejects_duplicate_ids(self):
        with self.assertRaisesRegex(FormatError, "duplicate entry ids"):
            Document("json", (Entry("x", "a"), Entry("x", "b")))

    def test_registry_rejects_mismatched_names_and_unknown_formats(self):
        local = FormatRegistry()
        with self.assertRaisesRegex(FormatError, "does not match"):
            local.register("other", SRTAdapter())
        local.register("srt", SRTAdapter())
        with self.assertRaisesRegex(FormatError, "unsupported format"):
            local.get("missing")

    def test_unknown_binary_content_does_not_crash_detection(self):
        with self.assertRaises(FormatError):
            detect_format(b"\xff\xfe\x00\x01", "unknown.bin")


class FormatSpecificTests(unittest.TestCase):
    def test_po_header_context_plural_and_existing_targets(self):
        document = POAdapter().parse((FIXTURES / "catalog.po").read_bytes())
        self.assertEqual(document.metadata["language"], "en")
        self.assertEqual(document.entries[0].context, "hud.enter")
        self.assertEqual(document.entries[0].target, "按 {key} 进入隔离区")
        plural = document.entries[-2:]
        self.assertEqual(
            [entry.source for entry in plural],
            ["Found %d artifact", "Found %d artifacts"],
        )
        self.assertEqual(
            [entry.provenance_dict["plural_index"] for entry in plural], ["0", "1"]
        )
        translated = document.extract({plural[1].id: "共找到 %d 件遗物"})
        rendered = POAdapter().render(translated)
        self.assertIn('msgstr[1] "共找到 %d 件遗物"', rendered)
        self.assertEqual(
            POAdapter().parse(rendered).entries[-1].target, "共找到 %d 件遗物"
        )

    def test_po_multiline_strings_survive_translation(self):
        raw = 'msgid "line one\\nline two {name}"\nmsgstr ""\n"old\\n"\n"target"\n'
        document = POAdapter().parse(raw)
        translated = document.extract(
            {document.entries[0].id: "第一行 {name}\\n第二行"}
        )
        reparsed = POAdapter().parse(POAdapter().render(translated))
        self.assertEqual(reparsed.entries[0].target, "第一行 {name}\\n第二行")

    def test_xliff_inline_ph_is_preserved(self):
        adapter = XLIFFAdapter()
        document = adapter.parse((FIXTURES / "dialogue.xlf").read_bytes())
        entry = document.entries[0]
        self.assertEqual(entry.placeholders, ("<Enter>",))
        translated = document.extract({entry.id: "按 <Enter> 继续"})
        rendered = adapter.render(translated)
        self.assertIn('<ph id="1">&lt;Enter&gt;</ph>', rendered)
        reparsed = adapter.parse(rendered)
        self.assertEqual(reparsed.entries[0].target, "按 <Enter> 继续")
        self.assertEqual(reparsed.entries[0].placeholders, entry.placeholders)

    def test_xliff_2_units_and_segments(self):
        raw = """<xliff xmlns="urn:oasis:names:tc:xliff:document:2.0" version="2.0">
          <file id="f1"><unit id="u1"><segment id="s1"><source>Hello {name}</source></segment>
          <segment id="s2"><source>Second</source><target>第二次</target></segment></unit></file></xliff>"""
        adapter = XLIFFAdapter()
        document = adapter.parse(raw)
        self.assertEqual(
            [entry.id for entry in document.entries], ["u1\x00s1", "u1\x00s2"]
        )
        translated = document.extract({document.entries[0].id: "你好 {name}"})
        reparsed = adapter.parse(adapter.render(translated))
        self.assertEqual(reparsed.entries[0].target, "你好 {name}")

    def test_srt_multiline_and_html_tokens(self):
        document = SRTAdapter().parse((FIXTURES / "dialogue.srt").read_bytes())
        self.assertIn("\n", document.entries[1].source)
        self.assertEqual(document.entries[1].placeholders, ("<i>", "</i>", "%d"))
        self.assertEqual(document.entries[0].context, "00:00:01,000 --> 00:00:04,250")

    def test_ass_keeps_commas_override_tags_and_speaker_context(self):
        document = ASSAdapter().parse((FIXTURES / "dialogue.ass").read_bytes())
        self.assertIn(", {player}.", document.entries[0].source)
        self.assertEqual(
            document.entries[0].placeholders, ("{\\i1}", "{player}", "{\\i0}")
        )
        self.assertIn("speaker: Sidorovich", document.entries[1].context)

    def test_json_pointer_ids_preserve_special_and_numeric_keys(self):
        document = JSONLocalizationAdapter().parse((FIXTURES / "en.json").read_bytes())
        ids = [entry.id for entry in document.entries]
        self.assertIn("/hud/special~1key~0name", ids)
        self.assertIn("/0", ids)
        self.assertIn("/quests/1/title", ids)
        translated = document.extract({"/hud/special~1key~0name": "使用 [item]"})
        reparsed = JSONLocalizationAdapter().parse(
            JSONLocalizationAdapter().render(translated)
        )
        self.assertEqual(
            reparsed.entries[ids.index("/hud/special~1key~0name")].target, "使用 [item]"
        )

    def test_vdf_quotes_translations_with_spaces_and_keeps_comments(self):
        adapter = VDFAdapter()
        document = adapter.parse((FIXTURES / "localization.vdf").read_bytes())
        translated = document.extract({document.entries[0].id: "按 {key} 进入"})
        rendered = adapter.render(translated)
        self.assertIn('"enter_zone" "按 {key} 进入"', rendered)
        self.assertIn("// Gameplay strings", rendered)
        self.assertEqual(adapter.parse(rendered).entries[0].target, "按 {key} 进入")

    def test_renpy_menu_triple_quotes_and_translation_blocks(self):
        adapter = RenPyAdapter()
        document = adapter.parse((FIXTURES / "scene.rpy").read_bytes())
        self.assertEqual(len(document.entries), 7)
        self.assertIn("\n", document.entries[4].source)
        self.assertEqual(document.entries[-1].target, "这里有新鲜的遗物！")
        translated = document.extract({document.entries[-1].id: "遗物便宜卖！"})
        rendered = adapter.render(translated)
        self.assertIn('new "遗物便宜卖！"', rendered)
        self.assertIn('old "Fresh artifacts for sale!"', rendered)
        self.assertEqual(adapter.parse(rendered).entries[-1].target, "遗物便宜卖！")

    def test_renpy_crlf_triple_quoted_render_span(self):
        raw = 'label x:\r\n    e """first\r\nsecond [name]"""\r\n'
        adapter = RenPyAdapter()
        document = adapter.parse(raw)
        translated = document.extract(
            {document.entries[0].id: "第一行 [name]\r\n第二行"}
        )
        reparsed = adapter.parse(adapter.render(translated))
        self.assertEqual(reparsed.entries[0].target, "第一行 [name]\r\n第二行")

    def test_locres_rebuild_preserves_hashes_namespaces_and_deduplicates(self):
        adapter = LocresAdapter()
        path = FIXTURES / "Game.locres"
        document = adapter.parse(path.read_bytes())
        original_hashes = [
            entry.provenance_dict["source_hash"] for entry in document.entries
        ]
        target = "再见"
        translated = document.extract(
            {
                "Dialogue\x00trader_greeting": target,
                "Dialogue\x00trader_farewell": target,
            }
        )
        rendered = adapter.render(translated)
        self.assertEqual(rendered[16], 1)
        reparsed = adapter.parse(rendered)
        self.assertEqual(
            [entry.id for entry in reparsed.entries],
            [entry.id for entry in document.entries],
        )
        self.assertEqual(
            [entry.provenance_dict["source_hash"] for entry in reparsed.entries],
            original_hashes,
        )
        self.assertEqual(
            reparsed.entries[2].provenance_dict["string_index"],
            reparsed.entries[3].provenance_dict["string_index"],
        )
        # Rendering must not mutate the parsed document's native string indexes.
        self.assertEqual(adapter.render(document), path.read_bytes())
        self.assertEqual(adapter.render(translated), rendered)

    def test_render_rejects_placeholder_damage_for_every_format(self):
        from dataclasses import replace

        for filename, format_name, _ in CASES:
            with self.subTest(format=format_name):
                document = parse_document((FIXTURES / filename).read_bytes(), filename)
                entry = next(item for item in document.entries if item.placeholders)
                damaged = replace(
                    document,
                    entries=tuple(
                        replace(item, target="damaged") if item.id == entry.id else item
                        for item in document.entries
                    ),
                )
                with self.assertRaises(FormatError):
                    render_document(damaged)

    def test_legal_subtitle_overlaps_are_accepted(self):
        srt = (
            "1\n00:00:01,000 --> 00:00:03,000\na\n\n"
            "2\n00:00:02,000 --> 00:00:04,000\nb\n"
        )
        self.assertEqual(len(SRTAdapter().parse(srt).entries), 2)
        ass = (
            "[Events]\nFormat: Layer, Start, End, Text\n"
            "Dialogue: 0,0:00:01.00,0:00:03.00,a\n"
            "Dialogue: 0,0:00:02.00,0:00:04.00,b\n"
        )
        self.assertEqual(len(ASSAdapter().parse(ass).entries), 2)

    def test_vdf_empty_objects_are_preserved_but_not_extracted(self):
        adapter = VDFAdapter()
        document = adapter.parse('"root" { "empty" { } "text" "hello" }')
        self.assertEqual([entry.id for entry in document.entries], ["root\x00text"])
        self.assertEqual(
            adapter.render(document), '"root" { "empty" { } "text" "hello" }'
        )


class FormatPipelineTests(unittest.TestCase):
    def test_translate_file_roundtrip_and_atomic_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.po"
            source.write_text('msgid "Hello {name}"\nmsgstr ""\n', encoding="utf-8")
            output = Path(tmp) / "translated.po"
            document, rendered, issues = translate_file(
                source,
                lambda text, _src, _tgt: "你好 " + text,
                output=output,
            )
            self.assertFalse(issues)
            self.assertTrue(output.is_file())
            self.assertEqual(parse_document(output.read_bytes(), source.name).entries,
                             document.entries)
            self.assertEqual(document.entries[0].target, "你好 Hello {name}")
            self.assertIsInstance(rendered, str)

    def test_translate_file_concurrent_writers_do_not_race(self):
        # Every writer must use its own temp file; a shared "<target>.part"
        # lets writers overwrite/unlink each other and corrupt the output.
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.po"
            source.write_text('msgid "Hello {name}"\nmsgstr ""\n', encoding="utf-8")
            output = Path(tmp) / "translated.po"
            errors: list[Exception] = []

            def worker():
                try:
                    translate_file(
                        source, lambda text, _src, _tgt: "你好 " + text,
                        output=output)
                except Exception as exc:  # pragma: no cover - regression guard
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertFalse(errors, errors)
            self.assertEqual(output.read_text(encoding="utf-8").count("你好 Hello"), 1)
            leftovers = sorted(path.name for path in Path(tmp).glob("*part*"))
            self.assertFalse(leftovers, leftovers)

    def test_translate_file_rejects_placeholder_damage(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.po"
            source.write_text('msgid "Hello {name}"\nmsgstr ""\n', encoding="utf-8")
            output = Path(tmp) / "bad.po"
            with self.assertRaises(FormatError):
                translate_file(
                    source,
                    lambda _source, _src, _tgt: "damaged",
                    output=output,
                )
            self.assertFalse(output.exists())


class MalformedInputTests(unittest.TestCase):
    def assert_malformed(self, adapter: str, data: str | bytes, filename: str = ""):
        instance = registry.get(adapter)
        with self.assertRaises(FormatError):
            instance.parse(data, filename)
        issues = instance.validate(data)
        self.assertTrue(issues)
        self.assertTrue(all(issue.severity == "error" for issue in issues))
        self.assertEqual(issues[0].code, "malformed")

    def test_malformed_po(self):
        self.assert_malformed("po", 'msgid "x"\nmsgstr[0] "y"\n')
        self.assert_malformed("po", 'msgid "unterminated\nmsgstr "x"\n')
        self.assert_malformed("po", 'msgctxt "ctx"\nmsgstr "x"\n')

    def test_malformed_xliff(self):
        self.assert_malformed("xliff", '<xliff version="1.2"><file>')
        self.assert_malformed(
            "xliff",
            '<xliff xmlns="urn:oasis:names:tc:xliff:document:1.2" version="9.9"/>',
        )
        self.assert_malformed(
            "xliff",
            '<xliff xmlns="urn:oasis:names:tc:xliff:document:1.2" version="1.2">'
            '<file><body><trans-unit id="x"><target>no source</target></trans-unit>'
            "</body></file></xliff>",
        )

    def test_malformed_srt(self):
        self.assert_malformed("srt", "1\n00:00:01,000 --> bad\ntext\n")
        self.assert_malformed("srt", "1\n00:00:04,000 --> 00:00:01,000\ntext\n")
        self.assert_malformed("srt", "1\n00:00:01,000 --> 00:00:02,000\n\n")
        self.assert_malformed(
            "srt",
            "1\n00:00:01,000 --> 00:00:03,000\na\n\n"
            "1\n00:00:02,000 --> 00:00:04,000\nb\n",
        )

    def test_malformed_ass(self):
        self.assert_malformed(
            "ass", "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,x\n"
        )
        self.assert_malformed(
            "ass",
            "[Events]\nFormat: Layer, Start, End, Text\nDialogue: 0,0:00:01.00,0:00:02.00\n",
        )
        self.assert_malformed(
            "ass",
            "[Events]\nFormat: Layer, Start, End, Text\nDialogue: 0,bad,0:00:02.00,x\n",
        )
        self.assert_malformed(
            "ass",
            "[Events]\nFormat: Layer, Start, End, Text\nDialogue: 0,0:00:01.00,0:00:02.00,{\\i1x\n",
        )

    def test_malformed_json(self):
        self.assert_malformed("json", '{"x": "a", "x": "b"}')
        self.assert_malformed("json", '{"x": NaN}')
        self.assert_malformed("json", '"not a localization root"')
        self.assert_malformed("json", '{"x": "unterminated}')

    def test_malformed_vdf(self):
        self.assert_malformed("vdf", '"root" { "x" "unterminated }')
        self.assert_malformed("vdf", '"root" { "x" "y" ')
        self.assert_malformed("vdf", '"root" { "x" "a" "x" "b" }')
        self.assert_malformed("vdf", '"root" { } trailing')

    def test_malformed_renpy(self):
        self.assert_malformed("renpy", 'label x:\n    e "unterminated\n')
        self.assert_malformed("renpy", 'translate zh x:\n    old "source"\n')
        self.assert_malformed("renpy", 'translate zh x:\n    new "target"\n')

    def test_locres_rejects_bad_magic_truncation_and_version(self):
        data = (FIXTURES / "Game.locres").read_bytes()
        self.assert_malformed("locres", b"not a locres")
        self.assert_malformed("locres", data[:20])
        for version in (0, 2, 3, 255):
            with self.subTest(version=version):
                malformed = data[:16] + bytes([version]) + data[17:]
                with self.assertRaisesRegex(
                    FormatError, f"unsupported .locres version {version}"
                ):
                    LocresAdapter().parse(malformed)
                self.assert_malformed("locres", malformed)

    def test_locres_rejects_bad_offsets_indexes_and_trailing_bytes(self):
        data = (FIXTURES / "Game.locres").read_bytes()
        self.assert_malformed(
            "locres", data[:17] + struct.pack("<Q", 999999) + data[25:]
        )
        self.assert_malformed("locres", data[:17] + struct.pack("<Q", 24) + data[25:])
        self.assert_malformed("locres", data + b"junk")
        # First key starts after namespace count, namespace FString and key count.
        key_start = 25 + 4 + (4 + len(b"UI\0")) + 4 + (4 + len(b"enter_zone\0")) + 4
        bad_index = data[:key_start] + struct.pack("<I", 999) + data[key_start + 4 :]
        self.assert_malformed("locres", bad_index)


if __name__ == "__main__":
    unittest.main()
