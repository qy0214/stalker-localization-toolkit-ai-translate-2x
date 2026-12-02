# -*- coding: utf-8 -*-
"""语音工坊 worker 进程（M3）。

职责边界（硬约束，来自宿主插件纪律）：
  * torch / ASR / TTS 等重运行时只允许活在**本进程**，插件宿主进程永不 import；
  * 只监听 127.0.0.1；文本链与组包路径受 work_root/游戏根约束；
  * 已实现握手、心跳、scan/extract/text/tts/pack 与持久化项目流水线；
    未知任务显式报错。重启不自动执行 ASR/TTS，由 project_resume 显式恢复。

跑法：
    python -m stalker_voice_core.worker --port 0
  port=0 表示由操作系统分配临时端口；握手行打到 stdout 供插件读取。

HTTP 面（全部 JSON）：
    GET  /health            心跳与进程状态
    POST /job               提交任务 {"kind": "echo", "payload": ...}
    GET  /job/<id>          查询任务状态
    POST /shutdown          优雅退出
"""

import argparse
import json
import os
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from stalker_voice_core import __version__
    from stalker_voice_core import protocol
else:
    from . import __version__
    from . import protocol


class _State(object):
    """worker 全局状态：无锁化到最小面（beat 用 GIL 原子读写的 float）。"""

    def __init__(self):
        self.started = time.time()
        self.beat = time.time()
        self.jobs = {}           # id -> dict(kind/status/result/error/times)
        self.jobs_lock = threading.RLock()
        self.cancel_events = {}
        self._next_id = 0

    def touch_beat(self):
        self.beat = time.time()

    def beat_age(self):
        return round(time.time() - self.beat, 3)

    def uptime(self):
        return round(time.time() - self.started, 3)

    def new_job(self, kind, payload, store=None):
        from stalker_voice_core.diagnostics import sanitize
        safe_payload = sanitize(payload or {})
        with self.jobs_lock:
            self._next_id += 1
            job_id = "%06d" % self._next_id
            if store is not None:
                store.create_job(job_id, kind, safe_payload,
                                 project_id=safe_payload.get("project_id"))
            self.jobs[job_id] = {
                "kind": kind, "status": "queued", "result": None,
                "error": None, "created": time.time(),
                "payload": safe_payload,
            }
            self.cancel_events[job_id] = threading.Event()
        return job_id

    def restore_jobs(self, store, limit=1000):
        """从项目库恢复任务查询面；恢复任务保持 interrupted，不自动执行。"""
        rows = store.list_jobs(limit=limit)
        with self.jobs_lock:
            for row in reversed(rows):
                job_id = row["id"]
                if not str(job_id).isdigit():
                    continue
                self._next_id = max(self._next_id, int(job_id))
                self.jobs[job_id] = {
                    "kind": row["kind"], "status": row["status"],
                    "result": row.get("result"), "error": row.get("error"),
                    "created": row["created_at"], "payload": row.get("payload") or {},
                    "persistent": True,
                }
                self.cancel_events[job_id] = threading.Event()
        return len(rows)

    def cancel_job(self, job_id):
        with self.jobs_lock:
            event = self.cancel_events.get(job_id)
            job = self.jobs.get(job_id)
            if event is not None:
                event.set()
            if job is not None and job["status"] == "queued":
                job["status"] = "cancelled"
                job["error"] = "cancelled before start"
            store = None
            if job is not None and job.get("persistent"):
                try:
                    store = _get_project_store(job.get("payload") or {})
                    store.update_job(job_id, job["status"], result=job.get("result"),
                                     error=job.get("error"))
                    if job.get("payload", {}).get("project_id") and \
                            job["status"] != "done":
                        store.request_cancel(job["payload"]["project_id"])
                except Exception as exc:
                    print("worker.cancel_job 写库失败: %s" % exc,
                          file=sys.stderr)
            return job is not None

    def set_status(self, job_id, status, result=None, error=None):
        from stalker_voice_core.diagnostics import sanitize
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if job is not None:
                job["status"] = status
                job["result"] = sanitize(result)
                job["error"] = sanitize(error)
                if job.get("persistent"):
                    try:
                        _get_project_store(job.get("payload") or {}).update_job(
                            job_id, status, result=job.get("result"), error=job.get("error"))
                    except Exception as exc:
                        print("worker.set_status 写库失败: %s" % exc,
                              file=sys.stderr)

    def get_job(self, job_id):
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            return dict(job) if job is not None else None


