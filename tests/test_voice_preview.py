# -*- coding: utf-8 -*-
"""增量预览发布回归（计划 #94/#95，2026-11-30）。

覆盖验收标准：
- 只编码新增或 WAV 哈希变化条目（复用 pack_voice_mod resume 语义）。
- 失败条目不进入预览音频树，但预览仍发布（failed 记录在 manifest/INFO）。
- PREVIEW_INFO.json 明确 coverage/is_final，防止误认为完整汉化。
- versioned 快照保留最近 N 个，超出删最旧。
- 预览 ZIP（stored）+ SHA-256，跨电脑解压布局一致。
- 原子替换：最终包发布不破坏预览；预览与正式包互不覆盖。
- 磁盘不足时保留最新 Preview、跳过快照/ZIP，不视为失败。
- 节拍判定 should_publish_preview 与 pipeline/worker 共用口径。
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))

try:
    import numpy as np  # noqa: E402
except ImportError:  # 任意设备门禁：缺 numpy 时让用例跳过，而非整文件崩溃
    np = None

try:
    import soundfile as sf  # noqa: E402
except ImportError:  # 任意设备门禁：缺可选音频依赖时让用例跳过，而非整文件崩溃
    sf = None

_NEED_SOUNDFILE = unittest.skipIf(
    np is None or sf is None, "需要 numpy + soundfile（可选音频依赖）")

from stalker_voice_core.pack import (  # noqa: E402
    archive_voice_mod,
    last_preview_packed,
    load_manifest,
    pack_incremental,
    pack_voice_mod,
    should_publish_preview,
    validate_voice_mod,
)


def _tone(seconds=0.25, sample_rate=24000):
    t = np.linspace(0.0, seconds, int(sample_rate * seconds), endpoint=False)
    return (0.4 * np.sin(2.0 * np.pi * 440.0 * t)).astype("float32")


@_NEED_SOUNDFILE
class _IncrementalBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_preview_")
        self.root = Path(self.tmp.name)
        self.game = self.root / "game"
        self.game.mkdir()
        self.wav = self.root / "wav"
        self.wav.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write_index(self, names):
        with open(self.wav / "_index.csv", "w", encoding="utf-8",
                  newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["wav", "sound", "char"])
            for name in names:
                writer.writerow([name + ".wav", "dialog/wolf/%s.wav" % name,
                                 "wolf"])
                sf.write(str(self.wav / (name + ".wav")), _tone(), 24000,
                         subtype="PCM_16")

    @staticmethod
    def _fake_encode(argv, **_kwargs):
        import subprocess
        target = Path(argv[-1])
        sf.write(str(target), _tone(0.2), 44100, format="OGG",
                 subtype="VORBIS")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")


class PackIncrementalTests(_IncrementalBase):
    def test_preview_publishes_and_writes_info_zip(self):
        self.write_index(["a", "b"])
        with mock.patch("stalker_voice_core.pack.subprocess.run",
                        side_effect=self._fake_encode):
            result = pack_incremental(
                self.wav, self.game, "NS7", ffmpeg="fake",
                preview_meta={"total_groups": 10, "project_id": "p1"})
        preview = result["preview"]
        self.assertFalse(preview["is_final"])
        self.assertEqual(preview["snapshot_index"], 1)
        self.assertEqual(preview["packed_groups"], 2)
        self.assertEqual(preview["coverage"], 0.2)
        preview_root = Path(preview["preview_mod"])
        self.assertEqual(preview_root.name, "ZH_Voice_NS7_Preview")
        info = json.loads((preview_root / "PREVIEW_INFO.json").read_text(
            encoding="utf-8"))
        self.assertFalse(info["is_final"])
        archive = preview["archive"]
        self.assertTrue(Path(archive["archive"]).is_file())
        with zipfile.ZipFile(archive["archive"]) as zf:
            self.assertIn("ZH_Voice_NS7_Preview/voice_manifest.json",
                          zf.namelist())
        sha_path = Path(archive["archive"] + ".sha256")
        self.assertEqual(
            sha_path.read_text(encoding="ascii").split()[0], archive["sha256"])

    def test_failed_entries_excluded_but_preview_still_published(self):
        self.write_index(["good", "missing"])
        (self.wav / "missing.wav").unlink()  # TTS 产物缺失 → pack 失败条目
        with mock.patch("stalker_voice_core.pack.subprocess.run",
                        side_effect=self._fake_encode):
            result = pack_incremental(self.wav, self.game, "NS7", ffmpeg="fake")
        preview = result["preview"]
        self.assertEqual(preview["packed_groups"], 1)
        self.assertEqual(preview["failed_groups"], 1)
        manifest = load_manifest(
            str(Path(preview["preview_mod"]) / "voice_manifest.json"))
        bad = [entry for entry in manifest["entries"]
               if entry.get("status") == "failed"]
        self.assertEqual(len(bad), 1)
        sounds = Path(preview["preview_mod"]) / "gamedata" / "sounds"
        self.assertTrue((sounds / "dialog/wolf/good.wav").is_file())
        self.assertFalse((sounds / "dialog/wolf/missing.wav").exists())
        # 正式包语义不变：同数据 pack_voice_mod 拒绝发布
        with mock.patch("stalker_voice_core.pack.subprocess.run",
                        side_effect=self._fake_encode):
            strict = pack_voice_mod(self.wav, self.game, "NS7",
                                    ffmpeg="fake", staging=True)
        self.assertFalse(strict["published"])

    def test_incremental_only_encodes_new_entries(self):
        self.write_index(["a", "b"])
        with mock.patch("stalker_voice_core.pack.subprocess.run",
                        side_effect=self._fake_encode) as encoder:
            pack_incremental(self.wav, self.game, "NS7", ffmpeg="fake")
            first_calls = len(encoder.call_args_list)
            # 追加一条新组再发布：只编码新增条目
            with open(self.wav / "_index.csv", "a", encoding="utf-8",
                      newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["c.wav", "dialog/wolf/c.wav", "wolf"])
                sf.write(str(self.wav / "c.wav"), _tone(), 24000,
                         subtype="PCM_16")
            result = pack_incremental(self.wav, self.game, "NS7", ffmpeg="fake")
        self.assertEqual(result["preview"]["snapshot_index"], 2)
        self.assertEqual(result["preview"]["packed_groups"], 3)
        self.assertLess(len(encoder.call_args_list) - first_calls, 2)

    def test_versioned_snapshots_retain_latest(self):
        self.write_index(["a"])
        with mock.patch("stalker_voice_core.pack.subprocess.run",
                        side_effect=self._fake_encode):
            for _ in range(4):
                pack_incremental(self.wav, self.game, "NS7", ffmpeg="fake",
                                 preview_mode="versioned", snapshot_keep=2)
        partials = sorted(
            child.name for child in (self.game / "MODS").iterdir()
            if "_Partial_" in child.name)
        self.assertEqual(len(partials), 2)
        self.assertTrue(partials[-1].endswith("000004"))

    def test_disk_low_keeps_preview_skips_zip(self):
        self.write_index(["a"])
        with mock.patch("stalker_voice_core.pack.subprocess.run",
                        side_effect=self._fake_encode):
            result = pack_incremental(self.wav, self.game, "NS7", ffmpeg="fake",
                                      min_free_bytes=(1 << 60))  # 必然不足
        preview = result["preview"]
        self.assertTrue(preview["disk_low"])
        self.assertIsNone(preview["archive"])
        self.assertIsNone(preview["snapshot"])
        self.assertTrue((Path(preview["preview_mod"])
                         / "PREVIEW_INFO.json").is_file())

    def test_preview_not_broken_by_final_publish(self):
        self.write_index(["a", "b"])
        with mock.patch("stalker_voice_core.pack.subprocess.run",
                        side_effect=self._fake_encode):
            pack_incremental(self.wav, self.game, "NS7", ffmpeg="fake")
            pack_voice_mod(self.wav, self.game, "NS7", ffmpeg="fake",
                           staging=True)
        self.assertTrue((self.game / "MODS" / "ZH_Voice_NS7_Preview"
                         / "voice_manifest.json").is_file())
        self.assertTrue((self.game / "MODS" / "ZH_Voice_NS7"
                         / "voice_manifest.json").is_file())

    def test_zip_cross_machine_layout_matches_manifest(self):
        self.write_index(["a"])
        with mock.patch("stalker_voice_core.pack.subprocess.run",
                        side_effect=self._fake_encode):
            result = pack_incremental(self.wav, self.game, "NS7", ffmpeg="fake")
        archive = result["preview"]["archive"]["archive"]
        manifest = load_manifest(
            str(Path(result["preview"]["preview_mod"]) / "voice_manifest.json"))
        expected = {entry["sound"] for entry
                    in manifest["entries"] if entry["status"] == "generated"}
        with zipfile.ZipFile(archive) as zf:
            bundled = {name.split("ZH_Voice_NS7_Preview/gamedata/sounds/", 1)[-1]
                       .replace("\\", "/")
                       for name in zf.namelist()
                       if name.startswith("ZH_Voice_NS7_Preview/gamedata/sounds/")}
        self.assertTrue(expected)
        self.assertEqual({s.lower() for s in expected},
                         {s.lower() for s in bundled})


class PreviewGateTests(_IncrementalBase):
    def test_gate_threshold_and_mod_filtering(self):
        self.write_index(["a", "b"])
        self.assertFalse(should_publish_preview(
            self.wav / "_index.csv", self.game, "NS7", 100))
        self.game.joinpath("ZH_VOICE_PREVIEW").mkdir()
        (self.game / "ZH_VOICE_PREVIEW" / "PREVIEW_INFO_000001.json").write_text(
            json.dumps({"mod_name": "NS7", "packed_groups": 1}),
            encoding="utf-8")
        # 新增 1 组（2-1）未达 100；另一 MOD 的历史信息不参与判定
        (self.game / "ZH_VOICE_PREVIEW" / "PREVIEW_INFO_000002.json").write_text(
            json.dumps({"mod_name": "OTHER", "packed_groups": 0}),
            encoding="utf-8")
        self.assertFalse(should_publish_preview(
            self.wav / "_index.csv", self.game, "NS7", 100))
        self.assertEqual(last_preview_packed(self.game, "NS7"), 1)
        self.assertEqual(last_preview_packed(self.game, "OTHER"), 0)
        self.assertTrue(should_publish_preview(
            self.wav / "_index.csv", self.game, "NS7", 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
