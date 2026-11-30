#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建 zh_voice 轻量在线插件；不包含 runtime、模型或二进制工具链。"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from voice_package_common import (  # noqa: E402
    assert_no_private_paths, iter_payload_files, sha256_file, safe_archive_path,
    write_sha256_sidecar, write_zip,
)

_CORE_DIRS = ("core/stalker_voice_core", "core/stalker_translate_core")
_FORBIDDEN_SUFFIXES = {".exe", ".gguf", ".safetensors", ".bin"}


def _constant(path: Path, name: str) -> int:
    """Read a protocol constant without importing optional runtime packages."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(target, ast.Name) and target.id == name
                   for target in node.targets):
                value = ast.literal_eval(node.value)
                if isinstance(value, int):
                    return value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == name and node.value is not None:
                value = ast.literal_eval(node.value)
                if isinstance(value, int):
                    return value
    raise ValueError("%s 缺少整数常量 %s" % (path, name))


def _product_version() -> str:
    manifest = json.loads(
        (ROOT / "products/zh_voice/manifest.json").read_text(encoding="utf-8-sig")
    )
    return str(manifest["version"])


def build_plugin_package(output):
    output = Path(output)
    version = _product_version()
    entries = []
    sources = []

    def add(source: Path, archive_path: str) -> None:
        archive_path = safe_archive_path(archive_path)
        entries.append({
            "source": source,
            "path": archive_path,
            "size": source.stat().st_size,
            "sha256": sha256_file(source),
        })

    add(ROOT / "plugins/zh_voice/plugin.py", "zh_voice/plugin.py")
    add(ROOT / "products/zh_voice/manifest.json", "zh_voice/manifest.json")
    for relative in (*_CORE_DIRS, "assets"):
        root = ROOT / relative
        sources.append(root)
        for path, payload_path in iter_payload_files(root):
            if path.suffix.lower() in _FORBIDDEN_SUFFIXES or (
                path.suffix.lower() == ".dll" and not payload_path.startswith("vendor/")
            ):
                raise ValueError("在线包不得包含 runtime/模型文件：%s" % payload_path)
            if relative == "assets":
                package_path = "zh_voice/assets/" + payload_path
            else:
                package_path = "zh_voice/%s/%s" % (
                    Path(relative).name, payload_path,
                )
            add(path, package_path)

    manifest = {
        "_format": "zh-voice-plugin/2",
        "id": "zh_voice",
        "version": version,
        "mode": "online",
        "worker_protocol": _constant(
            ROOT / "core/stalker_voice_core/protocol.py", "PROTOCOL_VERSION"
        ),
        "runtime_protocol": _constant(
            ROOT / "core/stalker_translate_core/runtime.py", "RUNTIME_PROTOCOL_VERSION"
        ),
        # file_count 必须与 zip 实际条目数一致（含本清单自身）——
        # 深审 2026-11-30 发现声明 68 vs 实际 69 的语义歧义，修正为自洽。
        "file_count": len(entries) + 1,
        "files": [{key: item[key] for key in ("path", "size", "sha256")}
                  for item in entries],
    }
    manifest_bytes = (json.dumps(
        manifest, ensure_ascii=False, indent=2, allow_nan=False,
    ) + "\n").encode("utf-8")
    assert_no_private_paths(manifest_bytes, [ROOT, *sources])
    write_zip(
        output,
        [(item["source"], item["path"]) for item in entries],
        [("PLUGIN_PACKAGE_MANIFEST.json", manifest_bytes)],
        compresslevel=6,
    )
    digest = write_sha256_sidecar(output)
    return {
        "output": str(output), "size": output.stat().st_size,
        "sha256": digest, "file_count": len(entries) + 1, "mode": "online",
        "version": version, "runtime_protocol": manifest["runtime_protocol"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    print(json.dumps(build_plugin_package(args.output), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
