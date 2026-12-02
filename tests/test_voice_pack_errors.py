# -*- coding: utf-8 -*-
"""pack 缺失索引诊断信息回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from stalker_voice_core import pack  # noqa: E402


class PackErrorTests(unittest.TestCase):
    def test_empty_dir_says_never_tts(self):
        with tempfile.TemporaryDirectory() as td:
            msg = pack._diagnose_missing_index(Path(td))
            self.assertIn("尚未运行 TTS", msg)

    def test_cancelled_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "tts_manifest.json").write_text(json.dumps({
                "cancelled": True, "generated": 5, "failed": 0}), encoding="utf-8")
            (p / "tts_quality_report.json").write_text(json.dumps({
                "cancelled": True, "generated": 5, "failed": 0}), encoding="utf-8")
            msg = pack._diagnose_missing_index(p)
            self.assertIn("取消", msg)

    def test_failed_quality_report(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "tts_manifest.json").write_text(json.dumps({
                "cancelled": False, "generated": 5, "failed": 2}), encoding="utf-8")
            (p / "tts_quality_report.json").write_text(json.dumps({
                "failed": 2}), encoding="utf-8")
            msg = pack._diagnose_missing_index(p)
            self.assertIn("失败", msg)
            self.assertIn("2", msg)

    def test_missing_index_raises_detailed_message(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            game = p / "game"
            game.mkdir()
            wav = p / "wav"
            wav.mkdir()
            with self.assertRaises(ValueError) as ctx:
                pack.pack_voice_mod(wav, game, "ZH_Voice")
            self.assertIn("尚未运行 TTS", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
