#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用在线 AI 翻译 MCP（本地 stdio，OpenAI 兼容 Provider）。"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import traceback
from collections import OrderedDict
from copy import deepcopy
from typing import Any, Callable

from stalker_translate_core import PROTOCOL_VERSION, tool_result

from .app import check_env, create_app
from .resources import asset_root
from .schema import (
    negotiate_protocol_version,
    normalize_progress,
    supports_structured_content,
    visible_tool_definitions,
)

SERVER_NAME = "stalker-translate-online"
SERVER_VERSION = "0.3.1"
_INSTRUCTIONS = (
    "STALKER 在线翻译（共享全链，2.x 同源筛选器/闸门/回写规则）。"
    "配置了 API 时：scan_project 估算 → translate_project（异步 job_id）→ "
    "job_status 轮询 → 只有 succeeded 可报完成 → validate_output 终核。"
    "无 API、用平台对话 AI 翻译时：plan_translation 报价定模式 → "
    "extract_batch 领一批 TSV → 平台 AI 用 GLOSSARY-CORE.md 作答 → "
    "merge_answers 交回落盘，循环至剩余为 0。"
    "unique>20000 句时 plan 会判 engine_required——停止对话硬翻，改用引擎轨。"
    "密钥只从环境变量读取。"
)


class RequestJobRegistry:
    """JSON-RPC requestId 到异步 job_id 的线程安全映射。"""

    def __init__(self, max_size: int = 4096):
        self.max_size = max(1, int(max_size))
        self._jobs: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _key(request_id: Any) -> str:
        # JSON 编码保留数字/字符串 ID 的类型，不把 0 和 "0" 合并。
        return json.dumps(request_id, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"))

    def bind(self, request_id: Any, job_id: str) -> None:
        with self._lock:
            self._jobs[self._key(request_id)] = job_id
            self._jobs.move_to_end(self._key(request_id))
            while len(self._jobs) > self.max_size:
                self._jobs.popitem(last=False)

    def resolve(self, request_id: Any) -> str | None:
        with self._lock:
            key = self._key(request_id)
            job_id = self._jobs.get(key)
            if job_id is not None:
                self._jobs.move_to_end(key)
            return job_id


class ToolCallCache:
    """有界、并发安全的 tools/call 幂等结果缓存。

    同一个 JSON-RPC id + 工具参数指纹只有一个执行者；并发重试等待该执行
    完成并复用结果。失败结果也会缓存，避免客户端重试重复产生副作用。
    """

    def __init__(self, max_size: int = 256):
        self.max_size = max(1, int(max_size))
        self._results: OrderedDict[str, Any] = OrderedDict()
        self._inflight: set[str] = set()
        self._condition = threading.Condition()

    @staticmethod
    def key(msg_id: Any, name: Any, arguments: Any) -> str:
        fingerprint = json.dumps(
            {"id": msg_id, "method": "tools/call",
             "tool": name, "arguments": arguments},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()

    def run(self, key: str, factory: Callable[[], Any]) -> Any:
        with self._condition:
            while key in self._inflight:
                self._condition.wait()
            if key in self._results:
                self._results.move_to_end(key)
                return deepcopy(self._results[key])
            self._inflight.add(key)
        try:
            outcome = factory()
        except BaseException:
            with self._condition:
                self._inflight.discard(key)
                self._condition.notify_all()
            raise
        with self._condition:
            self._results[key] = deepcopy(outcome)
            self._results.move_to_end(key)
            while len(self._results) > self.max_size:
                self._results.popitem(last=False)
            self._inflight.discard(key)
            self._condition.notify_all()
        return deepcopy(outcome)


class Server:
    def __init__(self):
        self.app = None
        self.send_lock = threading.Lock()
        self._app_lock = threading.Lock()
        self.protocol_version = PROTOCOL_VERSION
        self.request_jobs = RequestJobRegistry()
        self.tool_cache = ToolCallCache()
        # 捕获真实 stdout：core 作业在 redirect_stdout(sys.stderr) 上下文里
        # 运行时，协议响应不能被一起导向 stderr（JSON-RPC 流必须直达宿主）。
        self._out = sys.stdout

    def send(self, obj: dict[str, Any]) -> None:
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        with self.send_lock:
            self._out.write(data + "\n")
            self._out.flush()

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def log(self, message: str) -> None:
        sys.stderr.write("[%s] %s\n" % (SERVER_NAME, message))
        sys.stderr.flush()

    def load(self):
        if self.app is None:
            with self._app_lock:
                if self.app is None:
                    self.app = create_app()
        return self.app

    def result(self, msg_id: Any, result: dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "id": msg_id, "result": result})

    def error(self, msg_id: Any, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": msg_id,
                   "error": {"code": code, "message": message}})

    def handle(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            self.protocol_version = negotiate_protocol_version(
                params.get("protocolVersion"))
            self.result(msg_id, {
                "protocolVersion": self.protocol_version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": _INSTRUCTIONS,
            })
        elif method in ("notifications/initialized", "initialized"):
            return
        elif method == "ping":
            if msg_id is not None:
                self.result(msg_id, {})
        elif method == "tools/list":
            self.result(msg_id, {"tools": visible_tool_definitions(
                self.protocol_version)})
        elif method == "notifications/cancelled":
            if "requestId" in params:
                job_id = self.request_jobs.resolve(params["requestId"])
            else:
                job_id = params.get("job_id")  # 兼容旧客户端
            if job_id is not None and self.app is not None:
                self.app[3].cancel(job_id)
            return
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if msg_id is None:
                # 通知没有可复用的 JSON-RPC id，不执行有副作用的工具。
                return
            cache_key = self.tool_cache.key(msg_id, name, args)

            def invoke() -> tuple[Any, bool]:
                try:
                    payload = self.call_tool(name, args, params.get("_meta"), msg_id)
                    return payload, False
                except Exception as exc:
                    self.log("%s 失败：%s\n%s" % (name, exc, traceback.format_exc()))
                    return {"error": "%s: %s" % (type(exc).__name__, exc)}, True

            payload, is_error = self.tool_cache.run(cache_key, invoke)
            self.result(msg_id, self._render_tool_result(payload, is_error))
        elif msg_id is not None:
            self.error(msg_id, -32601, "未实现的方法：%s" % method)

    def _render_tool_result(self, payload: Any, is_error: bool) -> dict[str, Any]:
        result = tool_result(payload, is_error)
        if supports_structured_content(self.protocol_version):
            result["structuredContent"] = (
                payload if isinstance(payload, dict) else {"result": payload})
        return result

    def call_tool(self, name: str, args: dict[str, Any],
                  meta: dict[str, Any] | None,
                  request_id: Any = None) -> dict[str, Any]:
        cfg, provider, service, jobs = self.load()
        if name == "check_env":
            return check_env(cfg, provider, asset_root(), bool(args.get("deep")), service)
        if name == "scan_project":
            return jobs.scan(str(args.get("input_dir") or ""))
        if name == "translate_text":
            result = service.translate(
                str(args.get("text") or ""),
                str(args.get("source_lang") or "auto"),
                str(args.get("target_lang") or "chs"),
                str(args.get("context") or ""),
            )
            return {
                "translation": result.text, "source": result.source_text,
                "provider": result.provider, "model": result.model,
                "cache_hit": result.cache_hit, "retained_source": result.retained_source,
                "usage": result.usage.__dict__,
                "quality_issues": [{"code": i.code, "message": i.message}
                                   for i in result.issues],
            }
        if name == "translate_project":
            if meta is not None and "progressToken" in meta:
                token = meta["progressToken"]
            else:
                token = args.get("_progress_token")

            def progress(payload: dict[str, Any]) -> None:
                if token is not None:
                    self.notify("notifications/progress", {
                        "progressToken": token, **normalize_progress(payload)})

            job_id = jobs.start(
                str(args.get("input_dir") or ""),
                str(args.get("output_dir") or "") or None,
                str(args.get("source_lang") or "auto"),
                str(args.get("target_lang") or "chs"),
                args.get("concurrency"), progress,
            )
            # 必须在 tools/call 响应写出前绑定；0 是合法 requestId。
            if request_id is not None:
                self.request_jobs.bind(request_id, job_id)
            return {"job_id": job_id, "state": "queued"}
        if name == "job_status":
            status = jobs.status(str(args.get("job_id") or ""))
            return {"job_id": status.job_id, "state": status.state.value,
                    "progress": status.progress, "total": status.total,
                    "message": status.message, "output_dir": status.output_dir,
                    "usage": status.usage.__dict__,
                    "issues": [{"code": i.code, "message": i.message,
                                "source_id": i.source_id}
                               for i in status.issues]}
        if name == "job_cancel":
            status = jobs.cancel(str(args.get("job_id") or ""))
            return {"job_id": status.job_id, "state": status.state.value,
                    "message": status.message}
        if name == "validate_output":
            return jobs.validate(str(args.get("input_dir") or ""),
                                 str(args.get("output_dir") or ""))
        if name == "glossary_lookup":
            query = str(args.get("query") or "")
            limit = max(1, min(int(args.get("limit") or 20), 50))
            return {"query": query, "exact": service.glossary.lookup(query),
                    "hits": [{"source": k, "translation": v}
                             for k, v in service.glossary.hits(query, limit)]}
        if name in ("plan_translation", "extract_batch", "merge_answers"):
            from .agentkit import AgentKit
            kit = AgentKit(jobs, cfg)
            if name == "plan_translation":
                return kit.plan(
                    str(args.get("input_dir") or ""),
                    str(args.get("output_dir") or "") or None,
                    str(args.get("source_lang") or "auto"),
                    str(args.get("target_lang") or "chs"),
                )
            if name == "extract_batch":
                return kit.extract(
                    str(args.get("input_dir") or ""),
                    int(args.get("chunk") or 200),
                    int(args.get("part") or 1),
                    str(args.get("output_dir") or "") or None,
                )
            return kit.merge(
                str(args.get("input_dir") or ""),
                str(args.get("answers_file") or ""),
                str(args.get("output_dir") or "") or None,
            )
        raise ValueError("未知工具：%s" % name)


def main() -> int:
    server = Server()
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if isinstance(msg, dict):
            try:
                server.handle(msg)
            except Exception as exc:
                server.log("处理请求异常：%s\n%s" % (exc, traceback.format_exc()))
                if msg.get("id") is not None:
                    server.error(msg["id"], -32603, "内部错误，详见 stderr")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
