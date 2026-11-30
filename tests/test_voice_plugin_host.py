# -*- coding: utf-8 -*-
"""语音插件与 B250 宿主 HTTP 门面的契约回归。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from plugins.zh_voice import plugin  # noqa: E402


class VoicePluginHostTests(unittest.TestCase):
    def test_small_requests_prefer_host_facade(self):
        calls = []

        def http_post(url, body, content_type, timeout, max_bytes):
            calls.append((url, json.loads(body), content_type, timeout, max_bytes))
            return {"ok": True, "status": 202,
                    "body": json.dumps({"ok": True, "job_id": "000001"})}

        old_host = plugin._HOST
        plugin._HOST = SimpleNamespace(http_post=http_post)
        try:
            with patch("plugins.zh_voice.plugin.socket.create_connection") as connect:
                status, data = plugin.local_http(
                    "POST", "127.0.0.1", 12345, "/job",
                    payload={"kind": "echo", "payload": {}}, timeout=2.0)
        finally:
            plugin._HOST = old_host
        self.assertEqual(status, 202)
        self.assertEqual(data["job_id"], "000001")
        connect.assert_not_called()
        self.assertEqual(calls[0][0], "http://127.0.0.1:12345/job")
        self.assertEqual(calls[0][2], "application/json; charset=utf-8")
        self.assertEqual(calls[0][3], 2)
        self.assertEqual(calls[0][4], 1 << 20)

    def test_old_host_falls_back_to_socket(self):
        class FakeSocket:
            def __init__(self):
                self.sent = b""

            def sendall(self, data):
                self.sent += data

            def recv(self, _size):
                if self.sent and not hasattr(self, "answered"):
                    self.answered = True
                    return (b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n"
                            b"{\"ok\":true}")
                return b""

            def close(self):
                pass

        old_host = plugin._HOST
        plugin._HOST = None
        try:
            with patch("plugins.zh_voice.plugin.socket.create_connection",
                       return_value=FakeSocket()):
                status, data = plugin.local_http(
                    "GET", "127.0.0.1", 12345, "/health", timeout=2.0)
        finally:
            plugin._HOST = old_host
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
