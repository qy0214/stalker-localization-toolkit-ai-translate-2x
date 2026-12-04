#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建 / 校验通用 STALKER 在线翻译技能包。"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import normalize as _eol  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills/stalker-translate"
ONLINE = ROOT / "products/mcp_online"
ASSETS = ROOT / "assets"
DIST = ROOT / "dist"
ZIP_DATE = (2026, 11, 16, 0, 0, 0)
ASSET_NAMES = (
    "stalker_termbase.json",
    "glossary_builtin.json",
    "xray_pkg.zip",
    "THIRD_PARTY_NOTICES.txt",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def version() -> str:
    return str(json.loads((ROOT / "versions.json").read_text(
        encoding="utf-8"))["skill"])


def core_version() -> str:
    return str(json.loads((ROOT / "versions.json").read_text(
        encoding="utf-8"))["core"])


def zip_path(out_dir: Path = DIST) -> Path:
    return out_dir / ("stalker-translate-skill-%s.zip" % version())


def manifest_path(out_dir: Path = DIST) -> Path:
    return out_dir / ("stalker-translate-skill-%s.manifest.json" % version())


def entries() -> dict[str, Path]:
    result = {name: SKILL / name for name in
              ("SKILL.md", "manifest.json", "GLOSSARY-CORE.md")}
    for path in sorted((SKILL / "scripts").rglob("*.py")):
        result["scripts/" + path.relative_to(SKILL / "scripts").as_posix()] = path
    for name in ("server.py", "cli.py", "config.example.json", "pyproject.toml"):
        result["runtime/" + name] = ONLINE / name
    for package in ("stalker_translate_online", "stalker_translate_core"):
        for path in sorted((ONLINE / package).rglob("*.py")):
            result["runtime/" + package + "/" + path.relative_to(
                ONLINE / package).as_posix()] = path
    for name in ASSET_NAMES:
        result["runtime/assets/" + name] = ASSETS / name
    result["LICENSE"] = ROOT / "LICENSE"
    result["THIRD_PARTY_NOTICES.md"] = ROOT / "THIRD_PARTY_NOTICES.md"
    return result


def build_zip(out_dir: Path = DIST) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    target = zip_path(out_dir)
    tmp = target.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
        for arcname, source in sorted(entries().items()):
            info = zipfile.ZipInfo(arcname, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, _eol.read_entry(arcname, source))
    tmp.replace(target)
    return target


def build_manifest(out_dir: Path = DIST) -> dict[str, Any]:
    target = build_zip(out_dir)
    data = {
        "product": "skill", "version": version(), "runtime": "mcp_online",
        "core": core_version(), "package": target.name,
        "package_size": target.stat().st_size, "package_sha256": sha256(target),
        "skill_sha256": _eol.entry_sha256("SKILL.md", SKILL / "SKILL.md"),
        "glossary_sha256": _eol.entry_sha256("GLOSSARY-CORE.md", SKILL / "GLOSSARY-CORE.md"),
        "wrapper_sha256": _eol.entry_sha256("scripts/stalker_translate.py", SKILL / "scripts/stalker_translate.py"),
        "asset_sha256": {name: _eol.entry_sha256("runtime/assets/" + name, ASSETS / name)
                         for name in ASSET_NAMES},
        "entries": sorted(entries()),
    }
    manifest_path(out_dir).write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n")
    target.with_suffix(".zip.sha256").write_text(
        "%s  %s\n" % (data["package_sha256"], target.name),
        encoding="utf-8", newline="\n")
    return data


def check(out_dir: Path = DIST) -> int:
    errors: list[str] = []
    target = zip_path(out_dir)
    manifest = manifest_path(out_dir)
    if not target.is_file():
        errors.append("发布包不存在：%s" % target)
    if not manifest.is_file():
        errors.append("清单不存在：%s" % manifest)
    if errors:
        for message in errors:
            print("FAIL", message)
        return 1
    expected = entries()
    with zipfile.ZipFile(target) as archive:
        names = sorted(name for name in archive.namelist() if not name.endswith("/"))
        if names != sorted(expected):
            errors.append("zip 条目集合与源文件不一致")
        for arcname, source in expected.items():
            if arcname in archive.namelist() and archive.read(arcname) != _eol.read_entry(arcname, source):
                errors.append("zip 内容不一致：%s" % arcname)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data.get("version") != version():
        errors.append("清单版本与 versions.json 不一致")
    if data.get("package_sha256") != sha256(target):
        errors.append("清单包哈希与 zip 不一致")
    if data.get("asset_sha256") != {name: _eol.entry_sha256("runtime/assets/" + name, ASSETS / name)
                                     for name in ASSET_NAMES}:
        errors.append("清单资产哈希与根 assets/ 不一致")
    if errors:
        for message in errors:
            print("FAIL", message)
        return 1
    print("OK 技能包、包装脚本、运行时与资产哈希一致")
    print("zip=%s sha256=%s" % (target.name, sha256(target)))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--out-dir", default=str(DIST))
    args = parser.parse_args()
    if not args.build and not args.check:
        parser.error("必须指定 --build 或 --check")
    out_dir = Path(args.out_dir)
    if args.build:
        data = build_manifest(out_dir)
        print("已打包：%s（%d 字节）" % (zip_path(out_dir), data["package_size"]))
        print("sha256=%s" % data["package_sha256"])
    return check(out_dir)


if __name__ == "__main__":
    raise SystemExit(main())
