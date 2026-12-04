#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从已有 staging 重放 0.3.x 离线完整包，注入当前修复后的共享 core。

staging（tmp/full_src_037 等）保存三组件载荷，但不带 COMPONENT_MANIFEST.json，
构建器会重新扫描并生成清单。重放时用硬链接复制 staging 到新版本目录
（不重复占用 12GB 磁盘），再把仓库里当前的 core 与产品元数据覆盖进
offline-base，最后调用 compose_offline_package 产出 full 包与 SHA-256 旁车。

用法：
    python tools/rebuild_voice_offline_from_staging.py \
        --staging tmp/full_src_037 \
        --output dist/zh_voice_offline_full_0.3.8.zip
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from build_voice_offline import compose_offline_package  # noqa: E402

# 需要随版本更新注入 offline-base 的仓库文件（相对 ROOT）。
INJECT_FILES = [
    "products/zh_voice/manifest.json",
    *("core/stalker_voice_core/" + name for name in (
        "pack.py", "project.py", "offline.py", "translate.py", "pipeline.py",
        "audio.py", "discovery.py", "detect.py",
    )),
]


def _copytree_hardlink(source: Path, destination: Path) -> None:
    """硬链接复制目录树；跨设备时回退到复制文件。"""
    destination.mkdir(parents=True, exist_ok=True)
    for current, directories, files in os.walk(source):
        rel = Path(current).relative_to(source)
        target_dir = destination / rel
        for name in directories:
            (target_dir / name).mkdir(parents=True, exist_ok=True)
        for name in files:
            src = Path(current) / name
            dst = target_dir / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(src, dst)
            except OSError:
                shutil.copyfile(src, dst)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", required=True, help="已有 staging 的 components 根目录")
    parser.add_argument("--output", required=True, help="输出 full 包路径")
    args = parser.parse_args(argv)

    staging = Path(args.staging).expanduser().resolve()
    if not staging.is_dir():
        raise SystemExit("staging 不存在：%s" % staging)
    # 接受两种布局：直接是 components 根，或含一个 components/ 子目录。
    if not (staging / "offline-base").is_dir() and (staging / "components").is_dir():
        staging = staging / "components"
    if not (staging / "offline-base").is_dir():
        raise SystemExit("staging 缺少 offline-base 组件目录：%s" % staging)
    version = json.loads((ROOT / "versions.json").read_text(encoding="utf-8"))["zh_voice"]

    with tempfile.TemporaryDirectory(prefix="zhv_offline_rebuild_") as td:
        components = Path(td) / "components"
        _copytree_hardlink(staging, components)
        # staging 内可能残留上一次打包的组件清单（位于 offline-base/components/
        # 下）。它们不进载荷（_GENERATED_TOP 排除），但 _verify_existing_manifest
        # 会据其校验哈希；注入新 core 后必然失配，需移除让构建器重新生成。
        for stale in components.rglob("COMPONENT_MANIFEST.json"):
            if stale.is_file():
                stale.unlink()
        base = components / "offline-base"
        for relative in INJECT_FILES:
            source = ROOT / relative
            target = base / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            # 先断链再写，避免把硬链接写回原 staging。
            if target.exists():
                target.unlink()
            shutil.copyfile(source, target)
        result = compose_offline_package(components, args.output, profile="full")
    print(json.dumps({**result, "staging_version": version}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
