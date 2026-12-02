# -*- coding: utf-8 -*-
"""离线包硬件选档与包内模型一致性回归测试（0.3.7 BUG 修复）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from stalker_voice_core import offline  # noqa: E402


class HardwareTierTests(unittest.TestCase):
    def test_6gb_falls_back_to_bundled(self):
        with tempfile.TemporaryDirectory() as td:
            models = Path(td) / "models"
            models.mkdir()
            (models / "Hy-MT3-1.8B-Q8_0.gguf").write_bytes(b"GGUF")
            tier = offline.resolve_offline_tier(6144, models)
            self.assertEqual(tier, "mt3_q8")

    def test_no_bundled_model_keeps_hardware_recommendation(self):
        with tempfile.TemporaryDirectory() as td:
            models = Path(td) / "models"
            models.mkdir()
            tier = offline.resolve_offline_tier(1024, models)
            self.assertEqual(tier, "mt2")

    def test_12gb_keeps_hardware_recommendation(self):
        with tempfile.TemporaryDirectory() as td:
            models = Path(td) / "models"
            models.mkdir()
            (models / "Hy-MT3-1.8B-Q8_0.gguf").write_bytes(b"GGUF")
            tier = offline.resolve_offline_tier(12288, models)
            # 12GB 卡硬件推荐 7b；若包内只有 mt3_q8，应回退到实际存在的档位
            self.assertEqual(tier, "mt3_q8")


if __name__ == "__main__":
    unittest.main()
