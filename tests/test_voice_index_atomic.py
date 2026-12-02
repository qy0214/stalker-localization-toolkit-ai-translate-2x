# -*- coding: utf-8 -*-
"""_index.csv 原子写回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from stalker_voice_core import tts  # noqa: E402


class IndexAtomicTests(unittest.TestCase):
    def test_write_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "wav" / "_index.csv"
            rows = [{"wav": "a.wav", "sound": "sounds/a.ogg",
                     "char": "NPC", "line": "你好"}]
            tts._write_index(path, rows)
            import csv
            with open(path, encoding="utf-8-sig", newline="") as handle:
                got = list(csv.DictReader(handle))
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0]["wav"], "a.wav")

    def test_replace_failure_keeps_original(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "_index.csv"
            path.write_text("original", encoding="utf-8")
            with patch("stalker_voice_core.tts.os.replace",
                       side_effect=OSError("denied")):
                with self.assertRaises(OSError):
                    tts._write_index(path, [{"wav": "x.wav"}])
            self.assertEqual(path.read_text(encoding="utf-8"), "original")
            leftovers = list(Path(td).glob(".zhv_index_*.tmp"))
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
