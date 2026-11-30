#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stalker-translate-online 命令行入口。"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from stalker_translate_core.assets import resolve_asset_root

from .app import check_env, create_app
from .server import main as serve_main


def emit(obj, as_json: bool = True) -> None:
    if as_json:
        print(json.dumps(obj, ensure_ascii=False, indent=2))
    elif isinstance(obj, str):
        print(obj)
    else:
        print(json.dumps(obj, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stalker-translate-online")
    parser.add_argument("--config", help="配置文件路径")
    parser.add_argument("--plain", action="store_true", help="纯文本输出")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check"); p.add_argument("--deep", action="store_true")
    p = sub.add_parser("scan"); p.add_argument("input_dir")
    p = sub.add_parser("translate-text"); p.add_argument("text"); p.add_argument("--source-lang", default="auto"); p.add_argument("--target-lang", default="chs"); p.add_argument("--context", default="")
    p = sub.add_parser("translate"); p.add_argument("input_dir"); p.add_argument("--output-dir"); p.add_argument("--source-lang", default="auto"); p.add_argument("--target-lang", default="chs"); p.add_argument("--concurrency", type=int)
    p = sub.add_parser("status"); p.add_argument("job_id")
    p = sub.add_parser("cancel"); p.add_argument("job_id")
    p = sub.add_parser("validate"); p.add_argument("input_dir"); p.add_argument("output_dir")
    p = sub.add_parser("glossary"); p.add_argument("query"); p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("plan"); p.add_argument("input_dir"); p.add_argument("--output-dir")
    p.add_argument("--source-lang", default="auto"); p.add_argument("--target-lang", default="chs")
    p = sub.add_parser("extract"); p.add_argument("input_dir")
    p.add_argument("--chunk", type=int, default=200); p.add_argument("--part", type=int, default=1)
    p.add_argument("--output-dir"); p.add_argument("--source-lang", default="auto"); p.add_argument("--target-lang", default="chs")
    p = sub.add_parser("merge"); p.add_argument("input_dir"); p.add_argument("answers_file")
    p.add_argument("--output-dir"); p.add_argument("--source-lang", default="auto"); p.add_argument("--target-lang", default="chs")
    p = sub.add_parser("preview"); p.add_argument("input_dir")
    p.add_argument("--output-dir"); p.add_argument("--source-lang", default="auto"); p.add_argument("--target-lang", default="chs")
    p.add_argument("--limit", type=int)
    p = sub.add_parser("review"); p.add_argument("input_dir")
    p.add_argument("--output-dir"); p.add_argument("--source-lang", default="auto"); p.add_argument("--target-lang", default="chs")
    p.add_argument("--decisions-file"); p.add_argument("--approve", nargs="*", default=[])
    p.add_argument("--reject", nargs="*", default=[])
    p = sub.add_parser("polish"); p.add_argument("input_dir")
    p.add_argument("--output-dir"); p.add_argument("--source-lang", default="auto"); p.add_argument("--target-lang", default="chs")
    sub.add_parser("serve")
    args = parser.parse_args(argv)

    if args.command == "serve":
        return serve_main()
    cfg, provider, service, jobs = create_app(args.config)
    if args.command == "check":
        root = resolve_asset_root(Path(__file__).resolve().parent.parent / "__init__.py",
                                  "assets")
        emit(check_env(cfg, provider, root, args.deep, service), not args.plain)
    elif args.command == "scan":
        emit(jobs.scan(args.input_dir), not args.plain)
    elif args.command == "translate-text":
        result = service.translate(args.text, args.source_lang,
                                   args.target_lang, args.context)
        emit(result.text if args.plain else {
            "translation": result.text, "retained_source": result.retained_source,
            "cache_hit": result.cache_hit, "usage": result.usage.__dict__,
            "issues": [i.code for i in result.issues],
        }, not args.plain)
    elif args.command == "translate":
        job_id = jobs.start(args.input_dir, args.output_dir,
                            args.source_lang, args.target_lang,
                            args.concurrency)
        while True:
            status = jobs.status(job_id)
            if status.state.value in ("succeeded", "needs_review", "failed",
                                      "cancelled"):
                emit({"job_id": job_id, "state": status.state.value,
                      "progress": status.progress, "total": status.total,
                      "message": status.message,
                      "output_dir": status.output_dir,
                      "usage": status.usage.__dict__,
                      "issues": [i.code for i in status.issues]},
                     not args.plain)
                return 0 if status.state.value == "succeeded" else 1
            time.sleep(0.2)
    elif args.command == "status":
        status = jobs.status(args.job_id)
        emit({"job_id": status.job_id, "state": status.state.value,
              "progress": status.progress, "total": status.total,
              "message": status.message}, not args.plain)
    elif args.command == "cancel":
        status = jobs.cancel(args.job_id)
        emit({"job_id": status.job_id, "state": status.state.value,
              "message": status.message}, not args.plain)
    elif args.command == "validate":
        result = jobs.validate(args.input_dir, args.output_dir)
        emit(result, not args.plain)
        return 0 if result.get("ok") else 1
    elif args.command == "glossary":
        emit({"exact": service.glossary.lookup(args.query),
              "hits": [{"source": k, "translation": v}
                       for k, v in service.glossary.hits(args.query, args.limit)]},
             not args.plain)
    elif args.command in ("plan", "extract", "merge", "preview", "review",
                          "polish"):
        from .agentkit import AgentKit
        kit = AgentKit(jobs, cfg)
        if args.command == "plan":
            emit(kit.plan(args.input_dir, args.output_dir,
                          args.source_lang, args.target_lang), not args.plain)
        elif args.command == "extract":
            emit(kit.extract(args.input_dir, args.chunk, args.part,
                             args.output_dir, args.source_lang,
                             args.target_lang), not args.plain)
        elif args.command == "merge":
            emit(kit.merge_answers(args.input_dir, args.answers_file,
                                   args.output_dir, args.source_lang,
                                   args.target_lang), not args.plain)
        elif args.command == "preview":
            emit(kit.preview(args.input_dir, args.output_dir,
                             args.source_lang, args.target_lang,
                             args.limit), not args.plain)
        elif args.command == "review":
            emit(kit.review(args.input_dir, output_dir=args.output_dir,
                            source_lang=args.source_lang,
                            target_lang=args.target_lang,
                            decisions_file=args.decisions_file,
                            approve=args.approve, reject=args.reject),
                 not args.plain)
        else:
            result = kit.polish(args.input_dir, args.output_dir,
                                args.source_lang, args.target_lang)
            emit(result, not args.plain)
            return 0 if result.get("hard_gates_ok") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
