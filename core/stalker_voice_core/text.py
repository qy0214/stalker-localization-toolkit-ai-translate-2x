# -*- coding: utf-8 -*-
"""三级文本链：音频枚举 → ASR → 可断点续跑的台词 manifest。"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from .asr import ASRCancelled

_MANIFEST_SAVE_INTERVAL = 20

MANIFEST_FORMAT = "zh-voice-dialogue/1"
_VALID_STATUS = {"pending", "transcribed", "failed"}
_LANG_HINTS = (
    ("rus", "ru"), ("russian", "ru"),
    ("eng", "en"), ("english", "en"),
    ("ukr", "uk"), ("ukrainian", "uk"),
)


def _sha1_file(path):
    digest = hashlib.sha1(usedforsecurity=False)
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(value):
    text = str(value or "").replace("\\", "/")
    path = Path(text)
    return bool(text) and not path.is_absolute() and ".." not in path.parts


def _guess_language(relative):
    low = relative.lower()
    for hint, language in _LANG_HINTS:
        if hint in low:
            return language
    return ""


def _guess_role(relative):
    parts = [part for part in relative.lower().split("/") if part]
    if "characters_voice" in parts:
        index = parts.index("characters_voice") + 1
        if len(parts) > index + 1:
            return parts[index + 1]
    if "dialog" in parts:
        index = parts.index("dialog") + 1
        if len(parts) > index:
            return parts[index]
    return ""


def _atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".zhv_", suffix=".tmp",
                                     dir=str(path.parent))
    os.close(fd)
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def load_manifest(path):
    path = Path(path)
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or data.get("_format") != MANIFEST_FORMAT:
        raise ValueError("台词 manifest 格式不符")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError("台词 manifest entries 必须是数组")
    sids = set()
    audio_paths = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("台词 manifest 含非法条目")
        sid = str(entry.get("sid") or "")
        audio = str(entry.get("audio") or "")
        if len(sid) != 16 or not all(char in "0123456789abcdef" for char in sid):
            raise ValueError("台词 manifest 含非法 sid")
        if sid in sids or not _safe_relative(audio) or audio in audio_paths:
            raise ValueError("台词 manifest 含重复 sid 或不安全音频路径")
        if entry.get("status") not in _VALID_STATUS:
            raise ValueError("台词 manifest 含非法状态")
        sids.add(sid)
        audio_paths.add(audio)
    return data


def _new_entry(relative, language):
    sid = hashlib.sha1(relative.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
    return {
        "sid": sid,
        "audio": relative,
        "role": _guess_role(relative),
        "source_lang": language or _guess_language(relative),
        "status": "pending",
        "text": "",
        "source_text": "",
        "confidence": 0.0,
        "error": "",
        "attempts": 0,
        "audio_sha1": "",
        "updated": "",
    }


def _transcribe_entry(provider, full, entry, language, now, cancel=None):
    """处理单个音频：哈希/头校验/转写。返回 entry 更新 dict；已转写且
    未变更时返回 None；失败返回 failed 更新；取消上抛 ASRCancelled。"""
    try:
        audio_hash = _sha1_file(full)
    except OSError as exc:
        return {"status": "failed", "error": "read failed: %s" % exc,
                "updated": now}
    if (entry["status"] == "transcribed"
            and entry.get("audio_sha1") == audio_hash):
        return None
    updates = {"attempts": int(entry.get("attempts") or 0) + 1,
               "updated": now}
    try:
        if full.stat().st_size == 0:
            raise ValueError("empty audio")
        with open(full, "rb") as handle:
            header = handle.read(4)
        if full.suffix.lower() == ".wav":
            if header != b"RIFF":
                raise ValueError("invalid RIFF header")
        elif header != b"OggS":
            raise ValueError("invalid OggS header")
        result = provider.transcribe(
            str(full), language=entry.get("source_lang") or language,
            cancel=cancel)
        if isinstance(result, dict):
            text = str(result.get("text") or "").strip()
            result_lang = str(result.get("language") or "")
            confidence = result.get("confidence", 0.0)
        else:
            text = str(getattr(result, "text", "")).strip()
            result_lang = str(getattr(result, "language") or "")
            confidence = getattr(result, "confidence", 0.0)
        if not text:
            raise ValueError("empty ASR text")
        updates.update(
            status="transcribed", text=text, source_text=text, error="",
            source_lang=result_lang or entry.get("source_lang") or language or "",
            confidence=float(confidence)
            if isinstance(confidence, (int, float)) else 0.0,
            audio_sha1=audio_hash)
        return updates
    except Exception as exc:
        updates.update(status="failed", error="%s: %s" % (
            type(exc).__name__, str(exc)[:300]), audio_sha1=audio_hash)
        return updates


def transcribe_manifest(audio_root, manifest_file, provider, language=None,
                        cancel=None, progress=None, workers=None,
                        provider_factory=None):
    audio_root = Path(audio_root).expanduser().resolve()
    manifest_file = Path(manifest_file).expanduser().resolve()
    if not audio_root.is_dir():
        raise ValueError("音频根目录不存在：%s" % audio_root)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    if manifest_file.is_file():
        manifest = load_manifest(manifest_file)
    else:
        manifest = {
            "_format": MANIFEST_FORMAT,
            "audio_root": str(audio_root),
            "provider": getattr(provider, "name", type(provider).__name__),
            "created": now,
            "updated": now,
            "entries": [],
        }
    by_audio = {entry["audio"]: entry for entry in manifest["entries"]}
    resumed = sum(entry["status"] == "transcribed"
                  for entry in manifest["entries"])
    from .audio import enumerate_audio

    audio_files = []
    scan = enumerate_audio(audio_root, compute_hashes=False)
    for item in scan.get("files", []):
        if item.get("classification") == "non_speech":
            continue
        relative = item["relative_path"]
        audio_files.append((relative, Path(item["source_path"])))
    audio_files.sort(key=lambda item: item[0])
    current_paths = {relative for relative, _full in audio_files}
    for relative, entry in by_audio.items():
        if relative not in current_paths and entry["status"] != "failed":
            entry.update(status="failed", error="missing audio", updated=now)
    for relative, _full in audio_files:
        if relative not in by_audio:
            entry = _new_entry(relative, language)
            by_audio[relative] = entry
            manifest["entries"].append(entry)
    manifest["entries"].sort(key=lambda entry: entry["audio"])
    manifest["provider"] = getattr(provider, "name", type(provider).__name__)
    manifest["updated"] = now
    _atomic_json(manifest_file, manifest)

    cancelled = False
    done = 0
    total = len(audio_files)

    # 路数解析：显式参数 > 环境变量 > 按被识别 GPU 可用显存自动（1.1GB/路，上限 4）
    if workers is None:
        raw = os.environ.get("STALKER_VOICE_ASR_WORKERS", "").strip()
        try:
            workers = max(1, int(raw)) if raw else None
        except ValueError:
            workers = None
    if workers is None:
        from .asr import auto_asr_workers
        workers = auto_asr_workers(getattr(provider, "device", ""))
    if workers > 1 and provider_factory is None:
        workers = 1

    def _finish_one(relative, updates):
        nonlocal done
        entry = by_audio[relative]
        if updates is not None:
            entry.update(**updates)
        done += 1
        manifest["updated"] = now
        # 万条级 manifest 逐条落盘 IO 开销大：每 20 条或收尾时落盘
        if done == total or done % _MANIFEST_SAVE_INTERVAL == 0:
            _atomic_json(manifest_file, manifest)
        if progress is not None:
            progress(done, total, relative)

    if workers > 1:
        import concurrent.futures as _cf
        local = threading.local()

        def _thread_provider():
            prov = getattr(local, "provider", None)
            if prov is None:
                prov = provider_factory()
                local.provider = prov
            return prov

        def _work(item):
            relative, full = item
            updates = _transcribe_entry(
                _thread_provider(), full, by_audio[relative], language, now,
                cancel=cancel)
            return relative, updates

        with _cf.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_work, item) for item in audio_files]
            for fut in _cf.as_completed(futures):
                try:
                    relative, updates = fut.result()
                except ASRCancelled:
                    cancelled = True
                    break
                _finish_one(relative, updates)
                # 0.3.7：并行路径也必须响应外部 cancel.set()（此前只有串行
                # 分支检查，provider 只 set 事件不抛异常时取消被静默忽略）。
                if cancel is not None and cancel.is_set():
                    cancelled = True
                    break
            if cancelled:
                pool.shutdown(wait=False, cancel_futures=True)
                _atomic_json(manifest_file, manifest)
    else:
        for relative, full in audio_files:
            if cancel is not None and cancel.is_set():
                cancelled = True
                _atomic_json(manifest_file, manifest)
                break
            try:
                updates = _transcribe_entry(
                    provider, full, by_audio[relative], language, now,
                    cancel=cancel)
            except ASRCancelled:
                by_audio[relative].update(status="pending", error="",
                                         updated=now)
                cancelled = True
                _atomic_json(manifest_file, manifest)
                break
            _finish_one(relative, updates)
    counts = {status: sum(entry["status"] == status
                          for entry in manifest["entries"])
              for status in _VALID_STATUS}
    return {
        "manifest_file": str(manifest_file),
        "total": len(manifest["entries"]),
        "transcribed": counts["transcribed"],
        "failed": counts["failed"],
        "pending": counts["pending"],
        "resumed": resumed,
        "cancelled": cancelled,
    }
