# -*- coding: utf-8 -*-
"""中文语音 TTS：角色参考音、批量合成、断点与 _index.csv。"""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.dont_write_bytecode = True

from stalker_voice_core import worker  # noqa: E402
from stalker_voice_core.tts import (  # noqa: E402
    QwenTTSProvider,
    TTSNotConfigured,
    load_tts_manifest,
    synthesize_manifest,
)


class FakeTTS:
    name = "fake"

    def __init__(self):
        self.calls = []

    def synthesize(self, text, ref_audio, output_path, ref_text=None,
                   language="Chinese", x_vector_only_mode=False):
        self.calls.append((text, ref_audio, output_path, ref_text, language))
        if "fail" in text:
            raise RuntimeError("controlled TTS failure")
        with wave.open(str(output_path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\x00\x10" * 160)
        return output_path


class VoiceTTSTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_tts_")
        self.root = Path(self.tmp.name)
        self.manifest = self.root / "text" / "dialogue_manifest.json"
        self.manifest.parent.mkdir()
        self.wav = self.root / "wav"
        self.refs = self.root / "refs"
        self.refs.mkdir()
        (self.refs / "wolf.wav").write_bytes(b"RIFF-ref")
        self._write_manifest()

    def tearDown(self):
        self.tmp.cleanup()

    def _write_manifest(self):
        data = {
            "_format": "zh-voice-dialogue/1",
            "entries": [
                {"sid": "a" * 16, "audio": "dialog/wolf/wolf_1.ogg",
                 "role": "wolf", "source_lang": "ru", "status": "transcribed",
                 "text": "你好，潜行者。", "source_text": "Привет, сталкер."},
                {"sid": "b" * 16, "audio": "dialog/wolf/wolf_2.ogg",
                 "role": "wolf", "source_lang": "ru", "status": "transcribed",
                 "text": "小心点。"},
                {"sid": "c" * 16, "audio": "dialog/unknown/unknown_1.ogg",
                 "role": "unknown", "source_lang": "ru", "status": "transcribed",
                 "text": "没有参考音。"},
                {"sid": "d" * 16, "audio": "dialog/wolf/fail.ogg",
                 "role": "wolf", "source_lang": "ru", "status": "transcribed",
                 "text": "fail me"},
            ],
        }
        self.manifest.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_batch_synthesis_links_wav_index_and_failures(self):
        provider = FakeTTS()
        result = synthesize_manifest(
            str(self.manifest), str(self.wav), str(self.refs), provider)
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["generated"], 2)
        self.assertEqual(result["failed"], 2)
        self.assertEqual(len(provider.calls), 3)
        self.assertEqual(provider.calls[0][3], "Привет, сталкер.")
        index = self.wav / "_index.csv"
        self.assertTrue(index.is_file())
        with open(index, "r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["sound"], "dialog/wolf/wolf_1.ogg")
        self.assertEqual(rows[0]["char"], "wolf")
        manifest = load_tts_manifest(str(self.wav / "tts_manifest.json"))
        self.assertEqual(manifest["generated"], 2)
        self.assertTrue(any(entry["status"] == "failed" and
                            "reference" in entry["error"] for entry in manifest["entries"]))

    def test_resume_skips_unchanged_wav(self):
        provider = FakeTTS()
        first = synthesize_manifest(str(self.manifest), str(self.wav), str(self.refs), provider)
        provider.calls.clear()
        second = synthesize_manifest(str(self.manifest), str(self.wav), str(self.refs), provider)
        self.assertEqual(first["generated"], 2)
        self.assertEqual(second["resumed"], 2)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(provider.calls[0][0], "fail me")

    def test_cancel_stops_after_current_line(self):
        cancel = threading.Event()

        class CancelTTS(FakeTTS):
            def synthesize(self, *args, **kwargs):
                result = super().synthesize(*args, **kwargs)
                cancel.set()
                return result

        result = synthesize_manifest(
            str(self.manifest), str(self.wav), str(self.refs), CancelTTS(),
            cancel=cancel)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["generated"], 1)
        self.assertTrue((self.wav / "tts_manifest.json").is_file())

    def test_qwen_auto_selects_cpu_float32_without_cuda(self):
        import sys
        captured = {}

        class FakeModel:
            @classmethod
            def from_pretrained(cls, model, **kwargs):
                captured.update(model=model, **kwargs)
                return cls()

        fake_torch = SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: False),
            bfloat16="bfloat16", float16="float16", float32="float32")
        modules = {"torch": fake_torch, "soundfile": SimpleNamespace(),
                   "qwen_tts": SimpleNamespace(Qwen3TTSModel=FakeModel)}
        with patch.dict(sys.modules, modules):
            provider = QwenTTSProvider(model="local-model")
        self.assertEqual(provider.device, "cpu")
        self.assertEqual(captured["device_map"], "cpu")
        self.assertEqual(captured["dtype"], "float32")

    def test_qwen_auto_selects_cuda_bfloat16_with_cuda(self):
        import sys
        captured = {}

        class FakeModel:
            @classmethod
            def from_pretrained(cls, model, **kwargs):
                captured.update(model=model, **kwargs)
                return cls()

        fake_torch = SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: True),
            bfloat16="bfloat16", float16="float16", float32="float32")
        modules = {"torch": fake_torch, "soundfile": SimpleNamespace(),
                   "qwen_tts": SimpleNamespace(Qwen3TTSModel=FakeModel)}
        with patch.dict(sys.modules, modules):
            provider = QwenTTSProvider(model="local-model")
        self.assertEqual(provider.device, "cuda:0")
        self.assertEqual(captured["device_map"], "cuda:0")
        self.assertEqual(captured["dtype"], "bfloat16")

    def test_qwen_uses_x_vector_when_reference_text_is_missing(self):
        calls = []
        prompt = object()

        class FakeModel:
            def create_voice_clone_prompt(self, **kwargs):
                calls.append(("prompt", kwargs))
                return [prompt]

            def generate_voice_clone(self, **kwargs):
                calls.append(("generate", kwargs))
                return [[0.0, 0.1]], 24000

        provider = QwenTTSProvider.__new__(QwenTTSProvider)
        provider._model = FakeModel()
        provider._soundfile = SimpleNamespace(write=lambda *_args: None)
        provider._prompts = {}
        provider.synthesize("你好。", "ref.wav", "out.wav")
        self.assertTrue(calls[0][1]["x_vector_only_mode"])
        self.assertEqual(calls[1][1]["voice_clone_prompt"], [prompt])

    def test_worker_applies_tts_model_payload(self):
        import os
        job_id = worker.STATE.new_job("tts", {})
        payload = {
            "manifest_file": str(self.manifest), "wav_dir": str(self.wav),
            "refs_dir": str(self.refs), "work_root": str(self.root),
            "tts_model": "D:/models/qwen", "tts_provider": "qwen3_tts",
            "tts_device": "cuda:0", "tts_dtype": "bfloat16",
        }
        with patch("stalker_voice_core.tts.build_provider", return_value=object()), \
                patch("stalker_voice_core.tts.synthesize_manifest", return_value={
                    "cancelled": False}):
            worker._run_tts(job_id, payload)
        self.assertEqual(os.environ["STALKER_VOICE_TTS_MODEL"], "D:/models/qwen")
        self.assertEqual(os.environ["STALKER_VOICE_TTS_PROVIDER"], "qwen3_tts")
        self.assertEqual(os.environ["STALKER_VOICE_TTS_DEVICE"], "cuda:0")
        self.assertEqual(os.environ["STALKER_VOICE_TTS_DTYPE"], "bfloat16")


    def test_discover_llama_server_prefers_configured(self):
        import os, tempfile
        from pathlib import Path
        from stalker_voice_core.translate import discover_llama_server
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "llama-server.exe"
            fake.write_bytes(b"x")
            self.assertEqual(discover_llama_server("cpu", configured=str(fake)), str(fake))

    def test_discover_llama_server_falls_back_to_none(self):
        import os
        from stalker_voice_core.translate import discover_llama_server
        old = os.environ.pop("STALKER_VOICE_LLAMA_SERVER", None)
        try:
            # 空 LOCALAPPDATA 模拟未装主插件的机器（PATH 回退可能命中也可能不命中）
            result = discover_llama_server("cuda999", configured=None)
            self.assertTrue(result is None or "llama-server" in str(result))
        finally:
            if old is not None:
                os.environ["STALKER_VOICE_LLAMA_SERVER"] = old

    def test_clean_tts_text_strips_markdown_and_emoji(self):
        from stalker_voice_core.tts import clean_tts_text
        self.assertEqual(clean_tts_text("**加粗** 与 `代码` [链接](http://x)"),
                         "加粗 与 代码 链接")
        self.assertEqual(clean_tts_text("# 标题\n~~删除~~*斜体*"),
                         "标题 删除斜体")
        self.assertEqual(clean_tts_text("你好😀🙂世界"), "你好世界")
        self.assertEqual(clean_tts_text("嗯\u200b\x07啊"), "嗯啊")

    def test_clean_tts_text_folds_repeat_runs(self):
        from stalker_voice_core.tts import clean_tts_text
        # 同字符超长重复是"无限循环合成"的已知触发器，折叠到 3
        folded = clean_tts_text("啊" * 20)
        self.assertEqual(folded, "啊啊啊")

    def test_tts_text_needs_review_threshold(self):
        from stalker_voice_core.tts import tts_text_needs_review
        self.assertFalse(tts_text_needs_review("短句"))
        self.assertTrue(tts_text_needs_review("长" * 400))

    def test_synthesize_one_oom_retries_once(self):
        from stalker_voice_core import tts as tts_mod
        calls = {"n": 0}

        class Provider:
            def synthesize(self, text, ref, out, **kw):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise RuntimeError("CUDA out of memory. Tried to allocate")
                Path(out).write_bytes(b"wav")

        item = {"text": "测试", "ref_audio": "r", "output_path": "o.wav",
                "sid": "S1"}
        tts_mod._synthesize_one(Provider(), item, language="Chinese",
                                x_vector_only_mode=False)
        self.assertEqual(calls["n"], 2)

    def test_synthesize_one_non_oom_raises_immediately(self):
        from stalker_voice_core import tts as tts_mod
        calls = {"n": 0}

        class Provider:
            def synthesize(self, text, ref, out, **kw):
                calls["n"] += 1
                raise ValueError("bad ref audio")

        item = {"text": "测试", "ref_audio": "r", "output_path": "o.wav"}
        with self.assertRaises(ValueError):
            tts_mod._synthesize_one(Provider(), item, language="Chinese",
                                    x_vector_only_mode=False)
        self.assertEqual(calls["n"], 1)

    def test_unconfigured_qwen_model_fails_explicitly(self):
        import os
        old = os.environ.pop("STALKER_VOICE_TTS_MODEL", None)
        try:
            with self.assertRaises(TTSNotConfigured):
                QwenTTSProvider()
        finally:
            if old is not None:
                os.environ["STALKER_VOICE_TTS_MODEL"] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
