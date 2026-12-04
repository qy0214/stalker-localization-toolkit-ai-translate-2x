# -*- coding: utf-8 -*-
"""语音环境多源安装：本地真实 HTTP 交叉下载、测速与校验。"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.dont_write_bytecode = True

from stalker_voice_core import protocol, worker  # noqa: E402
from stalker_voice_core.setup import (  # noqa: E402
    TORCH_CUDA_SOURCES,
    _find_tool,
    assess_environment,
    download_file,
    download_model,
    fetch_model_manifest,
    install_dependencies,
    install_torch_cuda,
    model_download_sources,
    probe_download_sources,
    probe_pip_sources,
    probe_torch_cuda_sources,
    scan_environment,
    summarize_source_probes,
)


class _Handler(BaseHTTPRequestHandler):
    files = {}
    delays = {}

    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.path.startswith("/slow/"):
            time.sleep(self.delays.get("slow", 0.05))
        payload = self.files.get(self.path)
        if payload is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class VoiceSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        _Handler.files = {
            "/good/model.bin": b"correct-model-bytes" * 100,
            "/bad/model.bin": b"corrupt",
            "/slow/model.bin": b"correct-model-bytes" * 100,
            "/simple/qwen-tts/": b"<html>qwen-tts</html>",
        }
        _Handler.delays = {"slow": 0.08}

    def test_download_falls_back_and_verifies_sha256(self):
        expected = _Handler.files["/good/model.bin"]
        digest = hashlib.sha256(expected).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "model.bin"
            result = download_file(
                str(target),
                [("坏源", self.base + "/bad/model.bin"),
                 ("好源", self.base + "/good/model.bin")],
                expected_size=len(expected), expected_sha256=digest)
            self.assertEqual(result["source"], "好源")
            self.assertEqual(target.read_bytes(), expected)

    def test_download_rejects_hash_mismatch_from_all_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "model.bin"
            with self.assertRaises(RuntimeError):
                download_file(
                    str(target),
                    [("坏源", self.base + "/bad/model.bin")],
                    expected_size=len(_Handler.files["/good/model.bin"]),
                    expected_sha256=hashlib.sha256(
                        _Handler.files["/good/model.bin"]).hexdigest())
            self.assertFalse(target.exists())

    def test_probe_selects_fastest_real_source(self):
        results = probe_download_sources([
            ("慢源", self.base + "/slow/model.bin"),
            ("快源", self.base + "/good/model.bin"),
        ])
        self.assertEqual(results[0]["name"], "快源")
        self.assertTrue(results[0]["ok"])
        self.assertGreater(results[0]["bytes_per_sec"], 0)

    def test_probe_pip_sources_uses_real_http(self):
        results = probe_pip_sources([self.base + "/simple"], timeout=2)
        self.assertEqual(results[0]["url"], self.base + "/simple")
        self.assertTrue(results[0]["ok"])

    def test_dependency_install_tries_failed_probe_sources_too(self):
        calls = []

        class Proc:
            def __init__(self, command, **_kwargs):
                self.command = command
                self.returncode = 1 if "--index-url" in command and "bad" in command else 0
                self.stdout = iter(["installing\n"])

            def wait(self, timeout=None):
                return self.returncode

        def popen(command, **kwargs):
            calls.append(command)
            return Proc(command, **kwargs)

        probes = [{"url": "bad", "ok": False}, {"url": "good", "ok": True}]
        with patch("stalker_voice_core.setup.probe_pip_sources", return_value=probes), \
                patch("stalker_voice_core.setup.subprocess.Popen", side_effect=popen):
            result = install_dependencies("python", sources=["bad", "good"])
        self.assertEqual(result["source"], "good")
        self.assertEqual(len(calls), 2)

    def test_torch_cuda_has_multiple_independent_sources(self):
        sources = TORCH_CUDA_SOURCES["cu128"]
        self.assertGreaterEqual(len(sources), 2)
        self.assertEqual(len({name for name, _url in sources}), len(sources))

    def test_torch_cuda_install_retries_failed_sources(self):
        calls = []

        class Proc:
            def __init__(self, command, **_kwargs):
                self.command = command
                self.returncode = 1 if "--index-url" in command and "bad" in command else 0
                self.stdout = iter(["installing torch\n"])

            def wait(self, timeout=None):
                return self.returncode

        def popen(command, **kwargs):
            calls.append(command)
            return Proc(command, **kwargs)

        probes = [{"name": "坏源", "url": "bad", "ok": False},
                  {"name": "好源", "url": "good", "ok": True}]
        with patch("stalker_voice_core.setup.probe_torch_cuda_sources",
                   return_value=probes), \
                patch("stalker_voice_core.setup.subprocess.Popen", side_effect=popen):
            result = install_torch_cuda(
                "python", sources=[("坏源", "bad"), ("好源", "good")])
        self.assertEqual(result["source"], "good")
        self.assertEqual(len(calls), 2)
        self.assertIn("torch==2.11.0+cu128", calls[-1])
        self.assertIn("--force-reinstall", calls[-1])

    def test_model_download_rejects_path_traversal(self):
        manifest = {"repo": "evil/repo", "files": [
            {"path": "../escape.bin", "size": 1, "sha256": ""}]}
        with tempfile.TemporaryDirectory() as tmp, \
                patch("stalker_voice_core.setup.fetch_model_manifest",
                      return_value=manifest), \
                patch("stalker_voice_core.setup.download_file") as download:
            with self.assertRaises(ValueError):
                download_model("evil/repo", tmp)
            download.assert_not_called()

    def test_setup_jobs_are_registered(self):
        for kind in ("setup_scan", "setup_probe", "setup_deps", "setup_model"):
            self.assertTrue(protocol.job_supported(kind))

    def test_worker_setup_model_sets_worker_environment(self):
        import os
        calls = []

        def fake_download(repo, destination, **kwargs):
            calls.append((repo, str(destination)))
            return {"repo": repo}

        with tempfile.TemporaryDirectory() as tmp, \
                patch("stalker_voice_core.setup.download_model",
                      side_effect=fake_download):
            job_id = worker.STATE.new_job("setup_model", {})
            worker._run_setup_model(job_id, {"root": tmp})
            job = worker.STATE.get_job(job_id)
        self.assertEqual(job["status"], "done")
        self.assertEqual(len(calls), 2)
        self.assertEqual(os.environ["STALKER_VOICE_TTS_MODEL"],
                         str((Path(tmp) / "Qwen3-TTS-12Hz-0.6B-Base").resolve()))
        self.assertEqual(os.environ["STALKER_VOICE_ASR_MODEL"],
                         str((Path(tmp) / "faster-whisper-small").resolve()))

    def test_model_metadata_has_offline_hash_fallback(self):
        with patch("stalker_voice_core.setup._request", side_effect=OSError("blocked")):
            manifest = fetch_model_manifest("Qwen/Qwen3-TTS-12Hz-0.6B-Base")
        self.assertEqual(manifest["metadata_source"], "bundled")
        weights = next(item for item in manifest["files"]
                       if item["path"] == "model.safetensors")
        self.assertEqual(weights["sha256"],
                         "180b3b10eb1c9f1b4db7806d5475bae3071c0243c299d49926bab1da3b6946f6")

    def test_model_download_keeps_all_sources_even_if_local_probe_fails(self):
        sources = model_download_sources("Qwen/Qwen3-TTS-12Hz-0.6B-Base", "config.json")
        self.assertGreaterEqual(len(sources), 7)
        self.assertEqual(len({name for name, _url in sources}), len(sources))

    def test_find_tool_uses_host_relative_bin_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tool = root / "bin/ffmpeg.exe"
            tool.parent.mkdir()
            tool.write_bytes(b"ffmpeg")
            with patch("stalker_voice_core.setup.sys.executable",
                       str(root / "python/python.exe")), \
                    patch("stalker_voice_core.setup.shutil.which", return_value=""):
                self.assertEqual(_find_tool("ffmpeg"), str(tool.resolve()))

    def test_environment_assessment_lists_missing_items_and_offline_advice(self):
        result = assess_environment(
            {"ok": False, "packages": {}}, {}, {},
            {"ffmpeg": ""}, {"tts": {"ready": False}, "asr": {"ready": False}},
            {"free_bytes": 0, "minimum_free_bytes": 12 * 1024 ** 3},
            {"supported": False})
        self.assertFalse(result["ready"])
        self.assertIn("可用 Python 3.11+ x64", result["missing"])
        self.assertIn("ffmpeg", result["missing"])
        self.assertIn("Qwen3-TTS 模型", result["missing"])
        self.assertIn("至少 12GB 可用磁盘空间", result["missing"])
        self.assertIn("Windows x64", result["recommendation"])

    def test_environment_assessment_allows_cpu_and_warns_low_vram(self):
        packages = {name: True for name in (
            "torch", "qwen_tts", "soundfile", "faster_whisper",
            "ctranslate2", "av")}
        base = dict(
            python={"ok": True, "packages": packages},
            tools={"ffmpeg": "ffmpeg"},
            models={"tts": {"ready": True}, "asr": {"ready": True}},
            disk={"free_bytes": 20 * 1024 ** 3,
                  "minimum_free_bytes": 12 * 1024 ** 3},
            platform_info={"supported": True})
        cpu = assess_environment(torch={"cuda": False}, gpu={}, **base)
        self.assertTrue(cpu["ready"])
        self.assertIn("CPU", cpu["recommendation"])
        low = assess_environment(
            torch={"cuda": True}, gpu={"memory_mb": 2048}, **base)
        self.assertIn("4GB", low["recommendation"])

    def test_source_summary_recommends_offline_when_all_sources_fail(self):
        summary = summarize_source_probes({
            "model": [{"ok": False}], "pip": [{"ok": False}],
            "cuda": [{"ok": False}]})
        self.assertFalse(summary["can_download_models"])
        self.assertFalse(summary["can_install_dependencies"])
        self.assertIn("完全离线独立包", summary["recommendation"])

    def test_environment_scan_reports_python_packages_and_tools(self):
        report = scan_environment(sys.executable)
        self.assertTrue(report["python"]["ok"])
        self.assertIn("packages", report["python"])
        self.assertIn("torch", report["python"]["packages"])
        self.assertIn("qwen_tts", report["python"]["packages"])
        self.assertIn("ffmpeg", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
