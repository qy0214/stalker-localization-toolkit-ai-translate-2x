# -*- coding: utf-8 -*-
"""Host-safe translation model catalogue and download-source selection.

The canonical tier data lives in ``stalker_translate_core.models``.  This module
only adds voice-facing presentation and path resolution; it never imports a UI
or a model runtime and is safe for the plugin host process to load.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import quote, urlparse

from stalker_translate_core.models import BUILTIN_TIERS, TIER_PROFILES

TRANSLATION_SOURCE_OPTIONS = (
    ("official", "官方 HuggingFace"),
    ("hf_mirror", "HF Mirror"),
    ("modelscope", "ModelScope"),
    ("custom", "自定义 URL"),
    ("local", "本地模型"),
)
TRANSLATION_SOURCE_IDS = tuple(item[0] for item in TRANSLATION_SOURCE_OPTIONS)
_QUANT_RE = re.compile(
    r"(Q4_K_M|Q5_K_M|Q6_K|Q8_0|Q4_0|Q5_0|F16|BF16|IQ4_XS|IQ3_XXS)",
    re.IGNORECASE,
)


def default_model_root():
    configured = os.environ.get("STALKER_VOICE_TRANSLATE_MODEL_DIR", "").strip()
    return configured or os.environ.get("STALKER_VOICE_MODEL_DIR", "").strip() \
        or str(Path.home() / "STALKER-Voice-Models")


def normalize_tier(tier):
    value = str(tier or "mt2").strip().lower()
    if value not in TIER_PROFILES:
        raise ValueError("未知翻译模型档位：%s" % tier)
    return value


def normalize_source(source):
    value = str(source or "official").strip().lower()
    aliases = {"huggingface": "official", "hf": "hf_mirror", "ms": "modelscope"}
    value = aliases.get(value, value)
    if value not in TRANSLATION_SOURCE_IDS:
        raise ValueError("未知翻译模型下载源：%s" % source)
    return value


def detect_quantization(filename):
    match = _QUANT_RE.search(Path(str(filename or "")).name)
    return match.group(1).upper() if match else "未知/自定义"


def translation_model_profiles(model_root=None, custom_model=None):
    """Return JSON-safe rows for both UIs, including custom GGUF metadata."""
    root = Path(model_root or default_model_root()).expanduser()
    rows = []
    for tier in BUILTIN_TIERS:
        profile = TIER_PROFILES[tier]
        path = root / str(profile["file"])
        rows.append({
            "tier": tier,
            "label": str(profile.get("combo") or tier),
            "file": profile["file"],
            "quantization": detect_quantization(profile["file"]),
            "size_gb": float(profile.get("size_gb") or 0),
            "size_bytes_estimate": int(float(profile.get("size_gb") or 0) * 1024 ** 3),
            "ctx": int(profile.get("ctx") or 8192),
            "ram_gb": float(profile.get("ram_gb") or 0),
            "recommended_backend": "auto",
            "recommended_parallel": {"7b": 1, "mt2": 2,
                                     "mt3_q8": 2, "mt3_q4": 3}[tier],
            "model_id": str(profile.get("model_id") or "hy-mt2"),
            "path": str(path),
            "ready": path.is_file(),
            "description": str(profile.get("pos") or ""),
        })
    custom_path = Path(custom_model).expanduser() if custom_model else None
    custom_size = 0
    if custom_path and custom_path.is_file():
        custom_size = custom_path.stat().st_size
    rows.append({
        "tier": "custom",
        "label": str(TIER_PROFILES["custom"].get("combo") or "自定义 GGUF"),
        "file": custom_path.name if custom_path else "",
        "quantization": detect_quantization(custom_path.name if custom_path else ""),
        "size_gb": round(custom_size / 1024 ** 3, 3),
        "size_bytes": custom_size,
        "ctx": int(TIER_PROFILES["custom"].get("ctx") or 8192),
        "ram_gb": 0,
        "recommended_backend": "auto",
        "recommended_parallel": 1,
        "model_id": "custom",
        "path": str(custom_path) if custom_path else "",
        "ready": bool(custom_path and custom_path.is_file()),
        "description": str(TIER_PROFILES["custom"].get("pos") or ""),
    })
    return rows


def resolve_translation_model(tier="mt2", model_root=None, custom_model=None,
                              local_model=None):
    """Resolve a selected tier without contacting the network or loading GGUF."""
    tier = normalize_tier(tier)
    if tier == "custom":
        value = custom_model or local_model
        if not value:
            raise ValueError("自定义 GGUF 需要本地模型路径")
        return str(Path(value).expanduser().resolve())
    if local_model:
        return str(Path(local_model).expanduser().resolve())
    profile = TIER_PROFILES[tier]
    return str((Path(model_root or default_model_root()).expanduser()
                / str(profile["file"])).resolve())


def _format_custom_url(template, repo, filename):
    value = str(template or "").strip()
    if not value:
        raise ValueError("自定义下载源 URL 不能为空")
    encoded_repo = "/".join(quote(part, safe="") for part in repo.split("/"))
    encoded_file = "/".join(quote(part, safe="") for part in filename.split("/"))
    value = value.replace("{repo}", encoded_repo).replace("{file}", encoded_file)
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("自定义下载源只允许 HTTP/HTTPS URL")
    return value


def translation_download_sources(tier="mt2", source="official", custom_url=""):
    """Return ordered ``(display_name, URL)`` pairs for the selected source."""
    tier = normalize_tier(tier)
    source = normalize_source(source)
    if tier == "custom" or source == "local":
        return []
    profile = TIER_PROFILES[tier]
    filename = str(profile["file"])
    repo_hf = str(profile["repo_hf"])
    repo_ms = str(profile["repo_ms"])
    file_path = "/".join(quote(part, safe="") for part in filename.split("/"))
    if source == "official":
        return [("官方 HuggingFace", "https://huggingface.co/%s/resolve/main/%s"
                 % (repo_hf, file_path))]
    if source == "hf_mirror":
        return [("HF Mirror", "https://hf-mirror.com/%s/resolve/main/%s"
                 % (repo_hf, file_path))]
    if source == "modelscope":
        return [("ModelScope", "https://modelscope.cn/api/v1/models/%s/repo"
                 "?Revision=master&FilePath=%s" % (repo_ms, file_path))]
    return [("自定义 URL", _format_custom_url(custom_url, repo_hf, filename))]


__all__ = [
    "BUILTIN_TIERS", "TIER_PROFILES", "TRANSLATION_SOURCE_IDS",
    "TRANSLATION_SOURCE_OPTIONS", "default_model_root", "detect_quantization",
    "normalize_source", "normalize_tier", "resolve_translation_model",
    "translation_download_sources", "translation_model_profiles",
]
