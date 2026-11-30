# -*- coding: utf-8 -*-
"""构建 / 校验 zh_voice 在线插件包与发布清单。

离线完整包（7.2GB）超 GitHub 限制，走外部分发，不进列车清单；
列车资产为在线插件包 zh_voice_plugin_<版本>.zip。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def version() -> str:
    return str(json.loads((ROOT / "versions.json").read_text(
        encoding="utf-8"))["zh_voice"])


def core_version() -> str:
    return str(json.loads((ROOT / "versions.json").read_text(
        encoding="utf-8"))["core"])


def zip_path() -> Path:
    return DIST / ("zh_voice_plugin_%s.zip" % version())


def manifest_path() -> Path:
    return DIST / ("zh_voice_plugin_%s.manifest.json" % version())


def build() -> dict[str, Any]:
    import subprocess
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools/build_voice_plugin.py"),
         "--output", str(zip_path())],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError("zh_voice 插件包构建失败：%s" % proc.stderr[-400:])
    package = zip_path()
    details: dict[str, Any] = {
        "product": "zh_voice",
        "version": version(),
        "core": core_version(),
        "package": package.name,
        "package_size": package.stat().st_size,
        "package_sha256": sha256(package),
        "runtime_protocol": json.loads(
            zipfile.ZipFile(package).read(
                "PLUGIN_PACKAGE_MANIFEST.json").decode("utf-8")
        ).get("runtime_protocol"),
        "offline_package_note": (
            "离线完整包 zh_voice_offline_full_%s.zip（四组件 CPU/CUDA12/"
            "CUDA13/Vulkan，约 9.5GB）超 GitHub 单文件上限，走网盘/直接"
            "拷贝分发；SHA-256 见 dist 旁车文件。" % version()),
    }
    manifest_path().write_text(
        json.dumps(details, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n")
    return details


def check() -> dict[str, Any]:
    details = json.loads(manifest_path().read_text(encoding="utf-8"))
    package = zip_path()
    actual = {
        "product": "zh_voice", "version": version(), "core": core_version(),
        "package": package.name, "package_size": package.stat().st_size,
        "package_sha256": sha256(package),
    }
    for key, value in actual.items():
        if details.get(key) != value:
            raise ValueError("zh_voice 发布清单 %s 与当前产品不一致" % key)
    return details


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    if args.check:
        details = check()
    else:
        details = build()
    print(json.dumps(details, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
