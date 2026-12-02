# -*- coding: utf-8 -*-
"""离线包 root 路径清理回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
