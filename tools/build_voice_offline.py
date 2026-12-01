#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建 zh_voice 组件化离线包：base、CUDA 12/13、Vulkan 与 full。"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from voice_package_common import (  # noqa: E402
    assert_no_private_paths, canonical_digest, iter_payload_files, safe_archive_path,
    sha256_file, write_sha256_sidecar, write_zip,
)

COMPONENT_BACKENDS = {
    "offline-base": "cpu",
    "offline-cuda12": "cuda",
    "offline-cuda13": "cuda13",
    "offline-vulkan": "vulkan",
}
PHYSICAL_COMPONENTS = tuple(COMPONENT_BACKENDS)
PROFILES = ("base", "cuda12", "cuda13", "vulkan", "full")
_GENERATED_TOP = {
    "COMPONENT_MANIFEST.json", "OFFLINE_MANIFEST.json", "启动语音工坊.bat",
    "components",
}
_LAUNCHER = """@echo off
setlocal EnableExtensions
chcp 65001 >nul
rem %~dp0 尾反斜杠会转义 --root 闭引号；%%~fI 规范化去掉它，拼接引用统一加 \\。
for %%%%I in ("%~dp0") do set "VOICE_ROOT=%%%%~fI"
set "PYTHON=%VOICE_ROOT%\\runtime\\python.exe"
if not exist "%PYTHON%" (
  echo [BLOCKED] offline-base runtime missing: runtime\\python.exe
  echo [BLOCKED] 请确认已完整解压（runtime 目录必须与本 BAT 在同一层）。
  pause
  exit /b 3
)
if not defined STALKER_VOICE_BACKEND set "STALKER_VOICE_BACKEND=auto"
set "PYTHONPATH=%VOICE_ROOT%\\core;%PYTHONPATH%"
set "PATH=%VOICE_ROOT%\\bin;%PATH%"
"%PYTHON%" -m stalker_voice_core.offline --root "%VOICE_ROOT%" --backend "%STALKER_VOICE_BACKEND%" --launch %*
set "VOICE_EXIT=%ERRORLEVEL%"
if not "%VOICE_EXIT%"=="0" (
  echo [BLOCKED] offline preflight failed; see JSON report above.
  pause
)
exit /b %VOICE_EXIT%
"""


class OfflineComponentError(ValueError):
    """Invalid or stale component input."""


class OfflineComponentsBlocked(OfflineComponentError):
    """Required components are absent; no partial full package is published."""

    def __init__(self, blocked):
        self.blocked = list(blocked)
        super().__init__("; ".join(item["message"] for item in self.blocked))


@dataclass
class ComponentPayload:
    name: str
    source: Path
    files: list[dict]

    @property
    def backend(self):
        return COMPONENT_BACKENDS[self.name]

    @property
    def sha256(self):
        return canonical_digest([
            {key: item[key] for key in ("path", "size", "sha256")}
            for item in self.files
        ])


def _constant(path: Path, name: str) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else (
            [node.target] if isinstance(node, ast.AnnAssign) else []
        )
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            value = ast.literal_eval(node.value)
            if isinstance(value, int):
                return value
    raise ValueError("%s 缺少整数常量 %s" % (path, name))


def _version() -> str:
    return str(json.loads(
        (ROOT / "products/zh_voice/manifest.json").read_text(encoding="utf-8-sig")
    )["version"])


def _protocols() -> tuple[int, int]:
    return (
        _constant(ROOT / "core/stalker_voice_core/protocol.py", "PROTOCOL_VERSION"),
        _constant(ROOT / "core/stalker_translate_core/runtime.py", "RUNTIME_PROTOCOL_VERSION"),
    )


def _file_record(source: Path, relative: str) -> dict:
    return {
        "source": source, "path": safe_archive_path(relative),
        "size": source.stat().st_size, "sha256": sha256_file(source),
    }