STATE = _State()
_PROJECT_STORES = {}
_PROJECT_STORES_LOCK = threading.Lock()


def _get_project_store(payload):
    """按数据库路径缓存项目库；测试与宿主可用 payload.db_path 隔离。"""
    from stalker_voice_core.project import ProjectStore, default_database_path
    path = str((payload or {}).get("db_path") or default_database_path())
    key = os.path.normcase(os.path.abspath(path))
    with _PROJECT_STORES_LOCK:
        store = _PROJECT_STORES.get(key)
        if store is None:
            store = ProjectStore(path)
            _PROJECT_STORES[key] = store
        return store


def recover_project_store(store=None):
    """进程启动恢复点：只回收状态，不自动排队或运行模型阶段。"""
    store = store or _get_project_store({})
    recovered = store.recover_interrupted(job_stale_after=0)
    STATE.restore_jobs(store)
    return recovered


def _project_payload(job_id, payload):
    from stalker_voice_core.pipeline import PipelineRunner
    from stalker_voice_core.project import ProjectError
    p = dict(payload or {})
    store = _get_project_store(p)
    kind = STATE.get_job(job_id)["kind"]
    STATE.set_status(job_id, "running")
    if kind == "project_create":
        project = store.create_project(
            p.get("name") or p.get("project_id") or "语音项目",
            config=p.get("config"), work_root=p.get("work_root"),
            project_id=p.get("project_id"))
        result = {"project": project, "pipeline": None}
    else:
        project_id = str(p.get("project_id") or "").strip()
        if not project_id:
            raise ProjectError("PROJECT_NOT_FOUND", "project_id 不能为空")
        if kind == "project_scan":
            try:
                project = store.load_project(project_id)
            except ProjectError:
                project = store.create_project(
                    p.get("name") or project_id, config=p.get("config"),
                    work_root=p.get("work_root"), project_id=project_id)
        else:
            project = store.load_project(project_id)
        from stalker_voice_core.pipeline import STAGE_ORDER
        store.init_stages(project_id, STAGE_ORDER)
        if p.get("config"):
            store.update_project(project_id, config=p["config"])
        if kind == "project_scan":
            pipeline = PipelineRunner(store).run(project_id, stages=["discover", "preflight"])
        elif kind == "project_run":
            pipeline = PipelineRunner(store).run(project_id, stages=p.get("stages"))
        elif kind == "project_repair":
            names = p.get("stages")
            if not names:
                names = [row["name"] for row in store.list_stages(project_id)
                         if row["status"] in ("failed", "cancelled", "blocked")
                         or row.get("error_code") == "INTERRUPTED"]
            repaired = [store.repair_stage(project_id, name) for name in names]
            pipeline = {"repaired": repaired}
        else:  # project_resume
            names = p.get("stages")
            if not names:
                names = [row["name"] for row in store.list_stages(project_id)
                         if row["status"] != "done"]
            for name in names:
                row = store.get_stage(project_id, name)
                if row["status"] in ("failed", "cancelled", "blocked") \
                        or row.get("error_code") == "INTERRUPTED":
                    store.repair_stage(project_id, name)
            store.resume_project(project_id)
            pipeline = PipelineRunner(store).run(project_id, stages=names)
        result = {"project": store.load_project(project_id), "pipeline": pipeline}
    store.link_job_project(job_id, result["project"]["id"])
    STATE.set_status(job_id, "done", result=result)
    return result


def _run_echo(job_id, payload):
    """echo：把 payload 原样带回，附带一个小的回环证明。"""
    STATE.set_status(job_id, "running")
    STATE.set_status(job_id, "done", result={
        "echo": payload,
        "worker_pid": os.getpid(),
        "beat_age": STATE.beat_age(),
    })


def _set_progress(job_id, done, total, note=None):
    """进度写进任务 dict（读侧经 GET /job/<id> 可见）。"""
    with STATE.jobs_lock:
        job = STATE.jobs.get(job_id)
        if job is not None:
            job["progress"] = {"done": done, "total": total,
                               "note": note or ""}


