# -*- coding: utf-8 -*-
"""语音资源枚举、路径启发式与内容去重（纯离线，不调用 ASR/GPU）。

支持 OGG/WAV，输出格式、字节大小、相对路径、语音分类与可选 WAV 元数据。
默认流式计算 SHA1/SHA256，按内容而非文件名建立重复组；哈希失败显式记录，
不会把文件静默当成唯一内容。
"""
from __future__ import annotations

import hashlib
import os
import wave

AUDIO_EXT = (".ogg", ".wav")
AUDIO_EXTENSIONS = AUDIO_EXT

SPEECH_PATH_HINTS = (
    "characters_voice",
    "dialog",
    "speech",
)
NON_SPEECH_PATH_HINTS = ("music", "ambient", "weapons")

# 语言猜测：仅按目录/文件名中的词边界启发式，不作为识别结论。
LANG_HINTS = (
    ("rus", "ru"), ("russian", "ru"),
    ("eng", "en"), ("english", "en"),
    ("ukr", "uk"), ("ukrainian", "uk"),
)


def _parts(rel_lower):
    return [part for part in rel_lower.replace("\\", "/").split("/") if part]


def _guess_lang(rel_lower):
    for part in _parts(rel_lower):
        for hint, lang in LANG_HINTS:
            if part == hint or part.startswith(hint + "_") or part.startswith(hint + "-"):
                return lang
    return None


def classify_audio_path(relative_path):
    """返回 speech / non_speech / uncertain；不确定项保留，不静默丢弃。"""
    parts = _parts(relative_path.casefold())
    if any(hint in parts for hint in SPEECH_PATH_HINTS):
        return "speech"
    if any(hint in parts for hint in NON_SPEECH_PATH_HINTS):
        return "non_speech"
    return "uncertain"


def is_speech_path(relative_path):
    return classify_audio_path(relative_path) == "speech"


def _role(relative_path):
    parts = _parts(relative_path.casefold())
    if "dialog" in parts:
        index = parts.index("dialog") + 1
        if index < len(parts):
            return parts[index]
    if "characters_voice" in parts:
        index = parts.index("characters_voice") + 2
        if index < len(parts):
            return parts[index]
    return ""


def _content_hashes(path):
    sha1, sha256 = hashlib.sha1(usedforsecurity=False), hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            sha1.update(chunk)
            sha256.update(chunk)
    return sha1.hexdigest(), sha256.hexdigest()


def _wav_metadata(path):
    try:
        with wave.open(path, "rb") as handle:
            frames = handle.getnframes()
            rate = handle.getframerate()
            return {"duration": frames / float(rate) if rate else None,
                    "sample_rate": rate, "channels": handle.getnchannels()}
    except (OSError, EOFError, wave.Error):
        return {"duration": None, "sample_rate": None, "channels": None}


def _duplicate_groups(files):
    groups = {}
    for item in files:
        if not item["content_sha1"] or not item["content_sha256"]:
            continue
        key = (item["content_sha1"], item["content_sha256"], item["size"])
        groups.setdefault(key, []).append(item["relative_path"])
    result = []
    for (sha1, sha256, size), paths in sorted(groups.items()):
        if len(paths) > 1:
            result.append({"sha1": sha1, "sha256": sha256, "size": size,
                           "paths": sorted(paths)})
    return result


