# -*- coding: utf-8 -*-
"""任务 #79：持久化项目与 P0 阶段流水线回归（不运行 GPU/模型）。"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
sys.path.insert(0, str(CORE))
sys.dont_write_bytecode = True

from stalker_voice_core import protocol, worker  # noqa: E402
from stalker_voice_core.diagnostics import (  # noqa: E402
    GATE_INPUT_MISSING, GATE_OUTPUT_INVALID, STAGE_NOT_IMPLEMENTED,
    export_diagnostics,
)
from stalker_voice_core.pipeline import (  # noqa: E402
    DEFINITIONS, STAGE_ORDER, PipelineRunner,
)
from stalker_voice_core.project import ProjectStore  # noqa: E402


class VoiceProjectPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="zhv_project_")
        self.root = Path(self.tmp.name)
        self.game = self.root / "game"
        self.game.mkdir()
        self.db = self.root / "state" / "projects.sqlite3"
        self.store = ProjectStore(self.db, owner="test-owner")
        refs = self.root / "refs"
        refs.mkdir()
        self.config = {"game_root": str(self.game), "work_root": str(self.root),
                       "mod_name": "TEST", "refs_dir": str(refs)}

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def create(self, config=None, name="测试项目"):
        return self.store.create_project(name, config={**self.config, **(config or {})})

    def fake_handlers(self, calls=None):
        calls = calls if calls is not None else []
        paths = {
            "audio_root": self.root / "VOICE_SRC",
            "manifest_file": self.root / "ZH_VOICE_TEXT" / "dialogue_manifest.json",
            "translated_manifest_file": self.root / "ZH_VOICE_TEXT" / "translated.json",
            "wav_dir": self.root / "work" / "wav",
            "tts_index_file": self.root / "work" / "wav" / "_index.csv",
            "mod_root": self.game / "MODS" / "ZH_Voice_TEST",
            "archive_file": self.root / "release.zip",
        }
        for key in ("audio_root", "wav_dir", "mod_root"):
            paths[key].mkdir(parents=True, exist_ok=True)
        for key in ("manifest_file", "translated_manifest_file", "tts_index_file",
                    "archive_file"):
            paths[key].parent.mkdir(parents=True, exist_ok=True)
            paths[key].write_text("{}", encoding="utf-8")

        def handler(name):
            def run(ctx):
                calls.append(name)
                ctx.check_cancel()
                artifacts = {}
                for output in DEFINITIONS[name].outputs:
                    if output in paths:
                        artifacts[output] = str(paths[output])
                    elif output == "archives":
                        artifacts[output] = []
                    elif output == "archive_results":
                        artifacts[output] = []
                    elif output == "voice_src_root":
                        artifacts[output] = str(paths["audio_root"])
                    elif output == "game_root":
                        artifacts[output] = str(self.game)
                    elif output == "work_root":
                        artifacts[output] = str(self.root)
                    elif output == "item_count":
                        artifacts[output] = 0
                    elif output in ("transcribed", "failed", "pending"):
                        artifacts[output] = 0
                    elif output == "validated":
                        artifacts[output] = True
                    elif output == "generated":
                        artifacts[output] = 0
                    elif output == "archive_sha256":
                        artifacts[output] = "0" * 64
                return {"artifacts": artifacts}
            return run
        return {name: handler(name) for name in STAGE_ORDER}

    def test_create_load_update_list_and_config_snapshots(self):
        project = self.create({"api_key": "sk-verysecretvalue12345", "language": "zh"})
        self.assertEqual(project["status"], "active")
        self.assertIn("discover", [s["name"] for s in
                                   PipelineRunner(
                                       self.store, handlers=self.fake_handlers()).run(
                                           project["id"], ["discover"])["stages"]])
        # 项目创建本身不初始化阶段，更新会生成不可变快照。
        self.store.update_project(project["id"], name="改名", config={"language": "zh-CN"})
        loaded = self.store.load_project(project["id"])
        self.assertEqual(loaded["name"], "改名")
        self.assertEqual(loaded["config_version"], 2)
        self.assertEqual(loaded["config"]["language"], "zh-CN")
        self.assertEqual(loaded["config"]["api_key"], "[REDACTED]")
        self.assertEqual([p["id"] for p in self.store.list_projects()], [project["id"]])
        self.assertEqual(self.store.list_projects(status="cancelled"), [])
        with contextlib.closing(sqlite3.connect(self.db)) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            versions = connection.execute(
                "SELECT config_json FROM config_snapshots WHERE project_id=? ORDER BY version",
                (project["id"],)).fetchall()
        self.assertEqual(len(versions), 2)
        self.assertNotIn("sk-verysecretvalue12345", versions[0][0])

    def test_all_stages_and_repeated_run_are_idempotent(self):
        project = self.create()
        calls = []
        handlers = self.fake_handlers(calls)
        runner = PipelineRunner(self.store, handlers=handlers)
        first = runner.run(project["id"])
        self.assertEqual(first["status"], "completed", first)
        self.assertEqual(calls, list(STAGE_ORDER))
        self.assertTrue(all(row["status"] == "done" for row in first["stages"]))
        calls.clear()
        second = runner.run(project["id"])
        self.assertEqual(second["status"], "completed")
        self.assertEqual(calls, [])
        self.assertTrue(all(row["reused"] for row in second["stages"]))
        self.assertEqual(self.store.load_project(project["id"])["status"], "completed")

    def test_output_gate_failure_never_commits_done(self):
        project = self.create()
        runner = PipelineRunner(self.store, handlers={
            "discover": lambda _ctx: {"artifacts": {"archives": []}}})
        result = runner.run(project["id"], ["discover"])
        self.assertEqual(result["status"], "failed")
        stage = self.store.get_stage(project["id"], "discover")
        self.assertEqual(stage["status"], "failed")
        self.assertEqual(stage["error_code"], GATE_OUTPUT_INVALID)
        self.assertIsNone(stage["output"])
        self.assertEqual(self.store.list_errors(project["id"])[0]["code"],
                         GATE_OUTPUT_INVALID)

    def test_input_gate_and_not_implemented_are_explicit(self):
        project = self.create()
        blocked = PipelineRunner(self.store, handlers=self.fake_handlers()).run(
            project["id"], ["text"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["blocked"][0]["code"], GATE_INPUT_MISSING)
        second = self.create(name="未实现阶段项目")
        handlers = self.fake_handlers()
        handlers["archive"] = None
        result = PipelineRunner(self.store, handlers=handlers).run(second["id"])
        codes = {row["name"]: row["error_code"] for row in result["stages"]}
        self.assertEqual(codes["translate"], None)  # translate 已注册，由 fake handler 完成
        self.assertEqual(codes["archive"], STAGE_NOT_IMPLEMENTED)
        self.assertEqual(self.store.get_stage(second["id"], "translate")["status"],
                         "done")
        self.assertEqual(self.store.get_stage(second["id"], "archive")["status"],
                         "blocked")

    def test_cancel_is_persisted_and_repair_resumes(self):
        project = self.create()
        cancel = threading.Event()

        def discover(ctx):
            ctx.report(1, 1, "before cancel")
            cancel.set()
            ctx.check_cancel()
            return {"artifacts": {"archives": [], "game_root": str(self.game),
                                  "work_root": str(self.root)}}

        result = PipelineRunner(self.store, handlers={"discover": discover}).run(
            project["id"], ["discover"], cancel=cancel)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self.store.get_stage(project["id"], "discover")["status"],
                         "cancelled")
        self.assertTrue(self.store.load_project(project["id"])["cancel_requested"])
        self.store.repair_stage(project["id"], "discover")
        resumed = PipelineRunner(self.store, handlers=self.fake_handlers()).run(
            project["id"], ["discover"])
        self.assertEqual(resumed["status"], "completed")
        self.assertEqual(self.store.get_stage(project["id"], "discover")["attempts"], 2)

    def test_real_empty_pipeline_reaches_text_without_loading_models(self):
        project = self.create()
        with patch("stalker_voice_core.asr.build_provider") as build_provider:
            result = PipelineRunner(self.store).run(
                project["id"], ["discover", "preflight", "extract", "index", "text"])
        self.assertEqual(result["status"], "completed", result)
        build_provider.assert_not_called()
        self.assertEqual(self.store.get_stage(project["id"], "text")["output"]["item_count"], 0)
        self.assertTrue(Path(self.store.get_stage(project["id"], "index")["output"]["manifest_file"]).is_file())

    def test_filesystem_input_gate_blocks_missing_artifact(self):
        project = self.create()
        runner = PipelineRunner(self.store, handlers=self.fake_handlers())
        runner.run(project["id"], ["discover", "preflight"])
        voice_root = Path(self.store.get_stage(project["id"], "preflight")["output"]["voice_src_root"])
        voice_root.rmdir()
        result = runner.run(project["id"], ["extract"])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["blocked"][0]["code"], GATE_INPUT_MISSING)
        self.assertEqual(self.store.get_stage(project["id"], "extract")["attempts"], 0)

    def test_cancel_racing_with_stage_completion_is_safe(self):
        project = self.create()

        def discover(ctx):
            ctx.store.request_cancel(project["id"], "discover")
            return {"artifacts": {"archives": [], "game_root": str(self.game),
                                  "work_root": str(self.root)}}

        result = PipelineRunner(self.store, handlers={"discover": discover}).run(
            project["id"], ["discover"])
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self.store.get_stage(project["id"], "discover")["status"], "cancelled")

    def test_startup_recovery_does_not_steal_live_stage_lease(self):
        project = self.create()
        self.store.init_stages(project["id"], STAGE_ORDER)
        self.store.claim_stage(project["id"], "discover", lease_seconds=300,
                               owner="live-worker")
        self.store.create_job("000009", "project_run", {"project_id": project["id"]},
                              project_id=project["id"])
        self.store.update_job("000009", "running")
        recovered = self.store.recover_interrupted(job_stale_after=0)
        self.assertEqual(recovered["stages"], [])
        self.assertEqual(self.store.get_stage(project["id"], "discover")["status"],
                         "running")
        self.assertEqual(self.store.get_job("000009")["status"], "interrupted")

    def test_crash_recovery_reclaims_stage_and_worker_job(self):
        project = self.create()
        self.store.init_stages(project["id"], STAGE_ORDER)
        claim = self.store.claim_stage(project["id"], "discover", lease_seconds=1,
                                       owner="dead-worker")
        self.store.heartbeat_stage(project["id"], "discover", claim["run_id"], 1)
        self.store.create_job("000007", "project_run", {"project_id": project["id"]},
                              project_id=project["id"])
        self.store.update_job("000007", "running")
        self.store.create_job("000008", "project_scan", {"project_id": project["id"]},
                              project_id=project["id"])
        recovered = self.store.recover_interrupted(stale_after=0)
        self.assertIn({"project_id": project["id"], "stage": "discover"},
                      recovered["stages"])
        self.assertIn("000007", recovered["jobs"])
        self.assertIn("000008", recovered["jobs"])
        self.assertEqual(self.store.get_job("000008")["status"], "interrupted")
        self.assertEqual(self.store.get_stage(project["id"], "discover")["status"],
                         "pending")
        self.assertEqual(self.store.get_stage(project["id"], "discover")["error_code"],
                         "INTERRUPTED")
        self.assertEqual(self.store.get_job("000007")["status"], "interrupted")
        result = PipelineRunner(self.store, handlers=self.fake_handlers()).run(
            project["id"], ["discover"])
        self.assertEqual(result["status"], "completed")

    def test_live_lease_blocks_second_runner(self):
        project = self.create()
        self.store.init_stages(project["id"], STAGE_ORDER)
        self.store.claim_stage(project["id"], "discover", owner="live-worker")
        other = ProjectStore(self.db, owner="other-worker")
        try:
            result = PipelineRunner(other, handlers=self.fake_handlers()).run(
                project["id"], ["discover"])
        finally:
            other.close()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["blocked"][0]["code"], "STAGE_BUSY")
        self.assertEqual(self.store.get_stage(project["id"], "discover")["attempts"], 1)

    def test_archive_layers_merge_into_one_effective_tree(self):
        for name in ("gamedata.db0", "gamedata.db1"):
            (self.game / name).write_bytes(b"archive")
        calls = []

        def fake_extract(archive_path, out_dir, source_name=None, **_kwargs):
            calls.append((Path(archive_path).name, source_name))
            content = b"base" if Path(archive_path).name.endswith("db0") else b"patch"
            destination = Path(out_dir) / source_name / "sounds/dialog/wolf/line.ogg"
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
            return {"failed": 0, "cancelled": False, "extracted": 1}

        project = self.create()
        with patch("stalker_voice_core.extract.extract_archive",
                   side_effect=fake_extract):
            result = PipelineRunner(self.store).run(
                project["id"], ["discover", "preflight", "extract", "index"])
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(calls, [("gamedata.db0", "effective"),
                                 ("gamedata.db1", "effective")])
        discover = self.store.get_stage(project["id"], "discover")
        layers = json.loads(Path(discover["output"]["discovery_layer_file"])
                            .read_text(encoding="utf-8"))
        self.assertEqual([item["logical_path"] for item in layers["archives"]],
                         ["gamedata.db0", "gamedata.db1"])
        self.assertEqual([item["layer_index"] for item in layers["archives"]], [0, 1])
        stage = self.store.get_stage(project["id"], "index")
        audio_root = Path(stage["output"]["audio_root"])
        self.assertEqual((audio_root / "sounds/dialog/wolf/line.ogg").read_bytes(),
                         b"patch")
        self.assertEqual(stage["output"]["item_count"], 1)
        self.assertTrue(Path(stage["output"]["effective_audio_manifest"]).is_file())

    def test_index_materializes_mod_override_and_wav(self):
        mod = self.root / "mods" / "ExampleMod"
        base_voice = self.game / "gamedata/sounds/dialog/shared.ogg"
        mod_voice = mod / "gamedata/sounds/dialog/shared.ogg"
        wav_voice = mod / "gamedata/sounds/dialog/extra.wav"
        for path, data in ((base_voice, b"base"), (mod_voice, b"mod"),
                           (wav_voice, b"RIFF-mod-wav")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        project = self.create({"mod_roots": [str(mod)]})
        result = PipelineRunner(self.store).run(
            project["id"], ["discover", "preflight", "extract", "index"])
        self.assertEqual(result["status"], "completed", result)
        stage = self.store.get_stage(project["id"], "index")
        audio_root = Path(stage["output"]["audio_root"])
        self.assertEqual((audio_root / "sounds/dialog/shared.ogg").read_bytes(), b"mod")
        self.assertTrue((audio_root / "sounds/dialog/extra.wav").is_file())
        self.assertEqual(stage["output"]["item_count"], 2)
        items = self.store.list_items(project["id"], stage="index")
        self.assertEqual({item["audio_rel"] for item in items}, {
            "sounds/dialog/shared.ogg", "sounds/dialog/extra.wav"})
        self.assertEqual({item["metadata"]["format"] for item in items}, {"ogg", "wav"})

    def test_items_have_stable_ids_and_preserve_done_on_reindex(self):
        project = self.create()
        source = self.root / "VOICE_SRC" / "dialog" / "wolf"
        source.mkdir(parents=True)
        (source / "line.ogg").write_bytes(b"OggS-not-read")
        self.store.init_stages(project["id"], STAGE_ORDER)
        runner = PipelineRunner(self.store, handlers=self.fake_handlers())
        runner.run(project["id"], ["discover", "preflight", "extract"])
        # 使用真实 index 处理器验证稳定 ID，文本与模型不参与。
        from stalker_voice_core.pipeline import _index
        runner.handlers["index"] = _index
        runner.run(project["id"], ["index"])
        items = self.store.list_items(project["id"], stage="index")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["audio_rel"], "dialog/wolf/line.ogg")
        self.assertTrue(items[0]["metadata"]["speech"])
        self.store.update_item(project["id"], items[0]["item_id"], "done")
        self.store.upsert_items(project["id"], "index", [{
            "item_id": items[0]["item_id"], "audio_rel": items[0]["audio_rel"]}])
        self.assertEqual(self.store.list_items(project["id"])[0]["status"], "done")

    def test_config_change_invalidates_done_stages_and_downstream(self):
        """配置变更后，已完成阶段与下游必须失效重跑，不得复用旧产物。"""
        project = self.create()
        calls = []
        runner = PipelineRunner(self.store, handlers=self.fake_handlers(calls))
        first = runner.run(project["id"], ["discover", "preflight", "extract"])
        self.assertEqual(first["status"], "completed", first)
        self.assertIn("discover", calls)
        self.assertIn("preflight", calls)
        self.assertIn("extract", calls)

        # 什么都不改 → 阶段复用，不重跑。
        calls.clear()
        second = runner.run(project["id"], ["discover", "preflight", "extract"])
        self.assertEqual(calls, [], calls)
        self.assertTrue(all(stage.get("reused") for stage in second["stages"]))

        # 改配置（换 MOD 来源目录）→ 阶段与下游失效，必须重跑。
        other = self.root / "other_src"
        other.mkdir()
        self.store.update_project(project["id"], config={"mod_roots": [str(other)]})
        calls.clear()
        third = runner.run(project["id"], ["discover", "preflight", "extract"])
        self.assertIn("discover", calls)
        self.assertIn("preflight", calls)
        self.assertIn("extract", calls)
        self.assertTrue(third["invalidated"], third)
        self.assertIn("discover", third["invalidated"])

    def test_upsert_items_empty_list_clears_stage(self):
        """空扫描结果必须清空该阶段条目，不能残留上一次的旧条目。"""
        project = self.create()
        self.store.upsert_items(project["id"], "index", [
            {"item_id": "old-1", "audio_rel": "dialog/old.ogg"},
            {"item_id": "old-2", "audio_rel": "dialog/old2.ogg"},
        ])
        self.assertEqual(len(self.store.list_items(project["id"], stage="index")), 2)
        self.store.upsert_items(project["id"], "index", [])
        self.assertEqual(self.store.list_items(project["id"], stage="index"), [])

    def test_diagnostics_package_is_metadata_only_and_redacted(self):
        project = self.create({"api_key": "sk-diagnosticsecret123456"})
        secret = "sk-diagnosticsecret123456"
        raw = b"OggS-RAW-VOICE-MUST-NOT-LEAK"
        voice = self.root / "private.wav"
        voice.write_bytes(raw)
        self.store.event(project["id"], code="TEST_ERROR", level="error",
                         message="api_key=%s Authorization=Bearer abcdefghijk" % secret,
                         data={"text": "原始台词", "ref_audio": str(voice),
                               "audio_bytes": raw.decode("latin1"), "password": "hunter2"})
        exported = export_diagnostics(self.store, project["id"], self.root / "diag.zip")
        with zipfile.ZipFile(exported["path"]) as archive:
            self.assertEqual(set(archive.namelist()), {
                "manifest.json", "project.json", "items.json", "errors.json", "events.json"})
            content = b"\n".join(archive.read(name) for name in archive.namelist())
        self.assertNotIn(secret.encode(), content)
        self.assertNotIn(raw, content)
        self.assertNotIn("原始台词".encode(), content)
        self.assertNotIn(b"hunter2", content)
        import hashlib
        with zipfile.ZipFile(exported["path"]) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            for name, digest in manifest["members"].items():
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), digest)
        self.assertEqual(len(manifest["members"]), 4)

    def test_worker_dispatches_all_project_tasks_and_persists_jobs(self):
        state = worker._State()
        jobs = []

        def submit_and_wait(kind, payload):
            job_id, code = worker._submit(kind, payload)
            self.assertEqual(code, 202, (kind, code))
            deadline = time.time() + 10
            while time.time() < deadline:
                job = state.get_job(job_id)
                if job["status"] in ("done", "error", "cancelled"):
                    jobs.append(job)
                    return job
                time.sleep(0.02)
            self.fail("worker task timed out: %s" % kind)

        with patch.object(worker, "STATE", state), \
                patch.object(worker, "_get_project_store", return_value=self.store):
            created = submit_and_wait("project_create", {
                "project_id": "worker-project", "name": "worker",
                "work_root": str(self.root), "config": self.config})
            self.assertEqual(created["status"], "done", created)
            project_id = created["result"]["project"]["id"]
            scanned = submit_and_wait("project_scan", {
                "project_id": project_id, "work_root": str(self.root),
                "config": self.config})
            self.assertEqual(scanned["status"], "done", scanned)
            self.assertEqual(scanned["result"]["pipeline"]["status"], "completed")
            self.assertEqual(scanned["result"]["project"]["status"], "active")
            ran = submit_and_wait("project_run", {
                "project_id": project_id, "stages": ["discover", "preflight"]})
            self.assertEqual(ran["result"]["pipeline"]["status"], "completed")
            self.store.request_cancel(project_id)
            repaired = submit_and_wait("project_repair", {
                "project_id": project_id, "stages": ["discover"]})
            self.assertEqual(repaired["result"]["pipeline"]["repaired"][0]["status"],
                             "done")  # repair 不重置已完成阶段
            resumed = submit_and_wait("project_resume", {
                "project_id": project_id, "stages": ["discover"]})
            self.assertEqual(resumed["status"], "done", resumed)
            self.assertEqual(resumed["result"]["pipeline"]["status"], "completed")
        self.assertEqual(len(self.store.list_jobs(project_id=project_id)), 5)
        restored = worker._State()
        restored.restore_jobs(self.store)
        self.assertEqual(restored.get_job("000001")["status"], "done")
        self.assertEqual(restored.get_job("000005")["result"]["project"]["id"], project_id)
        self.assertEqual(restored._next_id, 5)
        for kind in ("scan", "extract", "text", "tts", "pack"):
            self.assertTrue(protocol.job_supported(kind))

    def test_worker_process_restart_recovers_database_job_query(self):
        db = self.root / "restart.sqlite3"
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(CORE)

        def start():
            process = subprocess.Popen(
                [sys.executable, "-m", "stalker_voice_core.worker", "--port", "0",
                 "--project-db", str(db)], cwd=str(CORE), env=environment,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
            line = process.stdout.readline().strip()
            handshake = protocol.parse_handshake(line)
            return process, "http://127.0.0.1:%d" % handshake["port"]

        def stop(process, base):
            try:
                post(base, "/shutdown")
                process.wait(timeout=5)
            finally:
                if process.stdout:
                    process.stdout.close()
                if process.stderr:
                    process.stderr.close()

        def post(base, path, payload=None):
            request = urllib.request.Request(
                base + path, data=json.dumps(payload or {}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read().decode("utf-8"))

        def wait(base, job_id):
            deadline = time.time() + 10
            while time.time() < deadline:
                with urllib.request.urlopen(base + "/job/" + job_id, timeout=5) as response:
                    job = json.loads(response.read().decode("utf-8"))["job"]
                if job["status"] in ("done", "error", "cancelled"):
                    return job
                time.sleep(0.03)
            self.fail("subprocess job timed out")

        process, base = start()
        try:
            created = post(base, "/job", {"kind": "project_create", "payload": {
                "project_id": "restart-project", "work_root": str(self.root),
                "config": self.config}})
            job = wait(base, created["job_id"])
            self.assertEqual(job["status"], "done", job)
            old_id = created["job_id"]
            # 模拟旧 worker 在任务执行中崩溃：数据库留下 running 状态。
            with contextlib.closing(sqlite3.connect(db)) as connection:
                with connection:
                    connection.execute("UPDATE jobs SET status='running' WHERE id=?", (old_id,))
        finally:
            stop(process, base)
        process, base = start()
        try:
            with urllib.request.urlopen(base + "/job/" + old_id, timeout=5) as response:
                recovered = json.loads(response.read().decode("utf-8"))["job"]
            self.assertEqual(recovered["status"], "interrupted")
            resumed = post(base, "/job", {"kind": "project_resume", "payload": {
                "project_id": "restart-project", "stages": ["discover", "preflight"]}})
            job = wait(base, resumed["job_id"])
            self.assertEqual(job["status"], "done", job)
            self.assertEqual(job["result"]["pipeline"]["status"], "completed")
        finally:
            stop(process, base)


if __name__ == "__main__":
    unittest.main(verbosity=2)
