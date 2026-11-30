# -*- coding: utf-8 -*-
"""中文语音 M3 文本链：manifest、ASR 适配与断点续跑。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.dont_write_bytecode = True

from stalker_voice_core import worker  # noqa: E402
from stalker_voice_core.asr import (  # noqa: E402
    ASRNotConfigured,
    CommandASRProvider,
    FasterWhisperProvider,
)
from stalker_voice_core.text import (  # noqa: E402
    load_manifest,
    transcribe_manifest,
)


class FakeProvider:
    name = "fake"

    def __init__(self):
        self.calls = []

    def transcribe(self, path, language=None, cancel=None):
        self.calls.append((str(path), language))
        if Path(path).name == "fail.ogg":
            raise RuntimeError("controlled ASR failure")
        return {"text": "你好，潜行者。", "language": language or "ru",
                "confidence": 0.91}


class VoiceTextChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_text_")
        self.root = Path(self.tmp.name)
        self.audio = self.root / "VOICE_SRC"
        self.audio.mkdir()
        self.manifest = self.root / "ZH_VOICE_TEXT" / "dialogue_manifest.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _ogg(self, rel, data=b"OggS-real-ish"):
        path = self.audio / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_manifest_links_audio_role_language_and_stable_ids(self):
        self._ogg("dialog/wolf/wolf_1.ogg")
        self._ogg("characters_voice/freedom/sidorovich/task.ogg")
        provider = FakeProvider()
        result = transcribe_manifest(
            str(self.audio), str(self.manifest), provider, language="ru")
        self.assertEqual(result["transcribed"], 2)
        self.assertEqual(result["failed"], 0)
        data = load_manifest(str(self.manifest))
        self.assertEqual(data["_format"], "zh-voice-dialogue/1")
        self.assertEqual(len({entry["sid"] for entry in data["entries"]}), 2)
        by_audio = {entry["audio"]: entry for entry in data["entries"]}
        wolf = by_audio["dialog/wolf/wolf_1.ogg"]
        sidorovich = by_audio["characters_voice/freedom/sidorovich/task.ogg"]
        self.assertEqual(wolf["role"], "wolf")
        self.assertEqual(sidorovich["role"], "sidorovich")
        self.assertEqual(wolf["source_lang"], "ru")
        self.assertEqual(wolf["status"], "transcribed")
        self.assertEqual(wolf["text"], "你好，潜行者。")
        self.assertEqual(wolf["source_text"], "你好，潜行者。")
        self.assertEqual(len(wolf["sid"]), 16)

    def test_worker_applies_asr_model_payload(self):
        job_id = worker.STATE.new_job("text", {})
        manifest = self.root / "work" / "dialogue_manifest.json"
        payload = {
            "audio_root": str(self.audio), "manifest_file": str(manifest),
            "work_root": str(self.root), "asr_model": "D:/models/whisper",
            "asr_provider": "faster_whisper", "asr_compute_type": "int8",
        }
        with patch("stalker_voice_core.asr.build_provider", return_value=object()), \
                patch("stalker_voice_core.text.transcribe_manifest", return_value={
                    "cancelled": False}):
            worker._run_text(job_id, payload)
        self.assertEqual(os.environ["STALKER_VOICE_ASR_MODEL"], "D:/models/whisper")
        self.assertEqual(os.environ["STALKER_VOICE_ASR_PROVIDER"], "faster_whisper")
        self.assertEqual(os.environ["STALKER_VOICE_ASR_COMPUTE_TYPE"], "int8")

    def test_resume_skips_done_and_retries_failed(self):
        self._ogg("dialog/wolf/done.ogg")
        self._ogg("dialog/wolf/fail.ogg")
        provider = FakeProvider()
        first = transcribe_manifest(str(self.audio), str(self.manifest), provider)
        self.assertEqual(first["transcribed"], 1)
        self.assertEqual(first["failed"], 1)
        self.assertEqual(len(provider.calls), 2)
        provider.calls.clear()
        second = transcribe_manifest(str(self.audio), str(self.manifest), provider)
        self.assertEqual(second["resumed"], 1)
        self.assertEqual(second["transcribed"], 1)
        self.assertEqual(second["failed"], 1)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(Path(provider.calls[0][0]).name, "fail.ogg")

    def test_empty_and_corrupt_audio_are_recorded_not_dropped(self):
        self._ogg("dialog/wolf/empty.ogg", b"")
        self._ogg("dialog/wolf/corrupt.ogg", b"not an ogg")
        self._ogg("dialog/wolf/good.ogg")
        provider = FakeProvider()
        result = transcribe_manifest(str(self.audio), str(self.manifest), provider)
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["failed"], 2)
        self.assertEqual(result["transcribed"], 1)
        self.assertEqual(len(provider.calls), 1)
        entries = {entry["audio"]: entry for entry in
                   load_manifest(str(self.manifest))["entries"]}
        self.assertEqual(entries["dialog/wolf/empty.ogg"]["status"], "failed")
        self.assertIn("empty", entries["dialog/wolf/empty.ogg"]["error"])
        self.assertIn("OggS", entries["dialog/wolf/corrupt.ogg"]["error"])

    def test_cancel_persists_partial_progress(self):
        for index in range(3):
            self._ogg("dialog/wolf/%d.ogg" % index)
        cancel = threading.Event()

        class CancelProvider(FakeProvider):
            def transcribe(self, path, language=None, cancel=None):
                result = super().transcribe(path, language, cancel)
                cancel.set()
                return result

        result = transcribe_manifest(
            str(self.audio), str(self.manifest), CancelProvider(), cancel=cancel)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["transcribed"], 1)
        data = load_manifest(str(self.manifest))
        self.assertEqual(len(data["entries"]), 3)
        self.assertEqual(sum(entry["status"] == "pending"
                             for entry in data["entries"]), 2)

    def test_faster_whisper_auto_selects_cpu_int8_without_cuda(self):
        captured = {}

        class FakeWhisper:
            def __init__(self, model, **kwargs):
                captured.update(model=model, **kwargs)

        modules = {
            "ctranslate2": SimpleNamespace(get_cuda_device_count=lambda: 0),
            "faster_whisper": SimpleNamespace(WhisperModel=FakeWhisper),
        }
        with patch.dict(sys.modules, modules):
            provider = FasterWhisperProvider(model="local-whisper")
        self.assertEqual(provider.device, "cpu")
        self.assertEqual(provider.compute_type, "int8")
        self.assertEqual(captured["device"], "cpu")

    def test_unconfigured_asr_fails_explicitly(self):
        old_model = os.environ.pop("STALKER_VOICE_ASR_MODEL", None)
        try:
            with self.assertRaises(ASRNotConfigured):
                FasterWhisperProvider()
        finally:
            if old_model is not None:
                os.environ["STALKER_VOICE_ASR_MODEL"] = old_model

    def test_command_provider_uses_argv_without_shell(self):
        old = os.environ.get("STALKER_VOICE_ASR_COMMAND")
        os.environ["STALKER_VOICE_ASR_COMMAND"] = (
            '"%s" -c "import json; print(json.dumps({\'text\':\'你好\','
            "'confidence':0.8}))\" {audio}" % sys.executable)
        try:
            provider = CommandASRProvider()
            result = provider.transcribe(str(self._ogg("dialog/wolf/a.ogg")), "ru")
            self.assertEqual(result.text, "你好")
            self.assertEqual(result.language, "ru")
        finally:
            if old is None:
                os.environ.pop("STALKER_VOICE_ASR_COMMAND", None)
            else:
                os.environ["STALKER_VOICE_ASR_COMMAND"] = old

    def test_wav_audio_is_transcribed_and_bad_wav_is_recorded(self):
        good = self.audio / "dialog/wolf/good.wav"
        good.parent.mkdir(parents=True, exist_ok=True)
        good.write_bytes(b"RIFF-real-ish")
        bad = self.audio / "dialog/wolf/bad.wav"
        bad.write_bytes(b"not a wav")
        result = transcribe_manifest(str(self.audio), str(self.manifest), FakeProvider())
        self.assertEqual(result["transcribed"], 1)
        self.assertEqual(result["failed"], 1)
        entries = {entry["audio"]: entry for entry in
                   load_manifest(str(self.manifest))["entries"]}
        self.assertEqual(entries["dialog/wolf/good.wav"]["status"], "transcribed")
        self.assertIn("RIFF", entries["dialog/wolf/bad.wav"]["error"])

    def test_manifest_rejects_duplicate_sids(self):
        self._ogg("dialog/wolf/a.ogg")
        transcribe_manifest(str(self.audio), str(self.manifest), FakeProvider())
        data = load_manifest(str(self.manifest))
        data["entries"].append(dict(data["entries"][0]))
        self.manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_manifest(str(self.manifest))


if __name__ == "__main__":
    unittest.main(verbosity=2)
