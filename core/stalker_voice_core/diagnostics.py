# -*- coding: utf-8 -*-
"""语音项目错误码、日志脱敏与白名单诊断包。

诊断包只含项目/阶段/条目/事件的元数据快照。绝不读取或打包音频、参考音、
模型、台词正文、SQLite 原文件及任意调用方提供的文件路径。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import zipfile
from pathlib import Path

SCHEMA_VERSION = 1

# 稳定字符串码，便于宿主、worker 与测试共享；不依赖异常 message 做分支。
PROJECT_NOT_FOUND = "PROJECT_NOT_FOUND"
PROJECT_EXISTS = "PROJECT_EXISTS"
INVALID_CONFIG = "INVALID_CONFIG"
INVALID_STATUS = "INVALID_STATUS"
INVALID_ITEM = "INVALID_ITEM"
ITEM_NOT_FOUND = "ITEM_NOT_FOUND"
JOB_NOT_FOUND = "JOB_NOT_FOUND"
STAGE_NOT_FOUND = "STAGE_NOT_FOUND"
STAGE_BUSY = "STAGE_BUSY"
STAGE_BLOCKED = "STAGE_BLOCKED"
LEASE_LOST = "LEASE_LOST"
INTERRUPTED = "INTERRUPTED"
CANCELLED = "CANCELLED"
GATE_INPUT_MISSING = "GATE_INPUT_MISSING"
GATE_OUTPUT_INVALID = "GATE_OUTPUT_INVALID"
STAGE_NOT_IMPLEMENTED = "STAGE_NOT_IMPLEMENTED"
STAGE_FAILED = "STAGE_FAILED"
PATH_OUTSIDE_ROOT = "PATH_OUTSIDE_ROOT"
INVALID_ARTIFACT = "INVALID_ARTIFACT"
DB_ERROR = "DB_ERROR"

ERROR_CODES = {
    code: code.lower().replace("_", " ") for code in (
        PROJECT_NOT_FOUND, PROJECT_EXISTS, INVALID_CONFIG, INVALID_STATUS,
        INVALID_ITEM, ITEM_NOT_FOUND, JOB_NOT_FOUND, STAGE_NOT_FOUND,
        STAGE_BUSY, STAGE_BLOCKED, LEASE_LOST, INTERRUPTED, CANCELLED,
        GATE_INPUT_MISSING, GATE_OUTPUT_INVALID, STAGE_NOT_IMPLEMENTED,
        STAGE_FAILED, PATH_OUTSIDE_ROOT, INVALID_ARTIFACT, DB_ERROR,
    )
}

_SENSITIVE_KEY = re.compile(
    r"(?:^|[_-])(api[_-]?key|access[_-]?key|secret(?:[_-]?key)?|token|password|passwd|"
    r"credential|authorization|private[_-]?key|cookie|session[_-]?id)(?:$|[_-])", re.I)
_URL_SECRET = re.compile(r"([a-z][a-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@", re.I)
_ENV_SECRET = re.compile(
    r"\b(api[_-]?key|access[_-]?key|secret(?:[_-]?key)?|token|password|passwd|"
    r"authorization)\b\s*[:=]\s*([^\s,;]+)", re.I)
_BEARER = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}", re.I)
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [^-]*(?:PRIVATE KEY|SECRET)-----.*?-----END [^-]*(?:PRIVATE KEY|SECRET)-----",
    re.I | re.S)
_COMMON_TOKEN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|hf_[A-Za-z0-9]{12,}|gh[pousr]_[A-Za-z0-9]{20,})\b")


def sensitive_key(key):
    text = str(key)
    normalized = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    compact = normalized.replace("_", "")
    return bool(_SENSITIVE_KEY.search(normalized)) or compact in {
        "apikey", "accesskey", "secret", "secretkey", "token", "password",
        "passwd", "credential", "credentials", "authorization", "privatekey",
        "cookie", "sessionid",
    }


def redact_text(value):
    """保守脱敏自由文本；宁可多涂也不把凭据写进日志。"""
    if value is None:
        return ""
    text = str(value)
    text = _PRIVATE_KEY.sub("[REDACTED_PRIVATE_KEY]", text)
    text = _URL_SECRET.sub(r"\1[REDACTED]@", text)
    text = _ENV_SECRET.sub(lambda m: "%s=[REDACTED]" % m.group(1), text)
    text = _BEARER.sub("[REDACTED_AUTH]", text)
    text = _COMMON_TOKEN.sub("[REDACTED_TOKEN]", text)
    return text


def sanitize(value, _depth=0):
    """递归保留结构并脱敏。密钥字段整体替换，不保留原值或长度。"""
    if _depth > 30:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if sensitive_key(key) or str(key).lower() in {
                "ref_audio", "reference_audio", "audio_bytes", "waveform", "transcript",
                "source_text", "text", "translation", "raw_text", "dialogue_text",
            }:
                result[str(key)] = "[REDACTED]"
            else:
                result[str(key)] = sanitize(item, _depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        return [sanitize(item, _depth + 1) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_text(value)


def safe_log(level, code, message, **fields):
    return {"ts": time.time(), "level": str(level), "code": str(code),
            "message": redact_text(message), "fields": sanitize(fields)}


def _json_bytes(value):
    return (json.dumps(sanitize(value), ensure_ascii=False, sort_keys=True,
                       indent=2, allow_nan=False) + "\n").encode("utf-8")


def export_diagnostics(store, project_id, destination=None):
    """导出单一 ZIP，返回路径与 SHA256。

    ZIP 成员固定为 manifest.json/project.json/items.json/errors.json/events.json，
    不使用绝对路径，不嵌入数据库或语音。目标目录不存在时创建；同目录临时文件
    完成后用 ``os.replace`` 原子发布。
    """
    payload = store.export_project(project_id)
    destination = Path(destination or os.environ.get("STALKER_VOICE_DATA_DIR") or ".")
    if destination.suffix.lower() == ".zip":
        target = destination
        parent = destination.parent
    else:
        parent = destination
        target = destination / ("zh_voice_diagnostics_%s.zip" % project_id)
    parent = parent.expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    members = {
        "project.json": payload["project"],
        "items.json": payload["items"],
        "errors.json": payload["errors"],
        "events.json": payload["events"],
    }
    hashes = {name: hashlib.sha256(_json_bytes(data)).hexdigest()
              for name, data in members.items()}
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "created_at": time.time(),
        "privacy": "metadata-only; no credentials, transcripts, audio or database",
        "members": hashes,
    }
    fd, temporary = tempfile.mkstemp(prefix=".zh_voice_diag_", suffix=".zip", dir=str(parent))
    os.close(fd)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in (("manifest.json", manifest), *members.items()):
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                archive.writestr(info, _json_bytes(data))
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return {"path": str(target), "sha256": digest, "members": sorted(members)}
