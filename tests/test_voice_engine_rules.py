# -*- coding: utf-8 -*-
"""高级引擎加载规则回归（计划 #97，调研 §8 六项边界）。

每项边界的合成夹具 + 「不猜测」行为的负例验证：
- fsgame：别名展开、行序 rank、used/recurs 标志、未定义引用保留原文。
- 归档头：已知后缀解析 entry_point；未知后缀 unknown + issue，不猜 auto_load。
- addon.init：name/platform/depends 解析；缺依赖/循环依赖显式 blocked。
- localization：不选语言时返回 unresolved，绝不默认后语言覆盖前语言。
- .xrignore：根与子目录模式合并；is_ignored 命中。
- MO2：modlist 顺序 + Overwrite 最高层；禁用项不入层序。
"""
from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))

from stalker_voice_core.engine_rules import (  # noqa: E402
    parse_fsgame_ltx, read_archive_header, parse_addon_init, sort_addons,
    select_localization, load_xrignore, is_ignored, parse_modlist_txt,
    mo2_layer_order,
)


class FsgameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_fsgame_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, text):
        path = self.root / "fsgame.ltx"
        path.write_bytes(text.replace("\n", "\r\n").encode("cp1251"))
        return path

    def test_alias_expansion_and_rank(self):
        path = self._write(
            "; main config\n"
            "$arch_dir$    = false| false| $game_dir$\n"
            "$game_dir$    = false| false| C:\\Game\\\n"
            "$game_data$  = true|   true|  $game_dir$|gamedata|\n"
            "$arch_delta$  = false| true|  $game_dir$|patches|\n")
        entries = parse_fsgame_ltx(path)
        by = {entry.alias: entry for entry in entries}
        # 第 4 段按 | 分割为多路径：$game_dir$|gamedata| → 两段
        self.assertEqual(by["game_data"].paths,
                         ("C:\\Game\\", "gamedata"))
        self.assertTrue(by["game_data"].used)
        self.assertTrue(by["game_data"].recurs)
        self.assertFalse(by["arch_delta"].used)
        self.assertTrue(by["arch_delta"].recurs)
        # 行序 rank：game_data 在 arch_delta 之前（层序低→高按定义序）
        self.assertLess(by["game_data"].rank, by["arch_delta"].rank)
        # 引用展开在定义之后生效
        self.assertEqual(by["game_data"].paths[0], "C:\\Game\\")

    def test_unknown_ref_kept_verbatim(self):
        path = self._write("$x$ = true| true| $not_defined$|sub|\n")
        entries = parse_fsgame_ltx(path)
        self.assertIn("$not_defined$", entries[0].paths[0])


class ArchiveHeaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_db_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_known_db_header_parsed(self):
        path = self.root / "resources.db0"
        entry_point = "gamedata\\"
        desc = entry_point.encode("cp1251") + b"\x00"
        payload = b"\x00" * 64
        header = struct.pack("<II", len(payload) + 8 + len(desc), len(desc))
        path.write_bytes(header + desc + payload)
        result = read_archive_header(path)
        self.assertEqual(result.entry_point, entry_point)
        self.assertIsNone(result.auto_load)  # 不猜测，交 fsgame/预检判定
        self.assertEqual(result.format, "db0")
        self.assertEqual(result.issues, ())

    def test_unknown_suffix_not_guessed(self):
        path = self.root / "mod.pack"
        path.write_bytes(b"whatever")
        result = read_archive_header(path)
        self.assertEqual(result.format, "unknown")
        self.assertIsNone(result.auto_load)
        self.assertTrue(result.issues)


class AddonInitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_addon_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _addon(self, name, text):
        path = self.root / (name or "addon") / "addon.init"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return parse_addon_init(path)

    def test_parse_and_topological_sort(self):
        base = self._addon("base", "name: Base Pack\nplatform: OGSR\n")
        ui = self._addon("ui", "name: UI Addon\nplatform: OGSR\ndepends:\n  - Base Pack\n")
        weapon = self._addon("wpn", "name: Weapons\nplatform: OGSR\ndepends:\n  - Base Pack\n  - UI Addon\n")
        ordered, blocked = sort_addons([weapon, ui, base])
        self.assertEqual(blocked, [])
        self.assertEqual([addon.name for addon in ordered],
                         ["Base Pack", "UI Addon", "Weapons"])

    def test_missing_dependency_blocked_not_guessed(self):
        lonely = self._addon("x", "name: Lonely\ndepends:\n  - Ghost\n")
        ordered, blocked = sort_addons([lonely])
        self.assertEqual(ordered, [])
        self.assertEqual(len(blocked), 1)
        self.assertIn("Ghost", blocked[0])

    def test_circular_dependency_blocked(self):
        a = self._addon("a", "name: A\ndepends:\n  - B\n")
        b = self._addon("b", "name: B\ndepends:\n  - A\n")
        ordered, blocked = sort_addons([a, b])
        self.assertEqual(ordered, [])
        self.assertEqual(len(blocked), 2)

    def test_missing_name_flagged(self):
        addon = self._addon("noname", "platform: OGSR\n")
        self.assertEqual(addon.name, "")
        self.assertTrue(addon.issues)


class LocalizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_loc_")
        self.root = Path(self.tmp.name)
        for lang in ("en-US", "ru-RU", "zh-CN"):
            (self.root / "mod_a" / "localization" / lang).mkdir(parents=True)
            (self.root / "mod_b" / "localization" / lang).mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_explicit_language_selected(self):
        result = select_localization(
            [self.root / "mod_a", self.root / "mod_b"], "ru-RU")
        self.assertEqual(len(result["selected"]), 2)
        self.assertTrue(all(item["language"] == "ru-ru"
                            for item in result["selected"]))

    def test_no_language_nothing_selected(self):
        result = select_localization(
            [self.root / "mod_a", self.root / "mod_b"], "")
        self.assertEqual(result["selected"], [])
        self.assertEqual(len(result["unresolved"]), 6)


class XrIgnoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_xrignore_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_root_and_nested_patterns(self):
        (self.root / ".xrignore").write_text(
            "# 注释\n*.log\ntmp/\n", encoding="utf-8")
        nested = self.root / "sub"
        nested.mkdir()
        (nested / ".xrignore").write_text("secret.db\n", encoding="utf-8")
        ignore = load_xrignore(self.root)
        self.assertTrue(is_ignored("sounds/test.LOG", ignore))
        self.assertTrue(is_ignored("sub/secret.db", ignore))
        self.assertFalse(is_ignored("sounds/ambience.ogg", ignore))


class Mo2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_mo2_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_modlist_order_and_overwrite_top(self):
        profile = self.root / "profiles" / "Default"
        profile.mkdir(parents=True)
        (profile / "modlist.txt").write_text(
            "# 注释\n"
            "+Base Game\n"
            "-Disabled Mod\n"
            "+Patch A\n"
            "+MOD B\n", encoding="utf-8")
        result = mo2_layer_order(profile, self.root / "mods" / "Overwrite")
        self.assertEqual([layer.name for layer in result["layers"]],
                         ["Base Game", "Patch A", "MOD B", "Overwrite"])
        self.assertTrue(result["overwrite"].is_overwrite)
        self.assertEqual(result["overwrite"].rank, 3)
        # 禁用项不入层序
        self.assertNotIn("Disabled Mod",
                         [layer.name for layer in result["layers"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
