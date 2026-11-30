# -*- coding: utf-8 -*-
"""组装 zh_voice 0.3.1 full 离线包的组件源目录（offline-base + offline-cuda12）。

⚠️ 本脚本是【构建机工具】，只为开发机产出发布产物——源路径指向开发机的
Python/venv/模型目录。发布产物（dist/*.zip）本身不含任何本机路径；
任意用户环境由包内启动器自行探测。产品铁律：产品代码不使用本机硬件
环境为参考，本文件不属于产品代码。
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from build_voice_offline import _copy_payload  # noqa: E402

CPU_ENV = ROOT / "tmp" / "zhv_cpu_env"
CUDA_ENV = Path(r"C:\Users\Admin\AppData\Local\STALKER Localization Toolkit"
                r"\zh_voice\worker-env")
MODELS = CUDA_ENV.parent / "models"
BIN = ROOT / "tmp" / "zh_voice_offline" / "bin"
XRKIT = ROOT / "tmp" / "zh_voice_offline" / "xrkit"
PYTHON_RUNTIME = Path(r"C:\Users\Admin\AppData\Local\Programs\Python\Python312")
STAGE = ROOT / "tmp" / "full_src_v3"
CUDA13_ENV = ROOT / "tmp" / "zhv_cuda13_env"

# CUDA 组件增量包：torch 家族 + triton（Windows cu wheel 内嵌 NVIDIA DLL）
CUDA_PACKAGES = ("torch", "torchaudio", "torchgen", "triton",
                 "functorch")


def assemble_cuda13(target: Path):
    """CUDA 13 组件：cu130 torch 载荷（构建无需真实硬件，验收另测）。"""
    print("== 组装 offline-cuda13 ==")
    stage = target / "offline-cuda13"
    if stage.exists():
        shutil.rmtree(stage)
    site = stage / "runtime/Lib/site-packages"
    site.mkdir(parents=True)
    source_site = CUDA13_ENV / "Lib/site-packages"
    if not (source_site / "torch").exists():
        raise FileNotFoundError("tmp/zhv_cuda13_env 缺 torch——先构建 cu13 环境")
    for name in CUDA_PACKAGES:
        src = source_site / name
        if not src.exists():
            print("   跳过缺失：%s" % name)
            continue
        print("   复制 %s ..." % name)
        _copy_payload(src, site / name)
        dist = source_site / ("%s.dist-info" % name)
        if dist.exists():
            _copy_payload(dist, site / ("%s.dist-info" % name))
    print("   cuda13 载荷就绪")


def assemble_vulkan(target: Path):
    """Vulkan 组件：llama.cpp Vulkan 后端二进制（翻译加速）。

    说明：PyTorch 无 Vulkan 后端，TTS/ASR 在 AMD/Intel 设备上由启动器
    明确回退 CPU；本组件只承载 llama.cpp Vulkan 翻译后端。
    """
    print("== 组装 offline-vulkan ==")
    stage = target / "offline-vulkan"
    if stage.exists():
        shutil.rmtree(stage)
    backends = stage / "backends/llama-cpp-vulkan"
    backends.mkdir(parents=True)
    import zipfile
    archive = ROOT / "tmp" / "llama_vulkan" / "llama-vulkan-x64.zip"
    if not archive.is_file():
        raise FileNotFoundError("tmp/llama_vulkan/llama-vulkan-x64.zip 缺失")
    with zipfile.ZipFile(archive) as zf:
        for member in zf.namelist():
            if member.endswith("/"):
                continue
            data = zf.read(member)
            relative = Path(member)
            out = (backends / relative.name if len(relative.parts) == 1
                   else backends / "/".join(relative.parts[1:]))
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
    (backends / "README.txt").write_text(
        "llama.cpp Vulkan 后端（b12855，官方构建）。\r\n"
        "用途：离线翻译 llama-server 的 Vulkan 加速。\r\n"
        "约束：PyTorch 无 Vulkan 后端，TTS/ASR 在无 CUDA 设备上\r\n"
        "由启动器自动回退 CPU——不伪造 GPU 加速。\r\n",
        encoding="utf-8")
    print("   vulkan 载荷就绪")


def assemble_base(target: Path):
    print("== 组装 offline-base ==")
    stage = target / "offline-base"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    _copy_payload(PYTHON_RUNTIME, stage / "runtime", exclude_site_packages=True)
    _copy_payload(CPU_ENV / "Lib/site-packages",
                  stage / "runtime/Lib/site-packages")
    _copy_payload(MODELS, stage / "models")
    _copy_payload(BIN, stage / "bin")
    _copy_payload(XRKIT, stage / "xrkit")
    for relative in ("core/stalker_voice_core", "core/stalker_translate_core"):
        _copy_payload(ROOT / relative, stage / relative)
    for relative in ("assets", "plugins/zh_voice"):
        _copy_payload(ROOT / relative, stage / relative)
    (stage / "products/zh_voice").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "products/zh_voice/manifest.json",
                    stage / "products/zh_voice/manifest.json")
    print("   base 载荷就绪")


def assemble_cuda12(target: Path):
    print("== 组装 offline-cuda12 ==")
    stage = target / "offline-cuda12"
    if stage.exists():
        shutil.rmtree(stage)
    site = stage / "runtime/Lib/site-packages"
    site.mkdir(parents=True)
    source_site = CUDA_ENV / "Lib/site-packages"
    for name in CUDA_PACKAGES:
        src = source_site / name
        if not src.exists():
            print("   跳过缺失：%s" % name)
            continue
        print("   复制 %s ..." % name)
        _copy_payload(src, site / name)
        dist = source_site / ("%s.dist-info" % name)
        if dist.exists():
            _copy_payload(dist, site / ("%s.dist-info" % name))
    print("   cuda12 载荷就绪")


def main():
    STAGE.mkdir(parents=True, exist_ok=True)
    assemble_base(STAGE)
    assemble_cuda12(STAGE)
    assemble_cuda13(STAGE)
    assemble_vulkan(STAGE)
    print("完成：%s" % STAGE)


if __name__ == "__main__":
    main()
