# -*- coding: utf-8 -*-
"""通用在线 MCP 工具契约与协议版本能力门控。"""
from __future__ import annotations

import math
from copy import deepcopy
from typing import Any

from stalker_translate_core import mcp as core_mcp
from stalker_translate_core.mcp import TOOL_DEFINITIONS

PROTOCOL_VERSION = core_mcp.PROTOCOL_VERSION
SUPPORTED_PROTOCOL_VERSIONS = getattr(
    core_mcp, "SUPPORTED_PROTOCOL_VERSIONS",
    ("2025-06-18", "2025-03-26", PROTOCOL_VERSION))
STRUCTURED_CONTENT_VERSION = "2025-06-18"

_BY_NAME = {tool["name"]: tool for tool in TOOL_DEFINITIONS}
_READ_ONLY = {"readOnlyHint": True, "destructiveHint": False,
              "openWorldHint": False, "idempotentHint": True}
_OPEN_WORLD = {"readOnlyHint": False, "destructiveHint": False,
               "openWorldHint": True, "idempotentHint": True}
_WRITES_OUTPUT = {"readOnlyHint": False, "destructiveHint": False,
                  "openWorldHint": True, "idempotentHint": True}
_CANCELLES = {"readOnlyHint": False, "destructiveHint": True,
              "openWorldHint": False, "idempotentHint": True}


def _output_schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties,
            "additionalProperties": True}


def _tool(name: str, description: str, input_schema: dict[str, Any],
          annotations: dict[str, bool], properties: dict[str, Any],
          shared: bool = False) -> dict[str, Any]:
    # 独立 ZIP 仍可能携带旧版共享契约；在这里补齐能力，避免修改产品镜像。
    definition = deepcopy(_BY_NAME[name]) if shared else {}
    definition.update({
        "name": name,
        "description": description,
        "inputSchema": input_schema,
        "annotations": dict(annotations),
        "outputSchema": _output_schema(properties),
    })
    return definition


def negotiate_protocol_version(requested: Any) -> str:
    negotiate = getattr(core_mcp, "negotiate_protocol_version", None)
    if negotiate:
        return negotiate(requested)
    return requested if requested in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_VERSION


def supports_structured_content(version: Any) -> bool:
    return version == STRUCTURED_CONTENT_VERSION


def visible_tool_definitions(version: Any) -> list[dict[str, Any]]:
    """2025-06-18 之前的客户端不接收 outputSchema。"""
    tools = deepcopy(ONLINE_TOOL_DEFINITIONS)
    if not supports_structured_content(version):
        for tool in tools:
            tool.pop("outputSchema", None)
    return tools


def _progress_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def _normalize_progress(payload: dict[str, Any]) -> dict[str, Any]:
    phase = str(payload.get("phase") or "translate")
    progress = _progress_number(payload.get("progress"))
    if progress is None:
        progress = _progress_number(payload.get("file_idx"))
    total = _progress_number(payload.get("total"))
    if total is None:
        total = _progress_number(payload.get("files"))
    if progress is None:
        progress = 0
    if phase == "done":
        progress = total if total is not None else max(1, progress)
    message = payload.get("message")
    if not isinstance(message, str) or not message:
        if phase == "scan":
            message = "正在扫描项目"
        elif phase == "done":
            message = "任务已结束：%s" % (payload.get("state") or "unknown")
        else:
            message = "正在翻译"
            if payload.get("file"):
                message += " %s" % payload["file"]
            if payload.get("reqs") is not None:
                message += "（请求 %s）" % payload["reqs"]
    result: dict[str, Any] = {"progress": progress}
    if total is not None:
        result["total"] = total
    result["message"] = message
    return result


normalize_progress = getattr(core_mcp, "normalize_progress", _normalize_progress)

