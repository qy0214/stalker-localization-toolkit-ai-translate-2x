# -*- coding: utf-8 -*-
"""通用在线翻译技能包与包装脚本测试。"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from mock_openai import MockOpenAI  # noqa: E402

BUILD = ROOT / "tools/gen_release_manifest_skill.py"


class SkillTests(unittest.TestCase):
    def test_package_wrapper_and_workflow(self):
        with tempfile.TemporaryDirectory(prefix="ait_skill_") as td:
            base = Path(td)
            dist = base / "dist"
            env = dict(os.environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            subprocess.run(
                [sys.executable, str(BUILD), "--build", "--out-dir", str(dist)],
                cwd=str(ROOT), env=env, check=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            versions = json.loads((ROOT / "versions.json").read_text(encoding="utf-8"))
            package = dist / ("stalker-translate-skill-%s.zip" % versions["skill"])
            self.assertTrue(package.is_file())
            extract = base / "skill"
            with zipfile.ZipFile(package) as archive:
                names = set(archive.namelist())
                self.assertIn("SKILL.md", names)
                self.assertIn("scripts/stalker_translate.py", names)
                self.assertIn("runtime/cli.py", names)
                self.assertIn("runtime/stalker_translate_core/mcp.py", names)
                self.assertIn("runtime/assets/stalker_termbase.json", names)
                archive.extractall(extract)

            skill_text = (extract / "SKILL.md").read_text(encoding="utf-8")
            self.assertNotIn("Hermes", skill_text)
            self.assertNotIn("C:\\Users", skill_text)
            # 0.3.0 知识技能契约：核心表引用、薄命令、熔断、不做 API 编排
            self.assertIn("硬性规则", skill_text)
            self.assertIn("本地小模型", skill_text)
            self.assertIn("不做 API 编排", skill_text)
            self.assertIn("GLOSSARY-CORE", skill_text)
            self.assertIn("plan/extract/merge/validate", skill_text)
            for command in ("preview", "review", "polish"):
                self.assertIn(command, skill_text)
            self.assertIn("user_protected", skill_text)
            self.assertNotIn("stats/extract/merge", skill_text)
            self.assertRegex(skill_text, r"engine_required")
            gloss = (extract / "GLOSSARY-CORE.md").read_text(encoding="utf-8")
            self.assertIn("普里皮亚季", gloss)
            self.assertIn("禁区", gloss)
            data = json.loads((extract / "manifest.json").read_text(
                encoding="utf-8"))
            self.assertEqual(data.get("version"), versions["skill"])
            wrapper = extract / "scripts/stalker_translate.py"
            help_result = subprocess.run(
                [sys.executable, str(wrapper), "--help"], cwd=str(extract),
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", timeout=30)
            self.assertEqual(help_result.returncode, 0, help_result.stderr)
            # wrapper 白名单必须转发技能契约的全部七个命令。
            wrapper_src = wrapper.read_text(encoding="utf-8")
            for cmd in ('"plan"', '"extract"', '"merge"', '"validate"',
                        '"preview"', '"review"', '"polish"'):
                self.assertIn(cmd, wrapper_src,
                              "wrapper 必须转发 %s" % cmd)
            self.assertNotIn('"pending"', wrapper_src,
                             "旧协议命令应已退役")
            for command in ("plan", "extract", "merge", "validate",
                            "preview", "review", "polish"):
                self.assertIn(command, help_result.stdout)

            mod = base / "mod"
            (mod / "text").mkdir(parents=True)
            (mod / "text/st_hello.xml").write_text(
                '<string_table><string id="hello"><rus>Привет, сталкер.</rus>'
                '</string></string_table>', encoding="utf-8")
            mock = MockOpenAI("mock-model").start()
            try:
                cfg = base / "config.json"
                cfg.write_text(json.dumps({
                    "base_url": mock.base_url, "model": "mock-model",
                    "allowed_roots": [str(base)], "rpm": 0, "tpm": 0,
                    "cache_dir": str(base / "cache"),
                    "audit_dir": str(base / "audit"),
                }), encoding="utf-8")
                prefix = [sys.executable, str(wrapper), "--config", str(cfg)]
                scan = subprocess.run(
                    prefix + ["scan", str(mod)], cwd=str(extract), env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", timeout=60)
                self.assertEqual(scan.returncode, 0, scan.stderr)
                self.assertEqual(json.loads(scan.stdout)["entries"], 1)
                text = subprocess.run(
                    prefix + ["translate-text", "Pripyat"], cwd=str(extract),
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", timeout=60)
                self.assertEqual(text.returncode, 0, text.stderr)
                self.assertEqual(json.loads(text.stdout)["translation"], "普里皮亚季")
            finally:
                mock.stop()


class WrapperForwardingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = ROOT / "skills" / "stalker-translate" / "scripts" / "stalker_translate.py"
        spec = importlib.util.spec_from_file_location("stalker_skill_wrapper", path)
        cls.wrapper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.wrapper)

    def _forwarded(self, argv):
        completed = subprocess.CompletedProcess([], 0)
        with mock.patch.object(self.wrapper, "candidates",
                               return_value=[["fake-cli"]]), \
                mock.patch.object(self.wrapper.shutil, "which",
                                  return_value="fake-cli"), \
                mock.patch.object(self.wrapper.subprocess, "run",
                                  return_value=completed) as run:
            self.assertEqual(self.wrapper.main(argv), 0)
        return run.call_args.args[0]

    def test_preview_review_polish_forward_all_arguments(self):
        preview = self._forwarded([
            "preview", "MOD", "--output-dir", "OUT", "--limit", "12",
            "--source-lang", "eng", "--target-lang", "chs"])
        self.assertEqual(preview, [
            "fake-cli", "preview", "MOD", "--limit", "12",
            "--output-dir", "OUT", "--source-lang", "eng",
            "--target-lang", "chs"])
        review = self._forwarded([
            "review", "MOD", "--output-dir", "OUT", "--approve", "abc",
            "--reject", "def", "--source-lang", "eng",
            "--target-lang", "chs"])
        self.assertEqual(review, [
            "fake-cli", "review", "MOD", "--approve", "abc", "--reject",
            "def", "--output-dir", "OUT", "--source-lang", "eng",
            "--target-lang", "chs"])
        polish = self._forwarded(["polish", "MOD", "--output-dir", "OUT"])
        self.assertEqual(polish, [
            "fake-cli", "polish", "MOD", "--output-dir", "OUT",
            "--source-lang", "auto", "--target-lang", "chs"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