def enumerate_audio(root_dir, max_files=200000, *, compute_hashes=True):
    """枚举一棵树里的 OGG/WAV，并返回文件清单与内容重复组。

    保留 M2 的汇总键，同时新增 ``files``、``by_format``、
    ``duplicate_groups``、``by_classification`` 与 ``hash_errors``。
    本函数只读文件内容用于哈希/WAV 头解析，不做音频解码或语言识别。
    """
    root_dir = os.path.abspath(root_dir)
    result = {
        "root": root_dir, "files_total": 0, "speech_total": 0,
        "by_lang": {}, "by_top_dir": {}, "by_format": {},
        "by_classification": {}, "speech_samples": [], "files": [],
        "duplicate_groups": [], "hash_errors": [],
        "truncated": False,
    }
    if not os.path.isdir(root_dir):
        result["error"] = "目录不存在"
        return result
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = sorted(
            name for name in dirnames
            if not name.lower().endswith(".git")
            and not os.path.islink(os.path.join(dirpath, name)))
        rel_dir = os.path.relpath(dirpath, root_dir).replace("\\", "/")
        top = rel_dir.split("/")[0] if rel_dir != "." else "(root)"
        for fn in sorted(filenames):
            if not fn.lower().endswith(AUDIO_EXT):
                continue
            if result["files_total"] >= max_files:
                result["truncated"] = True
                result["duplicate_groups"] = _duplicate_groups(result["files"])
                return result
            full = os.path.join(dirpath, fn)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            relative = os.path.relpath(full, root_dir).replace("\\", "/")
            low = relative.casefold()
            extension = os.path.splitext(fn)[1].lower().lstrip(".")
            try:
                size = os.path.getsize(full)
            except OSError as exc:
                result["hash_errors"].append(
                    {"path": relative, "error": "stat: %s" % exc})
                continue
            sha1 = sha256 = ""
            if compute_hashes:
                try:
                    sha1, sha256 = _content_hashes(full)
                except OSError as exc:
                    result["hash_errors"].append(
                        {"path": relative, "error": "hash: %s" % exc})
            classification = classify_audio_path(relative)
            speech = classification == "speech"
            metadata = (_wav_metadata(full) if extension == "wav" else
                        {"duration": None, "sample_rate": None, "channels": None})
            item = {
                "relative_path": relative, "path": relative,
                "source_path": full, "format": extension,
                "extension": "." + extension, "size": size,
                "speech": speech, "classification": classification,
                "role": _role(relative), "language": _guess_lang(low),
                "content_sha1": sha1, "content_sha256": sha256,
                **metadata,
            }
            result["files"].append(item)
            result["files_total"] += 1
            result["by_top_dir"][top] = result["by_top_dir"].get(top, 0) + 1
            result["by_format"][extension] = \
                result["by_format"].get(extension, 0) + 1
            result["by_classification"][classification] = \
                result["by_classification"].get(classification, 0) + 1
            if speech:
                result["speech_total"] += 1
                if item["language"]:
                    result["by_lang"][item["language"]] = \
                        result["by_lang"].get(item["language"], 0) + 1
                if len(result["speech_samples"]) < 50:
                    result["speech_samples"].append(relative)
    result["duplicate_groups"] = _duplicate_groups(result["files"])
    return result


def scan_voice_sources(game_root, voice_src_root=None):
    """scan 任务主入口：体检 + 散文件语音枚举 + 待解包存档清单。"""
    from stalker_voice_core import detect
    survey = detect.survey(game_root)
    sources = []
    if voice_src_root is None:
        voice_src_root = os.path.join(game_root, "VOICE_SRC")
    if os.path.isdir(voice_src_root):
        for name in sorted(os.listdir(voice_src_root)):
            sub = os.path.join(voice_src_root, name)
            if os.path.isdir(sub):
                sources.append(dict(enumerate_audio(sub), source=name))
    loose = []
    for entry in os.listdir(game_root) if os.path.isdir(game_root) else []:
        if entry.lower().startswith("gamedata") and \
                os.path.isdir(os.path.join(game_root, entry)):
            sounds = os.path.join(game_root, entry, "sounds")
            if os.path.isdir(sounds):
                loose.append(dict(enumerate_audio(sounds),
                                  source="%s/sounds" % entry))
    return {
        "survey": survey,
        "extracted_sources": sources,
        "loose_gamedata": loose,
        "archives_pending": [
            {"path": p, "source": n}
            for p, n in detect_list_archives_safe(game_root)
        ],
        "engine": engine_status_safe(),
    }


def detect_list_archives_safe(game_root):
    try:
        from stalker_voice_core.extract import find_archives
        return find_archives(game_root)
    except Exception:
        return []


def engine_status_safe():
    try:
        from stalker_voice_core.extract import engine_status
        return engine_status()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
