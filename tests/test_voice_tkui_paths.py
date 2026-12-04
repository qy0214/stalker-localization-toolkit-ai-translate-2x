# -*- coding: utf-8 -*-
"""tkui 游戏根校验回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

try:
    import tkinter  # noqa: F401
    TKINTER_AVAILABLE = True
except ImportError:
    TKINTER_AVAILABLE = False


class _Stub:
    """仅提供 _require_game_root 所需属性的最小替身。"""

    def __init__(self, value):
        self.game_var = _Var(value)

    def game_root(self):
        return self.game_var.get().strip().strip('"')


class _Var:
    def __init__(self, value):
        self._v = value

    def get(self):
        return self._v


def _require(game_root):
    from stalker_voice_core.tkui import VoiceWorkshopUI
    return VoiceWorkshopUI._require_game_root(_Stub(game_root))


@unittest.skipUnless(TKINTER_AVAILABLE, "tkinter unavailable")
class TkuiGameRootTests(unittest.TestCase):
    def test_empty_returns_none(self):
        with patch("stalker_voice_core.tkui.messagebox.showinfo") as shown:
            self.assertIsNone(_require("   "))
        shown.assert_called_once()

    def test_nonexistent_returns_none(self):
        missing = os.path.join(tempfile.gettempdir(), "zhv_missing_root_0x7F")
        with patch("stalker_voice_core.tkui.messagebox.showinfo") as shown:
            self.assertIsNone(_require(missing))
        shown.assert_called_once()

    def test_valid_path_resolved(self):
        with tempfile.TemporaryDirectory() as td:
            got = _require(td + os.sep)
            self.assertEqual(got, str(Path(td).resolve()))

    def test_quotes_stripped(self):
        with tempfile.TemporaryDirectory() as td:
            got = _require('"' + td + '"')
            self.assertEqual(got, str(Path(td).resolve()))

    def test_mark_translated_records_root(self):
        from stalker_voice_core.tkui import VoiceWorkshopUI
        stub = _Stub("whatever")
        stub._set_status = lambda text: None
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "ZH_VOICE_WORK"
            work.mkdir()
            mf = str(work / "translated_manifest.json")
            VoiceWorkshopUI.mark_translated(stub, {"manifest_file": mf})
            self.assertEqual(stub.translated_manifest, mf)
            self.assertEqual(stub.translated_manifest_root, str(work.resolve()))


if __name__ == "__main__":
    unittest.main()