ONLINE_TOOL_DEFINITIONS = [
    _tool(
        "check_env",
        "检查在线 Provider、共享资产、术语库与翻译流水线；deep=true 会发送测试翻译。",
        {"type": "object", "properties": {
            "deep": {"type": "boolean", "default": False}}},
        _OPEN_WORLD,
        {"ready": {"type": "boolean"}, "server": {"type": "object"},
         "provider": {"type": "string"}, "model": {"type": "string"},
         "endpoint": {"type": "object"}, "asset_sha256": {"type": "object"},
         "probe_ok": {"type": "boolean"}}, shared=True),
    _tool(
        "scan_project",
        "只读扫描 X-Ray 文本 XML，统计文件、条目、字符与预估 token/费用，不请求模型。",
        {"type": "object", "properties": {
            "input_dir": {"type": "string", "description": "MOD 根目录"}},
         "required": ["input_dir"]},
        _READ_ONLY,
        {"input_dir": {"type": "string"}, "files": {"type": "integer"},
         "entries": {"type": "integer"}, "characters": {"type": "integer"},
         "estimated_input_tokens": {"type": "integer"},
         "estimated_cost": {"type": "number"}, "mode": {"type": "string"}}),
    _tool(
        "translate_text",
        "翻译一小段 STALKER 文本，自动套用术语库；长文本使用 translate_project。",
        {"type": "object", "properties": {
            "text": {"type": "string"}, "context": {"type": "string"},
            "source_lang": {"type": "string", "enum": ["auto", "rus", "eng", "ukr"]},
            "target_lang": {"type": "string", "enum": ["chs", "eng", "rus", "ukr"]}},
         "required": ["text"]},
        _OPEN_WORLD,
        {"translation": {"type": "string"}, "source": {"type": "string"},
         "provider": {"type": "string"}, "model": {"type": "string"},
         "cache_hit": {"type": "boolean"},
         "retained_source": {"type": "boolean"}, "usage": {"type": "object"},
         "quality_issues": {"type": "array"}}, shared=True),
    _tool(
        "translate_project",
        "异步翻译 X-Ray 文本 XML；立即返回 job_id，不覆盖源文件。",
        {"type": "object", "properties": {
            "input_dir": {"type": "string"}, "output_dir": {"type": "string"},
            "source_lang": {"type": "string", "enum": ["auto", "rus", "eng", "ukr"]},
            "target_lang": {"type": "string", "enum": ["chs", "eng", "rus", "ukr"]},
            "concurrency": {"type": "integer", "minimum": 1, "maximum": 16}},
         "required": ["input_dir"]},
        _WRITES_OUTPUT,
        {"job_id": {"type": "string"}, "state": {"type": "string"},
         "message": {"type": "string"}}),
    _tool(
        "job_status",
        "查询异步翻译任务状态、进度、token 与问题。",
        {"type": "object", "properties": {"job_id": {"type": "string"}},
         "required": ["job_id"]},
        _READ_ONLY,
        {"job_id": {"type": "string"}, "state": {"type": "string"},
         "progress": {"type": "number"}, "total": {"type": "number"},
         "message": {"type": "string"}, "output_dir": {"type": "string"},
         "usage": {"type": "object"}, "issues": {"type": "array"}}),
    _tool(
        "job_cancel",
        "取消异步翻译任务；已写出文件保留。",
        {"type": "object", "properties": {"job_id": {"type": "string"}},
         "required": ["job_id"]},
        _CANCELLES,
        {"job_id": {"type": "string"}, "state": {"type": "string"},
         "message": {"type": "string"}}),
    _tool(
        "validate_output",
        "核对源与输出的 ID 集合、占位符、换行和中文产出。",
        {"type": "object", "properties": {
            "input_dir": {"type": "string"}, "output_dir": {"type": "string"}},
         "required": ["input_dir", "output_dir"]},
        _READ_ONLY,
        {"ok": {"type": "boolean"}, "checked_entries": {"type": "integer"},
         "missing_files": {"type": "integer"}, "issues": {"type": "array"}}),
    _tool(
        "glossary_lookup",
        "查询共享术语库；不请求模型。",
        {"type": "object", "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50}},
         "required": ["query"]},
        _READ_ONLY,
        {"query": {"type": "string"}, "exact": {"type": ["string", "null"]},
         "hits": {"type": "array"}}),
    _tool(
        "plan_translation",
        "对话技能第一步：本地全链收集（直取/筛选当场落盘）并给出规模报价与模式判定。",
        {"type": "object", "properties": {
            "input_dir": {"type": "string"}, "output_dir": {"type": "string"},
            "source_lang": {"type": "string", "enum": ["auto", "rus", "eng", "ukr"]},
            "target_lang": {"type": "string", "enum": ["chs", "eng", "rus", "ukr"]}},
         "required": ["input_dir"]},
        {"readOnlyHint": False, "destructiveHint": False,
         "openWorldHint": False, "idempotentHint": True},
        {"output_dir": {"type": "string"}, "unique_sentences": {"type": "integer"},
         "pending_keys": {"type": "integer"}, "dialog_batches_at_200": {"type": "integer"},
         "mode": {"type": "string"}, "state": {"type": "string"},
         "note": {"type": "string"}}),
    _tool(
        "extract_batch",
        "领取一批待答句子并写入紧凑 TSV；已作答与已直取句子自动缺席。",
        {"type": "object", "properties": {
            "input_dir": {"type": "string"},
            "chunk": {"type": "integer", "minimum": 1, "maximum": 1000},
            "part": {"type": "integer", "minimum": 1},
            "output_dir": {"type": "string"}},
         "required": ["input_dir"]},
        {"readOnlyHint": False, "destructiveHint": False,
         "openWorldHint": False, "idempotentHint": True},
        {"batch_file": {"type": "string"}, "part": {"type": "integer"},
         "of": {"type": "integer"}, "rows": {"type": "integer"},
         "unique_remaining_total": {"type": "integer"}, "state": {"type": "string"}}),
    _tool(
        "merge_answers",
        "交回作答 TSV，经闸门校验与术语回填后落盘，并返回剩余规模。",
        {"type": "object", "properties": {
            "input_dir": {"type": "string"},
            "answers_file": {"type": "string", "description": "答案 TSV 路径"},
            "output_dir": {"type": "string"}},
         "required": ["input_dir", "answers_file"]},
        {"readOnlyHint": False, "destructiveHint": False,
         "openWorldHint": False, "idempotentHint": True},
        {"sentences_applied": {"type": "integer"},
         "keys_answered": {"type": "integer"},
         "unique_remaining": {"type": "integer"},
         "output_dir": {"type": "string"}, "state": {"type": "string"},
         "note": {"type": "string"}}),
]
