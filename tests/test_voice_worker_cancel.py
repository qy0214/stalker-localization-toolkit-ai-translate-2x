# -*- coding: utf-8 -*-
"""worker queued 取消不被覆盖回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from stalker_voice_core import worker  # noqa: E402


class WorkerCancelTests(unittest.TestCase):
    def test_queued_cancel_skips_dispatch(self):
        job_id = worker.STATE.new_job("echo", {"text": "hello"})
        self.assertTrue(worker.STATE.cancel_job(job_id))
        self.assertEqual(worker.STATE.get_job(job_id)["status"], "cancelled")
        with patch("stalker_voice_core.worker._run_echo") as echo:
            worker._dispatch(job_id, "echo", {"text": "hello"})
        echo.assert_not_called()
        self.assertEqual(worker.STATE.get_job(job_id)["status"], "cancelled")
        self.assertEqual(worker.STATE.get_job(job_id)["error"],
                         "cancelled before start")

    def test_normal_dispatch_runs(self):
        job_id = worker.STATE.new_job("echo", {"text": "hello"})
        with patch("stalker_voice_core.worker._run_echo") as echo:
            worker._dispatch(job_id, "echo", {"text": "hello"})
        echo.assert_called_once()


if __name__ == "__main__":
    unittest.main()
