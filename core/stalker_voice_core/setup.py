# -*- coding: utf-8 -*-
"""语音工坊环境扫描、依赖安装与多源模型下载。"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from .sources import (
    PIP_SOURCES,
    TORCH_CUDA_SOURCES,
    TORCH_CUDA_VERSIONS,
    model_download_sources,
)

HF_MIRROR_API = "https://hf-mirror.com/api/models/"
HF_API = "https://huggingface.co/api/models/"
MODELSCOPE_API = "https://modelscope.cn/api/v1/models/"
_STATIC_MODEL_MANIFESTS = {
    "Qwen/Qwen3-TTS-12Hz-0.6B-Base": {
        "license": "apache-2.0",
        "files": [
            {"path": ".gitattributes", "size": 1519, "sha256": ""},
            {"path": "README.md", "size": 3640, "sha256": ""},
            {"path": "config.json", "size": 4494, "sha256": ""},
            {"path": "generation_config.json", "size": 245, "sha256": ""},
            {"path": "merges.txt", "size": 1671839, "sha256": ""},
            {"path": "model.safetensors", "size": 1829344272,
             "sha256": "180b3b10eb1c9f1b4db7806d5475bae3071c0243c299d49926bab1da3b6946f6"},
            {"path": "preprocessor_config.json", "size": 127, "sha256": ""},
            {"path": "speech_tokenizer/config.json", "size": 2336, "sha256": ""},
            {"path": "speech_tokenizer/configuration.json", "size": 76, "sha256": ""},
            {"path": "speech_tokenizer/model.safetensors", "size": 682293092,
             "sha256": "836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258"},
            {"path": "speech_tokenizer/preprocessor_config.json", "size": 234, "sha256": ""},
            {"path": "tokenizer_config.json", "size": 7344, "sha256": ""},
            {"path": "vocab.json", "size": 2776833, "sha256": ""},
        ],
    },
    "Systran/faster-whisper-small": {
        "license": "mit",
        "files": [
            {"path": ".gitattributes", "size": 1477, "sha256": ""},
            {"path": "README.md", "size": 1998, "sha256": ""},
            {"path": "config.json", "size": 2370, "sha256": ""},
            {"path": "model.bin", "size": 483546902,
             "sha256": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"},
            {"path": "tokenizer.json", "size": 2203239, "sha256": ""},
            {"path": "vocabulary.txt", "size": 459861, "sha256": ""},
        ],
    },
}


def _request(url, timeout=30, headers=None):
    request = urllib.request.Request(
        url, headers={"User-Agent": "STALKER-Voice-Workshop/0.3", **(headers or {})})
    return urllib.request.urlopen(request, timeout=timeout)


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_file(target, sources, *, expected_size=None, expected_sha256=None,
                  progress=None, cancel=None, timeout=60):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        size = target.stat().st_size
        if ((expected_size is None or size == expected_size)
                and (not expected_sha256
                     or _sha256_file(target) == expected_sha256)):
            return {"source": "cache", "size": size, "seconds": 0.0,
                    "sha256": _sha256_file(target) if expected_sha256 else ""}
    partial = target.with_suffix(target.suffix + ".part")
    errors = []
    for source_name, url in sources:
        if cancel is not None and cancel.is_set():
            raise RuntimeError("cancelled")
        started = time.monotonic()
        received = 0
        try:
            headers = {}
            if partial.is_file() and partial.stat().st_size:
                headers["Range"] = "bytes=%d-" % partial.stat().st_size
            with _request(url, timeout=timeout, headers=headers) as response:
                if getattr(response, "status", 200) == 200:
                    partial.write_bytes(b"")
                mode = "ab" if getattr(response, "status", 200) == 206 else "wb"
                last_report = 0.0
                with open(partial, mode) as handle:
                    while True:
                        if cancel is not None and cancel.is_set():
                            raise RuntimeError("cancelled")
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        handle.write(chunk)
                        received += len(chunk)
                        now = time.monotonic()
                        if progress is not None and now - last_report >= 0.2:
                            elapsed = max(0.001, now - started)
                            total = expected_size or (received + int(
                                response.headers.get("Content-Length", 0) or 0))
                            progress({
                                "source": source_name, "file": target.name,
                                "done": received, "total": total,
                                "bytes_per_sec": received / elapsed,
                                "eta_sec": (max(0, total - received)
                                            / max(1.0, received / elapsed)),
                            })
                            last_report = now
            size = partial.stat().st_size
            if expected_size is not None and size != expected_size:
                raise ValueError("大小不符：%d != %d" % (size, expected_size))
            digest = _sha256_file(partial)
            if expected_sha256 and digest != expected_sha256:
                raise ValueError("SHA-256 不符")
            os.replace(partial, target)
            return {"source": source_name, "size": size,
                    "seconds": round(time.monotonic() - started, 3),
                    "sha256": digest}
        except Exception as exc:
            errors.append("%s: %s" % (source_name, exc))
            if partial.exists():
                partial.unlink()
    raise RuntimeError("所有下载源失败；" + "；".join(errors[-4:]))


def probe_download_sources(sources, *, timeout=20, progress=None):
    results = []
    for name, url in sources:
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="zhv_probe_") as tmp:
                target = Path(tmp) / "probe.bin"
                download_file(target, [(name, url)], timeout=timeout,
                              progress=progress)
                size = target.stat().st_size
            elapsed = max(0.001, time.monotonic() - started)
            results.append({"name": name, "url": url, "ok": True,
                            "bytes": size, "seconds": round(elapsed, 3),
                            "bytes_per_sec": size / elapsed})
        except Exception as exc:
            results.append({"name": name, "url": url, "ok": False,
                            "error": str(exc)[:300]})
    results.sort(key=lambda item: (not item["ok"],
                                   -item.get("bytes_per_sec", 0)))
    return results


def probe_pip_sources(sources=None, *, timeout=15):
    results = []
    for base in sources or PIP_SOURCES:
        url = base.rstrip("/") + "/qwen-tts/"
        started = time.monotonic()
        try:
            with _request(url, timeout=timeout) as response:
                payload = response.read(4096)
            elapsed = max(0.001, time.monotonic() - started)
            results.append({"name": base, "url": base, "ok": response.status == 200,
                            "bytes": len(payload), "seconds": round(elapsed, 3),
                            "bytes_per_sec": len(payload) / elapsed})
        except Exception as exc:
            results.append({"name": base, "url": base, "ok": False,
                            "error": str(exc)[:300]})
    results.sort(key=lambda item: (not item["ok"],
                                   -item.get("bytes_per_sec", 0)))
    return results


def probe_torch_cuda_sources(cuda="cu128", *, sources=None, timeout=20):
    results = []
    for name, base in sources or TORCH_CUDA_SOURCES[cuda]:
        url = base.rstrip("/") + "/torch/"
        started = time.monotonic()
        try:
            with _request(url, timeout=timeout) as response:
                payload = response.read(4096)
            elapsed = max(0.001, time.monotonic() - started)
            results.append({"name": name, "url": base, "ok": response.status == 200,
                            "bytes": len(payload), "seconds": round(elapsed, 3),
                            "bytes_per_sec": len(payload) / elapsed})
        except Exception as exc:
            results.append({"name": name, "url": base, "ok": False,
                            "error": str(exc)[:300]})
    results.sort(key=lambda item: (not item["ok"],
                                   -item.get("bytes_per_sec", 0)))
    return results


def summarize_source_probes(groups):
    summary = {}
    for name, results in groups.items():
        ok = sum(bool(item.get("ok")) for item in results)
        summary[name] = {"available": ok, "total": len(results)}
    summary["can_install_dependencies"] = bool(
        summary.get("pip", {}).get("available")
        or summary.get("cuda", {}).get("available"))
    summary["can_download_models"] = bool(
        summary.get("model", {}).get("available"))
    if not summary["can_install_dependencies"] and not summary["can_download_models"]:
        summary["recommendation"] = ("所有在线下载源均不可达；请检查网络、代理或防火墙，"
                                     "也可改用完全离线独立包。")
    elif not summary["can_download_models"]:
        summary["recommendation"] = ("模型下载源均不可达；若本地尚无模型，"
                                     "请改用完全离线独立包。")
    elif not summary["can_install_dependencies"]:
        summary["recommendation"] = ("依赖下载源均不可达；请检查网络/代理，"
                                     "或改用完全离线独立包。")
    else:
        summary["recommendation"] = "在线下载源可用；失败源仍会逐个回退。"
    return summary


def install_dependencies(python, packages=None, sources=None, *, progress=None,
                         cancel=None):
    packages = packages or ("qwen-tts", "soundfile", "faster-whisper", "av<19")
    probes = probe_pip_sources(sources)
    ordered = [item["url"] for item in probes]
    for base in sources or PIP_SOURCES:
        if base not in ordered:
            ordered.append(base)
    errors = []
    for index_url in ordered:
        if cancel is not None and cancel.is_set():
            raise RuntimeError("cancelled")
        command = [python, "-m", "pip", "install", "--disable-pip-version-check",
                   "--index-url", index_url, "-U", *packages]
        proc = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace")
        try:
            for line in proc.stdout:
                if progress is not None:
                    progress({"source": index_url, "line": line.rstrip()})
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    raise RuntimeError("cancelled")
            code = proc.wait(timeout=1800)
            if code == 0:
                return {"source": index_url, "packages": list(packages)}
            errors.append("%s: pip exit %d" % (index_url, code))
        except Exception as exc:
            errors.append("%s: %s" % (index_url, exc))
            if proc.poll() is None:
                proc.kill()
    raise RuntimeError("依赖安装失败；" + "；".join(errors[-4:]))


def install_torch_cuda(python, *, cuda="cu128", sources=None, progress=None,
                       cancel=None):
    if cuda not in TORCH_CUDA_VERSIONS:
        raise ValueError("不支持的 CUDA 档：%s" % cuda)
    version = TORCH_CUDA_VERSIONS[cuda]
    probes = probe_torch_cuda_sources(cuda, sources=sources)
    ordered = [item["url"] for item in probes]
    for _name, base in sources or TORCH_CUDA_SOURCES[cuda]:
        if base not in ordered:
            ordered.append(base)
    errors = []
    for index_url in ordered:
        if cancel is not None and cancel.is_set():
            raise RuntimeError("cancelled")
        command = [python, "-m", "pip", "install", "--disable-pip-version-check",
                   "--index-url", index_url, "--force-reinstall",
                   "torch==%s+%s" % (version, cuda),
                   "torchaudio==%s+%s" % (version, cuda)]
        proc = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace")
        tail: list[str] = []
        try:
            for line in proc.stdout:
                text = line.rstrip()
                tail.append(text)
                if progress is not None:
                    progress({"source": index_url, "line": text})
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    raise RuntimeError("cancelled")
            code = proc.wait(timeout=3600)
            if code == 0:
                return {"source": index_url, "cuda": cuda,
                        "torch": "%s+%s" % (version, cuda)}
            # 失败要带 pip 输出尾部摘要（根因如 No matching distribution
            # ——Python 版本无对应 wheel、网络超时等），不能只报 exit 码。
            digest = " | ".join(
                item for item in tail[-6:] if item)[:400]
            errors.append("%s: pip exit %d：%s" % (index_url, code, digest))
        except Exception as exc:
            errors.append("%s: %s" % (index_url, exc))
            if proc.poll() is None:
                proc.kill()
    raise RuntimeError("CUDA PyTorch 安装失败；" + "；".join(errors[-4:]))


def fetch_model_manifest(repo, *, timeout=30):
    errors = []
    for base in (HF_MIRROR_API, HF_API):
        try:
            with _request(base + repo + "?blobs=true", timeout=timeout) as response:
                data = json.load(response)
            files = []
            for item in data.get("siblings", []):
                name = item.get("rfilename")
                if not name:
                    continue
                lfs = item.get("lfs") or {}
                files.append({"path": name, "size": int(item.get("size") or 0),
                              "sha256": lfs.get("sha256", "")})
            if files:
                return {"repo": repo, "files": files,
                        "license": (data.get("cardData") or {}).get("license", "")}
        except Exception as exc:
            errors.append("%s: %s" % (base, exc))
    static = _STATIC_MODEL_MANIFESTS.get(repo)
    if static:
        return {"repo": repo, "files": static["files"],
                "license": static["license"], "metadata_source": "bundled"}
    raise RuntimeError("模型元数据下载失败；" + "；".join(errors[-4:]))


def probe_model_sources(repo, *, timeout=30):
    manifest = fetch_model_manifest(repo, timeout=timeout)
    sample = min(manifest["files"], key=lambda item: item["size"] or 10**18)
    return probe_download_sources(
        model_download_sources(repo, sample["path"]), timeout=timeout)


def download_model(repo, destination, *, source_order=None, progress=None,
                   cancel=None, timeout=120):
    destination = Path(destination)
    manifest = fetch_model_manifest(repo)
    preferred = source_order or [item[0] for item in model_download_sources(repo, "")]
    files = sorted(manifest["files"], key=lambda item: item["size"])
    completed = []
    for index, item in enumerate(files, 1):
        if cancel is not None and cancel.is_set():
            raise RuntimeError("cancelled")
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("模型文件路径不安全：%s" % item["path"])
        sources = model_download_sources(repo, item["path"])
        if preferred:
            sources.sort(key=lambda pair: preferred.index(pair[0])
                         if pair[0] in preferred else len(preferred))
        target = destination / item["path"]
        result = download_file(
            str(target), sources, expected_size=item["size"] or None,
            expected_sha256=item["sha256"] or None, progress=progress,
            cancel=cancel, timeout=timeout)
        completed.append({**item, **result})
        if progress is not None:
            progress({"phase": "model", "file": item["path"],
                      "done": index, "total": len(files)})
    payload = {"_format": "zh-voice-model/1", "repo": repo,
               "destination": str(destination), "files": completed}
    (destination / ".voice_model_manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def download_translation_model(settings=None, *, progress=None, cancel=None, timeout=120):
    """Download the selected built-in GGUF, or resolve a local/custom model."""
    from .translate import translation_settings
    from .translation_models import (
        normalize_source, normalize_tier, resolve_translation_model,
        translation_download_sources,
    )

    settings = translation_settings(settings)
    tier = normalize_tier(settings.get("tier"))
    source = normalize_source(settings.get("source"))
    local_model = settings.get("local_model") or (
        settings.get("custom_model") if source == "local" else "")
    model = resolve_translation_model(
        tier, settings.get("model_root"), settings.get("custom_model"), local_model)
    if tier == "custom" or source == "local":
        path = Path(model)
        if not path.is_file() or path.suffix.lower() != ".gguf":
            raise ValueError("本地翻译模型不是有效 GGUF 文件：%s" % path)
        return {"tier": tier, "source": "local", "model": str(path),
                "size": path.stat().st_size, "cached": True}
    from stalker_translate_core.models import TIER_PROFILES
    profile = TIER_PROFILES[tier]
    item = {"path": profile["file"], "size": 0, "sha256": ""}
    if source != "custom":
        try:
            manifest = fetch_model_manifest(profile["repo_hf"], timeout=timeout)
            item = next((row for row in manifest["files"]
                         if row.get("path") == profile["file"]), item)
        except Exception:
            # The curated tier remains downloadable when metadata APIs are blocked;
            # download_file still records the actual size and SHA-256 below.
            pass
    sources = translation_download_sources(tier, source, settings.get("custom_url"))
    result = download_file(
        model, sources, expected_size=int(item.get("size") or 0) or None,
        expected_sha256=item.get("sha256") or None, progress=progress,
        cancel=cancel, timeout=timeout)
    path = Path(model)
    with open(path, "rb") as handle:
        if handle.read(4) != b"GGUF":
            raise ValueError("下载内容不是 GGUF：%s" % path)
    payload = {
        "_format": "zh-voice-translation-model/1", "tier": tier,
        "repo": profile["repo_hf"], "source": source, "model": str(path),
        "quantization_file": profile["file"], **result,
    }
    (path.parent / (path.name + ".translation.json")).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def preflight_translation_model(settings=None, *, hardware=None):
    from .translate import preflight_translation_model as inspect
    return inspect(settings, hardware=hardware)


def translation_model_catalog(model_root=None, custom_model=None):
    from .translation_models import translation_model_profiles
    return translation_model_profiles(model_root, custom_model)


def _find_tool(name):
    configured = os.environ.get("STALKER_VOICE_" + name.upper(), "")
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which(name)
    if found:
        return found
    executable = Path(sys.executable).resolve()
    filename = name + ".exe" if os.name == "nt" and not name.lower().endswith(".exe") else name
    for root in (executable.parent, executable.parent.parent):
        for candidate in (root / "bin" / filename, root / filename):
            if candidate.is_file():
                return str(candidate)
    return ""


def _platform_info():
    system = platform.system()
    machine = platform.machine().lower()
    return {
        "system": system,
        "release": platform.release(),
        "architecture": machine,
        "python_architecture": platform.architecture()[0],
        "supported": system == "Windows" and machine in ("amd64", "x86_64"),
    }


def _model_info():
    root = os.environ.get("STALKER_VOICE_MODEL_DIR", "").strip()
    if not root:
        root = os.path.join(os.path.expanduser("~"), "STALKER-Voice-Models")
    tts = os.environ.get("STALKER_VOICE_TTS_MODEL", "").strip() \
        or os.path.join(root, "Qwen3-TTS-12Hz-0.6B-Base")
    asr = os.environ.get("STALKER_VOICE_ASR_MODEL", "").strip() \
        or os.path.join(root, "faster-whisper-small")
    from .translation_models import default_model_root, resolve_translation_model
    translate_root = default_model_root()
    translate = os.environ.get("STALKER_VOICE_TRANSLATE_MODEL", "").strip()
    translate_tier = os.environ.get("STALKER_VOICE_TRANSLATE_TIER", "mt2")
    if not translate and translate_tier != "custom":
        translate = resolve_translation_model(translate_tier, translate_root)
    return {
        "root": root,
        "tts": {"path": tts,
                "ready": Path(tts, "model.safetensors").is_file()},
        "asr": {"path": asr,
                "ready": Path(asr, "model.bin").is_file()},
        "translate": {"path": translate, "ready": Path(translate).is_file()},
    }


def _disk_info(path, *, minimum_free_bytes=12 * 1024 ** 3):
    candidate = Path(path)
    try:
        while not candidate.exists() and candidate.parent != candidate:
            candidate = candidate.parent
        usage = shutil.disk_usage(str(candidate))
        return {"path": str(path), "checked_path": str(candidate),
                "free_bytes": usage.free, "total_bytes": usage.total,
                "minimum_free_bytes": minimum_free_bytes,
                "recommended_free_bytes": minimum_free_bytes + 4 * 1024 ** 3,
                "offline_minimum_free_bytes": 18 * 1024 ** 3,
                "offline_recommended_free_bytes": 22 * 1024 ** 3}
    except OSError as exc:
        return {"path": str(path), "free_bytes": 0, "error": str(exc),
                "minimum_free_bytes": minimum_free_bytes,
                "recommended_free_bytes": minimum_free_bytes + 4 * 1024 ** 3,
                "offline_minimum_free_bytes": 18 * 1024 ** 3,
                "offline_recommended_free_bytes": 22 * 1024 ** 3}


def assess_environment(python, torch, gpu, tools, models, disk, platform_info):
    packages = python.get("packages") or {}
    missing = []
    if not python.get("ok"):
        missing.append("可用 Python 3.11+ x64")
    for package, label in (("torch", "torch"), ("qwen_tts", "qwen-tts"),
                           ("soundfile", "soundfile"),
                           ("faster_whisper", "faster-whisper"),
                           ("ctranslate2", "ctranslate2"), ("av", "PyAV")):
        if python.get("ok") and not packages.get(package):
            missing.append(label)
    if not tools.get("ffmpeg"):
        missing.append("ffmpeg")
    if not models.get("tts", {}).get("ready"):
        missing.append("Qwen3-TTS 模型")
    if not models.get("asr", {}).get("ready"):
        missing.append("Whisper 模型")
    free = int(disk.get("free_bytes") or 0)
    minimum_free = int(disk.get("minimum_free_bytes") or 0)
    offline_minimum = int(disk.get("offline_minimum_free_bytes") or 0)
    offline_fits = bool(free >= offline_minimum) if offline_minimum else True
    if free < minimum_free:
        missing.append("至少 %.0fGB 可用磁盘空间" % (minimum_free / 1024 ** 3))
    can_run_tts = bool(python.get("ok") and packages.get("torch")
                       and packages.get("qwen_tts") and packages.get("soundfile")
                       and models.get("tts", {}).get("ready"))
    can_run_pipeline = bool(can_run_tts and packages.get("faster_whisper")
                            and packages.get("ctranslate2") and packages.get("av")
                            and tools.get("ffmpeg")
                            and models.get("asr", {}).get("ready"))
    if not platform_info.get("supported"):
        recommendation = ("当前系统/架构不在支持范围；当前离线包仅支持 Windows x64，"
                          "其他平台需要另行构建。")
    elif not python.get("ok"):
        recommendation = ("无法启动在线插件：缺少可用 Python 3.11+ x64。"
                          "请安装 Python 3.12 x64，或改用 Windows x64 完全离线包。")
    elif missing:
        recommendation = ("在线运行缺少：%s。可继续安装依赖/模型；"
                          "若网络或硬件无法满足，请改用完全离线独立包。"
                          % "、".join(missing))
        if not offline_fits:
            recommendation += (" 当前离线包至少需要 %.0fGB 可用空间"
                               % (offline_minimum / 1024 ** 3))
    elif not torch.get("cuda"):
        recommendation = "CPU 模式可运行，但速度较慢；建议使用 NVIDIA GPU。"
    elif gpu and int(gpu.get("memory_mb") or 0) < 4096:
        recommendation = "显存低于 4GB，可能内存不足；建议 CPU 模式或更大显存 GPU。"
    else:
        recommendation = "环境满足在线运行条件。"
    return {"missing": missing, "can_run_tts": can_run_tts,
            "can_run_pipeline": can_run_pipeline, "ready": can_run_pipeline,
            "offline_package_fits": offline_fits,
            "recommendation": recommendation}


def scan_environment(python=None):
    python = python or sys.executable
    code = (
        "import importlib.util,json,platform,sys;"
        "names=['torch','qwen_tts','soundfile','faster_whisper','ctranslate2','av'];"
        "print(json.dumps({'version':platform.python_version(),"
        "'machine':platform.machine(),'executable':sys.executable,"
        "'packages':{n:importlib.util.find_spec(n) is not None for n in names}}))"
    )
    try:
        proc = subprocess.run([python, "-c", code], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=20)
        info = json.loads(proc.stdout.strip())
        version = tuple(int(part) for part in str(info.get("version", "0")).split(".")[:2])
        info["ok"] = bool(proc.returncode == 0 and version >= (3, 11)
                          and str(info.get("machine", "")).lower() in ("amd64", "x86_64"))
        if not info["ok"] and proc.returncode == 0:
            info["error"] = "需要 Python 3.11+ x64"
    except Exception as exc:
        info = {"ok": False, "error": str(exc), "packages": {}}
    torch_info = {}
    if info.get("packages", {}).get("torch"):
        torch_code = (
            "import json,torch;print(json.dumps({'version':torch.__version__,'cuda':torch.cuda.is_available(),"
            "'gpu':torch.cuda.get_device_name(0) if torch.cuda.is_available() else ''}))")
        try:
            proc = subprocess.run([python, "-c", torch_code], capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=30)
            torch_info = json.loads(proc.stdout.strip())
        except Exception:
            torch_info = {"error": "torch 探测失败"}
    gpu = {}
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
             "--format=csv,noheader,nounits"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10)
        if proc.returncode == 0 and proc.stdout.strip():
            name, memory, driver = (part.strip() for part in proc.stdout.splitlines()[0].split(","))
            gpu = {"name": name, "memory_mb": int(memory), "driver": driver}
    except Exception:
        pass
    platform_info = _platform_info()
    models = _model_info()
    tools = {"ffmpeg": _find_tool("ffmpeg"), "ffprobe": _find_tool("ffprobe"),
             "sox": _find_tool("sox")}
    disk = _disk_info(
        models["root"],
        minimum_free_bytes=(16 if torch_info.get("cuda") or gpu else 12)
        * 1024 ** 3)
    assessment = assess_environment(
        info, torch_info, gpu, tools, models, disk, platform_info)
    return {
        "platform": platform_info,
        "python": info,
        "torch": torch_info,
        "gpu": gpu,
        "tools": tools,
        "models": models,
        "disk": disk,
        "ffmpeg": tools["ffmpeg"],
        "ffprobe": tools["ffprobe"],
        "sox": tools["sox"],
        "tts_model": models["tts"]["path"],
        "asr_model": models["asr"]["path"],
        **assessment,
    }
