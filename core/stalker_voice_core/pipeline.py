# -*- coding: utf-8 -*-
"""zh_voice P0 项目阶段流水线。

每个阶段都有上游、输入产物和输出产物门禁。执行结果只有在产物门禁通过后才
原子提交为 done；失败、取消和中断保留项目库状态。``translate`` 已接入共享
翻译运行时与译文硬闸门；``archive`` 仍未实现，保持明确 blocked。
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .diagnostics import (
    CANCELLED, GATE_INPUT_MISSING, GATE_OUTPUT_INVALID, INVALID_ARTIFACT,
    PATH_OUTSIDE_ROOT, STAGE_FAILED, STAGE_NOT_IMPLEMENTED,
)
from .project import ProjectError, StageBusy

STAGE_ORDER = (
    "discover", "preflight", "extract", "index", "text", "translate",
    "tts", "pack", "validate", "archive",
)


def _downstream_map():
    """阶段 -> 直接下游阶段集合，用于失效级联。"""
    mapping: dict[str, set] = {name: set() for name in STAGE_ORDER}
    for name, definition in DEFINITIONS.items():
        for parent in definition.requires:
            mapping.setdefault(parent, set()).add(name)
    return mapping


class StageCancelled(Exception):
    pass


class PipelineFailure(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data or {}


@dataclass(frozen=True)
class StageDefinition:
    name: str
    requires: tuple = ()
    inputs: tuple = ()
    outputs: tuple = ()
    implemented: bool = True
    description: str = ""


@dataclass
class StageContext:
    store: object
    project: dict
    config: dict
    inputs: dict
    cancel: threading.Event
    progress: object = None
    heartbeat: object = None

    def check_cancel(self):
        if self.cancel.is_set():
            raise StageCancelled()

    def report(self, done, total, note=""):
        self.check_cancel()
        if self.progress:
            self.progress(done, total, note)


@dataclass
class PipelineResult:
    project_id: str
    status: str
    stages: list = field(default_factory=list)
    blocked: list = field(default_factory=list)
    cancelled: bool = False
    invalidated: list = field(default_factory=list)

    def as_dict(self):
        return {"project_id": self.project_id, "status": self.status,
                "stages": self.stages, "blocked": self.blocked,
                "cancelled": self.cancelled, "invalidated": self.invalidated}


DEFINITIONS = {
    "discover": StageDefinition(
        "discover", outputs=("archives", "game_root", "work_root"),
        description="只读扫描游戏根与既有语音来源"),
    "preflight": StageDefinition(
        "preflight", requires=("discover",), inputs=("archives",),
        outputs=("archives", "game_root", "work_root", "voice_src_root"),
        description="检查路径、存档与解包引擎"),
    "extract": StageDefinition(
        "extract", requires=("preflight",), inputs=("archives", "voice_src_root"),
        outputs=("voice_src_root", "archive_results"),
        description="解包到项目独立 VOICE_SRC，不使用 NS7 工作路径"),
    "index": StageDefinition(
        "index", requires=("extract",), inputs=("voice_src_root",),
        outputs=("audio_root", "manifest_file", "item_count"),
        description="生成稳定条目 ID 与文本链 manifest 路径"),
    "text": StageDefinition(
        "text", requires=("index",), inputs=("audio_root", "manifest_file"),
        outputs=("manifest_file", "item_count", "transcribed", "failed", "pending"),
        description="复用可恢复 ASR 文本链；仅显式运行时调用"),
    "translate": StageDefinition(
        "translate", requires=("text",), inputs=("manifest_file",),
        outputs=("translated_manifest_file",),
        description="共享 llama.cpp 翻译、原文去重与译文硬闸门"),
    "tts": StageDefinition(
        "tts", requires=("translate",),
        inputs=("translated_manifest_file", "refs_dir"),
        outputs=("wav_dir", "tts_index_file"),
        description="复用 TTS 适配器；翻译门禁通过后才允许运行"),
    "pack": StageDefinition(
        "pack", requires=("tts",), inputs=("wav_dir", "tts_index_file"),
        outputs=("mod_root", "manifest_file"),
        description="转码与 JSGME 组包"),
    "validate": StageDefinition(
        "validate", requires=("pack",), inputs=("mod_root", "manifest_file"),
        outputs=("validated", "generated", "failed"),
        description="检查组包 manifest 与实际产物"),
    "archive": StageDefinition(
        "archive", requires=("validate",), inputs=("mod_root",),
        outputs=("archive_file", "archive_sha256"),
        description="全量验收后生成 ZIP 与 SHA-256"),
}


def _inside(path, roots):
    resolved = Path(path).expanduser().resolve()
    for root in roots:
        try:
            resolved.relative_to(Path(root).expanduser().resolve())
            return True
        except ValueError:
            continue
    return False


def _manifest_path(config, fallback):
    return str(config.get("manifest_file") or
               Path(config["work_root"]) / "ZH_VOICE_TEXT" / fallback)


def _write_json_artifact(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".zhv_artifact_", suffix=".tmp",
                                     dir=str(path.parent))
    os.close(fd)
    try:
        Path(temporary).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _output(result):
    if not isinstance(result, dict):
        raise PipelineFailure(GATE_OUTPUT_INVALID, "阶段处理器必须返回 dict")
    if "artifacts" in result:
        artifacts = result["artifacts"]
    else:
        artifacts = {key: value for key, value in result.items()
                     if key not in ("summary", "cancelled")}
    if not isinstance(artifacts, dict):
        raise PipelineFailure(GATE_OUTPUT_INVALID, "artifacts 必须是 dict")
    return artifacts


def _validate_outputs(definition, artifacts, config):
    missing = [name for name in definition.outputs if name not in artifacts]
    if missing:
        raise PipelineFailure(GATE_OUTPUT_INVALID,
                              "阶段缺少输出产物：%s" % ", ".join(missing),
                              {"missing": missing})
    roots = [config["work_root"]]
    if config.get("game_root"):
        roots.append(config["game_root"])
    for name, value in artifacts.items():
        if name in {"game_root", "work_root", "voice_src_root", "audio_root",
                    "refs_dir", "wav_dir", "mod_root"}:
            if not isinstance(value, str) or not Path(value).is_dir():
                raise PipelineFailure(INVALID_ARTIFACT, "输出目录不存在：%s" % name,
                                      {"artifact": name})
        if name.endswith("_file") or name == "manifest_file":
            if not isinstance(value, str) or not Path(value).is_file():
                raise PipelineFailure(INVALID_ARTIFACT, "输出文件不存在：%s" % name,
                                      {"artifact": name})
        if name in {"voice_src_root", "audio_root", "refs_dir", "wav_dir", "mod_root",
                    "manifest_file", "tts_index_file", "translated_manifest_file",
                    "archive_file"}:
            if not _inside(value, roots):
                raise PipelineFailure(PATH_OUTSIDE_ROOT, "输出路径越过项目根：%s" % name,
                                      {"artifact": name})
    try:
        json.dumps(artifacts, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise PipelineFailure(GATE_OUTPUT_INVALID, "输出产物不可 JSON 序列化：%s" % exc)


def _validate_inputs(definition, inputs, config):
    """处理器启动前验证文件系统输入，阻止“处理器忽略缺失输入却成功”。"""
    directory_names = {"voice_src_root", "audio_root", "refs_dir", "wav_dir", "mod_root"}
    for name in definition.inputs:
        value = inputs.get(name)
        if name == "archives":
            for entry in value or []:
                path = entry.get("path") if isinstance(entry, dict) else entry
                if not path or not Path(path).is_file():
                    raise PipelineFailure(GATE_INPUT_MISSING, "存档输入不存在：%s" % path,
                                          {"artifact": name})
            continue
        if name in directory_names:
            if (name == "refs_dir" and not value
                    and (config.get("tts_auto_reference")
                         or config.get("auto_reference", False))):
                continue
            if not isinstance(value, str) or not Path(value).is_dir():
                raise PipelineFailure(GATE_INPUT_MISSING, "输入目录不存在：%s" % name,
                                      {"artifact": name})
        elif name.endswith("_file") or name == "manifest_file":
            if not isinstance(value, str) or not Path(value).is_file():
                raise PipelineFailure(GATE_INPUT_MISSING, "输入文件不存在：%s" % name,
                                      {"artifact": name})


def default_handlers():
    """返回惰性适配器。模型模块只在实际运行到对应阶段时才 import。"""
    return {
        "discover": _discover,
        "preflight": _preflight,
        "extract": _extract,
        "index": _index,
        "text": _text,
        "translate": _translate,
        "tts": _tts,
        "pack": _pack,
        "validate": _validate,
        "archive": _archive,
    }


def _discovery(ctx, voice_src=None):
    from .discovery import discover_game

    patch_roots = list(ctx.config.get("patch_roots") or [])
    if voice_src:
        patch_roots.append(str(voice_src))
    return discover_game(
        game_root=ctx.config.get("game_root"),
        patch_roots=patch_roots,
        mod_roots=ctx.config.get("mod_roots") or (),
        gamedata_roots=ctx.config.get("gamedata_roots") or (),
        unpacked_roots=ctx.config.get("unpacked_roots") or (),
        zip_paths=ctx.config.get("zip_paths") or (),
        seven_zip_paths=ctx.config.get("seven_zip_paths") or (),
        compute_hashes=True,
    )


def _discover(ctx):
    from . import detect

    game_root = ctx.config.get("game_root")
    if not game_root or not Path(game_root).is_dir():
        raise PipelineFailure(INVALID_ARTIFACT, "game_root 无效")
    ctx.report(0, 1, "scan")
    result = _discovery(ctx)
    blocking = [issue for issue in result.blocked if issue.get("blocked")]
    if blocking:
        raise PipelineFailure(
            INVALID_ARTIFACT, "资源发现存在阻断项",
            {"issues": blocking[:20]})
    ordered_archives = [
        asset for asset in result.ordered_assets if asset.classification == "archive"
    ]
    archives = [
        {"layer_index": index,
         "path": asset.source_path,
         "source": detect.archive_source_name(asset.source_path),
         "source_kind": asset.source_kind,
         "logical_path": asset.logical_path,
         "format": detect.archive_format(asset.source_path)}
        for index, asset in enumerate(ordered_archives)
    ]
    layer_file = Path(ctx.config["work_root"]) / "ZH_VOICE_TEXT" / "discovery_layers.json"
    _write_json_artifact(layer_file, {
        "sources": [source.status() for source in result.sources],
        "archives": archives,
        "overridden": [asdict(asset) for asset in result.overridden],
        "effective_assets": [asdict(asset) for asset in result.assets],
    })
    summary = {
        "assets": len(result.assets),
        "overridden": len(result.overridden),
        "audio": sum(asset.classification in ("speech", "non_speech", "uncertain")
                     for asset in result.assets),
        "archives": len(archives),
        "sources": [source.status() for source in result.sources],
        "issues": list(result.blocked),
    }
    return {"artifacts": {
        "archives": archives,
        "game_root": game_root,
        "work_root": ctx.config["work_root"],
        "discovery_summary": summary,
        "discovery_layer_file": str(layer_file),
    }, "summary": summary}


def _preflight(ctx):
    archives = list(ctx.inputs.get("archives") or [])
    for entry in archives:
        path = entry.get("path") if isinstance(entry, dict) else entry
        if not path or not Path(path).is_file():
            raise PipelineFailure(INVALID_ARTIFACT, "存档不存在或已变化",
                                  {"archive": path})
    voice_src = str(ctx.config.get("voice_src_root") or
                    Path(ctx.config["work_root"]) / "VOICE_SRC")
    if not _inside(voice_src, [ctx.config["work_root"]]):
        raise PipelineFailure(PATH_OUTSIDE_ROOT, "voice_src_root 必须位于 work_root 内")
    Path(voice_src).mkdir(parents=True, exist_ok=True)
    if archives:
        from .extract import engine_status
        engine = engine_status()
        if not engine.get("ok"):
            raise PipelineFailure(INVALID_ARTIFACT, "解包引擎不可用",
                                  {"engine": engine})
    return {"artifacts": {"archives": archives, "game_root": ctx.config["game_root"],
                          "work_root": ctx.config["work_root"],
                          "voice_src_root": str(Path(voice_src).resolve())}}


def _extract(ctx):
    from .extract import extract_archive
    voice_src = Path(ctx.inputs["voice_src_root"])
    voice_src.mkdir(parents=True, exist_ok=True)
    results = []
    for index, entry in enumerate(ctx.inputs.get("archives") or [], 1):
        ctx.report(index - 1, len(ctx.inputs.get("archives") or []), "extract")
        result = extract_archive(
            entry["path"], str(voice_src), source_name="effective",
            engine=str(ctx.config.get("extract_engine") or "auto"),
            voice_only=bool(ctx.config.get("extract_voice_only", False)),
            voice_manifest=ctx.config.get("voice_manifest"),
            readback=True, cancel=ctx.cancel,
            progress=lambda _d, _t: ctx.check_cancel())
        if result.get("cancelled"):
            raise StageCancelled()
        if result.get("failed"):
            raise PipelineFailure(STAGE_FAILED, "存档解包存在失败条目",
                                  {"archive": entry.get("source"),
                                   "failed": result.get("failed")})
        results.append(result)
    ctx.report(len(results), len(results), "extract done")
    return {"artifacts": {"voice_src_root": str(voice_src),
                          "archive_results": results}}


def _sound_logical_path(value):
    parts = str(value or "").replace("\\", "/").split("/")
    lowered = [part.casefold() for part in parts]
    if "sounds" in lowered:
        return "/".join(parts[lowered.index("sounds"):])
    return "/".join(parts)


def _materialize_audio(ctx, voice_src):
    from . import audio
    from .discovery import safe_logical_path

    result = _discovery(ctx, voice_src=voice_src)
    blocking = [issue for issue in result.blocked if issue.get("blocked")]
    if blocking:
        raise PipelineFailure(
            INVALID_ARTIFACT, "有效音频视图存在阻断项",
            {"issues": blocking[:20]})
    effective = Path(ctx.config["work_root"]) / "VOICE_SRC" / "effective_audio"
    if not _inside(effective, [ctx.config["work_root"]]):
        raise PipelineFailure(PATH_OUTSIDE_ROOT, "有效音频目录越过项目根")
    if effective.exists():
        shutil.rmtree(effective)
    effective.mkdir(parents=True, exist_ok=True)
    selected = [
        asset for asset in result.assets
        if asset.extension.lower() in (".ogg", ".wav")
    ]
    for index, asset in enumerate(selected, 1):
        ctx.report(index - 1, len(selected), "materialize")
        logical = safe_logical_path(_sound_logical_path(asset.logical_path))
        if logical is None:
            raise PipelineFailure(INVALID_ARTIFACT, "音频逻辑路径不安全",
                                  {"path": asset.logical_path})
        destination = effective / Path(*logical.split("/"))
        if not _inside(destination, [effective]):
            raise PipelineFailure(PATH_OUTSIDE_ROOT, "音频输出路径越界",
                                  {"path": logical})
        destination.parent.mkdir(parents=True, exist_ok=True)
        if asset.container == "loose":
            shutil.copyfile(asset.source_path, destination)
        else:
            destination.write_bytes(asset.read_bytes())
    scan = audio.enumerate_audio(effective, compute_hashes=True)
    if scan.get("hash_errors") or scan.get("truncated"):
        raise PipelineFailure(
            INVALID_ARTIFACT, "音频索引不完整",
            {"hash_errors": scan.get("hash_errors", [])[:20],
             "truncated": bool(scan.get("truncated"))})
    return effective, scan, result


def _index(ctx):
    voice_src = Path(ctx.inputs["voice_src_root"])
    if not voice_src.is_dir():
        raise PipelineFailure(INVALID_ARTIFACT, "音频根目录不存在")
    manifest = _manifest_path(ctx.config, "dialogue_manifest.json")
    if not _inside(manifest, [ctx.config["work_root"]]):
        raise PipelineFailure(PATH_OUTSIDE_ROOT, "manifest_file 必须位于 work_root 内")
    audio_root, scan, discovery_result = _materialize_audio(ctx, voice_src)
    items = []
    for item in scan.get("files", []):
        relative = item["relative_path"]
        item_id = hashlib.sha256(relative.encode("utf-8")).hexdigest()[:16]
        items.append({
            "item_id": item_id,
            "source_path": item["source_path"],
            "audio_rel": relative,
            "role": item.get("role") or "",
            "metadata": {
                "speech": bool(item.get("speech")),
                "classification": item.get("classification"),
                "format": item.get("format"),
                "content_sha1": item.get("content_sha1"),
                "content_sha256": item.get("content_sha256"),
                "language": item.get("language"),
                "duration": item.get("duration"),
                "sample_rate": item.get("sample_rate"),
                "channels": item.get("channels"),
            },
        })
        ctx.check_cancel()
    ctx.store.upsert_items(ctx.project["id"], "index", items)
    _empty_text_manifest(manifest, audio_root)
    effective_manifest = Path(ctx.config["work_root"]) / "ZH_VOICE_TEXT" / "effective_audio_manifest.json"
    _write_json_artifact(effective_manifest, {
        "selected": [asdict(asset) for asset in discovery_result.assets
                     if asset.extension.lower() in (".ogg", ".wav")],
        "overridden": [asdict(asset) for asset in discovery_result.overridden
                       if asset.extension.lower() in (".ogg", ".wav")],
        "duplicate_groups": scan.get("duplicate_groups", []),
    })
    return {"artifacts": {
        "audio_root": str(audio_root),
        "manifest_file": manifest,
        "effective_audio_manifest": str(effective_manifest),
        "item_count": len(items),
        "duplicate_groups": scan.get("duplicate_groups", []),
        "discovery_summary": {
            "assets": len(discovery_result.assets),
            "overridden": len(discovery_result.overridden),
            "audio": len(scan.get("files", [])),
        },
    }}


def _empty_text_manifest(path, audio_root):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".zhv_manifest_", suffix=".tmp",
                                     dir=str(path.parent))
    os.close(fd)
    try:
        Path(temporary).write_text(json.dumps({
            "_format": "zh-voice-dialogue/1", "audio_root": str(audio_root),
            "entries": []}, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _text(ctx):
    from .text import load_manifest, transcribe_manifest
    items = ctx.store.list_items(ctx.project["id"], stage="index")
    speech = [item for item in items if item.get("metadata", {}).get("speech")]
    if not speech:
        _empty_text_manifest(ctx.inputs["manifest_file"], ctx.inputs["audio_root"])
        return {"artifacts": {"manifest_file": ctx.inputs["manifest_file"],
                              "item_count": len(items), "transcribed": 0,
                              "failed": 0, "pending": 0}}
    from .asr import build_provider
    prefix = "STALKER_VOICE_ASR_"
    for key, value in ctx.config.items():
        if key.startswith("asr_") and isinstance(value, (str, int, float)):
            os.environ[prefix + key[4:].upper()] = str(value)
    provider = build_provider()
    result = transcribe_manifest(
        ctx.inputs["audio_root"], ctx.inputs["manifest_file"], provider,
        language=ctx.config.get("language"),
        cancel=ctx.cancel,
        progress=lambda d, t, note: ctx.report(d, t, note))
    if result.get("cancelled"):
        raise StageCancelled()
    entries = {entry["audio"]: entry for entry in
               load_manifest(result["manifest_file"]).get("entries", [])}
    for item in items:
        item_id = item["item_id"]
        if not item.get("metadata", {}).get("speech"):
            ctx.store.update_item(ctx.project["id"], item_id, "skipped")
            continue
        entry = entries.get(item["audio_rel"]) or {}
        state = entry.get("status", "pending")
        status = "done" if state == "transcribed" else (
            "failed" if state == "failed" else "pending")
        error = entry.get("error") if status == "failed" else None
        ctx.store.update_item(ctx.project["id"], item_id, status, stage="text",
                              error_code="ASR_FAILED" if error else None,
                              error_message=error)
        if error:
            ctx.store.record_error(ctx.project["id"], "ASR_FAILED", error,
                                   stage="text", item_id=item_id,
                                   data={"audio_rel": item["audio_rel"]})
    return {"artifacts": {"manifest_file": result["manifest_file"],
                          "item_count": result["total"], **result}}


def _translate(ctx):
    from .text import load_manifest
    from .translate import (
        TranslationCancelled, TranslationError, translate_manifest,
    )

    source_file = Path(ctx.inputs["manifest_file"])
    output_file = Path(ctx.config.get("translated_manifest_file") or
                       Path(ctx.config["work_root"]) / "ZH_VOICE_TEXT" /
                       "translated_manifest.json")
    if not _inside(output_file, [ctx.config["work_root"]]):
        raise PipelineFailure(PATH_OUTSIDE_ROOT,
                              "translated_manifest_file 必须位于 work_root 内")
    if output_file.resolve() == source_file.resolve():
        raise PipelineFailure(INVALID_ARTIFACT, "翻译产物不能覆盖台词 manifest")
    try:
        result = translate_manifest(
            str(source_file), str(output_file), settings=ctx.config,
            cancel=ctx.cancel,
            progress=lambda done, total, note: ctx.report(done, total, "translate:" + note))
    except TranslationCancelled:
        raise StageCancelled()
    except TranslationError as exc:
        # Project DB stores orchestration metadata only, never dialogue evidence.
        safe_data = {key: value for key, value in exc.data.items()
                     if key in ("request_id", "attempts", "dedup_key", "entry_sids")}
        if exc.data.get("issues"):
            safe_data["issue_codes"] = sorted({
                str(item.get("code") or "unknown")
                for item in exc.data["issues"] if isinstance(item, dict)})
        raise PipelineFailure(exc.code, exc.message, safe_data)
    if result.get("cancelled"):
        raise StageCancelled()
    translated = load_manifest(str(output_file))
    by_audio = {entry["audio"]: entry for entry in translated["entries"]}
    for item in ctx.store.list_items(ctx.project["id"], stage="index"):
        entry = by_audio.get(item.get("audio_rel"))
        if entry and entry.get("status") == "transcribed":
            ctx.store.update_item(
                ctx.project["id"], item["item_id"], "done", stage="translate",
                metadata={"translation_request_id":
                          entry.get("translation_request_id", ""),
                          "translation_dedup": bool(entry.get("translation_reused"))})
    return {"artifacts": {"translated_manifest_file": str(output_file.resolve())},
            "summary": result}


def _tts(ctx):
    from .tts import build_provider, synthesize_manifest
    refs = ctx.inputs.get("refs_dir")
    auto_reference = bool(
        ctx.config.get("tts_auto_reference")
        or ctx.config.get("auto_reference", False)
    )
    if not refs and not auto_reference:
        raise PipelineFailure(GATE_INPUT_MISSING,
                              "未配置 refs_dir，也未启用自动参考音",
                              {"artifact": "refs_dir"})
    wav = str(ctx.config.get("wav_dir") or Path(ctx.config["work_root"]) / "work" / "wav")
    Path(wav).mkdir(parents=True, exist_ok=True)
    prefix = "STALKER_VOICE_TTS_"
    for key, value in ctx.config.items():
        if key.startswith("tts_") and isinstance(value, (str, int, float)):
            os.environ[prefix + key[4:].upper()] = str(value)
    provider = build_provider()
    result = synthesize_manifest(
        ctx.inputs["translated_manifest_file"], wav, refs, provider,
        language=str(ctx.config.get("language") or "Chinese"),
        auto_reference=auto_reference,
        audio_root=ctx.inputs.get("audio_root") or ctx.config.get("audio_root"),
        cancel=ctx.cancel,
        progress=lambda d, t, note: ctx.report(d, t, note))
    if result.get("cancelled"):
        raise StageCancelled()
    preview = _maybe_preview(ctx, wav)
    if preview is not None:
        result["preview"] = preview
    return {"artifacts": {"wav_dir": wav,
                          "tts_index_file": str(Path(wav) / "_index.csv")},
            "summary": result}


def _count_index_rows(index_path):
    from .pack import count_index_rows
    return count_index_rows(index_path)


def _last_preview_packed(game_root, mod_name):
    from .pack import last_preview_packed
    return last_preview_packed(game_root, mod_name)


def _maybe_preview(ctx, wav_dir):
    """增量预览 coordinator（计划 #94/#95）。

    config.preview_enabled 显式开启才运行（旧项目/旧测试行为不变，产品 UI
    默认勾选）。自上次预览以来新增的质量通过组数达到 preview_interval
    （默认 100，支持 20/50/100/200/自定义）时调用 pack_incremental。
    预览失败不阻断 TTS——只记错误事件，正式包门禁不受影响。
    """
    if not ctx.config.get("preview_enabled"):
        return None
    try:
        interval = int(ctx.config.get("preview_interval") or 100)
    except (TypeError, ValueError):
        interval = 100
    if interval < 1:
        return None
    index_path = Path(wav_dir) / "_index.csv"
    if not index_path.is_file():
        return None
    game_root = ctx.config.get("game_root")
    mod_name = str(ctx.config.get("mod_name") or "ZH_Voice")
    if not game_root or not Path(game_root).is_dir():
        return None
    from .pack import should_publish_preview
    if not should_publish_preview(index_path, game_root, mod_name, interval):
        return None
    from .pack import pack_incremental
    try:
        result = pack_incremental(
            wav_dir, game_root, mod_name,
            ffmpeg=ctx.config.get("ffmpeg"),
            ffprobe=ctx.config.get("ffprobe"),
            orig_root=ctx.config.get("orig_root"),
            cancel=ctx.cancel,
            preview_mode=str(ctx.config.get("preview_mode") or "latest"),
            snapshot_keep=int(ctx.config.get("preview_snapshot_keep") or 3),
            make_zip=bool(ctx.config.get("preview_make_zip", True)),
            min_free_bytes=int(ctx.config.get("preview_min_free_bytes") or 0),
            preview_meta={
                "project_id": ctx.project["id"],
                "total_groups": ctx.config.get("preview_total_groups"),
                "runtime_protocol": ctx.config.get("runtime_protocol"),
                "model": ctx.config.get("model"),
                "tier": ctx.config.get("tier"),
                "quantization": ctx.config.get("quantization"),
            })
    except Exception as exc:
        ctx.store.record_error(
            ctx.project["id"], "E_PREVIEW_PACK_FAILED",
            "预览发布失败（不阻断 TTS）：%s: %s" % (type(exc).__name__, exc),
            stage="tts")
        return None
    preview = result.get("preview") or {}
    if preview:
        ctx.store.event(
            ctx.project["id"], stage="tts", code="PREVIEW_SNAPSHOT",
            message="已发布增量预览快照 %s" % preview.get("snapshot_index"),
            data={"snapshot_index": preview.get("snapshot_index"),
                  "packed_groups": preview.get("packed_groups"),
                  "coverage": preview.get("coverage"),
                  "disk_low": preview.get("disk_low", False),
                  "preview_mod": preview.get("preview_mod")})
    return preview or None


def _pack(ctx):
    from .pack import pack_voice_mod
    game_root = ctx.config.get("game_root")
    if not game_root or not Path(game_root).is_dir():
        raise PipelineFailure(INVALID_ARTIFACT, "game_root 无效")
    mod_name = str(ctx.config.get("mod_name") or "ZH_Voice")
    result = pack_voice_mod(
        ctx.inputs["wav_dir"], game_root, mod_name,
        ffmpeg=ctx.config.get("ffmpeg") or shutil.which("ffmpeg"),
        ffprobe=ctx.config.get("ffprobe") or shutil.which("ffprobe"),
        orig_root=ctx.config.get("orig_root"), cancel=ctx.cancel,
        progress=lambda d, t, note: ctx.report(d, t, note), staging=True)
    if result.get("cancelled"):
        raise StageCancelled()
    if result.get("failed"):
        raise PipelineFailure(STAGE_FAILED, "组包存在失败条目",
                              {"failed": result["failed"]})
    return {"artifacts": {"mod_root": result["mod_root"],
                          "manifest_file": result["manifest_file"]}}


def _expected_sound_paths(index_path):
    if not index_path or not Path(index_path).is_file():
        return set()
    with open(index_path, "r", encoding="utf-8-sig", newline="") as handle:
        return {
            str(row.get("sound") or "").strip()
            for row in csv.DictReader(handle)
            if str(row.get("sound") or "").strip()
        }


def _validate(ctx):
    from .pack import validate_voice_mod

    expected = _expected_sound_paths(ctx.inputs.get("tts_index_file"))
    report = validate_voice_mod(ctx.inputs["mod_root"], expected_paths=expected)
    if report["critical"]:
        raise PipelineFailure(
            INVALID_ARTIFACT, "组包全量验收未通过",
            {"critical": report["critical"], "report": report})
    return {"artifacts": {
        "validated": True,
        "generated": report["pack_generated"],
        "failed": report["pack_failed"],
        "validation_report": report,
    }}


def _archive(ctx):
    from .pack import archive_voice_mod

    mod_name = str(ctx.config.get("mod_name") or "ZH_Voice")
    archive = str(ctx.config.get("archive_file") or
                  Path(ctx.config["work_root"]) / ("ZH_Voice_%s.zip" % mod_name))
    if not _inside(archive, [ctx.config["work_root"]]):
        raise PipelineFailure(PATH_OUTSIDE_ROOT, "archive_file 必须位于 work_root 内")
    result = archive_voice_mod(ctx.inputs["mod_root"], archive)
    return {"artifacts": {
        "archive_file": result["archive"],
        "archive_sha256": result["sha256"],
        "archive_report": result,
    }}


class PipelineRunner:
    def __init__(self, store, handlers=None, lease_seconds=300):
        self.store = store
        self.handlers = default_handlers()
        if handlers:
            self.handlers.update(handlers)
        self.lease_seconds = lease_seconds

    def _blocked(self, result, stage, code, message, data=None):
        self.store.block_stage(result.project_id, stage, code, message, data)
        row = self.store.get_stage(result.project_id, stage)
        result.stages.append(row)
        result.blocked.append({"stage": stage, "code": code, "message": message})

    def _record_failure(self, result, stage, run_id, code, message, data=None):
        """取消/恢复可能先于处理器返回；此时不能再次改写已易主的状态。"""
        try:
            self.store.fail_stage(result.project_id, stage, run_id, code, message, data)
        except ProjectError:
            current = self.store.get_stage(result.project_id, stage)
            if current and current["status"] == "cancelled":
                result.cancelled = True
                result.status = "cancelled"
            else:
                result.status = "failed"
            result.stages.append(current)
            return
        result.stages.append(self.store.get_stage(result.project_id, stage))
        result.status = "failed"

    def run(self, project_id, stages=None, cancel=None, progress=None):
        project = self.store.load_project(project_id)
        self.store.init_stages(project_id, STAGE_ORDER)
        project = self.store.load_project(project_id)
        selected = list(stages) if stages else list(STAGE_ORDER)
        unknown = [name for name in selected if name not in DEFINITIONS]
        if unknown:
            raise ProjectError("STAGE_NOT_FOUND", "未知阶段：%s" % ", ".join(unknown))
        selected = [name for name in STAGE_ORDER if name in selected]
        cancel = cancel or threading.Event()
        result = PipelineResult(project_id, "completed")
        dependency_failed = False
        # 配置变更后，旧的完成阶段不再代表当前配置：先失效它们（含下游），
        # 否则会一直复用上一次的发现/索引/翻译产物。
        invalidated = self.store.invalidate_stale_stages(
            project_id, downstream_of=_downstream_map())
        if invalidated:
            result.invalidated = list(invalidated)
        for name in selected:
            definition = DEFINITIONS[name]
            row = self.store.get_stage(project_id, name)
            if cancel.is_set() or project.get("cancel_requested"):
                self.store.request_cancel(project_id, name)
                result.cancelled = True
                result.status = "cancelled"
                result.stages.append(self.store.get_stage(project_id, name))
                continue
            if row["status"] == "done":
                result.stages.append(dict(row, reused=True))
                continue
            if row["status"] == "blocked":
                self._blocked(result, name, row.get("error_code") or "STAGE_BLOCKED",
                              row.get("error_message") or "阶段被阻断，请先 repair")
                dependency_failed = True
                continue
            if self.handlers.get(name) is None:
                self._blocked(result, name, STAGE_NOT_IMPLEMENTED,
                              "%s 尚未实现，未伪造成功" % name,
                              {"description": definition.description})
                dependency_failed = True
                continue
            missing_stages = [dependency for dependency in definition.requires
                              if self.store.get_stage(project_id, dependency)["status"] != "done"]
            if missing_stages:
                self._blocked(result, name, GATE_INPUT_MISSING,
                              "上游阶段未完成：%s" % ", ".join(missing_stages),
                              {"requires": missing_stages})
                dependency_failed = True
                continue
            upstream = {}

            def collect_outputs(stage_name, seen):
                if stage_name in seen:
                    return
                seen.add(stage_name)
                stage_row = self.store.get_stage(project_id, stage_name)
                upstream.update(stage_row.get("output") or {})
                for parent in DEFINITIONS[stage_name].requires:
                    collect_outputs(parent, seen)

            for dependency in definition.requires:
                collect_outputs(dependency, set())
            missing_inputs = [key for key in definition.inputs if key not in upstream]
            # refs_dir 是配置输入，其余输入必须来自上游产物快照。
            missing_inputs = [key for key in missing_inputs if key != "refs_dir"]
            if "refs_dir" in definition.inputs:
                refs = project["config"].get("refs_dir")
                auto_reference = bool(
                    project["config"].get("tts_auto_reference")
                    or project["config"].get("auto_reference", False)
                )
                if refs:
                    if not Path(refs).is_dir() or not _inside(
                            refs, [project["config"]["work_root"]]):
                        missing_inputs.append("refs_dir")
                elif not auto_reference:
                    missing_inputs.append("refs_dir")
            if missing_inputs:
                self._blocked(result, name, GATE_INPUT_MISSING,
                              "输入产物缺失：%s" % ", ".join(missing_inputs),
                              {"inputs": missing_inputs})
                dependency_failed = True
                continue
            inputs = {**upstream, "refs_dir": project["config"].get("refs_dir")}
            try:
                _validate_inputs(definition, inputs, project["config"])
            except PipelineFailure as exc:
                self._blocked(result, name, exc.code, exc.message, exc.data)
                dependency_failed = True
                continue
            try:
                claim = self.store.claim_stage(project_id, name, self.lease_seconds)
            except StageBusy:
                # 活跃租约属于另一个执行者，不能篡改它的 running 状态。
                row = self.store.get_stage(project_id, name)
                result.stages.append(dict(row, blocked_code="STAGE_BUSY",
                                          blocked_message="阶段仍有活跃租约"))
                result.blocked.append({"stage": name, "code": "STAGE_BUSY",
                                       "message": "阶段仍有活跃租约"})
                dependency_failed = True
                continue
            if claim is None:
                result.stages.append(dict(self.store.get_stage(project_id, name), reused=True))
                continue
            run_id = claim["run_id"]
            snapshot = {"config_hash": project["config_hash"],
                        "config_version": project["config_version"],
                        "inputs": inputs}
            stop_heartbeat = threading.Event()

            def heartbeat():
                interval = max(0.05, self.lease_seconds / 3.0)
                while not stop_heartbeat.wait(interval):
                    try:
                        self.store.heartbeat_stage(project_id, name, run_id, self.lease_seconds)
                    except Exception:
                        return

            thread = threading.Thread(target=heartbeat, daemon=True)
            thread.start()
            ctx = StageContext(
                self.store, project, project["config"], inputs, cancel, progress,
                heartbeat=lambda: self.store.heartbeat_stage(
                    project_id, name, run_id, self.lease_seconds))
            try:
                raw = self.handlers[name](ctx)
                ctx.check_cancel()
                artifacts = _output(raw)
                _validate_outputs(definition, artifacts, project["config"])
                completed = self.store.complete_stage(
                    project_id, name, run_id, inputs=snapshot, outputs=artifacts)
                result.stages.append(completed)
            except StageCancelled:
                self.store.request_cancel(project_id, name)
                result.cancelled = True
                result.status = "cancelled"
                result.stages.append(self.store.get_stage(project_id, name))
            except ProjectError as exc:
                self._record_failure(result, name, run_id, exc.code, exc.message)
            except PipelineFailure as exc:
                self._record_failure(result, name, run_id, exc.code, exc.message, exc.data)
            except Exception as exc:
                self._record_failure(result, name, run_id, STAGE_FAILED,
                                     "%s: %s" % (type(exc).__name__, exc))
            finally:
                stop_heartbeat.set()
                thread.join(timeout=1)
            if result.status in ("failed", "cancelled"):
                dependency_failed = True
        if dependency_failed and result.status == "completed":
            result.status = "blocked"
        if result.status == "completed":
            all_done = all(row["status"] == "done" for row in self.store.list_stages(project_id))
            self.store.update_project(project_id, status="completed" if all_done else "active")
        return result.as_dict()


def run_project(store, project_id, stages=None, cancel=None, progress=None, handlers=None):
    """函数式入口，便于 worker 与测试共享同一实现。"""
    return PipelineRunner(store, handlers=handlers).run(
        project_id, stages=stages, cancel=cancel, progress=progress)
