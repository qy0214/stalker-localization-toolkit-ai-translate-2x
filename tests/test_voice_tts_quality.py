# -*- coding: utf-8 -*-
"""任务 #82：TTS 产品化质量门禁与无 GPU 回归。"""
from __future__ import annotations

import csv
import json
import subprocess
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
from stalker_voice_core.pipeline import StageContext, _tts  # noqa: E402
from stalker_voice_core.tts import (  # noqa: E402
    DEFAULT_BATCH_SIZE,
    CommandTTSProvider,
    QwenTTSProvider,
    TTSCancelled,
    dynamic_batch_size,
    infer_role,
    inspect_tts_output,
    load_tts_manifest,
    plan_tts_batches,
    synthesize_manifest,
    tts_token_cap,
)


def write_wav(path, *, duration=0.2, amplitude=4096, valid=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not valid:
        path.write_bytes(b"RIFF-not-a-real-wave")
        return
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        frames = int(duration * 16000)
        handle.writeframes(b"\x00\x10" * frames if amplitude else b"\x00\x00" * frames)


class FakeBatchProvider:
    name = "fake_batch"

    def __init__(self, behaviours=None, cancel=None):
        self.behaviours = behaviours or {}
        self.cancel = cancel
        self.calls = []
        self.batch_sizes = []
        self.attempts = {}

    def _write(self, text, output_path):
        self.calls.append((text, output_path))
        attempt = self.attempts.get(text, 0) + 1
        self.attempts[text] = attempt
        behaviour = self.behaviours.get(text, ["valid"])
        if isinstance(behaviour, str):
            behaviour = [behaviour]
        action = behaviour[min(attempt - 1, len(behaviour) - 1)]
        if action == "fail":
            raise RuntimeError("controlled synthesis failure")
        if action == "cancel":
            raise TTSCancelled()
        if action == "silence":
            write_wav(output_path, amplitude=0)
        elif action == "zero":
            write_wav(output_path, duration=0)
        elif action == "invalid":
            write_wav(output_path, valid=False)
        else:
            write_wav(output_path)
        return str(output_path)

    def synthesize(self, text, ref_audio, output_path, **kwargs):
        return self._write(text, output_path)

    def synthesize_batch(self, items, **kwargs):
        self.batch_sizes.append(len(items))
        if self.cancel is not None:
            self.cancel.set()
            raise TTSCancelled()
        return [self._write(item["text"], item["output_path"]) for item in items]


class VoiceTTSQualityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_tts_quality_")
        self.root = Path(self.tmp.name)
        self.manifest = self.root / "text" / "dialogue_manifest.json"
        self.wav = self.root / "wav"
        self.refs = self.root / "refs"
        self.refs.mkdir()
        write_wav(self.refs / "wolf.wav")
        write_wav(self.refs / "natasha.wav")

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, entries, *, audio_root=None):
        rows = []
        for index, item in enumerate(entries, 1):
            row = {
                "sid": "%016x" % index,
                "audio": item.get("audio", "dialog/wolf/line_%d.ogg" % index),
                "role": item.get("role", "wolf"),
                "source_lang": "ru",
                "status": "transcribed",
                "text": item["text"],
                "source_text": item.get("source_text", "Исходная фраза"),
            }
            for key in ("asr_confidence", "confidence", "ref_audio"):
                if key in item:
                    row[key] = item[key]
            rows.append(row)
        data = {
            "_format": "zh-voice-dialogue/1",
            "entries": rows,
        }
        if audio_root is not None:
            data["audio_root"] = str(audio_root)
        self.manifest.parent.mkdir(parents=True, exist_ok=True)
        self.manifest.write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )

    def run_tts(self, provider, **kwargs):
        return synthesize_manifest(
            str(self.manifest), str(self.wav), str(self.refs), provider,
            **kwargs,
        )

    def index_rows(self):
        with open(self.wav / "_index.csv", "r", encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def quality_report(self):
        return json.loads(
            (self.wav / "tts_quality_report.json").read_text(encoding="utf-8")
        )

    def test_fixed_dialogue_and_special_role_mapping(self):
        entry = {"audio": "sounds/dialogs/cit_doctor_hello_dialog_001.ogg"}
        self.assertEqual(infer_role(entry), "dialogs/cit_doctor")
        self.assertEqual(infer_role({"role": "oso_stalker"}), "oso")
        self.assertEqual(infer_role({"role": "Narrator"}), "narrator")
        self.assertEqual(
            infer_role({"audio": "sounds/dialogs/custom_hello.ogg"},
                       role_map={"custom_hello": "custom_voice"}),
            "dialogs/custom_voice",
        )
        self.assertEqual(
            infer_role({"audio": "characters_voice/freedom/sidorovich/task.ogg"}),
            "freedom/sidorovich",
        )

    def test_refs_dir_role_file_has_priority_over_scored_original(self):
        audio_root = self.root / "audio"
        original = audio_root / "dialog/wolf/line_1.ogg"
        write_wav(original, duration=2.0)
        self.write_manifest([{
            "text": "你好。", "asr_confidence": 1.0,
        }], audio_root=audio_root)
        provider = FakeBatchProvider()
        result = self.run_tts(provider, auto_reference=True)
        self.assertEqual(result["generated"], 1)
        references = json.loads(
            (self.wav / "tts_references.json").read_text(encoding="utf-8")
        )["references"]
        self.assertEqual(Path(references["wolf"]).resolve(),
                         (self.refs / "wolf.wav").resolve())

    def test_auto_reference_scores_confidence_and_two_second_duration(self):
        audio_root = self.root / "audio"
        first = audio_root / "sounds/dialogs/cit_doctor_hello_dialog_1.ogg"
        second = audio_root / "sounds/dialogs/cit_doctor_hello_dialog_2.ogg"
        write_wav(first, duration=2.0)
        write_wav(second, duration=1.0)
        self.write_manifest([
            {"audio": "dialogs/cit_doctor_hello_dialog_1.ogg", "role": "",
             "text": "第一句。", "asr_confidence": 0.95},
            {"audio": "dialogs/cit_doctor_hello_dialog_2.ogg", "role": "",
             "text": "第二句。", "asr_confidence": 0.55},
        ], audio_root=audio_root)
        provider = FakeBatchProvider()
        result = synthesize_manifest(
            str(self.manifest), str(self.wav), "", provider,
            auto_reference=True, audio_root=str(audio_root),
        )
        self.assertEqual(result["generated"], 2)
        references = json.loads(
            (self.wav / "tts_references.json").read_text(encoding="utf-8")
        )["references"]
        self.assertEqual(Path(references["dialogs/cit_doctor"]).resolve(),
                         first.resolve())
        metadata = self.quality_report()["references"]["dialogs/cit_doctor"]
        self.assertEqual(metadata["source"], "audio_root")
        self.assertGreater(metadata["score"], 0.8)

    def test_manifest_audio_root_is_used_when_argument_is_omitted(self):
        audio_root = self.root / "embedded_audio"
        original = audio_root / "dialog/wolf/line_1.ogg"
        write_wav(original)
        self.refs.joinpath("wolf.wav").unlink()
        self.write_manifest([{"text": "你好。"}], audio_root=audio_root)
        result = synthesize_manifest(
            str(self.manifest), str(self.wav), "", FakeBatchProvider(),
            auto_reference=True,
        )
        self.assertEqual(result["generated"], 1)

    def test_role_and_cleaned_text_dedup_keeps_all_index_rows(self):
        self.write_manifest([
            {"text": "你好，潜行者。"},
            {"text": "%c[red]你好，潜行者。\\n"},
            {"text": "你好，潜行者。", "role": "natasha"},
        ])
        provider = FakeBatchProvider()
        result = self.run_tts(provider, auto_reference=True)
        self.assertEqual(result["groups"], 2)
        self.assertEqual(result["deduplicated"], 1)
        self.assertEqual(result["generated"], 2)
        self.assertEqual(len(provider.calls), 2)
        rows = self.index_rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["wav"], rows[1]["wav"])
        self.assertNotEqual(rows[0]["wav"], rows[2]["wav"])
        self.assertEqual(rows[1]["sound"], "dialog/wolf/line_2.ogg")
        record = next(
            item for item in load_tts_manifest(self.wav / "tts_manifest.json")["entries"]
            if item["sid"] == rows[0]["wav"].removesuffix(".wav")
        )
        self.assertEqual(len(record["content_sids"]), 2)

    def test_short_lines_use_batch_eight(self):
        self.write_manifest([
            {"text": "短句%d。" % index} for index in range(10)
        ])
        provider = FakeBatchProvider()
        result = self.run_tts(provider)
        self.assertEqual(DEFAULT_BATCH_SIZE, 8)
        self.assertEqual(provider.batch_sizes, [8, 2])
        self.assertEqual(result["generated"], 10)

    def test_dynamic_batches_and_token_caps(self):
        items = [{"sid": str(index), "text": "句" * length}
                 for index, length in enumerate(
                     [10] * 8 + [70] * 5 + [130] * 3 + [610] * 2
                 )]
        batches = plan_tts_batches(items)
        self.assertEqual([len(batch) for batch in batches], [8, 4, 1, 2, 1, 1, 1])
        self.assertEqual(dynamic_batch_size(10), 8)
        self.assertEqual(dynamic_batch_size(70), 4)
        self.assertEqual(dynamic_batch_size(130), 2)
        self.assertEqual(dynamic_batch_size(610), 1)
        self.assertLessEqual(tts_token_cap(610), 4096)
        self.assertLessEqual(tts_token_cap(130), 2048)

    def test_qwen_batch_is_non_streaming_deterministic_and_token_capped(self):
        calls = []

        class FakeModel:
            def create_voice_clone_prompt(self, **kwargs):
                return object()

            def generate_voice_clone(self, **kwargs):
                calls.append(kwargs)
                return [[0.1, 0.2] for _ in kwargs["text"]], 24000

        provider = QwenTTSProvider.__new__(QwenTTSProvider)
        provider._model = FakeModel()
        provider._soundfile = SimpleNamespace(write=lambda *_args: None)
        provider._prompts = {}
        results = provider.synthesize_batch([
            {"text": "甲" * 700, "ref_audio": "ref.wav",
             "output_path": "a.wav"},
            {"text": "乙" * 20, "ref_audio": "ref.wav",
             "output_path": "b.wav"},
        ])
        self.assertEqual(results, ["a.wav", "b.wav"])
        self.assertTrue(calls[0]["non_streaming_mode"])
        self.assertFalse(calls[0]["do_sample"])
        self.assertLessEqual(calls[0]["max_new_tokens"], 4096)

    def test_qwen_batch_failure_falls_back_to_single_items(self):
        calls = []

        class FakeModel:
            def create_voice_clone_prompt(self, **kwargs):
                return object()

            def generate_voice_clone(self, **kwargs):
                calls.append(kwargs)
                if len(kwargs["text"]) > 1:
                    raise RuntimeError("batch failed")
                return [[0.1, 0.2]], 24000

        provider = QwenTTSProvider.__new__(QwenTTSProvider)
        provider._model = FakeModel()
        provider._soundfile = SimpleNamespace(write=lambda *_args: None)
        provider._prompts = {}
        results = provider.synthesize_batch([
            {"text": "甲", "ref_audio": "ref.wav", "output_path": "a.wav"},
            {"text": "乙", "ref_audio": "ref.wav", "output_path": "b.wav"},
        ])
        self.assertEqual(results, ["a.wav", "b.wav"])
        self.assertEqual([len(call["text"]) for call in calls], [2, 1, 1])
        self.assertTrue(all(call["non_streaming_mode"] for call in calls))
        self.assertTrue(all(call["do_sample"] is False for call in calls))

    def test_qwen_loads_with_sdpa_by_default(self):
        captured = {}

        class FakeModel:
            @classmethod
            def from_pretrained(cls, model, **kwargs):
                captured.update(kwargs)
                return cls()

        fake_torch = SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: False),
            bfloat16="bfloat16", float16="float16", float32="float32",
        )
        modules = {
            "torch": fake_torch,
            "soundfile": SimpleNamespace(),
            "qwen_tts": SimpleNamespace(Qwen3TTSModel=FakeModel),
        }
        with patch.dict(sys.modules, modules):
            provider = QwenTTSProvider(model="local-model")
        self.assertEqual(provider.attn_implementation, "sdpa")
        self.assertEqual(captured["attn_implementation"], "sdpa")

    def test_near_silence_is_resynthesized_twice_before_success(self):
        self.write_manifest([{"text": "轻声句。"}])
        provider = FakeBatchProvider({
            "轻声句。": ["silence", "silence", "valid"],
        })
        result = self.run_tts(provider)
        self.assertEqual(result["generated"], 1)
        self.assertEqual(result["failed"], 0)
        entry = self.quality_report()["entries"][0]
        self.assertEqual(entry["attempts"], 3)
        self.assertEqual(entry["retries"], 2)
        self.assertEqual([issue["reason"] for issue in entry["issues"]],
                         ["near_silence", "near_silence"])
        self.assertEqual(self.quality_report()["retried"], 1)

    def test_zero_duration_is_detected_and_retried(self):
        self.write_manifest([{"text": "零时长。"}])
        provider = FakeBatchProvider({"零时长。": ["zero", "valid"]})
        result = self.run_tts(provider)
        self.assertEqual(result["generated"], 1)
        entry = self.quality_report()["entries"][0]
        self.assertEqual(entry["issues"][0]["reason"], "zero_duration")
        self.assertEqual(entry["attempts"], 2)

    def test_decode_failure_is_detected_and_retried(self):
        self.write_manifest([{"text": "坏音频。"}])
        provider = FakeBatchProvider({"坏音频。": ["invalid", "valid"]})
        result = self.run_tts(provider)
        self.assertEqual(result["generated"], 1)
        entry = self.quality_report()["entries"][0]
        self.assertEqual(entry["issues"][0]["reason"], "decode_failed")
        self.assertEqual(entry["attempts"], 2)

    def test_quality_failure_is_not_written_to_index(self):
        self.write_manifest([{"text": "始终静音。"}])
        provider = FakeBatchProvider({"始终静音。": "silence"})
        result = self.run_tts(provider)
        self.assertEqual(result["generated"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(self.index_rows(), [])
        self.assertFalse(list(self.wav.glob("*.wav")))
        report = self.quality_report()
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["entries"][0]["attempts"], 3)
        record = load_tts_manifest(self.wav / "tts_manifest.json")["entries"][0]
        self.assertEqual(record["status"], "failed")

    def test_output_inspector_reports_zero_duration_and_decode_failure(self):
        zero = self.root / "zero.wav"
        invalid = self.root / "invalid.wav"
        write_wav(zero, duration=0)
        write_wav(invalid, valid=False)
        self.assertEqual(inspect_tts_output(zero)["reason"], "zero_duration")
        self.assertEqual(inspect_tts_output(invalid)["reason"], "decode_failed")

    def test_wav_rms_dbfs_matches_known_amplitude_across_widths(self):
        """WAV RMS 必须按样本口径换算 dBFS，不得被字节分母压低。

        audioop.rms() 返回原始整数值域（16-bit 为 0..32768），配合
        full_scale = 1 << (8*width-1) 才是正确的 dBFS 换算；块权重用字节数
        时，字节数 = 样本数 x 宽度 x 声道数 对所有块同比例，比例因子在
        能量与计数中相消，结果与逐样本统计一致。此测试锁死该口径，防止
        日后被误改成"除以样本宽度"而压低 RMS。
        """
        import math
        import struct

        cases = ((2, 1, 16384), (2, 2, 16384), (4, 1, 2147483647))
        for width, channels, amplitude in cases:
            path = self.root / ("tone_w%d_c%d.wav" % (width, channels))
            path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(path), "wb") as handle:
                handle.setnchannels(channels)
                handle.setsampwidth(width)
                handle.setframerate(16000)
                if width == 2:
                    frame = struct.pack("<h", amplitude) * channels
                else:
                    frame = struct.pack("<i", amplitude) * channels
                handle.writeframes(frame * 8000)
            report = inspect_tts_output(path)
            full_scale = float(1 << (8 * width - 1))
            expected = 20.0 * math.log10(amplitude / full_scale)
            self.assertIsNotNone(report.get("rms_dbfs"), report)
            self.assertAlmostEqual(report["rms_dbfs"], expected, places=4,
                                   msg="width=%d ch=%d" % (width, channels))
            # 已知振幅的正常语音绝不能被判成近静音。
            self.assertNotEqual(report.get("reason"), "near_silence", report)

    def test_quiet_but_valid_voice_is_not_flagged_near_silence(self):
        """-24 dBFS 的轻声语音必须通过静音闸门（回归：RMS 分母写错会误判）。"""
        import math
        import struct

        amplitude = int(32768 * (10 ** (-24.0 / 20.0)))
        path = self.root / "quiet.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(struct.pack("<h", amplitude) * 16000)
        report = inspect_tts_output(path)
        self.assertIsNotNone(report.get("rms_dbfs"), report)
        self.assertAlmostEqual(report["rms_dbfs"], -24.0, places=1, msg=report)
        self.assertNotEqual(report.get("reason"), "near_silence", report)

    def test_cancel_before_synthesis_writes_report_and_empty_index(self):
        self.write_manifest([{"text": "取消。"}])
        cancel = threading.Event()
        cancel.set()
        provider = FakeBatchProvider()
        result = self.run_tts(provider, cancel=cancel)
        self.assertTrue(result["cancelled"])
        self.assertEqual(provider.calls, [])
        self.assertEqual(self.index_rows(), [])
        self.assertTrue(self.quality_report()["cancelled"])

    def test_batch_cancellation_leaves_pending_and_writes_report(self):
        self.write_manifest([{"text": "取消。"}])
        cancel = threading.Event()
        provider = FakeBatchProvider(cancel=cancel)
        result = self.run_tts(provider, cancel=cancel)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["generated"], 0)
        self.assertEqual(self.index_rows(), [])
        record = load_tts_manifest(self.wav / "tts_manifest.json")["entries"][0]
        self.assertEqual(record["status"], "pending")
        self.assertTrue(self.quality_report()["cancelled"])

    def test_command_provider_keeps_legacy_synthesize_contract(self):
        output = self.root / "command.wav"
        write_wav(output)
        provider = CommandTTSProvider(
            command='tts --text "{text}" --ref "{ref_audio}" --out "{output}"'
        )
        completed = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch("stalker_voice_core.tts.subprocess.run", return_value=completed) as run:
            result = provider.synthesize(
                "你好。", "ref.wav", str(output), ref_text="Привет.",
                language="Chinese",
            )
        self.assertEqual(result, str(output))
        argv = run.call_args.args[0]
        self.assertIn("你好。", argv)
        self.assertIn("ref.wav", argv)
        self.assertIn(str(output), argv)
        self.assertFalse(run.call_args.kwargs["shell"])

    def test_cancel_during_quality_retry_drops_stale_generated_index(self):
        self.write_manifest([{"text": "重试取消。"}])
        first = self.run_tts(FakeBatchProvider())
        self.assertEqual(first["generated"], 1)
        write_wav(self.wav / (("%016x" % 1) + ".wav"), amplitude=0)
        provider = FakeBatchProvider({"重试取消。": ["silence", "cancel"]})
        result = self.run_tts(provider)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["generated"], 0)
        self.assertEqual(self.index_rows(), [])
        record = load_tts_manifest(self.wav / "tts_manifest.json")["entries"][0]
        self.assertEqual(record["status"], "pending")
        self.assertFalse(list(self.wav.glob("*.wav")))

    def test_pipeline_tts_accepts_auto_reference_and_exposes_pack_index(self):
        audio_root = self.root / "pipeline_audio"
        write_wav(audio_root / "dialog/wolf/line_1.ogg")
        self.refs.joinpath("wolf.wav").unlink()
        self.write_manifest([{"text": "你好。"}], audio_root=audio_root)
        provider = FakeBatchProvider()
        ctx = StageContext(
            store=None, project={},
            config={"work_root": str(self.root), "wav_dir": str(self.wav),
                    "tts_auto_reference": True},
            inputs={"translated_manifest_file": str(self.manifest),
                    "audio_root": str(audio_root), "refs_dir": None},
            cancel=threading.Event(),
        )
        with patch("stalker_voice_core.tts.build_provider", return_value=provider):
            result = _tts(ctx)
        self.assertEqual(result["artifacts"]["tts_index_file"],
                         str(self.wav / "_index.csv"))
        self.assertTrue(Path(result["artifacts"]["tts_index_file"]).is_file())
        self.assertTrue(Path(result["summary"]["quality_report_file"]).is_file())
        self.assertEqual(len(provider.calls), 1)

    def test_worker_accepts_auto_reference_without_manual_refs(self):
        audio_root = self.root / "audio"
        write_wav(audio_root / "dialog/wolf/line_1.ogg")
        self.refs.joinpath("wolf.wav").unlink()
        self.write_manifest([{"text": "你好。"}], audio_root=audio_root)
        state = worker._State()
        job_id = state.new_job("tts", {})
        provider = FakeBatchProvider()
        payload = {
            "manifest_file": str(self.manifest), "wav_dir": str(self.wav),
            "work_root": str(self.root), "audio_root": str(audio_root),
            "auto_reference": True,
        }
        with patch.object(worker, "STATE", state), \
                patch("stalker_voice_core.tts.build_provider", return_value=provider):
            worker._run_tts(job_id, payload)
        row = state.get_job(job_id)
        self.assertEqual(row["status"], "done", row)
        self.assertTrue(Path(row["result"]["quality_report_file"]).is_file())
        self.assertEqual(len(provider.calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
