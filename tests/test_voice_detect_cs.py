# -*- coding: utf-8 -*-
"""晴空（CS）识别附加证据判定回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from stalker_voice_core import detect  # noqa: E402


class DetectCsTests(unittest.TestCase):
    def test_cs_evidence_bin_xrengine(self):
        # 仅靠 bin/xrEngine.exe（无 gamedata.dbc）必须能识别晴空：
        # 旧实现拿相对路径去比只有文件名的集合，永远不命中。
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bin").mkdir()
            (root / "bin" / "xrEngine.exe").write_bytes(b"MZ")
            result = detect.detect_game(str(root))
            self.assertEqual(result["kind"], "cs")

    def test_cs_evidence_gamedata_dbc(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bin").mkdir()
            (root / "bin" / "xrEngine.exe").write_bytes(b"MZ")
            (root / "gamedata.dbc").write_bytes(b"x")
            result = detect.detect_game(str(root))
            self.assertEqual(result["kind"], "cs")

    def test_cop_evidence_still_works(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # COP 的 xrEngine.exe 通常在游戏根（不是 bin 子目录）
            (root / "xrEngine.exe").write_bytes(b"MZ")
            (root / "gamedata.db0").write_bytes(b"x")
            result = detect.detect_game(str(root))
            self.assertEqual(result["kind"], "cop")

    def test_custom_engine_exe_names_are_xray(self):
        # 任意 MOD/引擎 fork 的 exe 名不固定：真实样本有 xrEngine_patched.exe、
        # XR_3DA.exe，社区还有各种构建名。只要命中 X-Ray 词根即识别为 X-Ray 系。
        for exe_name in ("xrEngine_patched.exe", "XR_3DA.exe",
                         "xrEngine_64.exe", "xr_3da_dx11.exe"):
            with self.subTest(exe=exe_name), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / exe_name).write_bytes(b"MZ")
                result = detect.detect_game(str(root))
                self.assertIn(result["kind"],
                              ("soc", "cop", "cs", "xray_modern"))

    def test_unknown_exe_but_gamedata_tree_is_xray(self):
        # 完全未知 exe 名，但存在 fsgame.ltx + gamedata 树 → 仍认 X-Ray 系
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "MyModLauncher.exe").write_bytes(b"MZ")
            (root / "fsgame.ltx").write_text("$game_data$ = true|true|gamedata",
                                             encoding="utf-8")
            (root / "gamedata").mkdir()
            result = detect.detect_game(str(root))
            self.assertEqual(result["kind"], "xray_modern")

    def test_generic_archive_names_without_known_dirs_are_xray(self):
        # 最大适配：exe 名未知、无 fsgame、无 gamedata/configs 目录，
        # 只有 X-Ray 通用存档命名（任意 MOD 的形态）→ 仍认 X-Ray 系。
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "WeirdLauncher.exe").write_bytes(b"MZ")
            (root / "anims.db0").write_bytes(b"x")
            (root / "jupiter_underground.sqfs").write_bytes(b"x")
            result = detect.detect_game(str(root))
            self.assertEqual(result["kind"], "xray_modern")


if __name__ == "__main__":
    unittest.main()
