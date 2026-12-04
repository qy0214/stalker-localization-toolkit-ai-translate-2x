# -*- coding: utf-8 -*-
"""Task #83: componentized offline layouts, selection, hashes and path safety."""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "core"))
sys.dont_write_bytecode = True

from build_voice_offline import (  # noqa: E402
    PHYSICAL_COMPONENTS, OfflineComponentError, OfflineComponentsBlocked,
    build_component_package, build_offline_package, compose_offline_package,
    main as offline_main,
)
from stalker_voice_core.offline import preflight_offline  # noqa: E402
from voice_package_common import safe_archive_path  # noqa: E402


def _write(path: Path, data: bytes = b"fixture") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _make_base(root: Path) -> Path:
    base = root / "PrivateUser" / "component-src" / "offline-base"
    _write(base / "runtime/python.exe", b"python")
    _write(base / "runtime/python312.dll", b"dll")
    _write(base / "runtime/Lib/os.py", b"stdlib")
    _write(base / "runtime/Lib/site-packages/torch/__init__.py", b"CPU_TORCH = True\n")
    _write(base / "runtime/Lib/site-packages/qwen_tts.py", b"package")
    _write(base / "models/Qwen3-TTS-12Hz-0.6B-Base/model.safetensors", b"tts")
    _write(base / "models/faster-whisper-small/model.bin", b"asr")
    for name in ("ffmpeg.exe", "ffprobe.exe", "JSGME.exe"):
        _write(base / "bin" / name, name.encode("ascii"))
    _write(base / "xrkit/xrkit_cli.exe", b"xrkit")
    for name in ("stalker_voice_core", "stalker_translate_core"):
        shutil.copytree(
            ROOT / "core" / name, base / "core" / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    _write(base / "plugins/zh_voice/plugin.py", b"plugin")
    _write(base / "assets/stalker_termbase.json", b"{}")
    _write(base / "products/zh_voice/manifest.json",
           (ROOT / "products/zh_voice/manifest.json").read_bytes())
    _write(base / "__pycache__/noise.pyc", b"excluded")
    _write(base / "runtime/Lib/site-packages/noise.pyc", b"excluded")
    return base


def _make_accelerator(root: Path, name: str) -> Path:
    source = root / "component-src" / name
    backend = name.removeprefix("offline-")
    _write(source / "runtime/Lib/site-packages/torch/__init__.py",
           ("BACKEND = %r\n" % backend).encode("ascii"))
    _write(source / ("backends/%s/backend.json" % backend),
           json.dumps({"backend": backend}).encode("ascii"))
    _write(source / ("bin/%s.dll" % backend), backend.encode("ascii"))
    return source


def _extract(archive: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as handle:
        handle.extractall(destination)
    return destination


class VoiceOfflinePackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_components_")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _assert_archive_hashes(self, output: Path):
        self.assertTrue(output.with_suffix(".zip.sha256").is_file())
        sidecar = output.with_suffix(".zip.sha256").read_bytes()
        self.assertNotIn(b"\r", sidecar)
        self.assertTrue(sidecar.endswith(b"\n"))
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        self.assertEqual(digest, sidecar.decode("ascii").split()[0])
        with zipfile.ZipFile(output) as archive:
            names = archive.namelist()
            self.assertEqual(len(names), len(set(names)))
            manifest = json.loads(archive.read("OFFLINE_MANIFEST.json"))
            self.assertEqual(manifest["file_count"], len(manifest["files"]))
            self.assertEqual(manifest["archive_entries"], len(names))
            self.assertEqual(
                {item["path"] for item in manifest["files"]},
                set(names) - {"OFFLINE_MANIFEST.json"},
            )
            for item in manifest["files"]:
                self.assertEqual(safe_archive_path(item["path"]), item["path"])
                self.assertEqual(item["size"], len(archive.read(item["path"])))
                self.assertEqual(
                    item["sha256"], hashlib.sha256(archive.read(item["path"])).hexdigest()
                )
            return names, manifest

    def test_base_is_independent_cpu_layout_with_hashes_and_no_private_paths(self):
        source = _make_base(self.root)
        output = self.root / "out/zh_voice_offline_base.zip"
        result = build_component_package("offline-base", source, output)
        names, manifest = self._assert_archive_hashes(output)
        self.assertEqual(result["profile"], "base")
        self.assertEqual(manifest["profile"], "base")
        self.assertEqual(manifest["component_order"], ["offline-base"])
        self.assertEqual(manifest["runtime_protocol"], 1)
        self.assertEqual(manifest["worker_protocol"], 1)
        self.assertIn("runtime/python.exe", names)
        self.assertIn("runtime/Lib/site-packages/torch/__init__.py", names)
        self.assertIn("core/stalker_voice_core/offline.py", names)
        self.assertIn("core/stalker_translate_core/runtime.py", names)
        self.assertIn("bin/ffmpeg.exe", names)
        self.assertIn("xrkit/xrkit_cli.exe", names)
        self.assertIn("models/faster-whisper-small/model.bin", names)
        self.assertFalse(any("__pycache__" in name or name.endswith(".pyc")
                             for name in names))
        self.assertFalse(any(name.startswith("runtime/Lib/site-packages/nvidia/")
                             for name in names))
        component = manifest["components"]["offline-base"]
        self.assertEqual(component["backend"], "cpu")
        self.assertEqual(component["payload_root"], "")
        self.assertEqual(len(component["sha256"]), 64)
        with zipfile.ZipFile(output) as archive:
            launcher = archive.read("启动语音工坊.bat").decode("utf-8")
            metadata = b"\n".join(
                archive.read(name) for name in names
                if name.endswith(".json") or name.endswith(".bat")
            )
        self.assertIn("stalker_voice_core.offline", launcher)
        self.assertNotIn("PrivateUser", metadata.decode("utf-8"))
        self.assertNotIn(str(self.root), metadata.decode("utf-8"))
        self.assertNotIn(str(self.root).replace("\\", "/"), metadata.decode("utf-8"))
        self.assertNotIn("ai_translate_plugin_v", launcher)
        extracted = _extract(output, self.root / "extracted-base")
        report = preflight_offline(
            extracted, hardware={"variant": "cpu"}, verify_hashes=True,
        )
        self.assertEqual(report["status"], "ready", report)
        self.assertEqual(report["selected_backend"], "cpu")
        self.assertEqual(report["selected_component"], "offline-base")
        self.assertEqual(report["runtime_protocol"], 1)

    def test_component_archives_compose_full_with_isolated_accelerators(self):
        components_dir = self.root / "components"
        for name in PHYSICAL_COMPONENTS:
            source = _make_base(self.root) if name == "offline-base" else (
                _make_accelerator(self.root, name)
            )
            archive = self.root / "built" / (name + ".zip")
            build_component_package(name, source, archive)
            _extract(archive, components_dir / name)
        output = self.root / "out/zh_voice_offline_full.zip"
        result = compose_offline_package(
            components_dir, output, profile="full",
        )
        names, manifest = self._assert_archive_hashes(output)
        self.assertEqual(result["components"], list(PHYSICAL_COMPONENTS))
        self.assertEqual(manifest["required_components"], list(PHYSICAL_COMPONENTS))
        self.assertEqual(set(manifest["components"]), set(PHYSICAL_COMPONENTS))
        for name in PHYSICAL_COMPONENTS[1:]:
            prefix = "components/%s/payload" % name
            self.assertIn(prefix + "/runtime/Lib/site-packages/torch/__init__.py", names)
            record = manifest["components"][name]
            self.assertEqual(record["payload_root"], prefix)
            with zipfile.ZipFile(output) as archive:
                component = json.loads(archive.read(record["manifest"]))
            self.assertEqual(component["sha256"], record["sha256"])
            self.assertEqual(component["sha256"], result["component_hashes"][name])
        self.assertIn("runtime/Lib/site-packages/torch/__init__.py", names)
        extracted = _extract(output, self.root / "extracted-full")
        cases = (
            # CUDA13 组件已移除（0.3.4+）：cuda13_ok 也不再选 cuda13。
            ({"variant": "cuda", "cuda13_ok": True}, "cuda"),
            ({"variant": "cuda", "cuda13_ok": False}, "cuda"),
            ({"variant": "vulkan"}, "vulkan"),
            ({"variant": "cpu"}, "cpu"),
        )
        for hardware, expected in cases:
            with self.subTest(expected=expected):
                report = preflight_offline(extracted, hardware=hardware)
                self.assertEqual(report["status"], "ready", report)
                self.assertEqual(report["selected_backend"], expected)
                if expected == "cpu":
                    self.assertEqual(
                        Path(report["pythonpath"][0]).resolve(),
                        (extracted / "runtime/Lib/site-packages").resolve(),
                    )
                else:
                    component = "offline-cuda12" if expected == "cuda" else (
                        "offline-" + expected
                    )
                    self.assertEqual(
                        Path(report["pythonpath"][0]).resolve(),
                        (extracted / "components" / component / "payload"
                         / "runtime/Lib/site-packages").resolve(),
                    )

    def test_selected_component_and_missing_optional_components_are_explicit(self):
        base = _make_base(self.root)
        components_dir = self.root / "components"
        components_dir.mkdir()
        shutil.copytree(base, components_dir / "offline-base")
        output = self.root / "out/base.zip"
        compose_offline_package(components_dir, output, profile="base")
        extracted = _extract(output, self.root / "base-only")
        degraded = preflight_offline(
            extracted, hardware={"variant": "cuda", "cuda13_ok": False},
        )
        self.assertEqual(degraded["status"], "ready")
        self.assertEqual(degraded["selected_backend"], "cpu")
        self.assertTrue(degraded["degraded"])
        self.assertEqual(degraded["accelerator_blocked"][0]["component"],
                         "offline-cuda12")
        explicit = preflight_offline(
            extracted, "cuda12", hardware={"variant": "cuda"},
        )
        self.assertEqual(explicit["status"], "blocked")
        self.assertEqual(explicit["blocked"][0]["code"], "ACCELERATOR_COMPONENT_MISSING")
        missing_output = self.root / "out/blocked-full.zip"
        with self.assertRaises(OfflineComponentsBlocked) as caught:
            compose_offline_package(
                components_dir, missing_output, profile="full",
            )
        self.assertEqual(
            [item["component"] for item in caught.exception.blocked],
            list(PHYSICAL_COMPONENTS[1:]),
        )
        self.assertFalse(missing_output.exists())

        shutil.copytree(
            _make_accelerator(self.root, "offline-cuda12"),
            components_dir / "offline-cuda12",
        )
        selected = self.root / "out/cuda12.zip"
        result = compose_offline_package(
            components_dir, selected, profile="cuda12",
        )
        self.assertEqual(result["components"], ["offline-base", "offline-cuda12"])

    def test_legacy_inputs_adapt_to_base_and_keep_core_with_no_source(self):
        python_runtime = self.root / "python"
        _write(python_runtime / "python.exe", b"python")
        _write(python_runtime / "python312.dll", b"dll")
        _write(python_runtime / "Lib/os.py", b"stdlib")
        _write(python_runtime / "Lib/site-packages/base_noise.py", b"excluded")
        worker = self.root / "venv"
        _write(worker / "Lib/site-packages/torch/__init__.py", b"CPU_TORCH = True\n")
        _write(worker / "Lib/site-packages/qwen_tts.py", b"package")
        models = self.root / "models"
        _write(models / "Qwen3-TTS-12Hz-0.6B-Base/model.safetensors", b"tts")
        _write(models / "faster-whisper-small/model.bin", b"asr")
        bin_dir = self.root / "bin"
        for name in ("ffmpeg.exe", "ffprobe.exe", "JSGME.exe"):
            _write(bin_dir / name, name.encode("ascii"))
        xrkit = self.root / "xrkit"
        _write(xrkit / "xrkit_cli.exe", b"xrkit")
        output = self.root / "out/legacy.zip"
        result = build_offline_package(
            python_runtime=python_runtime, worker_env=worker, models_dir=models,
            bin_dir=bin_dir, xrkit_dir=xrkit, output=output, include_source=False,
        )
        names, manifest = self._assert_archive_hashes(output)
        self.assertEqual(result["file_count"], manifest["file_count"])
        self.assertIn("runtime/Lib/site-packages/qwen_tts.py", names)
        self.assertNotIn("runtime/Lib/site-packages/base_noise.py", names)
        self.assertIn("core/stalker_voice_core/offline.py", names)
        self.assertIn("core/stalker_translate_core/runtime.py", names)
        self.assertNotIn("plugins/zh_voice/plugin.py", names)
        self.assertNotIn("assets/stalker_termbase.json", names)

    def test_malicious_component_manifest_and_cuda_base_are_rejected(self):
        source = _make_base(self.root)
        malicious = {
            "_format": "zh-voice-component/1", "name": "offline-base",
            "backend": "cpu", "worker_protocol": 1, "runtime_protocol": 1,
            "files": [{"path": "../escape.py", "size": 1, "sha256": "0" * 64}],
        }
        (source / "COMPONENT_MANIFEST.json").write_text(
            json.dumps(malicious), encoding="utf-8",
        )
        with self.assertRaises(OfflineComponentError):
            build_component_package(
                "offline-base", source, self.root / "out/malicious.zip",
            )
        (source / "COMPONENT_MANIFEST.json").unlink()
        _write(source / "runtime/Lib/site-packages/nvidia/cublas/bin/cublas.dll", b"cuda")
        with self.assertRaises(OfflineComponentError):
            build_component_package(
                "offline-base", source, self.root / "out/cuda-base.zip",
            )

    def test_cli_missing_full_components_returns_blocked_without_archive(self):
        components_dir = self.root / "cli-components"
        shutil.copytree(_make_base(self.root), components_dir / "offline-base")
        output = self.root / "out/cli-blocked.zip"
        with patch("sys.stdout", new_callable=io.StringIO) as stdout:
            code = offline_main([
                "--components-dir", str(components_dir), "--profile", "full",
                "--output", str(output),
            ])
        self.assertEqual(code, 3)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["status"], "blocked")
        # 三组件时代：缺 cuda12 与 vulkan 两个加速组件（CUDA13 已移除）。
        self.assertEqual(len(payload["blocked"]), 2)
        self.assertFalse(output.exists())

    def test_total_manifest_detects_component_hash_and_manifest_tampering(self):
        source = _make_base(self.root)
        output = self.root / "out/integrity.zip"
        build_component_package("offline-base", source, output)
        extracted = _extract(output, self.root / "integrity")
        manifest_path = extracted / "OFFLINE_MANIFEST.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        original = manifest["components"]["offline-base"]["sha256"]
        manifest["components"]["offline-base"]["sha256"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        report = preflight_offline(extracted, hardware={"variant": "cpu"})
        self.assertEqual(report["status"], "blocked")
        self.assertIn("COMPONENT_HASH_MISMATCH", {
            item["code"] for item in report["blocked"]
        })
        manifest["components"]["offline-base"]["sha256"] = original
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        component_path = extracted / "components/offline-base/COMPONENT_MANIFEST.json"
        component_path.write_bytes(component_path.read_bytes() + b"\n")
        report = preflight_offline(extracted, hardware={"variant": "cpu"})
        self.assertEqual(report["status"], "blocked")
        self.assertIn("COMPONENT_HASH_MISMATCH", {
            item["code"] for item in report["blocked"]
        })

    def test_protocol_mismatch_blocks_preflight(self):
        source = _make_base(self.root)
        output = self.root / "out/base.zip"
        build_component_package("offline-base", source, output)
        extracted = _extract(output, self.root / "protocol")
        manifest_path = extracted / "OFFLINE_MANIFEST.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["runtime_protocol"] += 1
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        report = preflight_offline(extracted, hardware={"variant": "cpu"})
        self.assertEqual(report["status"], "blocked")
        self.assertIn("RUNTIME_PROTOCOL_MISMATCH", {
            item["code"] for item in report["blocked"]
        })


if __name__ == "__main__":
    unittest.main(verbosity=2)