def _run_scan(job_id, payload):
    """scan：游戏根体检 + 已有语音枚举 + 待解包存档清单。只读。"""
    STATE.set_status(job_id, "running")
    from stalker_voice_core import audio
    game_root = str((payload or {}).get("game_root") or "").strip()
    voice_src = (payload or {}).get("voice_src_root") or None
    if not game_root or not os.path.isdir(game_root):
        STATE.set_status(job_id, "error",
                         error="game_root 无效：%r" % game_root)
        return
    _set_progress(job_id, 1, 2, "survey+enumerate")
    result = audio.scan_voice_sources(game_root, voice_src)
    _set_progress(job_id, 2, 2, "done")
    STATE.set_status(job_id, "done", result=result)


def _within(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def _run_text(job_id, payload):
    """text：音频 manifest + 可插拔 ASR，逐条落盘、支持断点续跑。"""
    STATE.set_status(job_id, "running")
    from stalker_voice_core.asr import build_provider
    from stalker_voice_core.text import transcribe_manifest
    p = payload or {}
    audio_root = str(p.get("audio_root") or "").strip()
    manifest_file = str(p.get("manifest_file") or "").strip()
    if not audio_root or not os.path.isdir(audio_root):
        STATE.set_status(job_id, "error", error="audio_root 无效")
        return
    if not manifest_file:
        STATE.set_status(job_id, "error", error="manifest_file 无效")
        return
    work_root = str(p.get("work_root") or os.path.dirname(audio_root)).strip()
    if not _within(audio_root, work_root) or not _within(manifest_file, work_root):
        STATE.set_status(job_id, "error", error="文本链路径超出 work_root")
        return
    if p.get("asr_model"):
        os.environ["STALKER_VOICE_ASR_MODEL"] = str(p["asr_model"])
    if p.get("asr_provider"):
        os.environ["STALKER_VOICE_ASR_PROVIDER"] = str(p["asr_provider"])
    if p.get("asr_compute_type"):
        os.environ["STALKER_VOICE_ASR_COMPUTE_TYPE"] = str(p["asr_compute_type"])
    if p.get("asr_device"):
        os.environ["STALKER_VOICE_ASR_DEVICE"] = str(p["asr_device"])
    provider = build_provider()
    cancel = STATE.cancel_events.get(job_id, threading.Event())

    def progress(done, total, note):
        _set_progress(job_id, done, total, "text:%s" % note)

    result = transcribe_manifest(
        audio_root, manifest_file, provider,
        language=str(p.get("language") or "").strip() or None,
        cancel=cancel, progress=progress,
        provider_factory=build_provider)
    STATE.set_status(job_id, "cancelled" if result["cancelled"] else "done",
                     result=result)


def _run_translate(job_id, payload):
    """translate：共享运行时翻译台词 manifest，不在此启动 TTS。"""
    STATE.set_status(job_id, "running")
    from stalker_voice_core.translate import translate_manifest
    p = payload or {}
    manifest_file = str(p.get("manifest_file") or "").strip()
    output_file = str(p.get("translated_manifest_file") or "").strip()
    if not manifest_file or not os.path.isfile(manifest_file):
        STATE.set_status(job_id, "error", error="manifest_file 无效")
        return
    if not output_file:
        output_file = os.path.join(os.path.dirname(manifest_file), "translated_manifest.json")
    work_root = str(p.get("work_root") or os.path.dirname(manifest_file)).strip()
    if not _within(manifest_file, work_root) or not _within(output_file, work_root):
        STATE.set_status(job_id, "error", error="翻译路径超出 work_root")
        return
    if os.path.abspath(manifest_file) == os.path.abspath(output_file):
        STATE.set_status(job_id, "error", error="翻译输出不能覆盖输入 manifest")
        return
    unwritable = _check_output_writable(Path(output_file).parent)
    if unwritable:
        STATE.set_status(job_id, "error", error=unwritable)
        return
    cancel = STATE.cancel_events.get(job_id, threading.Event())

    def progress(done, total, note):
        _set_progress(job_id, done, total, "translate:%s" % note)

    result = translate_manifest(
        manifest_file, output_file, settings=p.get("translate") or p,
        cancel=cancel, progress=progress)
    STATE.set_status(job_id, "cancelled" if result["cancelled"] else "done",
                     result=result)


def _run_extract(job_id, payload):
    """extract：xrkit 引擎把存档里的 sounds 树解进 VOICE_SRC。"""
    STATE.set_status(job_id, "running")
    from stalker_voice_core import extract
    p = payload or {}
    game_root = str(p.get("game_root") or "").strip()
    out_dir = str(p.get("out_dir") or "").strip()
    prefix = str(p.get("prefix") or "sounds")
    archives = p.get("archives")  # [(path, source_name)]；缺省=体检出的全部
    if not out_dir:
        STATE.set_status(job_id, "error", error="out_dir 无效")
        return
    work_root = str(p.get("work_root") or game_root or
                    os.path.dirname(out_dir)).strip()
    if not work_root or not _within(out_dir, work_root):
        STATE.set_status(job_id, "error", error="解包输出超出 work_root")
        return
    if not archives:
        if not game_root or not os.path.isdir(game_root):
            STATE.set_status(job_id, "error",
                             error="未指定 archives 且 game_root 无效")
            return
        archives = extract.find_archives(game_root)
    if not archives:
        STATE.set_status(job_id, "done", result={
            "results": [], "note": "没有可解包的存档"})
        return

    cancel = STATE.cancel_events.get(job_id, threading.Event())

    def progress(done, total):
        _set_progress(job_id, done, total, "extract")

    results = []
    cancelled = False
    n_total = len(archives)
    for i, (path, name) in enumerate(archives, 1):
        if cancel.is_set():
            cancelled = True
            break
        _set_progress(job_id, i, n_total, "extract:%s" % name)
        results.append(extract.extract_archive(
            path, out_dir, prefix=prefix, progress=progress,
            cancel=cancel, source_name=name))
    STATE.set_status(job_id, "cancelled" if cancelled else "done", result={
        "results": results,
        "extracted_total": sum(r["extracted"] for r in results),
        "failed_total": sum(r["failed"] for r in results),
        "cancelled": cancelled,
    })


def _run_pack(job_id, payload):
    """pack：WAV 转 OGG，输出 MODS/ZH_Voice_* 与时长 manifest。"""
    STATE.set_status(job_id, "running")
    from stalker_voice_core.pack import pack_voice_mod
    p = payload or {}
    game_root = str(p.get("game_root") or "").strip()
    wav_dir = str(p.get("wav_dir") or "").strip()
    if not game_root or not os.path.isdir(game_root):
        STATE.set_status(job_id, "error", error="game_root 无效")
        return
    if not wav_dir or not os.path.isdir(wav_dir):
        STATE.set_status(job_id, "error", error="wav_dir 无效")
        return
    unwritable = _check_output_writable(Path(game_root) / "MODS")
    if unwritable:
        STATE.set_status(job_id, "error", error=unwritable)
        return
    orig_root = str(p.get("orig_root") or "").strip() or None
    if orig_root and not _within(orig_root, game_root):
        STATE.set_status(job_id, "error", error="orig_root 超出游戏根目录")
        return
    ffmpeg = p.get("ffmpeg") or os.environ.get("STALKER_VOICE_FFMPEG") \
        or shutil.which("ffmpeg")
    ffprobe = p.get("ffprobe") or os.environ.get("STALKER_VOICE_FFPROBE") \
        or shutil.which("ffprobe")
    if not ffmpeg:
        STATE.set_status(job_id, "error", error="未找到 ffmpeg")
        return
    cancel = STATE.cancel_events.get(job_id, threading.Event())

    def progress(done, total, note):
        _set_progress(job_id, done, total, "pack:%s" % note)

    result = pack_voice_mod(
        wav_dir, game_root, str(p.get("mod_name") or "").strip(),
        ffmpeg=ffmpeg, ffprobe=ffprobe, orig_root=orig_root,
        cancel=cancel, progress=progress)
    STATE.set_status(job_id, "cancelled" if result["cancelled"] else "done",
                     result=result)


def _run_tts(job_id, payload):
    """tts：按台词 manifest 与角色参考音批量合成 WAV。"""
    STATE.set_status(job_id, "running")
    from stalker_voice_core.tts import build_provider, synthesize_manifest
    p = payload or {}
    manifest_file = str(p.get("manifest_file") or "").strip()
    wav_dir = str(p.get("wav_dir") or "").strip()
    refs_dir = str(p.get("refs_dir") or "").strip()
    auto_reference = bool(p.get("auto_reference") or p.get("tts_auto_reference"))
    audio_root = str(p.get("audio_root") or "").strip()
    if not manifest_file or not os.path.isfile(manifest_file):
        STATE.set_status(job_id, "error", error="manifest_file 无效")
        return
    if not wav_dir:
        STATE.set_status(job_id, "error", error="wav_dir 无效")
        return
    unwritable = _check_output_writable(wav_dir)
    if unwritable:
        STATE.set_status(job_id, "error", error=unwritable)
        return
    if not auto_reference and (not refs_dir or not os.path.isdir(refs_dir)):
        STATE.set_status(job_id, "error", error="refs_dir 无效")
        return
    if refs_dir and not os.path.isdir(refs_dir):
        STATE.set_status(job_id, "error", error="refs_dir 无效")
        return
    work_root = str(p.get("work_root") or os.path.dirname(manifest_file)).strip()
    if not _within(manifest_file, work_root) or not _within(wav_dir, work_root):
        STATE.set_status(job_id, "error", error="TTS 路径超出 work_root")
        return
    if audio_root and (not os.path.isdir(audio_root)
                       or not _within(audio_root, work_root)):
        STATE.set_status(job_id, "error", error="audio_root 无效")
        return
    if p.get("tts_model"):
        os.environ["STALKER_VOICE_TTS_MODEL"] = str(p["tts_model"])
    if p.get("tts_provider"):
        os.environ["STALKER_VOICE_TTS_PROVIDER"] = str(p["tts_provider"])
    if p.get("tts_device"):
        os.environ["STALKER_VOICE_TTS_DEVICE"] = str(p["tts_device"])
    if p.get("tts_dtype"):
        os.environ["STALKER_VOICE_TTS_DTYPE"] = str(p["tts_dtype"])
    provider = build_provider()
    cancel = STATE.cancel_events.get(job_id, threading.Event())

    def progress(done, total, note):
        _set_progress(job_id, done, total, "tts:%s" % note)

    result = synthesize_manifest(
        manifest_file, wav_dir, refs_dir, provider,
        language=str(p.get("language") or "Chinese"),
        x_vector_only_mode=bool(p.get("x_vector_only_mode", False)),
        auto_reference=auto_reference, audio_root=audio_root or None,
        cancel=cancel, progress=progress)
    preview = None
    if not result.get("cancelled") and p.get("preview_enabled"):
        preview = _publish_preview_if_due(
            job_id, wav_dir, p.get("game_root"),
            str(p.get("mod_name") or "ZH_Voice"), p)
    result["preview"] = preview
    STATE.set_status(job_id, "cancelled" if result["cancelled"] else "done",
                     result=result)


def _publish_preview_if_due(job_id, wav_dir, game_root, mod_name, payload):
    """TTS 完成后的增量预览节拍判定与发布（计划 #94/#95）。

    与 pipeline 的 coordinator 共用 should_publish_preview 判定；
    预览失败只记错误，不把 TTS 任务判失败。
    """
    from stalker_voice_core.pack import should_publish_preview, pack_incremental
    p = payload or {}
    try:
        interval = int(p.get("preview_interval") or 100)
    except (TypeError, ValueError):
        interval = 100
    if not game_root or not os.path.isdir(game_root):
        return None
    index_path = Path(wav_dir) / "_index.csv"
    if not should_publish_preview(index_path, game_root, mod_name, interval):
        return None
    try:
        result = pack_incremental(
            wav_dir, game_root, mod_name,
            ffmpeg=p.get("ffmpeg") or os.environ.get("STALKER_VOICE_FFMPEG")
            or shutil.which("ffmpeg"),
            ffprobe=p.get("ffprobe") or os.environ.get("STALKER_VOICE_FFPROBE")
            or shutil.which("ffprobe"),
            orig_root=p.get("orig_root"),
            preview_mode=str(p.get("preview_mode") or "latest"),
            snapshot_keep=int(p.get("preview_snapshot_keep") or 3),
            make_zip=bool(p.get("preview_make_zip", True)),
            min_free_bytes=int(p.get("preview_min_free_bytes") or 0),
            preview_meta={"total_groups": p.get("preview_total_groups")})
        preview = result.get("preview") or {}
        return preview or None
    except Exception as exc:
        return {"error": "%s: %s" % (type(exc).__name__, exc)}


def _run_preview_pack(job_id, payload):
    """preview_pack：手动发布一次增量预览（节拍判定通过才真正编码）。"""
    STATE.set_status(job_id, "running")
    from stalker_voice_core.pack import pack_incremental
    p = payload or {}
    game_root = str(p.get("game_root") or "").strip()
    wav_dir = str(p.get("wav_dir") or "").strip()
    mod_name = str(p.get("mod_name") or "").strip() or "ZH_Voice"
    if not game_root or not os.path.isdir(game_root):
        STATE.set_status(job_id, "error", error="game_root 无效")
        return
    if not wav_dir or not os.path.isdir(wav_dir):
        STATE.set_status(job_id, "error", error="wav_dir 无效")
        return
    try:
        result = pack_incremental(
            wav_dir, game_root, mod_name,
            ffmpeg=p.get("ffmpeg") or os.environ.get("STALKER_VOICE_FFMPEG")
            or shutil.which("ffmpeg"),
            ffprobe=p.get("ffprobe") or os.environ.get("STALKER_VOICE_FFPROBE")
            or shutil.which("ffprobe"),
            orig_root=p.get("orig_root"),
            preview_mode=str(p.get("preview_mode") or "latest"),
            snapshot_keep=int(p.get("preview_snapshot_keep") or 3),
            make_zip=bool(p.get("preview_make_zip", True)),
            min_free_bytes=int(p.get("preview_min_free_bytes") or 0),
            preview_meta={"total_groups": p.get("preview_total_groups")},
            cancel=STATE.cancel_events.get(job_id, threading.Event()))
        preview = result.get("preview") or {}
        if result.get("cancelled"):
            STATE.set_status(job_id, "cancelled", result=result)
        elif preview.get("packed_groups") is None:
            STATE.set_status(job_id, "error", error="预览发布失败")
        else:
            STATE.set_status(job_id, "done", result=preview)
    except Exception as exc:
        STATE.set_status(job_id, "error",
                         error="预览发布失败：%s: %s" % (type(exc).__name__, exc))


def _run_setup_scan(job_id, payload):
    STATE.set_status(job_id, "running")
    from stalker_voice_core.setup import scan_environment
    result = scan_environment(sys.executable)
    STATE.set_status(job_id, "done", result=result)


def _run_setup_probe(job_id, payload):
    STATE.set_status(job_id, "running")
    from stalker_voice_core.setup import (
        probe_model_sources, probe_pip_sources, probe_torch_cuda_sources,
        summarize_source_probes)
    groups = {
        "model": probe_model_sources("Qwen/Qwen3-TTS-12Hz-0.6B-Base"),
        "pip": probe_pip_sources(),
        "cuda": probe_torch_cuda_sources("cu128"),
    }
    result = {**groups, "summary": summarize_source_probes(groups)}
    STATE.set_status(job_id, "done", result=result)


def _run_setup_deps(job_id, payload):
    STATE.set_status(job_id, "running")
    from stalker_voice_core.setup import (
        install_dependencies, install_torch_cuda, scan_environment)
    cancel = STATE.cancel_events.get(job_id, threading.Event())

    def progress(row):
        note = row.get("line") or row.get("source") or "安装依赖"
        _set_progress(job_id, 0, 1, str(note)[-300:])

    environment = scan_environment(sys.executable)
    if environment.get("gpu") and not environment.get("torch", {}).get("cuda"):
        install_torch_cuda(sys.executable, progress=progress, cancel=cancel)
    result = install_dependencies(
        sys.executable, progress=progress, cancel=cancel)
    _set_progress(job_id, 1, 1, "依赖安装完成")
    STATE.set_status(job_id, "done", result=result)


def _run_setup_model(job_id, payload):
    STATE.set_status(job_id, "running")
    from stalker_voice_core.setup import download_model
    p = payload or {}
    root = str(p.get("root") or "").strip()
    if not root:
        STATE.set_status(job_id, "error", error="模型目录不能为空")
        return
    destination = Path(root).expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    cancel = STATE.cancel_events.get(job_id, threading.Event())
    preferred = p.get("source_order") or None

    def progress(row):
        if row.get("phase") == "model":
            _set_progress(job_id, int(row.get("done") or 0),
                          int(row.get("total") or 0), str(row.get("file") or ""))
        else:
            _set_progress(job_id, 0, 0, "%s %s" % (
                row.get("source", ""), row.get("file", "")))

    tts_dir = destination / "Qwen3-TTS-12Hz-0.6B-Base"
    asr_dir = destination / "faster-whisper-small"
    download_model("Qwen/Qwen3-TTS-12Hz-0.6B-Base", tts_dir,
                   source_order=preferred, progress=progress, cancel=cancel)
    download_model("Systran/faster-whisper-small", asr_dir,
                   source_order=preferred, progress=progress, cancel=cancel)
    os.environ["STALKER_VOICE_TTS_MODEL"] = str(tts_dir)
    os.environ["STALKER_VOICE_ASR_MODEL"] = str(asr_dir)
    STATE.set_status(job_id, "done", result={
        "root": str(destination), "tts_model": str(tts_dir),
        "asr_model": str(asr_dir),
    })


def _run_setup_translate_preflight(job_id, payload):
    STATE.set_status(job_id, "running")
    from stalker_voice_core.setup import preflight_translation_model
    STATE.set_status(job_id, "done", result=preflight_translation_model(payload or {}))


def _run_setup_translate_model(job_id, payload):
    STATE.set_status(job_id, "running")
    from stalker_voice_core.setup import download_translation_model
    cancel = STATE.cancel_events.get(job_id, threading.Event())

    def progress(row):
        note = row.get("file") or row.get("source") or "翻译模型"
        _set_progress(job_id, int(row.get("done") or 0),
                      int(row.get("total") or 0), str(note)[-300:])

    result = download_translation_model(
        payload or {}, progress=progress, cancel=cancel)
    STATE.set_status(job_id, "done", result=result)


def _check_output_writable(path):
    """任务入口预检输出目录写权限（0.3.7）。

    只读盘/网络盘无写权限时，checkpoint 与 manifest 写入会在任务中途抛
    PermissionError，既让任务失败又可能丢失已完成进度。这里提前明确拒绝。
    """
    target = Path(path)
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / (".zhv_write_test_%d" % os.getpid())
        with open(probe, "wb") as handle:
            handle.write(b"t")
        probe.unlink()
        return None
    except (OSError, ValueError):
        return "OUTPUT_DIR_NOT_WRITABLE"


def _dispatch(job_id, kind, payload):
    # 0.3.7：queued 阶段被取消的作业不得再启动任务线程覆盖 cancelled 状态。
    job = STATE.get_job(job_id)
    if job is not None and job["status"] == "cancelled":
        return
    try:
        if kind == "echo":
            _run_echo(job_id, payload)
        elif kind == "scan":
            _run_scan(job_id, payload)
        elif kind == "extract":
            _run_extract(job_id, payload)
        elif kind == "text":
            _run_text(job_id, payload)
        elif kind == "translate":
            _run_translate(job_id, payload)
        elif kind == "pack":
            _run_pack(job_id, payload)
        elif kind == "tts":
            _run_tts(job_id, payload)
        elif kind == "preview_pack":
            _run_preview_pack(job_id, payload)
        elif kind == "setup_scan":
            _run_setup_scan(job_id, payload)
        elif kind == "setup_probe":
            _run_setup_probe(job_id, payload)
        elif kind == "setup_deps":
            _run_setup_deps(job_id, payload)
        elif kind == "setup_model":
            _run_setup_model(job_id, payload)
        elif kind == "setup_translate_preflight":
            _run_setup_translate_preflight(job_id, payload)
        elif kind == "setup_translate_model":
            _run_setup_translate_model(job_id, payload)
        elif kind in protocol.PROJECT_JOB_KINDS:
            _project_payload(job_id, payload)
        else:  # protocol.job_supported 已在上游挡过；这里只兜底
            STATE.set_status(job_id, "error", error="unknown kind %r" % kind)
    except Exception as exc:  # 任务线程兜底：worker 绝不因任务崩进程
        STATE.set_status(job_id, "error", error="%s: %s"
                         % (type(exc).__name__, exc))


def _submit(kind, payload):
    """提交任务；返回 (job_id, http_status)。"""
    if not protocol.job_supported(kind):
        return None, 501
    store = None
    if kind in protocol.PROJECT_JOB_KINDS:
        try:
            store = _get_project_store(payload)
            payload = dict(payload or {})
            payload["project_id"] = payload.get("project_id")
            with STATE.jobs_lock:
                job_id = "%06d" % store.next_job_id()
                job_id = STATE.new_job(kind, payload, store=store)
                STATE.jobs[job_id]["persistent"] = True
        except Exception:
            return None, 400
    else:
        job_id = STATE.new_job(kind, payload)
    threading.Thread(target=_dispatch, args=(job_id, kind, payload),
                     daemon=True).start()
    return job_id, 202


class _Handler(BaseHTTPRequestHandler):
    server_version = "stalker_voice_core/" + __version__

    # ---- 基础设施 -------------------------------------------------------
    def log_message(self, fmt, *args):  # 静默默认访问日志（stderr 只留异常）
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 4 * 1024 * 1024:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # ---- 路由 -----------------------------------------------------------
    def do_GET(self):
        STATE.touch_beat()
        if self.path == "/health":
            self._send(200, {
                "ok": True, "service": protocol.SERVICE_NAME,
                "version": __version__, "pid": os.getpid(),
                "uptime_sec": STATE.uptime(), "beat_age_sec": STATE.beat_age(),
                "jobs_open": sum(1 for j in STATE.jobs.values()
                                 if j["status"] in ("queued", "running")),
            })
            return
        if self.path.startswith("/job/"):
            job = STATE.get_job(self.path[len("/job/"):].strip("/"))
            if job is None:
                self._send(404, {"ok": False, "error": "no such job"})
            else:
                self._send(200, {"ok": True, "job": job})
            return
        self._send(404, {"ok": False, "error": "unknown path"})

    def do_POST(self):
        STATE.touch_beat()
        body = self._body()
        if self.path == "/shutdown":
            self._send(200, {"ok": True, "bye": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if self.path.startswith("/job/") and self.path.endswith("/cancel"):
            job_id = self.path[len("/job/"):-len("/cancel")]
            if STATE.cancel_job(job_id):
                self._send(200, {"ok": True, "job_id": job_id,
                                 "message": "cancel requested"})
            else:
                self._send(404, {"ok": False, "error": "no such job"})
            return
        if self.path == "/job":
            kind = str(body.get("kind") or "")
            if kind not in protocol.JOB_KINDS:
                self._send(400, {"ok": False, "error": "missing/unknown kind"})
                return
            if not protocol.job_supported(kind):
                self._send(501, {
                    "ok": False,
                    "error": "kind %r 预留未实现（骨架版）" % kind,
                })
                return
            job_id, code = _submit(kind, body.get("payload"))
            self._send(code, {"ok": True, "job_id": job_id})
            return
        self._send(404, {"ok": False, "error": "unknown path"})


def _heartbeat_loop():
    """独立心跳线程：即使没有任何请求，beat 也在走——插件可据此区分
    “进程假死”与“空闲”。"""
    while True:
        STATE.touch_beat()
        time.sleep(protocol.HEARTBEAT_SEC)


def _extend_dll_search():
    """在线路径的 GPU 依赖 DLL 搜索：ctranslate2（CUDA12 构建）需要
    cublas64_12.dll——在线安装来自 torch CUDA wheel（torch/lib）或
    nvidia-* pip 包（site-packages/nvidia/*/lib）。不设置会在真实
    转写时崩溃（与离线包 bin/cuda 同一问题，见 2026-12-01 修复）。"""
    candidates = []
    for site in (__import__("site").getsitepackages()
                 + [os.path.dirname(os.__file__)]):
        base = Path(site)
        candidates.append(base / "torch" / "lib")
        nvidia = base / "nvidia"
        if nvidia.is_dir():
            candidates.extend(sorted(d for d in nvidia.glob("*/lib") if d.is_dir()))
    added = 0
    for d in candidates:
        if d.is_dir() and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(str(d))
                added += 1
            except OSError:
                pass
        if d.is_dir():
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
    if added:
        print("worker: %d 个 DLL 目录已加入搜索路径" % added, flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="stalker_voice_core worker")
    ap.add_argument("--port", type=int, default=0,
                    help="监听端口；0=系统分配临时端口")
    ap.add_argument("--project-db", default=None,
                    help="项目 SQLite 路径；默认 STALKER_VOICE_PROJECT_DB/用户数据目录")
    args = ap.parse_args(argv)
    if args.project_db:
        os.environ["STALKER_VOICE_PROJECT_DB"] = args.project_db
    _extend_dll_search()
    try:
        recover_project_store()
    except Exception as exc:
        print("project recovery failed: %s: %s" % (type(exc).__name__, exc),
              file=sys.stderr, flush=True)

    # stdout 只留给握手行；访问日志已静默，异常走 stderr。
    server = ThreadingHTTPServer(("127.0.0.1", args.port), _Handler)
    sys.stdout.write(protocol.handshake_line(os.getpid(),
                                             server.server_address[1],
                                             __version__))
    sys.stdout.flush()
    threading.Thread(target=_heartbeat_loop, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
