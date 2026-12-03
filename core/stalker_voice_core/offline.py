# -*- coding: utf-8 -*-
"""Hardware-aware offline package preflight and launcher.

The launcher negotiates through the shared runtime protocol, never through a
main-plugin version.  Accelerator payloads are isolated by component so CUDA 12,
CUDA 13 and Vulkan can coexist in one full package without overwriting each other.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import protocol as worker_protocol
from stalker_translate_core.runtime import (
    RUNTIME_PROTOCOL_VERSION, detect_hardware,
)

COMPONENT_BACKENDS = {
    "offline-base": "cpu",
    "offline-cuda12": "cuda",
    "offline-cuda13": "cuda13",
    "offline-vulkan": "vulkan",
}
BACKEND_COMPONENTS = {backend: name for name, backend in COMPONENT_BACKENDS.items()}
_LAUNCHER_NAME = "启动语音工坊.bat"


def _safe_relative(value: str) -> str:
    text = str(value or "")
    if not text or "\\" in text or "\x00" in text:
        raise ValueError("不安全的组件路径：%r" % value)
    path = PurePosixPath(text)
    if PureWindowsPath(text).drive or path.is_absolute() or text.startswith("/"):
        raise ValueError("组件路径不能是绝对路径：%r" % value)
    if any(part in ("", ".", "..") for part in text.split("/")):
        raise ValueError("组件路径含空段或穿越：%r" % value)
    if any(":" in part for part in text.split("/")):
        raise ValueError("组件路径含 ADS：%r" % value)
    return path.as_posix()


def _canonical_digest(payload) -> str:
    data = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层必须是对象：%s" % path.name)
    return data


def _component_hash(manifest: dict) -> str:
    files = manifest.get("files")
    if not isinstance(files, list):
        raise ValueError("组件清单缺少 files")
    normalized = []
    seen = set()
    for item in files:
        if not isinstance(item, dict):
            raise ValueError("组件文件条目必须是对象")
        path = _safe_relative(item.get("path"))
        if path in seen:
            raise ValueError("组件清单含重复路径：%s" % path)
        seen.add(path)
        size = item.get("size")
        digest = str(item.get("sha256") or "")
        if not isinstance(size, int) or size < 0 or len(digest) != 64:
            raise ValueError("组件文件大小或 SHA256 非法：%s" % path)
        normalized.append({"path": path, "size": size, "sha256": digest})
    return _canonical_digest(normalized)


def load_component_manifests(root: str | Path) -> dict[str, dict]:
    root = Path(root)
    components_root = root / "components"
    if not components_root.is_dir():
        return {}
    result = {}
    for name, backend in COMPONENT_BACKENDS.items():
        path = components_root / name / "COMPONENT_MANIFEST.json"
        if not path.is_file():
            continue
        manifest = _read_json(path)
        if manifest.get("_format") != "zh-voice-component/1":
            raise ValueError("组件清单格式不符：%s" % name)
        if manifest.get("name") != name or manifest.get("backend") != backend:
            raise ValueError("组件标识或后端不符：%s" % name)
        if manifest.get("runtime_protocol") != RUNTIME_PROTOCOL_VERSION:
            raise ValueError("组件 runtime protocol 不符：%s" % name)
        payload_root_value = manifest.get("payload_root") or ""
        payload_root = "" if payload_root_value == "" else _safe_relative(payload_root_value)
        digest = _component_hash(manifest)
        if manifest.get("sha256") != digest:
            raise ValueError("组件载荷哈希不符：%s" % name)
        manifest["_path"] = path
        manifest["_payload_root"] = payload_root
        result[name] = manifest
    return result


def _blocked(code: str, message: str, **data) -> dict:
    return {"code": code, "message": message, **data}


def _base_issues(root: Path) -> list[dict]:
    required = (
        "runtime/python.exe", "core/stalker_voice_core/webui.py",
        "core/stalker_voice_core/offline.py", "core/stalker_translate_core/runtime.py",
        "runtime/Lib/site-packages/torch/__init__.py",
        "bin/ffmpeg.exe", "bin/ffprobe.exe", "bin/JSGME.exe", "xrkit/xrkit_cli.exe",
        "models/Qwen3-TTS-12Hz-0.6B-Base/model.safetensors",
        "models/faster-whisper-small/model.bin",
    )
    issues = [
        _blocked("OFFLINE_BASE_FILE_MISSING", "offline-base 缺少必需文件：%s" % name,
                 path=name)
        for name in required if not (root / name).is_file()
    ]
    site_packages = root / "runtime/Lib/site-packages"
    if (site_packages / "nvidia").exists():
        issues.append(_blocked(
            "CPU_BASE_CONTAMINATED", "offline-base 混入了 NVIDIA 运行库；请使用 CPU 组件"
        ))
    for metadata in site_packages.glob("torch-*.dist-info/METADATA"):
        for line in metadata.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("version:") and "+cu" in line.lower():
                issues.append(_blocked(
                    "CPU_BASE_CONTAMINATED", "offline-base 的 torch 是 CUDA wheel；请改用 CPU wheel"
                ))
                break
    return issues


def _backend_order(hardware: dict) -> tuple[str, ...]:
    variant = str(hardware.get("variant") or "cpu").lower()
    if variant == "cuda":
        # 产品决策（2026-12-01）：不再选择 CUDA13 组件——CUDA12 全链兼容性
        # 更好（ctranslate2/llama-server/ggml-cuda 均为 CUDA12 构建），
        # cuda13 组件仅保留目录兼容不再参与自动选择。
        return ("cuda", "vulkan", "cpu")
    if variant == "vulkan":
        return ("vulkan", "cpu")
    return ("cpu",)


def _normalize_backend(value: str) -> str:
    backend = str(value or "auto").strip().lower()
    return {"cuda12": "cuda", "auto": "auto"}.get(backend, backend)


def _clean_root(value) -> str:
    """清理启动器传入的 root（0.3.7：不吞合法尾空格）。

    只剥离 cmd 吞参产生的尾 `\\"` 与包裹引号；普通空格属于合法路径内容，
    旧版 `rstrip('\\\\"')` 会把以空格结尾的目录名破坏，导致误报
    OFFLINE_MANIFEST_INVALID。
    """
    raw = str(value or "")
    if raw.endswith('\\"'):
        raw = raw[:-2]
    if raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    elif raw.endswith('"'):
        raw = raw[:-1]
    return raw


def resolve_offline_tier(vram_mb: int, models_dir: str | Path) -> str:
    """按硬件推荐档位，但若包内没有对应 GGUF 则回退到实际存在的档位。

    0.3.7 修复：6GB/12GB 卡被 `runtime.recommend_hardware` 判为 `7b`，
    而离线包只内置 Hy-MT3-1.8B-Q8_0；若把 `7b` 写进环境变量，
    `resolve_translation_model` 找不到文件会抛 TRANSLATION_MODEL_MISSING。
    """
    tier = "7b" if int(vram_mb or 0) >= 5120 else "mt2"
    models = Path(models_dir)
    if tier == "mt2":
        return tier
    # 7b 需要包内存在 7B GGUF；不存在则回退到包内实际可解析的正式档。
    has_7b = any(models.glob("*7B*.gguf")) or any(models.glob("*7b*.gguf"))
    if has_7b:
        return tier
    if (models / "Hy-MT3-1.8B-Q8_0.gguf").is_file():
        return "mt3_q8"
    return "mt2"


def preflight_offline(root: str | Path, requested_backend="auto", *,
                      hardware=None, verify_hashes=False) -> dict:
    """Inspect an extracted package without importing torch or loading a model."""
    # 兼容旧启动器：%~dp0 尾反斜杠转义闭引号，把后续参数吞进 root——清理。
    root = Path(_clean_root(root)).expanduser().resolve()
    requested = _normalize_backend(requested_backend)
    report = {
        "status": "blocked",
        "root": str(root),
        "requested_backend": requested,
        "selected_backend": "",
        "selected_component": "",
        "runtime_protocol": RUNTIME_PROTOCOL_VERSION,
        "worker_protocol": worker_protocol.PROTOCOL_VERSION,
        "available_components": [],
        "components": {},
        "blocked": [],
        "accelerator_blocked": [],
        "warnings": [],
        "degraded": False,
    }
    try:
        package_manifest = _read_json(root / "OFFLINE_MANIFEST.json")
    except (OSError, ValueError) as exc:
        report["blocked"].append(_blocked(
            "OFFLINE_MANIFEST_INVALID", "离线包清单缺失或非法：%s" % exc
        ))
        return report
    if package_manifest.get("runtime_protocol") != RUNTIME_PROTOCOL_VERSION:
        report["blocked"].append(_blocked(
            "RUNTIME_PROTOCOL_MISMATCH", "离线包与共享 runtime protocol 不兼容"
        ))
    if package_manifest.get("worker_protocol") != worker_protocol.PROTOCOL_VERSION:
        report["blocked"].append(_blocked(
            "WORKER_PROTOCOL_MISMATCH", "离线包与 worker protocol 不兼容"
        ))
    try:
        manifests = load_component_manifests(root)
    except ValueError as exc:
        report["blocked"].append(_blocked("COMPONENT_MANIFEST_INVALID", str(exc)))
        return report
    report["available_components"] = sorted(manifests)
    declared_components = package_manifest.get("components")
    if not isinstance(declared_components, dict):
        declared_components = {}
    for name, manifest in manifests.items():
        report["components"][name] = {
            "backend": manifest["backend"], "sha256": manifest["sha256"],
            "file_count": manifest["file_count"],
            "payload_root": manifest["_payload_root"],
        }
        declared = declared_components.get(name)
        if not isinstance(declared, dict) \
                or declared.get("sha256") != manifest["sha256"] \
                or declared.get("manifest_sha256") != _sha256(manifest["_path"]):
            report["blocked"].append(_blocked(
                "COMPONENT_HASH_MISMATCH", "组件与离线总清单哈希不符：%s" % name
            ))
        payload_root = root / manifest["_payload_root"]
        if verify_hashes:
            for item in manifest["files"]:
                path = payload_root / item["path"]
                try:
                    path.resolve().relative_to(payload_root.resolve())
                except (OSError, ValueError):
                    report["blocked"].append(_blocked(
                        "COMPONENT_PATH_UNSAFE", "组件载荷路径越界：%s" % item["path"]
                    ))
                    continue
                if not path.is_file() or path.stat().st_size != item["size"] \
                        or _sha256(path) != item["sha256"]:
                    report["blocked"].append(_blocked(
                        "COMPONENT_HASH_MISMATCH", "组件载荷校验失败：%s" % item["path"]
                    ))
    report["blocked"].extend(_base_issues(root))
    required_components = package_manifest.get("required_components")
    if isinstance(required_components, list):
        for name in required_components:
            if name in COMPONENT_BACKENDS and name not in manifests:
                report["blocked"].append(_blocked(
                    "REQUIRED_COMPONENT_MISSING",
                    "离线包声明的必需组件缺失：%s" % name,
                    component=name,
                ))
    if "offline-base" not in manifests:
        report["blocked"].append(_blocked(
            "OFFLINE_BASE_MISSING", "缺少 offline-base，无法启动或降级到 CPU"
        ))
    if report["blocked"]:
        return report
    if requested not in {"auto", *COMPONENT_BACKENDS.values()}:
        report["blocked"].append(_blocked(
            "BACKEND_UNSUPPORTED", "不支持的后端：%s" % requested
        ))
        return report
    try:
        detected = dict(hardware if hardware is not None else detect_hardware())
    except Exception as exc:
        detected = {"variant": "cpu"}
        report["warnings"].append("硬件探测失败，降级 CPU：%s" % type(exc).__name__)
    report["hardware"] = detected
    order = _backend_order(detected)
    if requested == "auto":
        candidates = order
    else:
        candidates = (requested,)
    selected = next(
        (backend for backend in candidates
         if BACKEND_COMPONENTS[backend] in manifests),
        "",
    )
    if not selected:
        wanted = BACKEND_COMPONENTS.get(requested, "")
        report["blocked"].append(_blocked(
            "ACCELERATOR_COMPONENT_MISSING" if requested != "cpu"
            else "CPU_COMPONENT_MISSING",
            "请求的后端组件缺失：%s" % wanted,
            component=wanted, fallback="cpu" if requested != "cpu" else "",
        ))
        return report
    if requested == "auto" and selected != order[0]:
        missing_component = BACKEND_COMPONENTS[order[0]]
        report["accelerator_blocked"].append(_blocked(
            "ACCELERATOR_COMPONENT_MISSING",
            "硬件推荐 %s，但组件 %s 缺失；已降级 CPU" % (order[0], missing_component),
            component=missing_component, fallback="cpu",
        ))
        report["degraded"] = True
        report["warnings"].append("加速组件不可用，CPU 模式耗时更长")
    component_name = BACKEND_COMPONENTS[selected]
    manifest = manifests[component_name]
    payload_root = root / manifest["_payload_root"]
    site_packages = payload_root / "runtime/Lib/site-packages"
    component_bin = payload_root / "bin"
    pythonpath = [str(root / "core")]
    if site_packages.is_dir():
        pythonpath.insert(0, str(site_packages))
    path_entries = [str(root / "bin")]
    if (root / "bin/cuda").is_dir():
        # ctranslate2（faster-whisper）按 CUDA12 构建需要 bin/cuda 下的
        # cublas64_12.dll / cudart64_12.dll——独立于所选组件（cuda13 组件
        # 服务 llama-server）。必须进 PATH/DLL 目录，否则 GPU 转写崩溃。
        path_entries.insert(0, str(root / "bin/cuda"))
    if component_bin.is_dir() and component_bin != root / "bin":
        path_entries.insert(0, str(component_bin))
    report.update({
        "status": "ready",
        "selected_backend": selected,
        "selected_component": component_name,
        "python": str(root / "runtime/python.exe"),
        "pythonpath": pythonpath,
        "path": path_entries,
        "environment": {
            "STALKER_VOICE_BACKEND": selected,
            "STALKER_VOICE_COMPONENT": component_name,
            "STALKER_VOICE_RUNTIME_PROTOCOL": str(RUNTIME_PROTOCOL_VERSION),
            "STALKER_VOICE_TRANSLATE_VARIANT": selected,
            "STALKER_VOICE_MODEL_DIR": str(root / "models"),
            "STALKER_VOICE_TTS_MODEL": str(
                root / "models/Qwen3-TTS-12Hz-0.6B-Base"
            ),
            "STALKER_VOICE_ASR_MODEL": str(root / "models/faster-whisper-small"),
            "STALKER_VOICE_ASR_PROVIDER": "faster_whisper",
        },
    })
    # 离线翻译引擎：包内 bin/cuda/llama-server.exe 存在时自动指向它，
    # 免去用户手动配置 STALKER_VOICE_LLAMA_SERVER；同时回落兼容
    # 主汉化插件已装引擎（%LOCALAPPDATA%\...\ai_translate\bin）。
    llama = root / "bin/cuda/llama-server.exe"
    if llama.is_file():
        report["environment"]["STALKER_VOICE_LLAMA_SERVER"] = str(llama)
    if (root / "models/Hy-MT3-1.8B-Q8_0.gguf").is_file():
        # 包内带 Hy-MT3-1.8B-Q8_0（Apache-2.0 可分发）→ 走共享 core 正式
        # mt3_q8 档：resolve 在 STALKER_VOICE_MODEL_DIR（=包内 models）命中，
        # prompt_mode=hymt3 / model_id=hy-mt3 / 官方采样全部正确。
        # 0.3.7：按硬件推荐档位，但只选包内实际存在的 GGUF，避免 6GB/12GB
        # 卡被判 7b 档后找不到模型而启动失败。
        # 用户仍可用 STALKER_VOICE_TRANSLATE_TIER 覆盖为其它档位。
        vram_mb = int((hardware or {}).get("vram", 0)
                      or (report.get("hardware") or {}).get("vram", 0))
        tier = resolve_offline_tier(vram_mb, root / "models")
        report["environment"].setdefault("STALKER_VOICE_TRANSLATE_TIER", tier)
    return report


def _configure_launch(report: dict) -> list[object]:
    if report["status"] != "ready":
        raise RuntimeError("离线包预检未通过")
    root = Path(report["root"])
    os.environ.update(report["environment"])
    os.environ["PYTHONPATH"] = os.pathsep.join(
        [*report["pythonpath"], os.environ.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(
        [*report["path"], os.environ.get("PATH", "")]
    ).rstrip(os.pathsep)
    for value in report["pythonpath"]:
        if value not in sys.path:
            sys.path.insert(0, value)
    handles = []
    if hasattr(os, "add_dll_directory"):
        payload = root / report["components"][report["selected_component"]]["payload_root"]
        candidates = [
            # base 根目录的 bin/cuda 装着 ctranslate2/faster-whisper 需要的
            # CUDA DLL；选独立加速组件后 payload 指向 components/.../payload，
            # 不再覆盖它，必须无条件加入，否则 Windows 上 GPU 转写加载失败。
            root / "bin/cuda",
            payload / "bin", payload / "bin/cuda",
            payload / "runtime/Lib/site-packages/torch/lib",
            *sorted((payload / "runtime/Lib/site-packages/nvidia").glob("*/lib")),
        ]
        for directory in candidates:
            if directory.is_dir():
                try:
                    handles.append(os.add_dll_directory(str(directory)))
                except OSError:
                    pass
    return handles


def launch_webui(root: str | Path, requested_backend="auto", *,
                 hardware=None, verify_hashes=False, args=()) -> dict:
    report = preflight_offline(
        root, requested_backend, hardware=hardware, verify_hashes=verify_hashes,
    )
    if report["status"] != "ready":
        return report
    handles = _configure_launch(report)
    # 优先 tkinter 原生界面（零浏览器依赖，任意用户可用）；
    # tkinter 不可用（精简系统）时降级 webui（浏览器链）。
    previous = sys.argv
    sys.argv = [_LAUNCHER_NAME, *args]
    try:
        try:
            from stalker_voice_core import tkui
            tkui.main(str(root))
        except ImportError as exc:
            print("[INFO] tkinter UI 不可用（%s），降级浏览器界面" % exc, flush=True)
            runpy.run_module("stalker_voice_core.webui", run_name="__main__")
    finally:
        sys.argv = previous
        for handle in handles:
            handle.close()
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--backend", default="auto",
                        choices=("auto", "cpu", "cuda", "cuda12", "cuda13", "vulkan"))
    parser.add_argument("--verify-hashes", action="store_true")
    parser.add_argument("--launch", action="store_true")
    parser.add_argument("webui_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.launch:
        report = launch_webui(
            args.root, args.backend, verify_hashes=args.verify_hashes,
            args=args.webui_args,
        )
    else:
        report = preflight_offline(
            args.root, args.backend, verify_hashes=args.verify_hashes,
        )
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if report["status"] == "ready" else 3


__all__ = [
    "BACKEND_COMPONENTS", "COMPONENT_BACKENDS", "launch_webui",
    "load_component_manifests", "preflight_offline",
]


if __name__ == "__main__":
    raise SystemExit(main())
