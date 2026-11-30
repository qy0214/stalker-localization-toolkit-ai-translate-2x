# -*- coding: utf-8 -*-
"""在线 MCP P0 协议回归：协商、幂等、取消与 stdio 进度。"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
PRODUCT = ROOT / "products/mcp_online"
sys.path.insert(0, str(PRODUCT))
sys.path.insert(0, str(CORE))
sys.path.insert(0, str(ROOT / "tests"))

from mock_openai import MockOpenAI  # noqa: E402
from stalker_translate_core.mcp import (  # noqa: E402
    TOOL_DEFINITIONS,
    negotiate_protocol_version,
    normalize_progress,
    supports_structured_content,
    tool_result,
)
from stalker_translate_online import resources  # noqa: E402
from stalker_translate_online.server import (  # noqa: E402
    RequestJobRegistry,
    Server,
    ToolCallCache,
)


class StdioClient:
    def __init__(self, cfg: Path, cwd: Path):
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join((str(CORE), str(PRODUCT)))
        env["STALKER_TRANSLATE_CONFIG"] = str(cfg)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "stalker_translate_online.server"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(cwd), env=env)
        self.q: queue.Queue = queue.Queue()
        self.notifications: list[dict] = []
        self.notification_lock = threading.Lock()
        self.next_id = 1
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            message = json.loads(line)
            if "id" in message or "error" in message:
                self.q.put(message)
            else:
                with self.notification_lock:
                    self.notifications.append(message)

    def send(self, message: dict) -> None:
        self.proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode())
        self.proc.stdin.flush()

    def request(self, method: str, params=None, request_id=None, timeout=30):
        if request_id is None:
            request_id = self.next_id
            self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": request_id,
                   "method": method, "params": params or {}})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = self.q.get(timeout=max(0.01, deadline - time.monotonic()))
            if response.get("id") == request_id:
                return response
        raise TimeoutError(method)

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def progress(self) -> list[dict]:
        with self.notification_lock:
            return [item["params"] for item in self.notifications
                    if item.get("method") == "notifications/progress"]

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        for stream in (self.proc.stdout, self.proc.stderr):
            stream.close()


def payload(response: dict):
    if "error" in response:
        raise AssertionError(response["error"])
    result = response["result"]
    if result.get("isError"):
        raise AssertionError(result["content"][0]["text"])
    return json.loads(result["content"][0]["text"])


def config(base: Path, mock: MockOpenAI) -> Path:
    path = base / "config.json"
    path.write_text(json.dumps({
        "base_url": mock.base_url, "model": "mock-model",
        "allowed_roots": [str(base)], "rpm": 0, "tpm": 0,
        "cache_dir": str(base / "cache"), "audit_dir": str(base / "audit"),
        "open_progress_page": False,
    }), encoding="utf-8")
    return path


class ServerUnitTests(unittest.TestCase):
    def test_canonical_contract_annotations_and_structured_result(self):
        self.assertEqual(negotiate_protocol_version("2099-01-01"), "2024-11-05")
        self.assertEqual(negotiate_protocol_version("2025-06-18"), "2025-06-18")
        self.assertTrue(supports_structured_content("2025-06-18"))
        self.assertFalse(supports_structured_content("2025-03-26"))
        for definition in TOOL_DEFINITIONS:
            self.assertIn("annotations", definition)
            self.assertEqual(definition["outputSchema"]["type"], "object")
        legacy = tool_result({"ok": True})
        modern = tool_result({"ok": True}, structured_content=True)
        self.assertNotIn("structuredContent", legacy)
        self.assertEqual(modern["structuredContent"], {"ok": True})
        self.assertEqual(modern["content"], legacy["content"])

    def test_request_registry_preserves_zero_and_id_types(self):
        registry = RequestJobRegistry()
        registry.bind(0, "numeric-job")
        registry.bind("0", "string-job")
        self.assertEqual(registry.resolve(0), "numeric-job")
        self.assertEqual(registry.resolve("0"), "string-job")
        self.assertIsNone(registry.resolve(1))

    def test_concurrent_retry_starts_one_job(self):
        class FakeJobs:
            def __init__(self):
                self.calls = 0
                self.started = threading.Event()
                self.release = threading.Event()

            def start(self, *args):
                self.calls += 1
                self.started.set()
                if not self.release.wait(5):
                    raise TimeoutError("test release")
                return "job-1"

        server = Server()
        jobs = FakeJobs()
        server.app = (None, None, None, jobs)
        responses = []

        def capture(msg_id, result):
            self.assertEqual(server.request_jobs.resolve(msg_id), "job-1")
            responses.append((msg_id, result))

        server.result = capture
        request = {"jsonrpc": "2.0", "id": 0, "method": "tools/call", "params": {
            "name": "translate_project", "arguments": {"input_dir": "mod"}}}
        first = threading.Thread(target=server.handle, args=(request,))
        second = threading.Thread(target=server.handle, args=(request,))
        first.start()
        self.assertTrue(jobs.started.wait(5))
        second.start()
        jobs.release.set()
        first.join(5)
        second.join(5)
        self.assertEqual(jobs.calls, 1)
        self.assertEqual(len(responses), 2)
        self.assertEqual(responses[0][1], responses[1][1])
        self.assertEqual(server.request_jobs.resolve(0), "job-1")

    def test_cache_is_bounded_and_argument_order_independent(self):
        cache = ToolCallCache(max_size=2)
        calls = []

        def factory():
            calls.append(1)
            return len(calls)

        first = cache.key(7, "scan_project", {"input_dir": "mod", "concurrency": 2})
        reordered = cache.key(7, "scan_project", {"concurrency": 2, "input_dir": "mod"})
        self.assertEqual(first, reordered)
        self.assertEqual(cache.run(first, factory), 1)
        self.assertEqual(cache.run(reordered, factory), 1)
        cache.run(cache.key(8, "scan_project", {}), factory)
        cache.run(cache.key(9, "scan_project", {}), factory)
        self.assertEqual(cache.run(first, factory), 4)
        self.assertEqual(len(calls), 4)

    def test_progress_normalization_removes_internal_fields(self):
        normalized = normalize_progress({
            "phase": "translate", "job_id": "secret", "file_idx": 0,
            "files": 3, "file": "text.xml", "reqs": 2})
        self.assertEqual(normalized, {
            "progress": 0, "total": 3, "message": "正在翻译 text.xml（请求 2）"})
        self.assertEqual(normalize_progress({"file_idx": True})["progress"], 0)
        self.assertEqual(normalize_progress({"phase": "done"})["progress"], 1)

    def test_asset_resolver_prefers_wheel_resources(self):
        with tempfile.TemporaryDirectory(prefix="ait_mcp_assets_") as tmp:
            root = Path(tmp)
            for name in ("stalker_termbase.json", "glossary_builtin.json", "xray_pkg.zip"):
                (root / name).write_bytes(b"asset")
            packaged = root / "assets"
            packaged.mkdir()
            for path in root.iterdir():
                if path.is_file():
                    path.replace(packaged / path.name)

            with patch.object(resources, "files", return_value=root):
                self.assertEqual(resources.asset_root(), packaged)

    def test_distribution_metadata_is_present(self):
        data = tomllib.loads((PRODUCT / "pyproject.toml").read_text(encoding="utf-8"))
        packages = data["tool"]["setuptools"]["packages"]
        self.assertIn("stalker_translate_core", packages)
        self.assertIn("stalker_translate_core.assets", packages)
        self.assertIn("stalker_translate_online", packages)
        server = json.loads((PRODUCT / "server.json").read_text(encoding="utf-8"))
        package = server["packages"][0]
        self.assertEqual(package["registryType"], "pypi")
        self.assertEqual(package["identifier"], "stalker-translate-online")
        self.assertEqual(package["version"], data["project"]["version"])
        self.assertEqual(package["transport"]["type"], "stdio")
        self.assertTrue((PRODUCT / "MANIFEST.in").is_file())


class StdioProtocolTests(unittest.TestCase):
    def test_negotiation_annotations_and_structured_content(self):
        with tempfile.TemporaryDirectory(prefix="ait_mcp_protocol_") as tmp:
            base = Path(tmp)
            mock = MockOpenAI("mock-model").start()
            client = StdioClient(config(base, mock), base)
            try:
                fallback = client.request("initialize", {"protocolVersion": "2099-01-01"})
                self.assertEqual(fallback["result"]["protocolVersion"], "2024-11-05")
                legacy_tools = client.request("tools/list")["result"]["tools"]
                self.assertTrue(all("outputSchema" not in tool for tool in legacy_tools))
                legacy = client.request("tools/call", {
                    "name": "glossary_lookup", "arguments": {"query": "Pripyat"}})
                self.assertNotIn("structuredContent", legacy["result"])
                self.assertEqual(payload(legacy)["exact"], "普里皮亚季")

                modern = client.request("initialize", {"protocolVersion": "2025-06-18"})
                self.assertEqual(modern["result"]["protocolVersion"], "2025-06-18")
                tools = client.request("tools/list")["result"]["tools"]
                self.assertEqual(len(tools), 11)
                for tool in tools:
                    self.assertEqual(tool["annotations"]["idempotentHint"], True)
                    self.assertEqual(tool["outputSchema"]["type"], "object")
                call = client.request("tools/call", {
                    "name": "glossary_lookup", "arguments": {"query": "Pripyat"}})
                self.assertEqual(call["result"]["structuredContent"]["exact"], "普里皮亚季")
                self.assertEqual(json.loads(call["result"]["content"][0]["text"]),
                                 call["result"]["structuredContent"])

                client.request("initialize", {"protocolVersion": "2025-03-26"})
                middle_tools = client.request("tools/list")["result"]["tools"]
                self.assertTrue(all("outputSchema" not in tool for tool in middle_tools))
                downgraded = client.request("tools/call", {
                    "name": "glossary_lookup", "arguments": {"query": "Pripyat"}})
                self.assertNotIn("structuredContent", downgraded["result"])
                self.assertIn("content", downgraded["result"])
            finally:
                client.close()
                mock.stop()

    def test_stdio_zero_id_cancel_retry_and_progress(self):
        with tempfile.TemporaryDirectory(prefix="ait_mcp_cancel_") as tmp:
            base = Path(tmp)
            mod = base / "mod"
            (mod / "text").mkdir(parents=True)
            (mod / "text/st_hello.xml").write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n<string_table>\n'
                '<string id="a"><rus>Привет, сталкер.</rus></string>\n'
                '<string id="b"><rus>Еще одна фраза.</rus></string>\n'
                '<string id="c"><rus>Третья фраза.</rus></string>\n'
                '</string_table>\n', encoding="utf-8")
            mock = MockOpenAI("mock-model", delay=0.4).start()
            client = StdioClient(config(base, mock), base)
            try:
                client.request("initialize", {"protocolVersion": "2025-06-18"})
                arguments = {"input_dir": str(mod), "concurrency": 1}
                params = {"name": "translate_project", "arguments": arguments,
                          "_meta": {"progressToken": 0}}
                started = payload(client.request("tools/call", params, request_id=0))
                retried = payload(client.request("tools/call", params, request_id=0))
                self.assertEqual(retried["job_id"], started["job_id"])
                client.notify("notifications/cancelled", {"requestId": 0})
                status = None
                for _ in range(100):
                    status = payload(client.request("tools/call", {
                        "name": "job_status",
                        "arguments": {"job_id": started["job_id"]}}))
                    if status["state"] == "cancelled":
                        break
                    time.sleep(0.02)
                self.assertEqual(status["state"], "cancelled", status)
                progress = client.progress()
                self.assertTrue(progress)
                for item in progress:
                    self.assertEqual(item["progressToken"], 0)
                    self.assertIsInstance(item["progress"], (int, float))
                    self.assertNotIsInstance(item["progress"], bool)
                    self.assertLessEqual(set(item), {
                        "progressToken", "progress", "total", "message"})
                    if "total" in item:
                        self.assertIsInstance(item["total"], (int, float))
                    if "message" in item:
                        self.assertIsInstance(item["message"], str)
            finally:
                client.close()
                mock.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