def _scan_component(name: str, source: Path) -> list[dict]:
    files = [
        _file_record(path, relative)
        for path, relative in iter_payload_files(source, excluded_top=_GENERATED_TOP)
    ]
    files.sort(key=lambda item: item["path"])
    return files


def _validate_base(files: list[dict]) -> None:
    paths = {item["path"] for item in files}
    required = {
        "runtime/python.exe", "runtime/Lib/site-packages/torch/__init__.py",
        "core/stalker_voice_core/webui.py", "core/stalker_voice_core/offline.py",
        "core/stalker_translate_core/runtime.py",
        "bin/ffmpeg.exe", "bin/ffprobe.exe", "bin/JSGME.exe", "xrkit/xrkit_cli.exe",
        "models/Qwen3-TTS-12Hz-0.6B-Base/model.safetensors",
        "models/faster-whisper-small/model.bin",
    }
    missing = sorted(required - paths)
    if missing:
        raise OfflineComponentError("offline-base 缺少必需组件：%s" % ", ".join(missing))
    if any(path.startswith("runtime/Lib/site-packages/nvidia/") for path in paths):
        raise OfflineComponentError("offline-base 混入 NVIDIA 运行库；加速组件必须独立")
    for item in files:
        path = item["path"]
        if path.startswith("runtime/Lib/site-packages/torch-") \
                and path.endswith(".dist-info/METADATA"):
            text = item["source"].read_text(encoding="utf-8", errors="replace")
            if any(line.lower().startswith("version:") and "+cu" in line.lower()
                   for line in text.splitlines()):
                raise OfflineComponentError(
                    "offline-base 的 torch 是 CUDA wheel；请提供 CPU wheel"
                )


def _validate_accelerator(name: str, files: list[dict]) -> None:
    if not files:
        raise OfflineComponentError("加速组件不能为空：%s" % name)
    if not any(item["path"].startswith(("runtime/", "bin/", "backends/"))
               for item in files):
        raise OfflineComponentError("加速组件没有 runtime/bin/backends 载荷：%s" % name)


def _verify_existing_manifest(name: str, source: Path, files: list[dict]) -> None:
    candidates = (
        source / "COMPONENT_MANIFEST.json",
        source / "components" / name / "COMPONENT_MANIFEST.json",
    )
    manifest_path = next((path for path in candidates if path.is_file()), None)
    if manifest_path is None:
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise OfflineComponentError("组件清单非法：%s" % manifest_path.name) from exc
    if not isinstance(manifest, dict) or manifest.get("_format") != "zh-voice-component/1":
        raise OfflineComponentError("组件清单格式不符：%s" % name)
    if manifest.get("name") != name or manifest.get("backend") != COMPONENT_BACKENDS[name]:
        raise OfflineComponentError("组件标识或后端不符：%s" % name)
    worker_protocol, runtime_protocol = _protocols()
    if manifest.get("worker_protocol") != worker_protocol \
            or manifest.get("runtime_protocol") != runtime_protocol:
        raise OfflineComponentError("组件 protocol 已过期：%s" % name)
    expected = manifest.get("files")
    if not isinstance(expected, list):
        raise OfflineComponentError("组件清单缺少 files：%s" % name)
    actual = {item["path"]: item for item in files}
    declared = {}
    for item in expected:
        if not isinstance(item, dict):
            raise OfflineComponentError("组件文件条目非法：%s" % name)
        try:
            path = safe_archive_path(item.get("path"))
        except ValueError as exc:
            raise OfflineComponentError("组件清单路径不安全：%r" % item.get("path")) from exc
        if path in declared:
            raise OfflineComponentError("组件清单路径重复：%s" % path)
        declared[path] = item
    if set(declared) != set(actual):
        raise OfflineComponentError("组件目录与清单不一致：%s" % name)
    for path, item in actual.items():
        record = declared[path]
        if record.get("size") != item["size"] or record.get("sha256") != item["sha256"]:
            raise OfflineComponentError("组件文件哈希/大小已变化：%s" % path)
    payload_hash = canonical_digest([
        {"path": item["path"], "size": item["size"], "sha256": item["sha256"]}
        for item in files
    ])
    if manifest.get("sha256") != payload_hash:
        raise OfflineComponentError("组件载荷哈希不符：%s" % name)


