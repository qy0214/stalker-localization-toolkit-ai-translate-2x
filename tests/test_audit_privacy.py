# -*- coding: utf-8 -*-
"""在线元数据审计的最小化与防泄漏回归。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "products/mcp_online"))
sys.path.insert(0, str(ROOT / "core"))

from stalker_translate_online.service import Audit  # noqa: E402


class AuditPrivacyTests(unittest.TestCase):
    def test_audit_drops_text_secrets_and_unknown_payload(self):
        canaries = [
            "CANARY_SOURCE_41c7", "CANARY_TARGET_b62e", "CANARY_PROMPT_930d",
            "CANARY_HEADER_a18f", "sk-canary-key-5f0d7491",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            audit = Audit(Path(tmp))
            audit.record(
                "translation_ok", job_id="job-1", kind="single", key="abc123",
                input_tokens=10, output_tokens=20,
                usage={"input_tokens": 10, "output_tokens": 20,
                       "source_text": canaries[0], "prompt": canaries[2]},
                source_text=canaries[0], target_text=canaries[1],
                prompt=canaries[2], headers={"Authorization": canaries[3]},
                api_key=canaries[4], unknown_payload=canaries[1])
            text = (Path(tmp) / "events.jsonl").read_text(encoding="utf-8")
        row = json.loads(text)
        self.assertEqual(row["job_id"], "job-1")
        self.assertEqual(row["input_tokens"], 10)
        self.assertEqual(row["output_tokens"], 20)
        self.assertNotIn("usage", row)
        for canary in canaries:
            self.assertNotIn(canary, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
