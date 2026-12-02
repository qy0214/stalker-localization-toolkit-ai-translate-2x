# -*- coding: utf-8 -*-
"""输出目录写权限预检回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from stalker_voice_core import worker  # noqa: E402


class WritableTests(unittest.TestCase):
    def test_writable_dir_returns_none(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(worker._check_output_writable(Path(td)))

    def test_nonexistent_parent_can_be_created(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "missing" / "sub"
            self.assertIsNone(worker._check_output_writable(target))

    def test_readonly_dir_returns_code(self):
        # 用一个文件充当"目录"，mkdir/open 必然失败，模拟只读/异常目标
        with tempfile.TemporaryDirectory() as td:
            blocker = Path(td) / "not_a_dir"
            blocker.write_text("x", encoding="utf-8")
            self.assertEqual(worker._check_output_writable(blocker / "sub"),
                             "OUTPUT_DIR_NOT_WRITABLE")

    def test_pack_rejects_unwritable_wav_dir(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td) / "game"
            game.mkdir()
            wav = Path(td) / "wav"
            wav.mkdir()
            job_id = worker.STATE.new_job("pack", {
                "game_root": str(game), "wav_dir": str(wav),
                "mod_name": "ZH_Voice"})
            with patch("stalker_voice_core.worker._check_output_writable",
                       return_value="OUTPUT_DIR_NOT_WRITABLE"):
                worker._dispatch(job_id, "pack", {
                    "game_root": str(game), "wav_dir": str(wav),
                    "mod_name": "ZH_Voice"})
            self.assertEqual(worker.STATE.get_job(job_id)["status"], "error")
            self.assertIn("OUTPUT_DIR_NOT_WRITABLE",
                          worker.STATE.get_job(job_id)["error"])


if __name__ == "__main__":
    unittest.main()
