# -*- coding: utf-8 -*-
"""tkui 结果状态分支显示回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

try:
    import tkinter  # noqa: F401
    TKINTER_AVAILABLE = True
except ImportError:
    TKINTER_AVAILABLE = False


class _StatusStub:
    def __init__(self):
        self.statuses = []

    def _set_status(self, text):
        self.statuses.append(text)


def _tts_after(stub):
    from stalker_voice_core.tkui import VoiceWorkshopUI
    return lambda result: VoiceWorkshopUI._tts_after(stub, result)


def _extract_after(stub):
    from stalker_voice_core.tkui import VoiceWorkshopUI
    return lambda result: VoiceWorkshopUI._extract_after(stub, result)


@unittest.skipUnless(TKINTER_AVAILABLE, "tkinter unavailable")
class TkuiStatusTests(unittest.TestCase):
    def test_tts_cancelled_not_reported_done(self):
        stub = _StatusStub()
        after = _tts_after(stub)
        after({"cancelled": True, "failed": 0, "generated": 3})
        joined = " ".join(stub.statuses)
        self.assertNotIn("合成完成", joined)
        self.assertIn("已取消", joined)

    def test_tts_failed_count_shown(self):
        stub = _StatusStub()
        after = _tts_after(stub)
        after({"cancelled": False, "failed": 3, "generated": 10})
        joined = " ".join(stub.statuses)
        self.assertIn("失败", joined)
        self.assertIn("3", joined)

    def test_tts_success_reports_done(self):
        stub = _StatusStub()
        after = _tts_after(stub)
        after({"cancelled": False, "failed": 0, "generated": 10})
        self.assertIn("合成完成", " ".join(stub.statuses))

    def test_extract_cancelled_not_reported_done(self):
        stub = _StatusStub()
        after = _extract_after(stub)
        after({"cancelled": True, "extracted": 2})
        self.assertNotIn("解包完成", " ".join(stub.statuses))


if __name__ == "__main__":
    unittest.main()
