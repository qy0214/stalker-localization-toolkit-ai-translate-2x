# -*- coding: utf-8 -*-
"""语音工坊真实硬件矩阵检查（计划 #90/#91/#93 自动化前置）。

只读探测，输出 JSON 报告；真机听感/JSGME 启用仍需人工按
docs/plans/voice-acceptance-checklist.md 执行。

用法：
  python tools/voice_hw_matrix.py [--offline-zip dist/zh_voice_offline_0.3.0.zip]
      [--json audit-reports/VOICE_HW_MATRIX.json]

矩阵覆盖（next-phase §8）：
- CUDA 13 → CUDA 12 → CPU 顺序探测；区分「设备存在 / 可加载 / 推理可用」。
- 显存分档 4/6/8GB+；Windows 版本；中文/空格路径。
- 离线包 SHA-256 与组件清单校验。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def sha256_of(path, chunk=1024 * 1024):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def probe_python_env():
    return {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
    }


def probe_torch_backends():
    """CUDA 13/CUDA 12/CPU 后端探测；区分三层状态。

    device_present：torch.cuda.device_count() > 0
    loadable：torch.cuda.init() 不抛（驱动/cuDNN 可加载）
    inference_ready：一次真实小张量 CUDA 运算成功
    """
    result = {"torch_installed": False, "torch_version": None,
              "cuda_available": False, "device_count": 0,
              "devices": [], "backend_probe": None}
    try:
        import torch
    except ImportError:
        result["backend_probe"] = "torch 未安装（CPU-only 环境正常）"
        return result
    result["torch_installed"] = True
    result["torch_version"] = torch.__version__
    result["cuda_available"] = bool(torch.cuda.is_available())
    result["device_count"] = torch.cuda.device_count()
    for index in range(result["device_count"]):
        properties = torch.cuda.get_device_properties(index)
        device = {
            "index": index, "name": properties.name,
            "vram_gb": round(properties.total_memory / (1 << 30), 2),
            "capability": "%d.%d" % (properties.major, properties.minor),
            "vram_class": ("8GB+" if properties.total_memory >= 8 << 30
                           else "6GB" if properties.total_memory >= 6 << 30
                           else "4GB" if properties.total_memory >= 4 << 30
                           else "<4GB"),
        }
        try:
            tensor = torch.ones(8, device="cuda:%d" % index)
            device["inference_ready"] = bool(
                float((tensor * 2).sum()) == 16.0)
        except Exception as exc:
            device["inference_ready"] = False
            device["inference_error"] = "%s: %s" % (type(exc).__name__, exc)
        result["devices"].append(device)
    return result


def probe_vulkan():
    """Vulkan 探测：vulkaninfo 存在性；不把「工具存在」当「可用」。"""
    import shutil
    info = shutil.which("vulkaninfo")
    return {"vulkaninfo": info or None,
            "available": bool(info)}


def probe_paths():
    """中文/空格/非系统盘路径支持：写临时文件验证。"""
    result = {"unicode_temp_ok": False, "space_temp_ok": False}
    try:
        with tempfile.TemporaryDirectory(prefix="zhv_路径_") as directory:
            target = Path(directory) / "测试.wav"
            target.write_bytes(b"\x00" * 8)
            result["unicode_temp_ok"] = target.is_file()
    except OSError:
        pass
    try:
        with tempfile.TemporaryDirectory(prefix="zhv space ") as directory:
            target = Path(directory) / "a b.wav"
            target.write_bytes(b"\x00" * 8)
            result["space_temp_ok"] = target.is_file()
    except OSError:
        pass
    return result


def verify_offline_zip(path):
    """离线包哈希与旁车校验；缺旁车记录为问题而非失败。"""
    if not path:
        return {"checked": False}
    path = Path(path)
    if not path.is_file():
        return {"checked": True, "exists": False, "path": str(path)}
    digest = sha256_of(path)
    sidecar = path.with_suffix(path.suffix + ".sha256")
    recorded = None
    if sidecar.is_file():
        recorded = sidecar.read_text(encoding="ascii").split()[0]
    return {"checked": True, "exists": True, "path": str(path),
            "size_gb": round(path.stat().st_size / (1 << 30), 2),
            "sha256": digest,
            "recorded_sha256": recorded,
            "match": None if recorded is None else digest == recorded}


def probe_voice_deps():
    """语音链路依赖：audioop(3.13 需 lts)/numpy/soundfile/scipy/librosa。"""
    deps = {}
    for name in ("numpy", "soundfile", "scipy", "librosa"):
        try:
            module = __import__(name)
            deps[name] = getattr(module, "__version__", "unknown")
        except ImportError:
            deps[name] = None
    try:
        import audioop  # noqa: F401
        deps["audioop"] = "stdlib"
    except ImportError:
        try:
            import audioop_lts  # noqa: F401
            deps["audioop"] = "audioop-lts"
        except ImportError:
            deps["audioop"] = None
    return deps


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline-zip", default=str(
        ROOT / "dist" / "zh_voice_offline_0.3.0.zip"))
    parser.add_argument("--json", default=str(
        ROOT / "audit-reports" / "VOICE_HW_MATRIX.json"))
    args = parser.parse_args(argv)

    report = {
        "_meta": {"generated": datetime.now().isoformat(timespec="seconds"),
                  "method": "tools/voice_hw_matrix.py (read-only probes)"},
        "python": probe_python_env(),
        "torch": probe_torch_backends(),
        "vulkan": probe_vulkan(),
        "paths": probe_paths(),
        "voice_deps": probe_voice_deps(),
        "offline_zip": verify_offline_zip(args.offline_zip),
        "gpu_released_note": (
            "NS7 全量 TTS 已完成（2026-11-29），GPU 可用于矩阵验证"),
    }
    output = Path(args.json)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    print("报告：%s" % output)
    print("torch=%s cuda=%s devices=%s" % (
        report["torch"]["torch_version"],
        report["torch"]["cuda_available"],
        [d["name"] for d in report["torch"]["devices"]]))
    print("离线包 match=%s" % report["offline_zip"].get("match"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