def discover_component(name: str, source_dir: str | Path) -> ComponentPayload:
    if name not in PHYSICAL_COMPONENTS:
        raise OfflineComponentError("不存在的物理组件：%s" % name)
    source = Path(source_dir).expanduser().resolve()
    files = _scan_component(name, source)
    _verify_existing_manifest(name, source, files)
    if name == "offline-base":
        _validate_base(files)
    else:
        _validate_accelerator(name, files)
    return ComponentPayload(name=name, source=source, files=files)


def _component_manifest(payload: ComponentPayload, payload_root="") -> tuple[dict, bytes]:
    worker_protocol, runtime_protocol = _protocols()
    manifest = {
        "_format": "zh-voice-component/1",
        "name": payload.name,
        "backend": payload.backend,
        "kind": "base" if payload.name == "offline-base" else "accelerator",
        "version": _version(),
        "worker_protocol": worker_protocol,
        "runtime_protocol": runtime_protocol,
        "payload_root": payload_root,
        "file_count": len(payload.files),
        "files": [{key: item[key] for key in ("path", "size", "sha256")}
                  for item in payload.files],
        "sha256": payload.sha256,
    }
    data = (json.dumps(
        manifest, ensure_ascii=False, indent=2, allow_nan=False,
    ) + "\n").encode("utf-8")
    assert_no_private_paths(data, [ROOT, payload.source])
    return manifest, data


def _json_bytes(value) -> bytes:
    return (json.dumps(
        value, ensure_ascii=False, indent=2, allow_nan=False,
    ) + "\n").encode("utf-8")


def _compose_payloads(payloads: list[ComponentPayload], profile: str,
                      output: Path, progress=None) -> dict:
    worker_protocol, runtime_protocol = _protocols()
    entries = []
    extras = []
    component_records = {}
    for payload in payloads:
        if payload.name == "offline-base":
            prefix = ""
        else:
            prefix = "components/%s/payload" % payload.name
        for item in payload.files:
            archive_path = prefix + ("/" + item["path"] if prefix else item["path"])
            entries.append((item["source"], archive_path))
        manifest, data = _component_manifest(payload, prefix)
        manifest_path = "components/%s/COMPONENT_MANIFEST.json" % payload.name
        extras.append((manifest_path, data))
        component_records[payload.name] = {
            "backend": payload.backend,
            "manifest": manifest_path,
            "manifest_sha256": _sha256_bytes(data),
            "payload_root": prefix,
            "file_count": len(payload.files),
            "sha256": payload.sha256,
        }
    launcher = _LAUNCHER.encode("utf-8")
    assert_no_private_paths(launcher, [ROOT, *(item.source for item in payloads)])
    extras.append(("启动语音工坊.bat", launcher))
    files = []
    for source, archive_path in entries:
        files.append({
            "path": archive_path, "size": source.stat().st_size,
            "sha256": sha256_file(source),
        })
    for archive_path, data in extras:
        files.append({
            "path": archive_path, "size": len(data),
            "sha256": _sha256_bytes(data),
        })
    files.sort(key=lambda item: item["path"])
    names = [payload.name for payload in payloads]
    manifest = {
        "_format": "zh-voice-offline/2",
        "id": "zh_voice",
        "version": _version(),
        "profile": profile,
        "status": "ready",
        "worker_protocol": worker_protocol,
        "runtime_protocol": runtime_protocol,
        "component_order": names,
        "components": component_records,
        "required_components": list(PHYSICAL_COMPONENTS) if profile == "full" else names,
        "blocked": [],
        "file_count": len(files),
        "archive_entries": len(files) + 1,
        "files": files,
    }
    offline_data = _json_bytes(manifest)
    assert_no_private_paths(
        offline_data, [ROOT, *(payload.source for payload in payloads)],
    )
    write_zip(
        output, entries, [*extras, ("OFFLINE_MANIFEST.json", offline_data)],
        compresslevel=1, progress=progress,
    )
    digest = write_sha256_sidecar(output)
    return {
        "output": str(output), "size": output.stat().st_size, "sha256": digest,
        "version": manifest["version"], "profile": profile,
        "components": names, "component_hashes": {
            name: record["sha256"] for name, record in component_records.items()
        },
        "runtime_protocol": runtime_protocol,
        "file_count": len(files), "archive_entries": len(files) + 1,
    }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve_components(profile: str, components=None) -> list[str]:
    if profile == "full":
        requested = list(PHYSICAL_COMPONENTS)
    elif profile != "base":
        requested = ["offline-base", "offline-" + profile]
    else:
        requested = ["offline-base"]
    if components:
        requested.extend(components)
    result = []
    for name in requested:
        if name not in PHYSICAL_COMPONENTS:
            raise OfflineComponentError("不支持的离线组件：%s" % name)
        if name not in result:
            result.append(name)
    if result[0] != "offline-base":
        result.remove("offline-base")
        result.insert(0, "offline-base")
    return result


