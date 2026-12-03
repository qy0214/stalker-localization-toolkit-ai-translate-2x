# -*- coding: utf-8 -*-
"""tkui 预检写权限探测层级/清理回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

try:
    import tkinter  # noqa: F401
except ImportError:  # 无界面构建环境可能没有 tkinter
    tkui = None
else:
    from stalker_voice_core import tkui  # noqa: E402


@unittest.skipUnless(tkui is not None, "tkinter unavailable")
class PrecheckTests(unittest.TestCase):
    def test_probe_targets_work_root_and_is_cleaned(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            report, probe = tkui.probe_writable(str(root))
            self.assertTrue(report["writable"])
            self.assertIn("ZH_VOICE_WORK", str(probe))
            self.assertFalse(Path(probe).exists())

    def test_disk_usage_error_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            report = tkui.check_disk_free(td, free=None, error="network down")
            self.assertTrue(report["issues"])
            self.assertNotIn("NoneGB", " ".join(report["issues"]))


if __name__ == "__main__":
    unittest.main()
