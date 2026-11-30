# -*- coding: utf-8 -*-
"""2.0.30 IWP 代码修复回归测试（六项根因）。"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "core"))

from stalker_translate_core.pipeline import InfrastructureError  # noqa: E402
from stalker_translate_core.xray import restore_xml_comments  # noqa: E402


class InfraErrorTests(unittest.TestCase):
    def test_infrastructure_error_not_caught_by_except_exception(self):
        """基础设施故障必须穿透 except Exception（否则会落盘为保留原文）。"""
        caught = None
        try:
            try:
                raise InfrastructureError("引擎未运行")
            except Exception as e:  # noqa: BLE001
                caught = e
        except InfrastructureError:
            caught = "propagated"
        self.assertEqual(caught, "propagated")

    def test_infrastructure_error_is_not_output_truncated(self):
        self.assertFalse(issubclass(InfrastructureError, Exception))
        self.assertFalse(issubclass(InfrastructureError, OSError))


class CommentRestoreTests(unittest.TestCase):
    def test_restore_comments_only_adds_lines(self):
        src = ("<?xml version='1.0'?>\n<xml>\n"
               "  <!-- NOTE A -->\n  <unit id='a'>原文</unit>\n"
               "  <!-- NOTE B -->\n  <unit id='b'>其它</unit>\n</xml>\n")
        out = ("<?xml version='1.0'?>\n<xml>\n"
               "  <unit id='a'>译文</unit>\n"
               "  <unit id='b'>其它</unit>\n</xml>\n")
        fixed = restore_xml_comments(src, out)
        self.assertIn("<!-- NOTE A -->", fixed)
        self.assertIn("<!-- NOTE B -->", fixed)
        # 正文/元素一个字都没改：剔除注释行后应逐行等于原文
        out_lines = [l for l in out.splitlines() if "<!--" not in l]
        fixed_lines = [l for l in fixed.splitlines() if "<!--" not in l]
        self.assertEqual(fixed_lines, out_lines)

    def test_restore_comments_skips_illegal_source_comment(self):
        src = "<!-- bad -- comment -->\n<unit>原文</unit>"
        out = "<unit>译文</unit>"
        self.assertEqual(restore_xml_comments(src, out), out)

    def test_restore_comments_noop_when_source_has_none(self):
        self.assertEqual(restore_xml_comments("<a/>", "<b/>"), "<b/>")


class ModelIdInferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 从 plugin.py 抽取纯函数，避免加载 UI 依赖
        import ast
        source = (ROOT / "plugins" / "ai_translate" / "plugin.py").read_text(
            encoding="utf-8")
        tree = ast.parse(source)
        fn = next(n for n in tree.body
                  if isinstance(n, ast.FunctionDef)
                  and n.name == "_infer_model_id_from_path")
        ns = {"os": os}
        exec(compile(ast.Module(body=[fn], type_ignores=[]),
                     "<plugin>", "exec"), ns)
        cls.infer = staticmethod(ns["_infer_model_id_from_path"])

    def test_known_families(self):
        self.assertEqual(self.infer("Hy-MT3-1.8B-Q4_K_M.gguf"), "hy-mt3-q4_k_m")
        self.assertEqual(self.infer("Hy-MT2-1.8B-Q8_0.gguf"), "hy-mt2-q8_0")
        self.assertEqual(self.infer("Hy-MT1.5-1.8B-Q4_K_M.gguf"),
                         "hy-mt1.5-q4_k_m")

    def test_unknown_family_returns_stem_not_fake_hy_mt2(self):
        result = self.infer("MyCustom-Model.gguf")
        self.assertNotEqual(result, "hy-mt2")
        self.assertEqual(result, "MyCustom-Model")




class AuditIterationTests(unittest.TestCase):
    """第二轮深度审计发现的回归（InfrastructureError 连锁缺口 + 并发计数）。"""

    def test_failed_counter_is_locked(self):
        """确认所有裸 failed_strings += 1 已替换为线程安全 _inc_failed。"""
        import re
        for name in ("job.py", "project.py", "single_text.py", "table.py"):
            src = (ROOT / "core" / "stalker_translate_core" / name).read_text(
                encoding="utf-8")
            bare = [l for l in src.splitlines()
                    if "self.failed_strings += 1" in l
                    and not l.strip().startswith("#")]
            self.assertEqual(bare, [], "%s 仍有裸计数" % name)

    def test_infra_abort_merged_into_cancelled(self):
        """_cancelled() 必须把 infra_abort 视为取消（在途 worker 停下）。"""
        import sys
        sys.path.insert(0, str(ROOT / "tmp" / "audit_tools2" / "Lib" / "site-packages"))
        src = (ROOT / "core" / "stalker_translate_core" / "offline_job.py").read_text(
            encoding="utf-8")
        self.assertIn("self._infra_abort.is_set()",
                      src.split("def _cancelled")[1].split("def ")[0])

    def test_job_run_catches_infrastructure_error(self):
        src = (ROOT / "core" / "stalker_translate_core" / "job.py").read_text(
            encoding="utf-8")
        self.assertIn("except InfrastructureError as e:", src)

    def test_gui_worker_catches_infrastructure_error(self):
        src = (ROOT / "plugins" / "ai_translate" / "plugin.py").read_text(
            encoding="utf-8")
        # 至少 3 处：self_check 两处 + GUI worker 一处
        self.assertGreaterEqual(src.count("except InfrastructureError"), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
