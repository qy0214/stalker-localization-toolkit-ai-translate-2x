# -*- coding: utf-8 -*-
"""语音插件 UI helper 回归（2026-11-30 D1 修复）。

D1：plugins/zh_voice/plugin.py 曾有 23 处 `ui_call(_label_set, ...)`
但 `_label_set` 未定义（从 ai_translate 复制调用时漏掉实现）。
NameError 在 ui_call 求参阶段抛出，内部 try 保护不到 → 23 条 UI
路径直接崩溃。本测试防止该函数再次丢失。
"""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "zh_voice" / "plugin.py"


class LabelSetDefinedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse(PLUGIN.read_text(encoding="utf-8"))

    def _module_functions(self):
        return {n.name for n in self.tree.body
                if isinstance(n, ast.FunctionDef)}

    def test_label_set_is_defined_at_module_level(self):
        self.assertIn("_label_set", self._module_functions())

    def test_no_undefined_ui_helpers(self):
        """收集模块级已定义函数，断言全文件调用点均可解析。"""
        defined = self._module_functions()
        missing = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                if node.id.startswith("_label") and node.id not in defined:
                    missing.add(node.id)
        self.assertEqual(missing, set())

    def test_label_set_call_sites_reference_existing_function(self):
        """所有 ui_call(_label_set, ...) 的第一实参必须指向已定义函数。"""
        defined = self._module_functions()
        for node in ast.walk(self.tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "ui_call" and node.args):
                arg = node.args[0]
                if isinstance(arg, ast.Name) and arg.id not in defined:
                    self.fail("ui_call 引用未定义函数: %s (line %d)"
                              % (arg.id, node.lineno))

    def test_label_set_behaves_like_ai_translate_helper(self):
        """实现应吞异常（_UI 未注入时不抛），与 ai_translate 同口径。"""
        source = PLUGIN.read_text(encoding="utf-8")
        start = source.index("def _label_set")
        body = source[start:source.index("\ndef ", start + 10)]
        self.assertIn("try:", body)
        self.assertIn("except Exception:", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