def compose_offline_package(components_dir: str | Path, output: str | Path, *,
                            components=None, profile="base", progress=None) -> dict:
    if profile not in PROFILES:
        raise OfflineComponentError("不支持的离线 profile：%s" % profile)
    components_dir = Path(components_dir).expanduser().resolve()
    names = resolve_components(profile, components)
    blocked = []
    for name in names:
        source = components_dir / name
        if not source.is_dir():
            blocked.append({
                "code": "COMPONENT_DIRECTORY_MISSING",
                "component": name,
                "message": "缺少组件目录：%s（offline-base 仍可独立 CPU 运行）" % name,
                "fallback": "cpu" if name != "offline-base" else "",
            })
    if blocked:
        raise OfflineComponentsBlocked(blocked)
    payloads = [discover_component(name, components_dir / name) for name in names]
    return _compose_payloads(payloads, profile, Path(output), progress=progress)


def build_component_package(component: str, source_dir: str | Path,
                            output: str | Path, *, progress=None) -> dict:
    if component == "offline-full":
        return compose_offline_package(
            source_dir, output, profile="full", progress=progress,
        )
    payload = discover_component(component, source_dir)
    if component == "offline-base":
        return _compose_payloads([payload], "base", Path(output), progress=progress)
    manifest, data = _component_manifest(payload)
    write_zip(
        Path(output),
        [(item["source"], item["path"]) for item in payload.files],
        [("COMPONENT_MANIFEST.json", data)],
        compresslevel=1, progress=progress,
    )
    digest = write_sha256_sidecar(output)
    return {
        "output": str(output), "size": Path(output).stat().st_size,
        "sha256": digest, "version": _version(), "component": component,
        "backend": payload.backend, "component_sha256": payload.sha256,
        "runtime_protocol": _protocols()[1], "file_count": len(payload.files),
    }


def _copy_payload(source: Path, destination: Path, *, exclude_site_packages=False):
    for path, relative in iter_payload_files(source):
        parts = Path(relative).parts
        if exclude_site_packages and parts[:2] == ("Lib", "site-packages"):
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)


