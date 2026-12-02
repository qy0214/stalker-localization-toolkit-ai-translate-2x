# -*- coding: utf-8 -*-
"""独立语音 Web UI：本地 HTTP、worker 代理与六页向导。"""
from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.dont_write_bytecode = True

from stalker_voice_core.webui import create_server  # noqa: E402


class _WorkerHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _send(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"ok": True, "service": "fake-worker"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        self._send({"ok": True, "job_id": "000001", "echo": body})


class VoiceWebUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worker = ThreadingHTTPServer(("127.0.0.1", 0), _WorkerHandler)
        cls.worker_thread = threading.Thread(target=cls.worker.serve_forever, daemon=True)
        cls.worker_thread.start()
        cls.ui = create_server(
            "127.0.0.1", 0,
            worker_url="http://127.0.0.1:%d" % cls.worker.server_address[1])
        cls.ui_thread = threading.Thread(target=cls.ui.serve_forever, daemon=True)
        cls.ui_thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.ui.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.ui.shutdown()
        cls.ui.server_close()
        cls.ui_thread.join(timeout=5)
        cls.worker.shutdown()
        cls.worker.server_close()
        cls.worker_thread.join(timeout=5)

    def test_index_has_six_step_wizard(self):
        with urllib.request.urlopen(self.base + "/", timeout=5) as response:
            html = response.read().decode("utf-8")
        for label in ("① 环境", "② 依赖", "③ 模型", "④ 解包/台词", "⑤ 合成", "⑥ 组包"):
            self.assertIn(label, html)
        # 现行文案：模型下载入口写的是「语音模型 7 源测速」（旧文案「多源」已废弃）
        self.assertIn("7 源", html)

    def test_health_and_job_proxy(self):
        with urllib.request.urlopen(self.base + "/api/health", timeout=5) as response:
            data = json.loads(response.read())
        self.assertTrue(data["ok"])
        request = urllib.request.Request(
            self.base + "/api/jobs",
            data=json.dumps({"kind": "echo", "payload": {"hi": 1}}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=5) as response:
            data = json.loads(response.read())
        self.assertEqual(data["job_id"], "000001")
        self.assertEqual(data["echo"]["kind"], "echo")


if __name__ == "__main__":
    unittest.main(verbosity=2)
