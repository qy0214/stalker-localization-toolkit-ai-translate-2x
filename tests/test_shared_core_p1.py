# -*- coding: utf-8 -*-
"""Shared-core P1 regressions: ownership, stale apply, backups and QA gates."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

from stalker_translate_core.offline_job import OfflineTranslationJob  # noqa: E402
from stalker_translate_core.termbase import Termbase  # noqa: E402
from stalker_translate_core.vendor import load_vendor  # noqa: E402
from stalker_translate_core.xray import read_encoding_chain  # noqa: E402


class FakeServer:
    model_id = "test-model"
    prompt_mode = "prompt-a"
    sampling = {"temperature": 0.1}

    def __init__(self):
        self.calls = []

    def translate(self, text, _lang, _target, **_kwargs):
        self.calls.append(text)
        return "译文：" + text

    def translate_batch(self, lines, _lang, _target, **_kwargs):
        self.calls.extend(lines)
        return "\n".join("[%d] 译文：%s" % (i + 1, line)
                         for i, line in enumerate(lines))


class SharedCoreP1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ait_shared_p1_")
        self.root = Path(self.tmp.name)
        self.parser = load_vendor(str(ROOT / "assets" / "xray_pkg.zip"))
        self.termbase_path = self.root / "termbase.json"
        self.termbase_path.write_text("{}", encoding="utf-8")
        self.rel = "configs/text/st_items.xml"
        self.source = self.root / "in" / self.rel
        self.output = self.root / "out" / self.rel
        self.source.parent.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def make_job(self, server=None, glossary=None, **kwargs):
        options = dict(
            out_dir=str(self.root / "out"), glossary=glossary or {},
            auto_session_terms=False, freq_names=False, tm_lite=False,
            force_glossary=False, protect_proper=False,
            log=lambda *_args, **_kw: None,
            detail=lambda *_args, **_kw: None,
            pipeline_version="p1-test",
        )
        options.update(kwargs)
        return OfflineTranslationJob(
            self.parser, server or FakeServer(), str(self.root / "in"),
            "text", "eng", "chs", termbase=Termbase(str(self.termbase_path)),
            data_root=str(self.root), **options)

    def write_source(self, entries):
        body = "".join('<string id="%s"><text>%s</text></string>' % pair
                       for pair in entries)
        self.source.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<string_table>' + body + '</string_table>\n', encoding="utf-8")

    def values(self, path):
        entities = self.parser.parse_xray_text_xml(
            str(path), read_encoding_chain(str(path))) or []
        return {entity.id: self.parser.getRecommendLangText(
            entity, "chs")[1] for entity in entities}

    def test_manual_edit_survives_and_is_persisted(self):
        self.write_source([("a", "Open the door.")])
        first_server = FakeServer()
        self.assertTrue(self.make_job(first_server).run())
        self.output.write_text(
            self.output.read_text(encoding="utf-8").replace(
                "译文：Open the door.", "人工修订。"), encoding="utf-8")

        second_server = FakeServer()
        second_server.prompt_mode = "prompt-b"
        second = self.make_job(second_server)
        self.assertTrue(second.run())
        self.assertEqual(second_server.calls, [])
        self.assertEqual(self.values(self.output)["a"], "人工修订。")
        saved = json.loads((self.root / "out" / ".ai_translate_provenance.json")
                           .read_text(encoding="utf-8"))
        self.assertTrue(saved["entries"][self.rel + "::a"]["user_edited"])

        third_server = FakeServer()
        third = self.make_job(third_server, glossary={"Door": "门"})
        third._load_provenance(str(self.root / "out"))
        self.assertTrue(third.run())
        self.assertEqual(third_server.calls, [])
        self.assertEqual(self.values(self.output)["a"], "人工修订。")

    def test_manual_structural_edit_protects_whole_file_across_source_change(self):
        self.write_source([("a", "Open the door.")])
        self.assertTrue(self.make_job().run())
        self.output.write_text(
            self.output.read_text(encoding="utf-8").replace(
                "</string_table>", "<!-- manual structure --></string_table>"),
            encoding="utf-8")
        observer = self.make_job()
        observer._load_provenance(str(self.root / "out"))
        state = observer._capture_table_state(
            str(self.source), str(self.output), self.rel)
        self.assertTrue(state["file_protected"])
        observer._save_provenance(str(self.root / "out"))
        saved = json.loads((self.root / "out" / ".ai_translate_provenance.json")
                           .read_text(encoding="utf-8"))
        self.assertIn(self.rel, saved["user_edited_files"])

        self.write_source([("a", "Open the door."), ("b", "New source.")])
        server = FakeServer()
        job = self.make_job(server)
        job.run()
        self.assertEqual(server.calls, [])
        self.assertNotIn("b", self.values(self.output))
        self.assertIn("<!-- manual structure -->",
                      self.output.read_text(encoding="utf-8"))

    def test_manual_edit_during_review_is_not_overwritten(self):
        self.write_source([("a", "%s Open the door.")])
        self.assertTrue(self.make_job().run())

        def edit_during_review(_request):
            self.output.write_text(
                self.output.read_text(encoding="utf-8").replace(
                    "译文：%s Open the door.", "审核期间人工改。"),
                encoding="utf-8")
            return "%s 审核译文。"

        server = FakeServer()
        server.prompt_mode = "prompt-b"
        job = self.make_job(server, review_hook=edit_during_review)
        job.run()
        self.assertEqual(self.values(self.output)["a"], "审核期间人工改。")

    def test_stale_source_snapshot_is_rejected_without_output(self):
        self.write_source([("a", "Open the door.")])
        job = self.make_job()
        snapshot = job._capture_table_state(
            str(self.source), str(self.output), self.rel)
        self.write_source([("a", "Changed source.")])
        self.assertFalse(job._write_table_changes(
            str(self.source), str(self.output),
            {"a": ("text", "开门。")}, self.rel, snapshot=snapshot))
        self.assertFalse(self.output.exists())

    def test_actual_change_backups_rotate_and_restore(self):
        self.write_source([("a", "Open the door.")])
        job = self.make_job(backup_keep=1)
        self.assertTrue(job._write_table_changes(
            str(self.source), str(self.output),
            {"a": ("text", "译文一。")}, self.rel))
        first = self.output.read_bytes()
        self.assertTrue(job._write_table_changes(
            str(self.source), str(self.output),
            {"a": ("text", "译文二。")}, self.rel))
        second = self.output.read_bytes()
        backup_dir = self.root / "out" / ".ai_translate_backups" / self.rel
        index_path = backup_dir / "index.json"
        self.assertEqual(len(json.loads(index_path.read_text(encoding="utf-8"))), 1)

        # Identical bytes are not an actual change and must not rotate backups.
        self.assertTrue(job._write_table_changes(
            str(self.source), str(self.output),
            {"a": ("text", "译文二。")}, self.rel))
        self.assertEqual(len(json.loads(index_path.read_text(encoding="utf-8"))), 1)

        self.assertTrue(job._write_table_changes(
            str(self.source), str(self.output),
            {"a": ("text", "译文三。")}, self.rel))
        rows = json.loads(index_path.read_text(encoding="utf-8"))
        self.assertEqual(len(rows), 1)
        self.assertEqual((backup_dir / rows[-1]["path"]).read_bytes(), second)
        self.assertTrue(job._restore_backup(str(self.output), rel=self.rel))
        self.assertEqual(self.output.read_bytes(), second)
        self.assertNotEqual(first, second)

    def test_single_term_change_invalidates_only_matching_entry(self):
        self.write_source([("a", "Boar is here."), ("b", "Open the door.")])
        first_server = FakeServer()
        first = self.make_job(first_server, glossary={"Boar": "野猪"},
                              force_glossary=True, hard_glossary_keys={"Boar"})
        self.assertTrue(first.run())
        before = self.values(self.output)
        self.assertEqual(before["b"], "译文：Open the door.")

        second_server = FakeServer()
        second = self.make_job(second_server, glossary={"Boar": "野猪王"},
                               force_glossary=True, hard_glossary_keys={"Boar"})
        self.assertTrue(second.run())
        after = self.values(self.output)
        self.assertEqual(len(second_server.calls), 1)
        self.assertIn("野猪王", after["a"])
        self.assertEqual(after["b"], before["b"])

    def test_review_introduced_hard_error_is_revalidated_and_rejected(self):
        self.write_source([("a", "%s Open the door.")])
        reviewed = []

        def hook(request):
            reviewed.append(request)
            return "开门。"  # deliberately drops the runtime placeholder

        job = self.make_job(review_hook=hook)
        self.assertFalse(job._write_table_changes(
            str(self.source), str(self.output),
            {"a": ("text", "%s 开门。")}, self.rel,
            origins={"a": "model"}))
        self.assertEqual(len(reviewed), 1)
        self.assertIn("runtime_tokens", reviewed[0]["risks"])
        self.assertFalse(self.output.exists())

        accepted = self.make_job(review_hook=lambda _request: "%s 人工复核。")
        self.assertTrue(accepted._write_table_changes(
            str(self.source), str(self.output),
            {"a": ("text", "%s 机器初译。")}, self.rel,
            origins={"a": "model"}))
        self.assertEqual(self.values(self.output)["a"], "%s 人工复核。")

    def test_fingerprint_covers_source_model_prompt_glossary_core_and_qa(self):
        self.write_source([("a", "Open the door.")])
        job = self.make_job(glossary={"Door": "门"})
        baseline = job._entry_fingerprint("Open the door.", "eng")
        core_before = job._core_fingerprint()
        variants = []
        job.tgt = "rus"
        variants.append(job._entry_fingerprint("Open the door.", "eng"))
        job.tgt = "chs"
        job.srv.model_id = "other-model"
        variants.append(job._entry_fingerprint("Open the door.", "eng"))
        job.srv.model_id = "test-model"
        job.srv.prompt_mode = "prompt-b"
        variants.append(job._entry_fingerprint("Open the door.", "eng"))
        job.srv.prompt_mode = "prompt-a"
        job.srv.prompt_extra = "keep names"
        variants.append(job._entry_fingerprint("Open the door.", "eng"))
        job.srv.prompt_extra = ""
        job.glossary["Door"] = "门扇"
        variants.append(job._entry_fingerprint("Open the door.", "eng"))
        job.glossary["Door"] = "门"
        job._core_fingerprint_cache = "other-core"
        variants.append(job._entry_fingerprint("Open the door.", "eng"))
        job._core_fingerprint_cache = core_before
        job.qa_policy = {"require_cjk": True}
        variants.append(job._entry_fingerprint("Open the door.", "eng"))
        job.qa_policy = {}
        job._configured_pipeline_version = "other-pipeline"
        variants.append(job._entry_fingerprint("Open the door.", "eng"))
        variants.append(job._entry_fingerprint("Changed source.", "eng"))
        self.assertTrue(all(value != baseline for value in variants))
        self.assertEqual(len(set(variants)), len(variants))

    def test_prompt_and_qa_invalidation_are_entry_scoped(self):
        self.write_source([("a", "Boar"), ("b", "Open the door.")])
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.output.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n<string_table>'
            '<string id="a"><text>野猪</text></string>'
            '<string id="b"><text>still English</text></string>'
            '</string_table>\n', encoding="utf-8")
        first = self.make_job(glossary={"Boar": "野猪"})
        first._record_provenance(self.rel, "a", "Boar", "野猪",
                                 "deterministic", lang="text")
        first._record_provenance(self.rel, "b", "Open the door.",
                                 "still English", "model", lang="text")
        first._save_provenance(str(self.root / "out"))

        prompt_server = FakeServer()
        prompt_server.prompt_mode = "prompt-b"
        prompt_job = self.make_job(prompt_server, glossary={"Boar": "野猪"})
        prompt_job._load_provenance(str(self.root / "out"))
        state = prompt_job._capture_table_state(
            str(self.source), str(self.output), self.rel)
        self.assertEqual(prompt_job._entry_invalidation_reason(
            self.rel, "a", "Boar", "text", "野猪", state), "")
        self.assertEqual(prompt_job._entry_invalidation_reason(
            self.rel, "b", "Open the door.", "text", "still English", state),
            "prompt_changed")

        qa_job = self.make_job(glossary={"Boar": "野猪"},
                               qa_policy={"require_cjk": True})
        qa_job._load_provenance(str(self.root / "out"))
        state = qa_job._capture_table_state(
            str(self.source), str(self.output), self.rel)
        self.assertEqual(qa_job._entry_invalidation_reason(
            self.rel, "a", "Boar", "text", "野猪", state), "")
        self.assertEqual(qa_job._entry_invalidation_reason(
            self.rel, "b", "Open the door.", "text", "still English", state),
            "qa_policy")


if __name__ == "__main__":
    unittest.main(verbosity=2)
