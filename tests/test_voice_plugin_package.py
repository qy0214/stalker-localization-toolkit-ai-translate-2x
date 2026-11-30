# -*- coding: utf-8 -*-
"""zh_voice 轻量在线包：完整 core、无 runtime/模型与哈希回归。"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.dont_write_bytecode = True

from build_voice_plugin import build_plugin_package  # noqa: E402
from voice_package_common import safe_archive_path  # noqa: E402


class VoicePluginPackageTests(unittest.TestCase):
    def test_online_package_has_all_core_without_runtime_or_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "zh_voice_plugin.zip"
            result = build_plugin_package(output)
            self.assertEqual(result["mode"], "online")
            product_version = json.loads(
                (ROOT / "products/zh_voice/manifest.json").read_text(encoding="utf-8")
            )["version"]
            self.assertEqual(result["version"], product_version)
            self.assertEqual(result["runtime_protocol"], 1)
            sidecar = output.with_suffix(".zip.sha256").read_bytes()
            self.assertNotIn(b"\r", sidecar)
            self.assertTrue(sidecar.endswith(b"\n"))
            self.assertEqual(
                hashlib.sha256(output.read_bytes()).hexdigest(),
                sidecar.decode("ascii").split()[0],
            )
            with zipfile.ZipFile(output) as archive:
                names = set(archive.namelist())
                manifest = json.loads(archive.read("PLUGIN_PACKAGE_MANIFEST.json"))
                self.assertTrue(all(not name.startswith("/") for name in names))
                for item in manifest["files"]:
                    self.assertEqual(safe_archive_path(item["path"]), item["path"])
                    self.assertEqual(
                        hashlib.sha256(archive.read(item["path"])).hexdigest(),
                        item["sha256"],
                    )
            self.assertIn("zh_voice/plugin.py", names)
            for module in (
                "discovery", "pipeline", "project", "translate", "tts", "pack",
                "diagnostics", "offline",
            ):
                self.assertIn("zh_voice/stalker_voice_core/%s.py" % module, names)
            self.assertIn("zh_voice/stalker_translate_core/runtime.py", names)
            self.assertIn("zh_voice/assets/stalker_termbase.json", names)
            for core_name in ("stalker_voice_core", "stalker_translate_core"):
                expected = {
                    "zh_voice/%s/%s" % (core_name, path.relative_to(
                        ROOT / "core" / core_name
                    ).as_posix())
                    for path in (ROOT / "core" / core_name).rglob("*.py")
                    if "__pycache__" not in path.parts
                }
                self.assertTrue(expected <= names, sorted(expected - names))
            self.assertFalse(any(name.startswith("zh_voice/runtime/") for name in names))
            self.assertFalse(any(name.startswith("zh_voice/models/") for name in names))
            self.assertFalse(any(
                PurePosixPath(name).suffix.lower() in {
                    ".exe", ".gguf", ".safetensors", ".bin",
                }
                for name in names
            ))
            self.assertIn("zh_voice/stalker_voice_core/vendor/lzhuf_dll.dll", names)
            self.assertEqual(manifest["file_count"], result["file_count"])
            metadata = json.dumps(manifest, ensure_ascii=False)
            self.assertNotIn(str(ROOT), metadata)
            self.assertNotIn(str(ROOT).replace("\\", "/"), metadata)

    def test_archive_path_helper_rejects_absolute_and_traversal_paths(self):
        for value in ("../escape.py", "/absolute.py", "C:/Users/private/file.py",
                      "C:\\Users\\private\\file.py", "a//b.py", "a/stream:ads.py"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                safe_archive_path(value)
        self.assertFalse(PureWindowsPath(safe_archive_path("core/module.py")).drive)


if __name__ == "__main__":
    unittest.main(verbosity=2)
