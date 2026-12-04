# -*- coding: utf-8 -*-
"""任务 #80：通用 zh_voice 资源发现与解包契约（纯离线）。"""
from __future__ import annotations

import hashlib
import importlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import wave
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CORE = os.path.join(ROOT, "core")
sys.path.insert(0, CORE)

from stalker_voice_core import audio, detect, discovery, extract  # noqa: E402


def put(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class DiscoveryTests(unittest.TestCase):
    def test_effective_fs_priority_and_same_name_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "game"
            patch = root / "patch"
            mod_a = root / "mods" / "A"
            mod_b = root / "mods" / "B"
            loose = root / "loose"
            shared = "sounds/dialog/shared.ogg"
            put(base / "gamedata" / shared, b"base")
            put(base / "gamedata" / "sounds/dialog/base.wav", b"base-only")
            put(patch / "gamedata" / shared, b"patch")
            put(mod_a / "gamedata" / shared, b"mod-a")
            put(mod_b / "gamedata" / shared, b"mod-b")
            put(mod_b / "gamedata" / "sounds/dialog/mod_b.wav", b"mod-b-only")
            put(loose / shared, b"loose")

            result = discovery.discover_game(
                game_root=base,
                patch_roots=[patch],
                mod_roots=[mod_a, mod_b],
                unpacked_roots=[loose],
            )
            selected = {asset.logical_path: asset for asset in result.assets}
            self.assertEqual(selected[shared].read_bytes(), b"loose")
            self.assertEqual(selected[shared].source_kind, "loose")
            self.assertTrue(selected[shared].selected_source)
            self.assertIn("sounds/dialog/base.wav", selected)
            self.assertIn("sounds/dialog/mod_b.wav", selected)
            self.assertEqual(
                [asset.source_kind for asset in result.overridden
                 if asset.logical_path.casefold() == shared.casefold()],
                ["base", "patch", "mod", "mod"],
            )
            self.assertGreater(selected[shared].source_priority,
                               selected["sounds/dialog/mod_b.wav"].source_priority)

    def test_nested_engine_layouts_are_found_without_mods_or_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            expected = {
                "db/configs/configs.db0",
                "db/sounds/sounds.xdb",
                "database/sound/voice.db0",
            }
            for relative in expected:
                put(root / relative, b"archive")
            put(root / "MODS/ignored.db0", b"mod")
            put(root / "backups/ignored.db1", b"backup")
            put(root / "VOICE_SRC/ignored.db2", b"extracted")
            result = discovery.discover_game(game_root=root)
            found = {asset.logical_path for asset in result.assets
                     if asset.classification == "archive"}
            self.assertEqual(found, expected)

    def test_archive_order_follows_layers_not_logical_filename_sort(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "mods" / "A"
            second = root / "mods" / "B"
            first_archive = put(first / "z_layer.sq_patch", b"first")
            second_archive = put(second / "a_layer.sq_patch", b"second")
            result = discovery.discover_game(mod_roots=[first, second])
            ordered = [asset.source_path for asset in result.ordered_assets
                       if asset.classification == "archive"]
            self.assertEqual(ordered, [str(first_archive), str(second_archive)])
            self.assertEqual(len(result.assets), 2)

    def test_archive_enumerator_uses_natural_numeric_order(self):
        """db2 必须排在 db10 前；同目录多存档按数字后缀递增加载。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("gamedata.db10", "gamedata.db2", "gamedata.db1",
                         "gamedata.db0",
                         "bin/resources.sq_patch_10",
                         "bin/resources.sq_patch_2"):
                put(root / name, b"db")
            ordered = detect.list_archives(root, recursive=True)
            self.assertEqual(ordered, [
                "gamedata.db0", "gamedata.db1", "gamedata.db2",
                "gamedata.db10",
                os.path.join("bin", "resources.sq_patch_2"),
                os.path.join("bin", "resources.sq_patch_10"),
            ])

    def test_priority_wins_even_when_sources_are_out_of_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            loose = root / "loose"
            base = root / "base"
            put(loose / "sounds/dialog/a.ogg", b"loose")
            put(base / "gamedata/sounds/dialog/a.ogg", b"base")
            result = discovery.discover([
                discovery.SourceSpec(loose, "loose"),
                discovery.SourceSpec(base, "base"),
            ])
            self.assertEqual(result.resolve("sounds/dialog/a.ogg").read_bytes(),
                             b"loose")
            self.assertEqual([asset.source_kind for asset in result.overridden],
                             ["base"])

    def test_base_root_discovers_archives_and_gamedata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            put(root / "gamedata.db0", b"db")
            put(root / "bin/resources.sq_meshes", b"sqfs")
            put(root / "gamedata/sounds/dialog/a.ogg", b"voice")
            result = discovery.discover_game(game_root=root)
            self.assertEqual({asset.logical_path for asset in result.assets},
                             {"gamedata.db0", "bin/resources.sq_meshes",
                              "sounds/dialog/a.ogg"})

    def test_direct_gamedata_mod_and_unpacked_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gamedata = root / "gamedata"
            mod = root / "arbitrary mod"
            unpacked = root / "already unpacked"
            put(gamedata / "sounds/dialog/g.ogg", b"g")
            put(mod / "gamedata" / "sounds/dialog/m.ogg", b"m")
            put(unpacked / "sounds/dialog/u.wav", b"u")
            result = discovery.discover_game(
                gamedata_roots=[gamedata],
                mod_roots=[mod],
                unpacked_roots=[unpacked],
            )
            self.assertEqual(
                {asset.logical_path for asset in result.assets},
                {"sounds/dialog/g.ogg", "sounds/dialog/m.ogg",
                 "sounds/dialog/u.wav"},
            )
            adapters = discovery.adapters_for([
                discovery.SourceSpec(gamedata, "gamedata"),
                discovery.SourceSpec(mod, "mod"),
                discovery.SourceSpec(unpacked, "unpacked"),
            ])
            self.assertEqual([type(adapter).__name__ for adapter in adapters],
                             ["LooseTreeAdapter"] * 3)

    def test_zip_wrapper_paths_and_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "mod.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Wrapper/GAMEDATA/sounds/dialog/a.ogg", b"zip-audio")
                zf.writestr("Wrapper/gamedata/sounds/weapons/shot.wav", b"shot")
                zf.writestr("../escape.ogg", b"bad")
                zf.writestr("/absolute.ogg", b"bad")
                zf.writestr("C:/drive.ogg", b"bad")
            result = discovery.discover_game(zip_paths=[archive])
            self.assertEqual({asset.logical_path for asset in result.assets},
                             {"sounds/dialog/a.ogg", "sounds/weapons/shot.wav"})
            asset = result.resolve("sounds/dialog/a.ogg")
            self.assertEqual(asset.container, "zip")
            self.assertEqual(asset.read_bytes(), b"zip-audio")
            self.assertTrue(any(item["code"] == "unsafe_path"
                                for item in result.blocked))

    def test_missing_seven_zip_dependency_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = put(Path(tmp) / "mod.7z", b"7z")
            with mock.patch.object(discovery.importlib.util, "find_spec",
                                   return_value=None):
                result = discovery.discover_game(seven_zip_paths=[archive])
            self.assertEqual(result.assets, ())
            self.assertTrue(any(item["code"] == "dependency_missing"
                                and "py7zr" in item["message"]
                                for item in result.blocked))

    def test_asset_content_hashes_are_optional_but_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            put(root / "gamedata/sounds/dialog/a.ogg", b"hash-me")
            result = discovery.discover_game(
                gamedata_roots=[root / "gamedata"], compute_hashes=True)
            asset = result.resolve("sounds/dialog/a.ogg")
            self.assertEqual(asset.content_sha1,
                             hashlib.sha1(b"hash-me").hexdigest())
            self.assertEqual(asset.content_sha256,
                             hashlib.sha256(b"hash-me").hexdigest())


class DetectAudioTests(unittest.TestCase):
    def test_xray_archive_suffixes_are_generic(self):
        names = [
            "gamedata.db", "gamedata.db0", "gamedata.db12", "gamedata.xdb",
            "gamedata.db_base_configs", "gamedata.db_xpatch",
            "gamedata.db_levels_#0", "gamedata.dbb_base",
            "gamedata.dbc_update_2", "gamedata.dbd1", "gamedata.dbe",
            "resources.sqfs", "gamedata.sq_base", "gamedata.sq_patch",
            "gamedata.sq_patch_2", "gamedata.sq_base_configs",
            "gamedata.sq_sounds", "not-an-archive.sqp",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in names:
                put(root / name, b"")
            put(root / "bin" / "xray.sq_meshes", b"")
            found = {name.replace("\\", "/") for name in detect.list_archives(root)}
            self.assertEqual(found, {name for name in names
                                     if name != "not-an-archive.sqp"}
                             | {"bin/xray.sq_meshes"})
            self.assertEqual(detect.archive_source_name("gamedata.sq_patch_2"),
                             "gamedata")

    def test_ogg_wav_metadata_heuristics_and_content_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            duplicate = b"same voice content"
            put(root / "sounds/characters_voice/wolf/a.ogg", duplicate)
            put(root / "sounds/dialog/barman/a.wav", duplicate)
            wav_path = root / "sounds/dialog/rus/line.wav"
            wav_path.parent.mkdir(parents=True)
            with wave.open(str(wav_path), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(16000)
                handle.writeframes(b"\x00\x00" * 160)
            put(root / "sounds/weapons/shot.ogg", b"unique-shot")
            put(root / "sounds/music/theme.wav", b"unique-music")

            result = audio.enumerate_audio(root)
            self.assertEqual(result["files_total"], 5)
            self.assertEqual(result["by_format"], {"ogg": 2, "wav": 3})
            self.assertEqual(result["speech_total"], 3)
            by_path = {item["relative_path"]: item for item in result["files"]}
            ogg = by_path["sounds/characters_voice/wolf/a.ogg"]
            self.assertEqual((ogg["format"], ogg["size"], ogg["speech"]),
                             ("ogg", len(duplicate), True))
            self.assertEqual(ogg["content_sha1"],
                             hashlib.sha1(duplicate).hexdigest())
            wav = by_path["sounds/dialog/rus/line.wav"]
            self.assertEqual((wav["sample_rate"], wav["channels"], wav["language"]),
                             (16000, 1, "ru"))
            self.assertAlmostEqual(wav["duration"], 0.01)
            groups = [group for group in result["duplicate_groups"]
                      if len(group["paths"]) == 2]
            self.assertEqual(len(groups), 1)
            self.assertEqual(set(groups[0]["paths"]),
                             {"sounds/characters_voice/wolf/a.ogg",
                              "sounds/dialog/barman/a.wav"})
            self.assertEqual(groups[0]["sha1"], ogg["content_sha1"])
            self.assertEqual(groups[0]["sha256"], ogg["content_sha256"])


class ExtractTests(unittest.TestCase):
    @staticmethod
    def _make_db(path: Path, entries):
        eng_dir = os.path.join(CORE, "stalker_voice_core", "vendor")
        sys.path.insert(0, eng_dir)
        eng = importlib.import_module("stalker_fs")
        raw = eng.pack_db([(name, data, False) for name, data in entries],
                          fmt="xdb")
        path.write_bytes(raw)
        return eng

    def test_vendor_path_traversal_is_rejected_and_readback_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "gamedata.db0"
            self._make_db(archive, [
                ("sounds/dialog/good.ogg", b"good"),
                ("sounds/dialog/../../escape.ogg", b"escape"),
                ("configs/test.xml", b"config"),
            ])
            report = extract.extract_archive(
                str(archive), str(root / "out"), engine="vendor")
            self.assertEqual(report["failed"], 1)
            self.assertFalse((root / "escape.ogg").exists())
            self.assertFalse((root / "out/escape.ogg").exists())
            self.assertTrue((root / "out/gamedata/sounds/dialog/good.ogg").is_file())
            self.assertTrue(report["readback"]["ok"])

    def test_voice_only_manifest_filters_vendor_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "gamedata.db0"
            self._make_db(archive, [
                ("sounds/dialog/keep.ogg", b"keep"),
                ("sounds/dialog/keep.wav", b"keep-wav"),
                ("sounds/weapons/drop.ogg", b"drop"),
                ("configs/drop.xml", b"drop"),
            ])
            manifest = extract.write_voice_manifest([
                "sounds/dialog/keep.ogg", "sounds/dialog/keep.wav",
                "sounds/weapons/drop.ogg", "configs/drop.xml",
            ], root / "voice.txt")
            report = extract.extract_archive(
                str(archive), str(root / "out"), engine="vendor",
                voice_only=True, voice_manifest=str(manifest))
            self.assertEqual((report["matched"], report["extracted"]), (2, 2))
            self.assertFalse((root / "out/gamedata/sounds/weapons").exists())

    def test_xrkit_discovery_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_cli = put(root / "env/xrkit_cli.exe", b"env")
            package_cli = put(root / "package/xrkit_cli.exe", b"package")
            host_cli = put(root / "host/xrkit_cli.exe", b"host")
            path_cli = put(root / "path/xrkit_cli.exe", b"path")
            environ = {"XRKIT_CLI": str(env_cli)}
            with mock.patch.object(extract, "_packaged_xrkit_candidates",
                                   return_value=[str(package_cli)]), \
                    mock.patch.object(extract, "_host_xrkit_candidates",
                                      return_value=[str(host_cli)]), \
                    mock.patch.object(extract.shutil, "which",
                                      return_value=str(path_cli)):
                self.assertEqual(extract.find_xrkit_cli(environ=environ).origin,
                                 "environment")
                self.assertEqual(extract.find_xrkit_cli(environ={}).origin,
                                 "package")
                with mock.patch.object(extract, "_packaged_xrkit_candidates",
                                       return_value=[]):
                    self.assertEqual(extract.find_xrkit_cli(environ={}).origin,
                                     "host")
                    with mock.patch.object(extract, "_host_xrkit_candidates",
                                           return_value=[]):
                        self.assertEqual(extract.find_xrkit_cli(environ={}).origin,
                                         "path")

    def test_auto_falls_back_to_xrkit_and_readback_failure_does_not_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = put(root / "gamedata.sq_patch", b"ZZZZ")
            cli = put(root / "xrkit_cli.exe", b"fake")
            manifest = put(root / "voice.txt", b"sounds/dialog/line.ogg\n")

            def incomplete_run(command, **kwargs):
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(extract, "_engine",
                                   side_effect=RuntimeError("vendor unavailable")), \
                    mock.patch.object(extract.subprocess, "run",
                                      side_effect=incomplete_run):
                report = extract.extract_archive(
                    str(archive), str(root / "out"), engine="auto",
                    voice_only=True, voice_manifest=str(manifest),
                    xrkit_cli=str(cli))
            self.assertEqual(report["engine"], "xrkit_cli")
            self.assertFalse(report["readback"]["ok"])
            self.assertFalse((root / "out/gamedata").exists())

    def test_xrkit_missing_is_explicitly_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = put(root / "gamedata.sq_patch", b"ZZZZ")
            clean_env = {key: value for key, value in os.environ.items()
                         if key not in extract.XRKIT_ENV_VARS}
            with mock.patch.dict(os.environ, clean_env, clear=True), \
                    mock.patch.object(extract.shutil, "which", return_value=None), \
                    mock.patch.object(extract, "_packaged_xrkit_candidates",
                                      return_value=[]), \
                    mock.patch.object(extract, "_host_xrkit_candidates",
                                      return_value=[]):
                status = extract.xrkit_cli_status()
                self.assertFalse(status["ok"])
                self.assertEqual(status["code"], "xrkit_missing")
                with self.assertRaises(extract.XRKitError) as caught:
                    extract.extract_archive(str(archive), str(root / "out"),
                                            engine="xrkit_cli")
                self.assertEqual(caught.exception.code, "xrkit_missing")

    def test_xrkit_manifest_invocation_and_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = put(root / "gamedata.sq_patch", b"sqfs")
            cli = put(root / "xrkit_cli.exe", b"fake")
            manifest = put(root / "voice.txt",
                           b"sounds/dialog/line.ogg\nsounds/dialog/line.wav\n")

            def fake_run(command, **kwargs):
                out = Path(command[command.index("--unpack-package") + 2])
                put(out / "sounds/dialog/line.ogg", b"ogg")
                put(out / "sounds/dialog/line.wav", b"wav")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(extract.subprocess, "run",
                                   side_effect=fake_run) as run_mock:
                report = extract.extract_archive(
                    str(archive), str(root / "out"), engine="xrkit_cli",
                    voice_only=True, voice_manifest=str(manifest),
                    xrkit_cli=str(cli))
            command = run_mock.call_args.args[0]
            self.assertIn("--only", command)
            self.assertIn(str(manifest), command)
            self.assertEqual((report["matched"], report["extracted"]), (2, 2))
            self.assertTrue(report["readback"]["ok"])
            self.assertEqual(report["engine"], "xrkit_cli")

    def test_manifest_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = put(Path(tmp) / "voice.txt", b"../escape.ogg\n")
            with self.assertRaises(extract.XRKitError) as caught:
                extract.read_voice_manifest(str(manifest))
            self.assertEqual(caught.exception.code, "unsafe_manifest_path")


if __name__ == "__main__":
    unittest.main(verbosity=2)