def build_offline_package(*, python_runtime=None, worker_env=None, models_dir=None,
                          bin_dir=None, xrkit_dir=None, output,
                          include_source=True, progress=None, components_dir=None,
                          components=None, profile="base"):
    """Compose prepared components, or adapt the legacy full-input CLI to base.

    Legacy input always includes the shared core. ``include_source=False`` only
    omits optional plugin/assets/product metadata; a runnable base still requires
    both core packages and the CPU runtime.
    """
    if components_dir is not None:
        return compose_offline_package(
            components_dir, output, components=components, profile=profile,
            progress=progress,
        )
    required_inputs = {
        "python_runtime": python_runtime, "worker_env": worker_env,
        "models_dir": models_dir, "bin_dir": bin_dir, "xrkit_dir": xrkit_dir,
    }
    missing = [name for name, value in required_inputs.items() if not value]
    if missing:
        raise OfflineComponentError("缺少旧式构建参数：%s" % ", ".join(missing))
    python_runtime = Path(python_runtime)
    worker_env = Path(worker_env)
    models_dir = Path(models_dir)
    bin_dir = Path(bin_dir)
    xrkit_dir = Path(xrkit_dir)
    site_packages = worker_env / "Lib/site-packages"
    required_files = (
        python_runtime / "python.exe", site_packages / "torch/__init__.py",
        models_dir / "Qwen3-TTS-12Hz-0.6B-Base/model.safetensors",
        models_dir / "faster-whisper-small/model.bin",
        bin_dir / "ffmpeg.exe", bin_dir / "ffprobe.exe", bin_dir / "JSGME.exe",
        xrkit_dir / "xrkit_cli.exe",
    )
    absent = [str(path) for path in required_files if not path.is_file()]
    if absent:
        raise FileNotFoundError("离线包缺少组件：%s" % ", ".join(absent))
    with tempfile.TemporaryDirectory(prefix="zhv_offline_base_") as temporary:
        stage = Path(temporary) / "offline-base"
        stage.mkdir()
        _copy_payload(python_runtime, stage / "runtime", exclude_site_packages=True)
        _copy_payload(site_packages, stage / "runtime/Lib/site-packages")
        _copy_payload(models_dir, stage / "models")
        _copy_payload(bin_dir, stage / "bin")
        _copy_payload(xrkit_dir, stage / "xrkit")
        for relative in ("core/stalker_voice_core", "core/stalker_translate_core"):
            _copy_payload(ROOT / relative, stage / relative)
        if include_source:
            for relative in ("assets", "plugins/zh_voice"):
                _copy_payload(ROOT / relative, stage / relative)
            target = stage / "products/zh_voice/manifest.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "products/zh_voice/manifest.json", target)
        payload = discover_component("offline-base", stage)
        return _compose_payloads([payload], "base", Path(output), progress=progress)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--component", choices=(*PHYSICAL_COMPONENTS, "offline-full"))
    parser.add_argument("--source", help="物理组件载荷目录；full 时作为组件总目录")
    parser.add_argument("--components-dir", help="已构建组件的总目录")
    parser.add_argument("--components", nargs="+", choices=PHYSICAL_COMPONENTS)
    parser.add_argument("--profile", choices=PROFILES, default="base")
    parser.add_argument("--python-runtime")
    parser.add_argument("--worker-env")
    parser.add_argument("--models")
    parser.add_argument("--bin")
    parser.add_argument("--xrkit")
    parser.add_argument("--no-source", action="store_true")
    args = parser.parse_args(argv)

    def progress(done, total, name):
        if done % 100 == 0 or done == total:
            print("打包 %d/%d %s" % (done, total, name), flush=True)

    try:
        if args.component:
            if not args.source:
                parser.error("--component 需要 --source")
            result = build_component_package(
                args.component, args.source, args.output, progress=progress,
            )
        elif args.components_dir:
            result = compose_offline_package(
                args.components_dir, args.output, components=args.components,
                profile=args.profile, progress=progress,
            )
        else:
            result = build_offline_package(
                python_runtime=args.python_runtime, worker_env=args.worker_env,
                models_dir=args.models, bin_dir=args.bin, xrkit_dir=args.xrkit,
                output=args.output, include_source=not args.no_source,
                progress=progress,
            )
    except OfflineComponentsBlocked as exc:
        print(json.dumps({
            "status": "blocked", "output": args.output, "blocked": exc.blocked,
        }, ensure_ascii=False, indent=2))
        return 3
    except (OfflineComponentError, FileNotFoundError, ValueError) as exc:
        print(json.dumps({
            "status": "error", "output": args.output,
            "message": "%s: %s" % (type(exc).__name__, exc),
        }, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
