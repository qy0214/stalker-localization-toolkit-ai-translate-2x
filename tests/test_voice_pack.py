# -*- coding: utf-8 -*-
"""中文语音 M3：JSGME 组包、manifest 与时长报告。"""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
sys.dont_write_bytecode = True

from stalker_voice_core.pack import (  # noqa: E402
    _atomic_zip_write, archive_voice_mod, load_manifest, pack_voice_mod,
    probe_duration, validate_voice_mod)


class VoicePackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_pack_")
        self.root = Path(self.tmp.name)
        self.wav = self.root / "work" / "wav"
        self.wav.mkdir(parents=True)
        self.game = self.root / "game"
        self.game.mkdir()
        self.orig = self.root / "VOICE_SRC" / "sounds"
        self.orig.mkdir(parents=True)
        (self.wav / "a.wav").write_bytes(b"RIFF-a")
        (self.wav / "b.wav").write_bytes(b"RIFF-b")
        with open(self.wav / "_index.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["wav", "sound", "char", "line"])
            writer.writeheader()
            writer.writerows([
                {"wav": "a.wav", "sound": "dialog/wolf/wolf_1.ogg", "char": "wolf", "line": 2},
                {"wav": "b.wav", "sound": "characters_voice/freedom/sidorovich/task.ogg", "char": "sidorovich", "line": 3},
            ])
        for rel in ("dialog/wolf/wolf_1.ogg",
                    "characters_voice/freedom/sidorovich/task.ogg"):
            path = self.orig / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"OggS-original")
        self._metrics_patch = patch(
            "stalker_voice_core.pack.decoded_audio_metrics",
            side_effect=self._fake_metrics)
        self._metrics_patch.start()

    def tearDown(self):
        self._metrics_patch.stop()
        self.tmp.cleanup()

    @staticmethod
    def _fake_metrics(path):
        duration = 3.5 if "wolf" in Path(path).parts else 1.8
        return {"duration": duration, "rms": 0.1, "peak": 0.5}

    def _runner(self, ffmpeg_calls):
        def run(argv, **_kwargs):
            if "-show_entries" in argv:
                source = Path(argv[-1])
                if "VOICE_SRC" in str(source):
                    duration = "2.0"
                else:
                    duration = "3.5" if source.name == "wolf_1.ogg" else "1.8"
                return subprocess.CompletedProcess(argv, 0, stdout=duration + "\n", stderr="")
            ffmpeg_calls.append(list(argv))
            target = Path(argv[-1])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"OggS-packed" * 100)
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        return run

    def test_duration_prefers_soundfile_over_ffprobe(self):
        audio = self.wav / "a.wav"
        fake_soundfile = SimpleNamespace(
            info=lambda _path: SimpleNamespace(duration=2.5))
        with patch.dict(sys.modules, {"soundfile": fake_soundfile}), \
                patch("stalker_voice_core.pack.subprocess.run") as run:
            self.assertEqual(probe_duration("ffprobe", audio), 2.5)
            run.assert_not_called()

    def test_pack_mirrors_jsgme_tree_and_writes_duration_manifest(self):
        calls = []
        with patch("stalker_voice_core.pack.subprocess.run", side_effect=self._runner(calls)):
            result = pack_voice_mod(
                str(self.wav), str(self.game), "NS7",
                ffmpeg="ffmpeg", ffprobe="ffprobe", orig_root=str(self.orig))
        self.assertEqual(result["generated"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["long_duration"], 0)
        mod_root = self.game / "MODS" / "ZH_Voice_NS7"
        packed = mod_root / "gamedata" / "sounds" / "characters_voice" / "freedom" / "sidorovich" / "task.ogg"
        rejected = mod_root / "gamedata" / "sounds" / "dialog" / "wolf" / "wolf_1.ogg"
        self.assertTrue(packed.is_file())
        self.assertFalse(rejected.exists())
        self.assertIn("-ar", calls[0])
        self.assertIn("44100", calls[0])
        self.assertIn("-ac", calls[0])
        self.assertIn("1", calls[0])
        self.assertIn("libvorbis", calls[0])
        self.assertIn("6", calls[0])
        manifest = load_manifest(str(mod_root / "voice_manifest.json"))
        self.assertEqual(manifest["_format"], "zh-voice-pack/1")
        self.assertEqual(manifest["mod_name"], "NS7")
        self.assertEqual(manifest["generated"], 1)
        self.assertEqual(manifest["failed"], 1)
        self.assertEqual(manifest["long_duration"], 0)
        self.assertTrue(any("时长仍超限" in entry.get("error", "")
                            for entry in manifest["entries"]))

    def test_resume_skips_unchanged_outputs(self):
        calls = []
        with patch("stalker_voice_core.pack.subprocess.run", side_effect=self._runner(calls)):
            first = pack_voice_mod(str(self.wav), str(self.game), "NS7",
                                   ffmpeg="ffmpeg", ffprobe="ffprobe")
            calls.clear()
            second = pack_voice_mod(str(self.wav), str(self.game), "NS7",
                                    ffmpeg="ffmpeg", ffprobe="ffprobe")
        self.assertEqual(first["generated"], 2)
        self.assertEqual(second["resumed"], 2)
        self.assertEqual(calls, [])

    def test_encode_failure_is_recorded_without_silence_filter(self):
        calls = []

        def run(argv, **_kwargs):
            if "-show_entries" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout="1.0\n", stderr="")
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="controlled failure")

        with patch("stalker_voice_core.pack.subprocess.run", side_effect=run):
            result = pack_voice_mod(str(self.wav), str(self.game), "NS7",
                                    ffmpeg="ffmpeg", ffprobe="ffprobe")
        self.assertEqual(result["generated"], 0)
        self.assertEqual(result["failed"], 2)
        self.assertTrue(all("-af" not in command for command in calls))

    def test_failed_reencode_keeps_existing_target_audio(self):
        """重编码失败不得删除上一次已成功生成的目标音频。"""
        from unittest.mock import call

        # 先正常生成一版，得到目标路径与可用旧文件。
        calls = []
        with patch("stalker_voice_core.pack.subprocess.run", side_effect=self._runner(calls)):
            first = pack_voice_mod(str(self.wav), str(self.game), "NS7",
                                   ffmpeg="ffmpeg", ffprobe="ffprobe")
        self.assertEqual(first["generated"], 2)
        manifest = load_manifest(str(
            self.game / "MODS" / "ZH_Voice_NS7" / "voice_manifest.json"))
        generated = [e for e in manifest["entries"] if e.get("status") == "generated"]
        self.assertTrue(generated)
        target = self.game / "MODS" / "ZH_Voice_NS7" / "gamedata" / "sounds" / \
            generated[0]["sound"]
        old_bytes = target.read_bytes()
        self.assertTrue(old_bytes)

        # 改动源 wav，令 wav_sha1 变化以绕过 resume，强制重新编码。
        for wav in self.wav.glob("*.wav"):
            wav.write_bytes(wav.read_bytes() + b"-changed")

        # 第二次：ffprobe 仍可用，但 ffmpeg 编码失败。旧目标必须保留。
        def fail_encode(argv, **_kwargs):
            if "-show_entries" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout="2.0\n", stderr="")
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="encode failed")

        with patch("stalker_voice_core.pack.subprocess.run", side_effect=fail_encode):
            second = pack_voice_mod(str(self.wav), str(self.game), "NS7",
                                    ffmpeg="ffmpeg", ffprobe="ffprobe")
        self.assertEqual(second["failed"], 2)
        self.assertEqual(target.read_bytes(), old_bytes)

    def test_path_traversal_and_unsafe_mod_name_are_rejected(self):
        with open(self.wav / "_index.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["wav", "sound", "char", "line"])
            writer.writeheader()
            writer.writerow({"wav": "a.wav", "sound": "../evil.ogg", "char": "wolf", "line": 2})
        with self.assertRaises(ValueError):
            pack_voice_mod(str(self.wav), str(self.game), "NS7",
                           ffmpeg="ffmpeg", ffprobe="ffprobe")
        with self.assertRaises(ValueError):
            pack_voice_mod(str(self.wav), str(self.game), "../NS7",
                           ffmpeg="ffmpeg", ffprobe="ffprobe")
        self.assertFalse((self.root / "evil.ogg").exists())

    def test_duplicate_output_paths_are_rejected_case_insensitively(self):
        with open(self.wav / "_index.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["wav", "sound", "char", "line"])
            writer.writeheader()
            writer.writerows([
                {"wav": "a.wav", "sound": "dialog/wolf/line.ogg", "char": "wolf", "line": 2},
                {"wav": "b.wav", "sound": "Dialog/Wolf/Line.OGG", "char": "wolf", "line": 3},
            ])
        with self.assertRaisesRegex(ValueError, "重复输出路径"):
            pack_voice_mod(str(self.wav), str(self.game), "NS7",
                           ffmpeg="ffmpeg", ffprobe="ffprobe")

    def test_missing_wav_is_reported_in_manifest(self):
        (self.wav / "a.wav").unlink()
        with patch("stalker_voice_core.pack.subprocess.run", side_effect=self._runner([])):
            result = pack_voice_mod(str(self.wav), str(self.game), "NS7",
                                    ffmpeg="ffmpeg", ffprobe="ffprobe")
        self.assertEqual(result["generated"], 1)
        self.assertEqual(result["failed"], 1)
        manifest = load_manifest(str(
            self.game / "MODS" / "ZH_Voice_NS7" / "voice_manifest.json"))
        self.assertTrue(any(entry["status"] == "failed" for entry in manifest["entries"]))


    def test_wav_target_is_preserved_validated_and_archived(self):
        try:
            import soundfile
        except ImportError:
            self.skipTest("需要 soundfile（可选音频依赖）")

        source = self.wav / "voice.wav"
        soundfile.write(str(source), [0.1 * ((index % 10) - 4) for index in range(2400)],
                        24000, subtype="PCM_16")
        with open(self.wav / "_index.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["wav", "sound", "char", "line"])
            writer.writeheader()
            writer.writerow({"wav": "voice.wav", "sound": "dialog/wolf/line.wav",
                             "char": "wolf", "line": 2})
        result = pack_voice_mod(str(self.wav), str(self.game), "WAVTEST")
        self.assertEqual(result["generated"], 1, result)
        mod_root = Path(result["mod_root"])
        target = mod_root / "gamedata/sounds/dialog/wolf/line.wav"
        self.assertTrue(target.is_file())
        self.assertEqual(soundfile.info(str(target)).samplerate, 22050)
        validation = validate_voice_mod(mod_root, {"dialog/wolf/line.wav"})
        self.assertEqual(validation["critical"], 0, validation)
        archive = self.root / "release" / "voice.zip"
        report = archive_voice_mod(mod_root, archive)
        self.assertEqual(report["validation"]["critical"], 0)
        self.assertTrue(Path(str(archive) + ".sha256").is_file())
        with zipfile.ZipFile(archive) as zf:
            self.assertIn("ZH_Voice_WAVTEST/gamedata/sounds/dialog/wolf/line.wav",
                          zf.namelist())

    def test_repack_drops_entries_removed_from_index(self):
        """索引删除一条后重新组包：旧条目与旧音频都不得残留在 MOD 中。"""
        calls = []
        with patch("stalker_voice_core.pack.subprocess.run", side_effect=self._runner(calls)):
            first = pack_voice_mod(str(self.wav), str(self.game), "NS7",
                                   ffmpeg="ffmpeg", ffprobe="ffprobe")
        self.assertEqual(first["generated"], 2)
        mod_root = self.game / "MODS" / "ZH_Voice_NS7"
        removed = mod_root / "gamedata/sounds/characters_voice/freedom/sidorovich/task.ogg"
        self.assertTrue(removed.is_file())

        # 从索引中删除该条（模拟用户删掉一条台词后重新组包）。
        index_path = self.wav / "_index.csv"
        kept = [line for line in index_path.read_text(encoding="utf-8").splitlines()
                if "b.wav" not in line]
        index_path.write_text("\n".join(kept) + "\n", encoding="utf-8")

        calls.clear()
        with patch("stalker_voice_core.pack.subprocess.run", side_effect=self._runner(calls)):
            second = pack_voice_mod(str(self.wav), str(self.game), "NS7",
                                    ffmpeg="ffmpeg", ffprobe="ffprobe")
        self.assertEqual(second["generated"], 1)
        # 旧条目既不在 manifest 里，旧音频文件也必须删除。
        manifest = load_manifest(str(mod_root / "voice_manifest.json"))
        sounds = {entry["sound"] for entry in manifest["entries"]}
        self.assertNotIn("characters_voice/freedom/sidorovich/task.ogg", sounds)
        self.assertFalse(removed.exists(), "旧音频文件必须随条目一起清理")
        validation = validate_voice_mod(mod_root)
        self.assertEqual(validation["critical"], 0, validation)

    def test_repack_drops_entries_removed_from_index_with_staging(self):
        """staging=True 同样镜像当前索引：暂存复制旧包后仍清理已删条目。"""
        calls = []
        with patch("stalker_voice_core.pack.subprocess.run", side_effect=self._runner(calls)):
            first = pack_voice_mod(str(self.wav), str(self.game), "STAGED",
                                   ffmpeg="ffmpeg", ffprobe="ffprobe",
                                   staging=True)
        self.assertEqual(first["generated"], 2)
        mod_root = self.game / "MODS" / "ZH_Voice_STAGED"
        removed = mod_root / "gamedata/sounds/characters_voice/freedom/sidorovich/task.ogg"
        self.assertTrue(removed.is_file())
        self.assertFalse(mod_root.with_name("." + mod_root.name + ".staging").exists())

        index_path = self.wav / "_index.csv"
        kept = [line for line in index_path.read_text(encoding="utf-8").splitlines()
                if "b.wav" not in line]
        index_path.write_text("\n".join(kept) + "\n", encoding="utf-8")

        calls.clear()
        with patch("stalker_voice_core.pack.subprocess.run", side_effect=self._runner(calls)):
            second = pack_voice_mod(str(self.wav), str(self.game), "STAGED",
                                    ffmpeg="ffmpeg", ffprobe="ffprobe",
                                    staging=True)
        self.assertEqual(second["generated"], 1)
        manifest = load_manifest(str(mod_root / "voice_manifest.json"))
        sounds = {entry["sound"] for entry in manifest["entries"]}
        self.assertNotIn("characters_voice/freedom/sidorovich/task.ogg", sounds)
        self.assertFalse(removed.exists(), "staging 路径也必须清理旧音频")
        validation = validate_voice_mod(mod_root)
        self.assertEqual(validation["critical"], 0, validation)

    def test_atomic_zip_write_concurrent_writers_do_not_race(self):
        """多个 worker 同时打包同一目标：唯一临时文件 + 原子替换，不留 .part。"""
        from concurrent.futures import ThreadPoolExecutor

        source_dir = self.root / "src"
        source_dir.mkdir()
        payload = source_dir / "payload.txt"
        payload.write_text("voice", encoding="utf-8")
        target = self.root / "out" / "voice.zip"

        def write_once(index):
            _atomic_zip_write(target, ((payload, "payload_%d.txt" % index),))

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(write_once, range(8)))

        self.assertTrue(target.is_file())
        with zipfile.ZipFile(target) as zf:
            names = zf.namelist()
            self.assertEqual(len(names), 1, names)
            self.assertTrue(names[0].startswith("payload_"), names)
            self.assertEqual(zf.read(names[0]), b"voice")
        leftovers = [p for p in target.parent.glob(".*part") if p.is_file()]
        self.assertEqual(leftovers, [], leftovers)

    def test_staging_failure_keeps_previous_mod(self):
        final = self.game / "MODS" / "ZH_Voice_NS7"
        final.mkdir(parents=True)
        (final / "previous.txt").write_text("keep", encoding="utf-8")

        def fail_run(argv, **_kwargs):
            if "-show_entries" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout="1.0\n", stderr="")
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="fail")

        with patch("stalker_voice_core.pack.subprocess.run", side_effect=fail_run):
            result = pack_voice_mod(
                str(self.wav), str(self.game), "NS7", ffmpeg="ffmpeg",
                ffprobe="ffprobe", staging=True)
        self.assertFalse(result["published"])
        self.assertEqual((final / "previous.txt").read_text(encoding="utf-8"), "keep")
        self.assertTrue(Path(result["staging_root"]).is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
