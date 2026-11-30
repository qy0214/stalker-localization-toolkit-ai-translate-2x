# -*- coding: utf-8 -*-
"""Shared translation runtime contracts, without real model inference."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.dont_write_bytecode = True

from stalker_translate_core.runtime import (  # noqa: E402
    RUNTIME_PROTOCOL_VERSION,
    LlamaServerClient,
    ServerConfig,
    build_server_argv,
    parallel_max_routes,
    recommend_hardware,
)


class _Response:
    def __init__(self, status, payload):
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self, size=-1):
        return self._body if size is None or int(size) <= 0 else self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        return False


class _Transport:
    def __init__(self):
        self.get_calls = []
        self.post_calls = []

    def get(self, url, headers=None, timeout=30.0):
        self.get_calls.append((url, headers, timeout))
        return _Response(200, {"status": "ok"})

    def post(self, url, data, headers=None, timeout=30.0):
        self.post_calls.append((url, data, headers, timeout))
        payload = json.loads(data.decode("utf-8"))
        return _Response(200, {
            "choices": [{
                "message": {"content": "你好。"},
                "finish_reason": "stop",
            }],
            "echo_model": payload["model"],
        })


class TranslateRuntimeTests(unittest.TestCase):
    def test_protocol_is_stable_and_not_plugin_version(self):
        self.assertEqual(RUNTIME_PROTOCOL_VERSION, 1)
        self.assertNotIsInstance(RUNTIME_PROTOCOL_VERSION, str)

    def test_hardware_recommendation_cpu_and_cuda(self):
        cpu = recommend_hardware(None, [])
        self.assertEqual(cpu["variant"], "cpu")
        self.assertEqual(cpu["tier"], "mt2")
        cuda = recommend_hardware(
            ("NVIDIA GeForce RTX 3060", 6144, "580.0", 8.6),
            [("NVIDIA GeForce RTX 3060", 6144)],
        )
        self.assertEqual(cuda["variant"], "cuda")
        self.assertTrue(cuda["cuda13_ok"])

    def test_parallel_budget_boundaries(self):
        self.assertEqual(parallel_max_routes(0, 100, 50), 0)
        self.assertEqual(parallel_max_routes(1000, 2000, 50), 1)
        self.assertEqual(parallel_max_routes(1000, 100, 100), 8)
        self.assertEqual(parallel_max_routes(100000, 100, 1), 16)

    def test_server_argv_cpu_and_multi_gpu(self):
        cpu = build_server_argv(ServerConfig(
            exe="llama-server.exe", model="model.gguf", variant="cpu",
            ctx_size=8192, parallel=3,
        ), 12345)
        self.assertIn("--n-gpu-layers", cpu)
        self.assertEqual(cpu[cpu.index("--n-gpu-layers") + 1], "0")
        self.assertEqual(cpu[cpu.index("--ctx-size") + 1], "24576")
        self.assertEqual(cpu[cpu.index("--parallel") + 1], "3")
        self.assertIn("--slot-prompt-similarity", cpu)
        self.assertNotIn("-lv", cpu)

        gpu = build_server_argv(ServerConfig(
            exe="llama-server.exe", model="model.gguf", variant="cuda",
            ctx_size=4096, parallel=2, gpu_layers=33,
            temperature=0.7, top_p=0.6, top_k=20,
            repetition_penalty=1.05,
        ), 23456)
        self.assertEqual(gpu[gpu.index("--n-gpu-layers") + 1], "33")
        self.assertEqual(gpu[gpu.index("--temp") + 1], "0.7")
        self.assertEqual(gpu[gpu.index("--top-p") + 1], "0.6")
        self.assertEqual(gpu[gpu.index("--top-k") + 1], "20")
        self.assertIn("-lv", gpu)

    def test_server_config_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            ServerConfig(exe="x", model="m", variant="unknown")
        with self.assertRaises(ValueError):
            ServerConfig(exe="x", model="m", ctx_size=0)
        with self.assertRaises(ValueError):
            ServerConfig(exe="x", model="m", parallel=0)

    def test_client_health_and_chat_with_injected_transport(self):
        transport = _Transport()
        client = LlamaServerClient(
            "http://127.0.0.1:1234", "hy-mt3", transport,
        )
        self.assertEqual(client.health()["status"], "ok")
        output = client.chat_completion(
            [{"role": "user", "content": "Hello."}],
            temperature=0.7, max_tokens=64, timeout=10,
        )
        self.assertEqual(output, "你好。")
        _url, body, headers, timeout = transport.post_calls[0]
        self.assertEqual(headers["X-STALKER-Runtime-Protocol"], "1")
        self.assertEqual(timeout, 10)
        self.assertEqual(json.loads(body.decode("utf-8"))["model"], "hy-mt3")

    def test_client_rejects_protocol_mismatch(self):
        with self.assertRaises(ValueError):
            LlamaServerClient(
                "http://127.0.0.1:1234", "hy-mt3", _Transport(),
                protocol_version=RUNTIME_PROTOCOL_VERSION + 1,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
