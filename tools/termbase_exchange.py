#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""TBX / TMX / CSV 导入导出命令行。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
from stalker_translate_core.exchange import (  # noqa: E402
    export_csv,
    export_tbx,
    export_tmx,
    import_csv,
    import_tbx,
    import_tmx,
)
from stalker_translate_core.termbase import Termbase  # noqa: E402


def _load_rows(path: Path) -> list[dict]:
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("exchange input must be a JSON array of row objects")
    return rows


def _write_rows(path: Path, rows: list[dict]) -> None:
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="TBX / TMX / CSV 术语交换")
    sub = parser.add_subparsers(dest="command", required=True)
    tbx_out = sub.add_parser("tbx-export")
    tbx_out.add_argument("--termbase", required=True, type=Path)
    tbx_out.add_argument("--out", required=True, type=Path)
    tbx_in = sub.add_parser("tbx-import")
    tbx_in.add_argument("--in", dest="input", required=True, type=Path)
    tbx_in.add_argument("--out", required=True, type=Path)
    for name in ("tmx-export", "csv-export"):
        export = sub.add_parser(name)
        export.add_argument("--in", dest="input", required=True, type=Path)
        export.add_argument("--out", required=True, type=Path)
        export.add_argument("--source-lang", default="ru")
        export.add_argument("--target-lang", default="zh-Hans")
    for name in ("tmx-import", "csv-import"):
        import_parser = sub.add_parser(name)
        import_parser.add_argument("--in", dest="input", required=True, type=Path)
        import_parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "tbx-export":
        store = Termbase(str(args.termbase))
        layers = store.load_layers()
        table = dict(layers["canon_table"])
        table.update(layers["names_table"])
        export_tbx(table, args.out, layers["details"])
        result = {"entries": len(table), "output": str(args.out)}
    elif args.command == "tbx-import":
        rows = import_tbx(args.input)
        _write_rows(args.out, rows)
        result = {"entries": len(rows), "output": str(args.out)}
    elif args.command in ("tmx-export", "csv-export"):
        rows = _load_rows(args.input)
        exporter = export_tmx if args.command == "tmx-export" else export_csv
        exporter(rows, args.out, source_lang=args.source_lang,
                 target_lang=args.target_lang)
        result = {"entries": len(rows), "output": str(args.out)}
    else:
        rows = import_tmx(args.input) if args.command == "tmx-import" \
            else import_csv(args.input)
        _write_rows(args.out, rows)
        result = {"entries": len(rows), "output": str(args.out)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
