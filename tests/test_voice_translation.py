# -*- coding: utf-8 -*-
"""Task #81: shared-runtime voice translation, with no model/GPU execution."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
sys.path.insert(0, str(CORE))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.dont_write_bytecode = True

from stalker_translate_core.domain import TranslationResult  # noqa: E402
from stalker_translate_core.runtime import (  # noqa: E402
    RUNTIME_PROTOCOL_VERSION, LlamaServerClient,
)
from stalker_voice_core import protocol, worker  # noqa: E402
from stalker_voice_core.pipeline import PipelineRunner  # noqa: E402
from stalker_voice_core.project import ProjectStore  # noqa: E402
from stalker_voice_core.setup import (  # noqa: E402
    download_translation_model, preflight_translation_model,
)
from stalker_voice_core.text import load_manifest  # noqa: E402
from stalker_voice_core.translate import (  # noqa: E402
    LlamaTranslationProvider, TranslationError,
    TranslationRuntimeConfig, UrllibHttpTransport, recommend_translation_plan,
    translate_manifest, translation_dedup_key, translation_quality_issues,
)
from stalker_voice_core.translation_models import (  # noqa: E402
    translation_download_sources, translation_model_profiles,
)
from stalker_voice_core.tts import synthesize_manifest  # noqa: E402


class FakeProvider:
    name = "fake-translator"
    parallel = 1
    retries = 0
    model_id = "fake-gguf"
    retry_delay = 0.0

    def __init__(self, answer=None, failures=None, delay=0.0, parallel=1, retries=0):
        self.answer = answer or (lambda text, source_lang: "你好，潜行者。")
        self.failures = {
            key: list(value) if isinstance(value, (list, tuple)) else [value]
            for key, value in (failures or {}).items()
        }
        self.delay = delay
        self.parallel = parallel
        self.retries = retries
        self.calls = []
        self.active = 0
        self.peak = 0
        self.lock = threading.Lock()
        self.closed = False

    def translate(self, request):
        with self.lock:
            self.calls.append(request)
            self.active += 1
            self.peak = max(self.peak, self.active)
            pending = self.failures.get(request.text) or []
            failure = pending.pop(0) if pending else None
        try:
            if self.delay:
                time.sleep(self.delay)
            if failure == "error":
                raise OSError("controlled transport failure")
            if failure == "same":
                return TranslationResult(text=request.text, provider=self.name,
                                         model=self.model_id,
                                         request_id=request.request_id)
            value = self.answer(request.text, request.source_lang)
            return TranslationResult(text=value, provider=self.name,
                                     model=self.model_id,
                                     request_id=request.request_id)
        finally:
            with self.lock:
                self.active -= 1

    def close(self):
        self.closed = True


class _Response:
    def __init__(self, status, payload):
        self.status = status
        self.body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self, size=-1):
        return self.body if size is None or int(size) <= 0 else self.body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        return False


class FakeTransport:
    def __init__(self, content="你好。"):
        self.content = content
        self.calls = []

    def get(self, url, headers=None, timeout=30.0):
        self.calls.append(("GET", url, headers, timeout))
        return _Response(200, {"status": "ok"})

    def post(self, url, data, headers=None, timeout=30.0):
        self.calls.append(("POST", url, headers, timeout))
        return _Response(200, {"choices": [{
            "message": {"content": self.content}, "finish_reason": "stop"}]})


class _HttpHandler(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *_args):
        pass

    def _send(self, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"status": "ok"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        type(self).calls.append((dict(self.headers), body))
        self._send({"choices": [{
            "message": {"content": "你好，潜行者。"}, "finish_reason": "stop"}]})


class FakeTTS:
    name = "fake-tts"

    def __init__(self):
        self.calls = []

    def synthesize(self, text, ref_audio, output_path, **kwargs):
        self.calls.append((text, ref_audio, output_path))
        with wave.open(str(output_path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(24000)
            handle.writeframes(b"\x00\x10" * 2400)
        return output_path


class VoiceTranslationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_translate_")
        self.root = Path(self.tmp.name)
        self.manifest = self.root / "text" / "dialogue_manifest.json"
        self.output = self.root / "text" / "translated_manifest.json"

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, rows):
        entries = []
        for index, row in enumerate(rows):
            entries.append({
                "sid": ("%016x" % (index + 1)), "audio": "dialog/wolf/%d.ogg" % index,
                "role": "wolf", "source_lang": row.get("source_lang", "ru"),
                "status": row.get("status", "transcribed"),
                "text": row.get("text", row.get("source", "")),
                "source_text": row.get("source", row.get("text", "")),
            })
        self.manifest.parent.mkdir(parents=True, exist_ok=True)
        self.manifest.write_text(json.dumps({
            "_format": "zh-voice-dialogue/1", "audio_root": str(self.root / "audio"),
            "entries": entries}, ensure_ascii=False), encoding="utf-8")

    def test_dedup_uses_language_and_normalized_source(self):
        self.write_manifest([
            {"source": "Привет,   сталкер.", "source_lang": "rus"},
            {"source": "Привет, сталкер.", "source_lang": "ru"},
            {"source": "Ｈｅｌｌｏ,  stalker.", "source_lang": "eng"},
            {"source": "Hello, stalker.", "source_lang": "en"},
            {"source": "Привет, сталкер.", "source_lang": "uk"},
        ])
        provider = FakeProvider()
        ids = iter(["request-ru", "request-en", "request-uk"])
        result = translate_manifest(
            str(self.manifest), str(self.output), provider,
            request_id_factory=lambda: next(ids))
        self.assertEqual(len(provider.calls), 3)
        self.assertEqual(result["translated"], 3)
        self.assertEqual(result["deduplicated_entries"], 2)
        data = load_manifest(str(self.output))
        self.assertEqual(data["entries"][0]["translation_request_id"], "request-ru")
        self.assertEqual(data["entries"][1]["translation_request_id"], "request-ru")
        self.assertTrue(data["entries"][1]["translation_reused"])
        self.assertNotEqual(data["entries"][0]["translation_request_id"],
                            data["entries"][4]["translation_request_id"])
        self.assertEqual(data["translation"]["runtime_protocol"], RUNTIME_PROTOCOL_VERSION)
        self.assertEqual(translation_dedup_key("Hello,  stalker", "eng"),
                         translation_dedup_key("Hello, stalker", "en"))
        self.assertNotEqual(translation_dedup_key("Hello", "en"),
                            translation_dedup_key("Hello", "ru"))

    def test_concurrency_limit_and_user_override(self):
        words = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot"]
        self.write_manifest([{"source": word, "source_lang": "en"} for word in words])
        provider = FakeProvider(delay=0.04, parallel=3)
        result = translate_manifest(str(self.manifest), str(self.output), provider)
        self.assertEqual(result["parallel"], 3)
        self.assertEqual(provider.peak, 3)
        self.assertLessEqual(provider.peak, 3)
        self.output.unlink()
        provider = FakeProvider(delay=0.03, parallel=3)
        result = translate_manifest(str(self.manifest), str(self.output), provider,
                                    parallel=1)
        self.assertEqual(result["parallel"], 1)
        self.assertEqual(provider.peak, 1)
        with self.assertRaises(ValueError):
            translate_manifest(str(self.manifest), str(self.output), FakeProvider(),
                               parallel=17)

    def test_vram_budget_recommends_parallel_and_user_can_override(self):
        model = self.root / "fake.gguf"
        model.write_bytes(b"GGUF" + b"\x00" * 60)
        estimate = {"weights": 100, "kv": 50, "compute": 68,
                    "total": 218, "approx": False, "ok": True}
        hardware = {"variant": "cuda", "vram": 1000, "gpu_name": "fake-gpu"}
        with patch("stalker_voice_core.translate.estimate_vram_mib",
                   return_value=estimate):
            auto = recommend_translation_plan(
                str(model), "mt3_q4", 8192, "cuda", None, hardware=hardware)
            overridden = recommend_translation_plan(
                str(model), "mt3_q4", 8192, "cuda", 5, hardware=hardware)
        self.assertEqual(auto["budget_parallel"], 14)
        # 现行口径（PARALLEL_CAP 动态路数）：预算可容纳的路数即推荐值，
        # 不再写死 3 路；用户覆盖仍生效。
        self.assertEqual(auto["recommended_parallel"], 14)
        self.assertEqual(auto["parallel"], 14)
        self.assertEqual(overridden["parallel"], 5)
        self.assertTrue(overridden["parallel_overridden"])

    def test_quality_gates_han_cyrillic_number_model_placeholder_and_same(self):
        source = "Привет, AK-74M. %s $name <b>123</b>"
        valid = "你好，AK-74M。%s $name <b>123</b>"
        self.assertEqual(translation_quality_issues(source, valid, "ru"), [])
        cases = {
            "target_missing": "Hello, AK-74M. %s $name <b>123</b>",
            "residual_cyrillic": "你好，Привет AK-74M。%s $name <b>123</b>",
            "number_fidelity": "你好，AK-74M。%s $name <b>124</b>",
            "model_fidelity": "你好，AK-75M。%s $name <b>123</b>",
            "runtime_token_damage": "你好，AK-74M。%d $name <b>123</b>",
            "untranslated": source,
        }
        for code, candidate in cases.items():
            with self.subTest(code=code):
                issues = translation_quality_issues(source, candidate, "ru")
                self.assertIn(code, {issue["code"] for issue in issues})

    def test_quality_failure_retries_then_commits(self):
        self.write_manifest([{"source": "Open the door.", "source_lang": "en"}])
        provider = FakeProvider(
            answer=lambda _text, _lang: "开门。",
            failures={"Open the door.": "same"}, retries=1)
        result = translate_manifest(str(self.manifest), str(self.output), provider,
                                    retries=1, retry_delay=0)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(result["translated"], 1)
        self.assertEqual(load_manifest(str(self.output))["entries"][0]["text"], "开门。")

    def test_transport_failure_retry_and_exhaustion_are_atomic(self):
        self.write_manifest([{"source": "Open the door.", "source_lang": "en"}])
        provider = FakeProvider(failures={"Open the door.": "error"}, retries=1)
        result = translate_manifest(str(self.manifest), str(self.output), provider,
                                    retries=1, retry_delay=0)
        self.assertEqual(len(provider.calls), 2)
        self.assertTrue(self.output.is_file())
        self.output.write_text("previous-good-output", encoding="utf-8")
        provider = FakeProvider(failures={"Open the door.": ["error", "error"]}, retries=1)
        with self.assertRaises(TranslationError) as caught:
            translate_manifest(str(self.manifest), str(self.output), provider,
                               retries=1, retry_delay=0)
        self.assertEqual(caught.exception.code, "TRANSLATION_PROVIDER_FAILED")
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous-good-output")

    def test_checkpoint_resumes_completed_dedup_groups(self):
        self.write_manifest([
            {"source": "first", "source_lang": "en"},
            {"source": "second", "source_lang": "en"},
        ])
        provider = FakeProvider(failures={"second": "error"}, delay=0.02)
        with self.assertRaises(TranslationError):
            translate_manifest(str(self.manifest), str(self.output), provider,
                               retries=0, retry_delay=0)
        checkpoint = Path(str(self.output) + ".progress.json")
        self.assertTrue(checkpoint.is_file())
        resumed_provider = FakeProvider()
        result = translate_manifest(
            str(self.manifest), str(self.output), resumed_provider,
            retries=0, retry_delay=0)
        self.assertEqual(result["resumed"], 1)
        self.assertEqual([call.text for call in resumed_provider.calls], ["second"])
        self.assertFalse(checkpoint.exists())
        self.assertEqual(len(load_manifest(str(self.output))["entries"]), 2)

    def test_exhausted_quality_gate_marks_failed_and_keeps_original(self):
        # 现行产品决策（0.3.2+）：质量失败不中止整体——失败行标记 failed，
        # 输出照常落盘，TTS 跳过失败行保留游戏原声。
        self.write_manifest([{"source": "Привет, сталкер, как дела?",
                              "source_lang": "ru"}])
        result = translate_manifest(
            str(self.manifest), str(self.output),
            FakeProvider(answer=lambda text, _lang: text))
        # 质量闸门对"译文仍是源语言"判失败；现行策略标记 failed 并保留输出，
        # 不再抛异常中止整体（TTS 会跳过失败行、游戏保留原声）。
        self.assertTrue(self.output.exists())
        entries = load_manifest(str(self.output))["entries"]
        self.assertTrue(entries)
        self.assertEqual(entries[0]["source_text"], "Привет, сталкер, как дела?")
        # 质量失败请求不得计入 translated；必须单列，避免报告虚报已翻译。
        self.assertEqual(result["translated"], 0)
        self.assertEqual(result["quality_failed_requests"], 1)
        self.assertEqual(result["failed"], 1)

    def test_already_chinese_and_empty_manifest_need_no_provider(self):
        self.write_manifest([{"source": "你好，潜行者。", "source_lang": "zh"}])
        with patch("stalker_voice_core.translate.build_provider") as build:
            result = translate_manifest(str(self.manifest), str(self.output))
        build.assert_not_called()
        self.assertEqual(result["already_target"], 1)
        self.write_manifest([])
        with patch("stalker_voice_core.translate.build_provider") as build:
            result = translate_manifest(str(self.manifest), str(self.output))
        build.assert_not_called()
        self.assertEqual(result["total"], 0)

    def test_llama_provider_uses_shared_client_and_injected_transport(self):
        transport = FakeTransport()
        config = TranslationRuntimeConfig(model="fake.gguf", model_id="hy-mt3",
                                          prompt_mode="hymt3", variant="cpu")
        client = LlamaServerClient("http://127.0.0.1:1234", "hy-mt3", transport)
        provider = LlamaTranslationProvider(config, client=client)
        result = provider.translate(type("Request", (), {
            "text": "Hello.", "source_lang": "en", "target_lang": "chs",
            "request_id": "request-1"})())
        self.assertEqual(result.text, "你好。")
        self.assertEqual(result.request_id, "request-1")
        method, _url, headers, _timeout = transport.calls[-1]
        self.assertEqual(method, "POST")
        self.assertEqual(headers["X-STALKER-Runtime-Protocol"], "1")

    def test_default_urllib_transport_posts_runtime_protocol(self):
        _HttpHandler.calls = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), _HttpHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = "http://127.0.0.1:%d" % server.server_address[1]
            transport = UrllibHttpTransport()
            self.assertEqual(transport.get(base + "/health", timeout=2).status, 200)
            config = TranslationRuntimeConfig(model="fake.gguf", base_url=base,
                                              model_id="hy-mt2", variant="cpu")
            client = LlamaServerClient(base, "hy-mt2", transport)
            result = LlamaTranslationProvider(config, client=client).translate(
                type("Request", (), {"text": "Hello.", "source_lang": "en",
                                     "target_lang": "chs", "request_id": "r-urllib"})())
            self.assertEqual(result.text, "你好，潜行者。")
            headers, body = _HttpHandler.calls[-1]
            self.assertEqual(
                {key.lower(): value for key, value in headers.items()}
                ["x-stalker-runtime-protocol"], "1")
            self.assertEqual(body["model"], "hy-mt2")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_custom_gguf_catalog_preflight_and_sources(self):
        model = self.root / "Hy-MT3-1.8B-Q4_K_M.gguf"
        model.write_bytes(b"GGUF" + b"\x00" * 60)
        settings = {
            "tier": "custom", "custom_model": str(model), "variant": "cpu",
            "ctx_size": 4096, "parallel": 1, "base_url": "http://127.0.0.1:1",
        }
        report = preflight_translation_model(
            settings, hardware={"variant": "cpu", "vram": 0, "gpu_name": ""})
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["quantization"], "Q4_K_M")
        self.assertEqual(report["size_bytes"], model.stat().st_size)
        self.assertEqual(report["ctx_size"], 4096)
        rows = translation_model_profiles(self.root, str(model))
        custom = next(row for row in rows if row["tier"] == "custom")
        self.assertTrue(custom["ready"])
        self.assertEqual(custom["quantization"], "Q4_K_M")
        for source in ("official", "hf_mirror", "modelscope"):
            urls = translation_download_sources("mt3_q4", source)
            self.assertEqual(len(urls), 1)
            self.assertTrue(urls[0][1].startswith("https://"))
        custom_url = "https://example.invalid/{repo}/{file}"
        self.assertEqual(translation_download_sources("mt2", "custom", custom_url)[0][1],
                         "https://example.invalid/tencent/Hy-MT2-1.8B-GGUF/"
                         "Hy-MT2-1.8B-Q8_0.gguf")
        self.assertEqual(translation_download_sources("mt2", "local"), [])
        with self.assertRaises(ValueError):
            translation_download_sources("mt2", "custom", "file:///etc/passwd")

    def test_custom_gguf_download_uses_selected_url_and_sidecar(self):
        target = self.root / "Hy-MT2-1.8B-Q8_0.gguf"
        calls = []

        def fake_download(path, sources, **kwargs):
            calls.append((path, sources, kwargs))
            Path(path).write_bytes(b"GGUF" + b"\x00" * 60)
            return {"source": sources[0][0], "size": 64, "sha256": "abc"}

        with patch("stalker_voice_core.setup.download_file", side_effect=fake_download):
            result = download_translation_model({
                "tier": "mt2", "source": "custom",
                "custom_url": "https://example.invalid/model.gguf",
                "model_root": str(self.root),
            })
        self.assertEqual(result["model"], str(target.resolve()))
        self.assertEqual(calls[0][1][0][1], "https://example.invalid/model.gguf")
        self.assertTrue(Path(str(target) + ".translation.json").is_file())


class VoiceTranslationPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_tr_pipeline_")
        self.root = Path(self.tmp.name)
        self.game = self.root / "game"
        self.game.mkdir()
        self.refs = self.root / "refs"
        self.refs.mkdir()
        (self.refs / "wolf.wav").write_bytes(b"RIFF-ref")
        self.store = ProjectStore(self.root / "state" / "projects.sqlite3")
        self.manifest = self.root / "ZH_VOICE_TEXT" / "dialogue_manifest.json"

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def project_with_text(self, source="Привет, сталкер.", source_lang="ru"):
        project = self.store.create_project("translation", config={
            "game_root": str(self.game), "work_root": str(self.root),
            "refs_dir": str(self.refs), "translate_retries": 0,
        })
        self.manifest.parent.mkdir(parents=True, exist_ok=True)
        self.manifest.write_text(json.dumps({
            "_format": "zh-voice-dialogue/1", "entries": [{
                "sid": "a" * 16, "audio": "dialog/wolf/line.ogg", "role": "wolf",
                "source_lang": source_lang, "status": "transcribed",
                "text": source, "source_text": source,
            }]}, ensure_ascii=False), encoding="utf-8")
        self.store.init_stages(project["id"], ["text", "translate", "tts"])
        claim = self.store.claim_stage(project["id"], "text")
        self.store.complete_stage(project["id"], "text", claim["run_id"], outputs={
            "manifest_file": str(self.manifest), "item_count": 1,
            "transcribed": 1, "failed": 0, "pending": 0})
        return project

    def test_pipeline_translate_commits_gated_manifest_consumable_by_tts(self):
        project = self.project_with_text()
        provider = FakeProvider(answer=lambda _text, _lang: "你好，潜行者。")
        with patch("stalker_voice_core.translate.build_provider", return_value=provider):
            result = PipelineRunner(self.store).run(project["id"], ["translate"])
        self.assertEqual(result["status"], "completed", result)
        stage = self.store.get_stage(project["id"], "translate")
        output = Path(stage["output"]["translated_manifest_file"])
        data = load_manifest(str(output))
        self.assertEqual(data["_format"], "zh-voice-dialogue/1")
        self.assertEqual(data["entries"][0]["text"], "你好，潜行者。")
        self.assertEqual(data["entries"][0]["source_text"], "Привет, сталкер.")
        self.assertTrue(data["entries"][0]["translation_request_id"])
        self.assertEqual(data["entries"][0]["translation_provenance"]["quality_gate"], 1)
        tts = FakeTTS()
        synthesized = synthesize_manifest(
            str(output), str(self.root / "wav"), str(self.refs), tts)
        self.assertEqual(synthesized["generated"], 1)
        self.assertEqual(tts.calls[0][0], "你好，潜行者。")
        self.assertEqual(tts.calls[0][2],
                         str((self.root / "wav" / ("a" * 16 + ".wav")).resolve()))

    def test_pipeline_quality_failure_marks_entry_failed_and_keeps_output(self):
        # 现行产品决策（0.3.2+）：质量失败标记条目 failed 并继续，
        # 阶段照常完成、输出照常落盘；TTS 跳过失败行保留游戏原声。
        project = self.project_with_text()
        provider = FakeProvider(answer=lambda text, _lang: text)
        with patch("stalker_voice_core.translate.build_provider", return_value=provider):
            result = PipelineRunner(self.store).run(project["id"], ["translate"])
        self.assertEqual(result["status"], "completed", result)
        stage = self.store.get_stage(project["id"], "translate")
        self.assertIsNotNone(stage["output"])
        output = Path(stage["output"]["translated_manifest_file"])
        self.assertTrue(output.is_file())
        entries = load_manifest(str(output))["entries"]
        self.assertTrue(any(entry.get("status") == "failed" for entry in entries))

    def test_worker_translate_job_is_registered_and_dispatches(self):
        for kind in ("translate", "setup_translate_preflight", "setup_translate_model"):
            self.assertTrue(protocol.job_supported(kind))
        self.project_with_text()
        state = worker._State()
        job_id = state.new_job("translate", {})
        payload = {
            "work_root": str(self.root), "manifest_file": str(self.manifest),
            "translated_manifest_file": str(self.root / "ZH_VOICE_TEXT" / "out.json"),
            "translate": {"tier": "custom", "parallel": 2},
        }
        with patch.object(worker, "STATE", state), \
                patch("stalker_voice_core.translate.translate_manifest",
                      return_value={"cancelled": False, "translated": 1}) as translate:
            worker._run_translate(job_id, payload)
        self.assertEqual(state.get_job(job_id)["status"], "done")
        self.assertEqual(translate.call_args.kwargs["settings"], payload["translate"])

    def test_pipeline_empty_translation_does_not_load_runtime(self):
        project = self.project_with_text()
        self.manifest.write_text(json.dumps({
            "_format": "zh-voice-dialogue/1", "entries": []}), encoding="utf-8")
        with patch("stalker_voice_core.translate.build_provider") as build:
            result = PipelineRunner(self.store).run(project["id"], ["translate"])
        self.assertEqual(result["status"], "completed", result)
        build.assert_not_called()


class VoiceTranslationUiTests(unittest.TestCase):
    def test_webui_keeps_six_pages_and_exposes_translation_controls(self):
        from stalker_voice_core.webui import _HTML
        for label in ("① 环境", "② 依赖", "③ 模型", "④ 解包/台词", "⑤ 合成", "⑥ 组包"):
            self.assertIn(label, _HTML)
        for marker in ("tr_tier", "tr_source", "tr_local", "tr_preflight",
                       "preflightTranslate", "translateText", "translated_manifest.json"):
            self.assertIn(marker, _HTML)

    def test_plugin_model_page_keeps_six_tabs_and_adds_translation_fields(self):
        from fake_host import FakeApi
        from plugins.zh_voice import plugin
        old_core = os.environ.get("STALKER_VOICE_CORE_DIR")
        os.environ["STALKER_VOICE_CORE_DIR"] = str(CORE)
        try:
            api = FakeApi()
            self.assertTrue(api.install(plugin))
            tab = api.build()
            self.assertEqual(len(api.ui.tab_titles), 6)
            self.assertIsNotNone(tab.translate_tier_combo)
            self.assertIsNotNone(tab.translate_source_combo)
            self.assertIsNotNone(tab.translate_local_entry)
            self.assertIsNotNone(tab.btn_translate_preflight)
            self.assertIsNotNone(tab.btn_translate)
            api.ui.assert_no_warns()
        finally:
            if old_core is None:
                os.environ.pop("STALKER_VOICE_CORE_DIR", None)
            else:
                os.environ["STALKER_VOICE_CORE_DIR"] = old_core


if __name__ == "__main__":
    unittest.main(verbosity=2)
