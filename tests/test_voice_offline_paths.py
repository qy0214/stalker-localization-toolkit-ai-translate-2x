# -*- coding: utf-8 -*-
"""离线包 root 路径清理回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from stalker_voice_core import offline  # noqa: E402


class OfflinePathTests(unittest.TestCase):
    def test_trailing_space_preserved(self):
        raw = r"C:\voice pack "
        self.assertEqual(offline._clean_root(raw), raw)

    def test_cmd_swallowed_quote_and_slash_stripped(self):
        raw = r'C:\voice pack\"'
        self.assertEqual(offline._clean_root(raw), r"C:\voice pack")

    def test_plain_quote_stripped(self):
        raw = r'"C:\voice pack"'
        self.assertEqual(offline._clean_root(raw), r"C:\voice pack")

    def test_normal_path_unchanged(self):
        raw = r"C:\voice pack"
        self.assertEqual(offline._clean_root(raw), raw)

    def test_configure_launch_registers_base_bin_cuda_with_accelerator(self):
        """选独立加速组件时，DLL 搜索目录仍须包含 base 根部的 bin/cuda。"""
        if not hasattr(os, "add_dll_directory"):
            self.skipTest("需要 Windows add_dll_directory")
        with tempfile.TemporaryDirectory(prefix="zhv_dll_") as td:
            root = Path(td)
            (root / "bin/cuda").mkdir(parents=True)
            payload = root / "components/offline-cuda12/payload/bin"
            payload.mkdir(parents=True)
            report = {
                "status": "ready",
                "root": str(root),
                "pythonpath": [str(root / "core")],
                "path": [str(root / "bin/cuda")],
                "environment": {},
                "components": {
                    "offline-cuda12": {"payload_root": "components/offline-cuda12/payload"}},
                "selected_component": "offline-cuda12",
            }
            registered = []
            with patch.object(offline.os, "add_dll_directory",
                              side_effect=lambda p: registered.append(p) or object()):
                offline._configure_launch(report)
        self.assertIn(str(root / "bin/cuda"), registered)
        self.assertIn(str(payload), registered)


if __name__ == "__main__":
    unittest.main()
