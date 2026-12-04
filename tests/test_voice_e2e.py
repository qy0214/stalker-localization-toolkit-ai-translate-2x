# -*- coding: utf-8 -*-
"""Task #83: full ten-stage E2E with synthetic audio and fake model transports.

No GPU, model weight, llama-server, ffmpeg process or network connection is used.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import sqlite3
import sys
import tempfile
import time
import unittest
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

try:
    import numpy as np
except ImportError:  # 任意设备门禁：缺 numpy 时跳过 E2E，不阻断其余测试
    np = None

try:
    import soundfile as sf
except ImportError:  # 任意设备门禁：缺可选音频依赖时跳过 E2E，不阻断其余测试
    sf = None

try:
    import scipy  # noqa: F401
except ImportError:
    scipy = None

_NEED_AUDIO_DEPS = unittest.skipIf(
    np is None or sf is None or scipy is None,
    "需要 numpy + soundfile + scipy（语音 E2E 专用依赖）")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.dont_write_bytecode = True

from stalker_translate_core.runtime import LlamaServerClient  # noqa: E402
from stalker_voice_core import worker  # noqa: E402
from stalker_voice_core.diagnostics import export_diagnostics  # noqa: E402
from stalker_voice_core.pipeline import STAGE_ORDER, PipelineRunner  # noqa: E402
from stalker_voice_core.project import ProjectStore  # noqa: E402
from stalker_voice_core.text import load_manifest  # noqa: E402
from stalker_voice_core.translate import (  # noqa: E402
    LlamaTranslationProvider, TranslationRuntimeConfig,
)


def _tone(seconds=0.3, sample_rate=24000):
    values = np.arange(int(seconds * sample_rate), dtype=np.float32)
    return (0.2 * np.sin(2 * math.pi * 220 * values / sample_rate)).astype(np.float32)


class _Response:
    status = 200

    def __init__(self, payload):
        self.body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self, size=-1):
        return self.body if size is None or int(size) <= 0 else self.body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        return False


class _FakeTranslationTransport:
    """Runtime HTTP port fake; records protocol headers and returns fixed Chinese."""

    def __init__(self):
        self.calls = []

    def get(self, url, headers=None, timeout=30.0):
        self.calls.append(("GET", url, headers, timeout))
        return _Response({"status": "ok"})

    def post(self, url, data, headers=None, timeout=30.0):
        self.calls.append(("POST", url, headers, timeout))
        request = json.loads(data.decode("utf-8"))
        prompt = request["messages"][-1]["content"]
        answer = "小心危险。" if "Берегись" in prompt else "你好，潜行者。"
        return _Response({"choices": [{
            "message": {"content": answer}, "finish_reason": "stop",
        }]})


class _FakeASR:
    name = "fake-asr-e2e"

    def __init__(self):
        self.calls = []

    def transcribe(self, path, language=None, cancel=None):
        self.calls.append(Path(path).name)
        text = "Берегись опасности." if "line2" in Path(path).name else "Привет, сталкер."
        return {"text": text, "language": "ru", "confidence": 0.99}


class _FakeTTS:
    name = "fake-tts-e2e"

    def __init__(self):
        self.calls = []

    def synthesize(self, text, ref_audio, output_path, ref_text=None,
                   language="Chinese", x_vector_only_mode=False):
        self.calls.append((text, ref_audio, Path(output_path).name))
        sf.write(str(output_path), _tone(), 24000, subtype="PCM_16")
        return output_path


class _FakeFFmpegTransport:
    """Replace only the encoder subprocess; emit a real decodable synthetic OGG."""

    def __init__(self):
        self.calls = []

    def run(self, argv, **_kwargs):
        self.calls.append(list(argv))
        target = Path(argv[-1])
        waveform, sample_rate = sf.read(str(argv[argv.index("-i") + 1]), dtype="float32")
        if waveform.ndim > 1:
            waveform = waveform.mean(axis=1)
        sf.write(
            str(target), waveform, 44100, format="OGG", subtype="VORBIS",
        )
        import subprocess

        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")


@_NEED_AUDIO_DEPS
class VoiceNoGpuE2ETests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_e2e_")
        self.root = Path(self.tmp.name)
        self.game = self.root / "game"
        self.refs = self.root / "refs"
        self.refs.mkdir()
        self.db = self.root / "state/projects.sqlite3"
        self.asr = _FakeASR()
        self.tts = _FakeTTS()
        self.transport = _FakeTranslationTransport()
        self.ffmpeg = _FakeFFmpegTransport()
        config = TranslationRuntimeConfig(
            model="fake.gguf", variant="cpu", model_id="fake-runtime",
            retries=0, base_url="http://fake-runtime.invalid",
        )
        client = LlamaServerClient(
            config.base_url, config.model_id, self.transport,
        )
        self.translator = LlamaTranslationProvider(config, client=client)
        self._write_game_audio()

    def tearDown(self):
        self.tmp.cleanup()

    def _write_game_audio(self):
        sounds = self.game / "gamedata/sounds/dialog/wolf"
        sounds.mkdir(parents=True)
        wav_path = sounds / "line1.wav"
        with wave.open(str(wav_path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(22050)
            handle.writeframes((_tone(sample_rate=22050) * 32767).astype("<i2").tobytes())
        sf.write(
            str(sounds / "line2.ogg"), _tone(sample_rate=22050), 22050,
            format="OGG", subtype="VORBIS",
        )
        sf.write(str(self.refs / "wolf.wav"), _tone(), 24000, subtype="PCM_16")

    def _config(self):
        return {
            "game_root": str(self.game), "work_root": str(self.root),
            "mod_name": "E2E", "refs_dir": str(self.refs),
            "language": "ru", "tts_auto_reference": True,
            "translate_variant": "cpu", "translate_parallel": 1,
            "translate_retries": 0, "ffmpeg": "fake-ffmpeg",
            "ffprobe": "fake-ffprobe", "api_key": "sk-e2esecret123456789",
        }

    def test_full_pipeline_recovers_and_delivers_zip_diagnostics_and_hashes(self):
        store = ProjectStore(self.db, owner="e2e-worker")
        state = worker._State()
        with patch.object(worker, "STATE", state), \
                patch.object(worker, "_get_project_store", return_value=store):
            job_id, code = worker._submit("project_create", {
                "project_id": "e2e-project", "name": "无 GPU 全链 E2E",
                "work_root": str(self.root), "db_path": str(self.db),
                "config": self._config(),
            })
            self.assertEqual(code, 202)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                created_job = state.get_job(job_id)
                if created_job["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.01)
            self.assertEqual(created_job["status"], "done", created_job)
            project_id = created_job["result"]["project"]["id"]
        try:
            with patch("stalker_voice_core.asr.build_provider", return_value=self.asr), \
                    patch("stalker_voice_core.tts.build_provider", return_value=self.tts), \
                    patch("stalker_voice_core.translate.build_provider",
                          return_value=self.translator), \
                    patch("stalker_voice_core.pack.subprocess.run",
                          side_effect=self.ffmpeg.run):
                first = PipelineRunner(store).run(
                    project_id, ["discover", "preflight", "extract", "index",
                                 "text", "translate"],
                )
                self.assertEqual(first["status"], "completed", first)
                self.assertEqual(store.load_project(project_id)["status"], "active")
        finally:
            store.close()

        # A fresh store simulates worker restart and proves SQLite stage recovery.
        store = ProjectStore(self.db, owner="e2e-worker-restarted")
        try:
            with patch("stalker_voice_core.asr.build_provider", return_value=self.asr), \
                    patch("stalker_voice_core.tts.build_provider", return_value=self.tts), \
                    patch("stalker_voice_core.translate.build_provider",
                          return_value=self.translator), \
                    patch("stalker_voice_core.pack.subprocess.run",
                          side_effect=self.ffmpeg.run):
                runner = PipelineRunner(store)
                second = runner.run(project_id)
                self.assertEqual(second["status"], "completed", second)
                self.assertEqual(
                    [row["name"] for row in second["stages"]], list(STAGE_ORDER),
                )
                self.assertTrue(all(row["reused"] for row in second["stages"][:6]))
                self.assertEqual(store.load_project(project_id)["status"], "completed")
                self.assertTrue(all(row["status"] == "done"
                                    for row in store.list_stages(project_id)))
                items = store.list_items(project_id)
                self.assertEqual(len(items), 2)
                self.assertEqual({item["status"] for item in items}, {"done"})
                translated = load_manifest(store.get_stage(
                    project_id, "translate"
                )["output"]["translated_manifest_file"])
                self.assertEqual(len(translated["entries"]), 2)
                self.assertTrue(all(entry["translation_provenance"]["runtime_protocol"] == 1
                                    for entry in translated["entries"]))
                mod_root = Path(store.get_stage(project_id, "pack")["output"]["mod_root"])
                wav_output = mod_root / "gamedata/sounds/dialog/wolf/line1.wav"
                ogg_output = mod_root / "gamedata/sounds/dialog/wolf/line2.ogg"
                self.assertTrue(wav_output.is_file())
                self.assertTrue(ogg_output.is_file())
                self.assertEqual(sf.info(str(wav_output)).samplerate, 22050)
                self.assertEqual(sf.info(str(ogg_output)).samplerate, 44100)
                archive_file = Path(store.get_stage(
                    project_id, "archive"
                )["output"]["archive_file"])
                expected_hash = store.get_stage(
                    project_id, "archive"
                )["output"]["archive_sha256"]
                self.assertEqual(hashlib.sha256(archive_file.read_bytes()).hexdigest(),
                                 expected_hash)
                self.assertEqual(
                    archive_file.with_suffix(".zip.sha256").read_text("ascii").split()[0],
                    expected_hash,
                )
                with zipfile.ZipFile(archive_file) as archive:
                    names = archive.namelist()
                    self.assertIn("ZH_Voice_E2E/gamedata/sounds/dialog/wolf/line1.wav",
                                  names)
                    self.assertIn("ZH_Voice_E2E/gamedata/sounds/dialog/wolf/line2.ogg",
                                  names)
                    self.assertTrue(all(not name.startswith("/") and ".." not in
                                        Path(name).parts for name in names))
                store.event(
                    project_id, code="E2E_DIAGNOSTIC", level="error",
                    message="api_key=sk-e2esecret123456789",
                    data={"text": "原始台词不得进入诊断包"},
                )
                diagnostic = export_diagnostics(
                    store, project_id, self.root / "diagnostics.zip",
                )
                with zipfile.ZipFile(diagnostic["path"]) as archive:
                    self.assertEqual(set(archive.namelist()), {
                        "manifest.json", "project.json", "items.json",
                        "errors.json", "events.json",
                    })
                    content = b"\n".join(archive.read(name) for name in archive.namelist())
                    manifest = json.loads(archive.read("manifest.json"))
                self.assertNotIn(b"sk-e2esecret123456789", content)
                self.assertNotIn("原始台词".encode("utf-8"), content)
                for name, digest in manifest["members"].items():
                    with zipfile.ZipFile(diagnostic["path"]) as archive:
                        self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(),
                                         digest)
                calls = (len(self.asr.calls), len(self.tts.calls),
                         len(self.transport.calls), len(self.ffmpeg.calls))
                resumed = runner.run(project_id)
                self.assertEqual(resumed["status"], "completed", resumed)
                self.assertTrue(all(row["reused"] for row in resumed["stages"]))
                self.assertEqual(
                    calls,
                    (len(self.asr.calls), len(self.tts.calls),
                     len(self.transport.calls), len(self.ffmpeg.calls)),
                )
            self.assertEqual(len(self.asr.calls), 2)
            self.assertEqual(len(self.tts.calls), 2)
            self.assertEqual(len(self.ffmpeg.calls), 1)
            self.assertTrue(self.transport.calls)
            self.assertTrue(all(call[2]["X-STALKER-Runtime-Protocol"] == "1"
                                for call in self.transport.calls if call[0] == "POST"))
            with contextlib.closing(sqlite3.connect(self.db)) as connection:
                self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0],
                                 "ok")
                self.assertEqual(connection.execute(
                    "SELECT COUNT(*) FROM stages WHERE status='done'"
                ).fetchone()[0], len(STAGE_ORDER))
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
