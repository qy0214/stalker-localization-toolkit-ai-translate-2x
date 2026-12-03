# -*- coding: utf-8 -*-
"""Shared-runtime translation for zh_voice, without UI or TTS dependencies.

The module owns three boundaries: a small injectable ``TranslationProvider``
port, deterministic translation quality gates, and an atomic dialogue-manifest
adapter.  The default provider talks to the shared ``LlamaServerClient`` and can
optionally supervise a local llama.cpp process through ``ServerConfig``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from stalker_translate_core.domain import TranslationResult
from stalker_translate_core.models import TIER_PROFILES
from stalker_translate_core.pipeline import (
    TRANSLATION_SYS_PROMPT,
    TRANSLATION_SYS_PROMPT_EN,
    budget_max_tokens,
    detect_text_lang,
    find_glue_residue,
    has_cjk,
    looks_like_prompt_echo,
    runtime_tokens_match,
    semantic_role_issues,
    strip_output_wrappers,
)
from stalker_translate_core.runtime import (
    PARALLEL_CAP,
    PARALLEL_CPU_BUDGET,
    PARALLEL_GPU_BUDGET,
    RUNTIME_PROTOCOL_VERSION,
    LlamaServerClient,
    ServerConfig,
    VARIANT_ORDER,
    build_server_argv,
    detect_hardware,
    estimate_vram_mib,
    parallel_max_routes,
    physical_ram_mb,
    pick_local_port,
)

from .text import load_manifest
from .translation_models import (
    default_model_root,
    detect_quantization,
    normalize_source,
    normalize_tier,
    resolve_translation_model,
    translation_model_profiles,
)

TARGET_LANGUAGE = "chs"
QUALITY_GATE_VERSION = 1
_LANG_ALIASES = {
    "rus": "ru", "russian": "ru", "eng": "en", "english": "en",
    "ukr": "uk", "ukrainian": "uk", "zh": "zh", "chinese": "zh",
    "chs": "zh", "zh-cn": "zh", "zh-tw": "zh",
}
_PLACEHOLDER_RE = re.compile(
    r"</?[A-Za-z][^>]*>"
    r"|\[\[[^\]\r\n]+\]\]"
    r"|\{[A-Za-z_][A-Za-z0-9_.:\-]*\}"
    r"|\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b"
    r"|\$\$[A-Za-z0-9_]+\$\$"
    r"|\$[A-Za-z_][A-Za-z0-9_]*"
    r"|%c\[[^\]]*\]"
    r"|%[-+ #0-9.*$]*[A-Za-z]"
    r"|\\[nrt]"
)
_NUMBER_RE = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?![\w.])")
_MODEL_RE = re.compile(
    r"(?<!\w)(?:[A-Za-zА-ЯЁа-яЁё][A-Za-zА-ЯЁа-яЁё0-9]*"
    r"(?:[-./][A-Za-z0-9]+)+|[A-Za-z]{1,8}\d{1,6}[A-Za-z]?|"
    r"\d+(?:\.\d+)?[xX]\d+)(?!\w)"
)
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]{2,}")


class TranslationCancelled(RuntimeError):
    pass


class TranslationError(RuntimeError):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data or {}


class TranslationQualityError(TranslationError):
    def __init__(self, message, issues):
        super().__init__("TRANSLATION_QUALITY_FAILED", message, {"issues": issues})
        self.issues = list(issues)


@dataclass(frozen=True)
class VoiceTranslationRequest:
    text: str
    source_lang: str = "auto"
    target_lang: str = TARGET_LANGUAGE
    request_id: str = ""


@runtime_checkable
class TranslationProvider(Protocol):
    name: str

    def translate(self, request: VoiceTranslationRequest) -> TranslationResult | str: ...


class UrllibHttpTransport:
    """stdlib transport satisfying the shared runtime port; injectable in tests."""

    def get(self, url, headers=None, timeout=30.0):
        request = urllib.request.Request(url, headers=headers or {}, method="GET")
        return urllib.request.urlopen(request, timeout=timeout)

    def post(self, url, data, headers=None, timeout=30.0):
        request = urllib.request.Request(
            url, data=data, headers=headers or {}, method="POST")
        return urllib.request.urlopen(request, timeout=timeout)


def normalize_source_language(value):
    text = str(value or "auto").strip().lower().replace("_", "-")
    return _LANG_ALIASES.get(text, text)


def normalize_source_text(value):
    """Unicode/whitespace normalization for dedup; wording and case stay intact."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def translation_dedup_key(text, source_lang="auto"):
    normalized = normalize_source_text(text)
    language = normalize_source_language(source_lang)
    if language in ("", "auto", "text"):
        language = detect_text_lang(normalized) or "auto"
    payload = json.dumps([language, normalized], ensure_ascii=False,
                         separators=(",", ":"))
    return language + ":" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def _protected_values(text, pattern):
    return [match.group(0) for match in pattern.finditer(text or "")]


def _normalized_numbers(values):
    return Counter(value.replace(",", "") for value in values)


def translation_quality_issues(source, candidate, source_lang="auto",
                               target_lang=TARGET_LANGUAGE):
    """Return deterministic hard-gate issues; an empty list means safe to emit."""
    source = str(source or "")
    candidate = str(candidate or "")
    issues = []

    def add(code, message, evidence=()):
        issues.append({"code": code, "message": message,
                       "evidence": [str(item) for item in evidence][:8]})

    if not candidate.strip():
        add("empty_output", "译文为空")
        return issues
    source_normalized = normalize_source_text(source)
    candidate_normalized = normalize_source_text(candidate)
    if candidate_normalized.casefold() == source_normalized.casefold():
        add("untranslated", "译文与原文相同")
    if str(target_lang).lower() in ("chs", "zh", "chinese") and not has_cjk(candidate):
        add("target_missing", "译文不含汉字")
    if not runtime_tokens_match(source, candidate) \
            or _protected_values(source, _PLACEHOLDER_RE) \
            != _protected_values(candidate, _PLACEHOLDER_RE):
        add("runtime_token_damage", "占位符/控制符缺失、改写或顺序变化")
    source_numbers = _normalized_numbers(_protected_values(source, _NUMBER_RE))
    candidate_numbers = _normalized_numbers(_protected_values(candidate, _NUMBER_RE))
    if source_numbers != candidate_numbers:
        add("number_fidelity", "数字数量或值发生变化",
            sorted((source_numbers - candidate_numbers).elements()))
    source_models = Counter(value.casefold() for value in _protected_values(source, _MODEL_RE))
    candidate_models = Counter(value.casefold() for value in _protected_values(candidate, _MODEL_RE))
    if source_models != candidate_models:
        add("model_fidelity", "数字型号/标识发生变化",
            sorted((source_models - candidate_models).elements()))
    without_protected = _PLACEHOLDER_RE.sub(" ", candidate)
    without_protected = _MODEL_RE.sub(" ", without_protected)
    residual = sorted(set(_CYRILLIC_RE.findall(without_protected)))
    if residual:
        add("residual_cyrillic", "译文残留未翻译西里尔词", residual)
    if looks_like_prompt_echo(candidate, source):
        add("prompt_echo", "译文包含提示词复述")
    glue = find_glue_residue(candidate)
    if glue:
        add("glue_residue", "检测到中外文粘连残词", glue)
    roles = semantic_role_issues(source, candidate, normalize_source_language(source_lang))
    if roles:
        add("semantic_role_conflict", "人称或付款语义方向冲突", roles)
    return issues


def discover_llama_server(variant="auto", configured=None):
    """按序发现 llama-server：显式配置 → 环境变量 → 主汉化插件已装引擎 → PATH。

    返回存在的可执行文件路径（str）；找不到时返回 None。
    主汉化插件（2.x）安装时把 llama.cpp 落在
    %LOCALAPPDATA%\\STALKER Localization Toolkit\\ai_translate\\bin\\<variant>/，
    语音工坊直接复用同一引擎与模型生态，不重复下载。
    """
    if configured:
        cand = Path(configured).expanduser()
        if cand.is_file():
            return str(cand)
    env = os.environ.get("STALKER_VOICE_LLAMA_SERVER", "").strip()
    if env:
        cand = Path(env).expanduser()
        if cand.is_file():
            return str(cand)
    variants = [variant] if variant and variant != "auto" else ["cuda13", "cuda", "vulkan", "cpu"]
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
    base = local / "STALKER Localization Toolkit" / "ai_translate" / "bin"
    for v in variants:
        cand = base / v / "llama-server.exe"
        if cand.is_file():
            return str(cand)
    for v in variants:
        cand = base / v / "llama-server"
        if cand.is_file():
            return str(cand)
    from shutil import which
    hit = which("llama-server")
    return str(hit) if hit else None

def translation_settings(config=None):
    """Merge nested/flat project config with environment defaults (no mutation)."""
    config = dict(config or {})
    settings = {}
    nested = config.get("translate") or config.get("translation") or {}
    if isinstance(nested, dict):
        settings.update(nested)
    for key, value in config.items():
        if key in ("translate", "translation"):
            continue
        if isinstance(value, (str, int, float, bool)):
            settings[key] = value
            if key.startswith("translate_"):
                settings[key[len("translate_"):]] = value
        elif key.startswith("translate_") and isinstance(value, dict):
            settings[key[len("translate_"):]] = value
    aliases = {
        "model_tier": "tier", "model_path": "custom_model", "model": "custom_model",
        "download_source": "source", "context_size": "ctx_size",
        "concurrency": "parallel", "backend": "variant",
    }
    for old, new in aliases.items():
        if old in settings and new not in settings:
            settings[new] = settings[old]
    settings.setdefault("tier", os.environ.get("STALKER_VOICE_TRANSLATE_TIER", "mt2"))
    settings.setdefault("source", os.environ.get("STALKER_VOICE_TRANSLATE_SOURCE", "official"))
    settings.setdefault("model_root", default_model_root())
    settings.setdefault("custom_model", os.environ.get("STALKER_VOICE_TRANSLATE_MODEL", ""))
    settings.setdefault("local_model", "")
    settings.setdefault("custom_url", os.environ.get("STALKER_VOICE_TRANSLATE_URL", ""))
    settings.setdefault("variant", os.environ.get("STALKER_VOICE_TRANSLATE_VARIANT", "auto"))
    settings.setdefault("base_url", os.environ.get("STALKER_VOICE_TRANSLATE_BASE_URL", ""))
    _engine_cfg = (settings.get("runtime_exe") or "").strip()
    _discovered = discover_llama_server(
        os.environ.get("STALKER_VOICE_TRANSLATE_VARIANT", "auto"), _engine_cfg or None)
    settings.setdefault(
        "runtime_exe",
        _discovered or os.environ.get("STALKER_VOICE_LLAMA_SERVER", "llama-server"))
    return settings


@dataclass(frozen=True)
class TranslationRuntimeConfig:
    model: str
    tier: str = "mt2"
    variant: str = "cpu"
    ctx_size: int = 8192
    parallel: int = 1
    recommended_parallel: int = 1
    gpu_layers: int = 99
    model_id: str = "hy-mt2"
    prompt_mode: str = "legacy"
    temperature: float = 0.1
    top_p: float | None = None
    top_k: int | None = None
    repetition_penalty: float | None = None
    max_tokens: int = 0
    exe: str = "llama-server"
    base_url: str = ""
    retries: int = 2
    retry_delay: float = 0.25
    timeout: float = 180.0
    startup_timeout: float = 90.0


def recommend_translation_plan(model, tier="mt2", ctx_size=None, variant="auto",
                               parallel=None, hardware=None):
    """Use shared VRAM/RAM budgets; an explicit user parallel value wins."""
    tier = normalize_tier(tier)
    profile = TIER_PROFILES[tier]
    ctx = int(ctx_size or profile.get("ctx") or 8192)
    if ctx <= 0:
        raise ValueError("翻译上下文必须为正数")
    hardware = hardware or detect_hardware()
    selected_variant = str(variant or "auto").lower()
    if selected_variant == "auto":
        selected_variant = str(hardware.get("variant") or "cpu")
    if selected_variant not in VARIANT_ORDER:
        raise ValueError("不支持的翻译后端：%s" % selected_variant)
    estimate = estimate_vram_mib(model, ctx, parallel=1,
                                 gpu_layers=0 if selected_variant == "cpu" else 99)
    weights = int(estimate.get("weights") or 0)
    kv = max(1, int(estimate.get("kv") or 0))
    if selected_variant == "cpu":
        budget = int(physical_ram_mb() * PARALLEL_CPU_BUDGET)
        try:
            weights = Path(model).stat().st_size // (1024 * 1024)
        except OSError:
            weights = 0
    else:
        budget = int(int(hardware.get("vram") or 0) * PARALLEL_GPU_BUDGET)
    budget_parallel = parallel_max_routes(budget, weights, kv)
    profile_parallel = {"7b": 1, "mt2": 2, "mt3_q8": 2, "mt3_q4": 3,
                        "custom": 1}[tier]
    # 自动路数按用户硬件显存预算取最优（每槽位仍是完整 8192 上下文，
    # 权重只载一份）；档位保守值仅作预算不可用时的回退，不再封顶。
    recommended = max(1, min(budget_parallel or profile_parallel,
                             PARALLEL_CAP))
    selected_parallel = recommended if parallel in (None, "", "auto") else int(parallel)
    if not 1 <= selected_parallel <= PARALLEL_CAP:
        raise ValueError("翻译并发必须在 1..%d" % PARALLEL_CAP)
    return {
        "variant": selected_variant, "ctx_size": ctx,
        "parallel": selected_parallel, "recommended_parallel": recommended,
        "budget_parallel": budget_parallel, "budget_mib": budget,
        "weights_mib": weights, "kv_per_route_mib": kv,
        "vram_estimate": dict(estimate), "hardware": dict(hardware),
        "parallel_overridden": parallel not in (None, "", "auto")
        and selected_parallel != recommended,
    }


def resolve_translation_config(settings=None, hardware=None):
    settings = translation_settings(settings)
    tier = normalize_tier(settings.get("tier"))
    source = normalize_source(settings.get("source"))
    local_model = settings.get("local_model") or (
        settings.get("custom_model") if source == "local" else "")
    model = resolve_translation_model(
        tier, settings.get("model_root"), settings.get("custom_model"), local_model)
    profile = TIER_PROFILES[tier]
    plan = recommend_translation_plan(
        model, tier, settings.get("ctx_size"), settings.get("variant"),
        settings.get("parallel"), hardware=hardware)
    sampling = dict(profile.get("sampling") or {})
    retries = int(settings.get("retries", 2))
    if retries < 0 or retries > 10:
        raise ValueError("翻译重试次数必须在 0..10")
    return TranslationRuntimeConfig(
        model=model, tier=tier, variant=plan["variant"],
        ctx_size=plan["ctx_size"], parallel=plan["parallel"],
        recommended_parallel=plan["recommended_parallel"],
        gpu_layers=int(settings.get("gpu_layers", 99)),
        model_id=str(settings.get("model_id") or profile.get("model_id") or "custom"),
        prompt_mode=str(profile.get("prompt_mode") or "legacy"),
        temperature=float(settings.get("temperature", sampling.get("temperature", 0.1))),
        top_p=float(sampling["top_p"]) if sampling.get("top_p") is not None else None,
        top_k=int(sampling["top_k"]) if sampling.get("top_k") is not None else None,
        repetition_penalty=float(sampling["repetition_penalty"])
        if sampling.get("repetition_penalty") is not None else None,
        max_tokens=int(settings.get("max_tokens", sampling.get("max_tokens", 0)) or 0),
        exe=str(settings.get("runtime_exe") or "llama-server"),
        base_url=str(settings.get("base_url") or "").rstrip("/"),
        retries=retries, retry_delay=max(0.0, float(settings.get("retry_delay", 0.25))),
        timeout=max(1.0, float(settings.get("timeout", 180))),
        startup_timeout=max(1.0, float(settings.get("startup_timeout", 90))),
    )


def preflight_translation_model(settings=None, hardware=None):
    """Inspect local files/hardware only; never loads a model or calls a GPU."""
    settings = translation_settings(settings)
    errors = []
    warnings = []
    try:
        config = resolve_translation_config(settings, hardware=hardware)
    except Exception as exc:
        return {"ok": False, "model_ready": False, "runtime_ready": False,
                "errors": ["%s: %s" % (type(exc).__name__, exc)],
                "warnings": [], "settings": settings}
    model = Path(config.model)
    model_ready = model.is_file() and model.suffix.lower() == ".gguf"
    if not model_ready:
        errors.append("GGUF 不存在或扩展名不正确：%s" % model)
    elif model.stat().st_size < 8:
        errors.append("GGUF 文件过小或损坏：%s" % model)
    else:
        try:
            with open(model, "rb") as handle:
                if handle.read(4) != b"GGUF":
                    errors.append("文件不是有效 GGUF 头：%s" % model)
        except OSError as exc:
            errors.append("无法读取 GGUF：%s" % exc)
    runtime_ready = bool(config.base_url)
    executable = ""
    if not config.base_url:
        executable = shutil.which(config.exe) or (config.exe if Path(config.exe).is_file() else "")
        runtime_ready = bool(executable)
        if not runtime_ready:
            errors.append("未找到 llama-server；请配置 runtime_exe 或 external base_url")
    plan = recommend_translation_plan(
        config.model, config.tier, config.ctx_size, config.variant,
        config.parallel, hardware=hardware)
    if config.parallel > config.recommended_parallel:
        warnings.append("当前并发 %d 高于预算建议 %d；请确保显存/内存充足"
                        % (config.parallel, config.recommended_parallel))
    size = model.stat().st_size if model.is_file() else 0
    return {
        "ok": model_ready and runtime_ready, "model_ready": model_ready,
        "runtime_ready": runtime_ready, "runtime_external": bool(config.base_url),
        "runtime_exe": executable or config.exe, "model": str(model),
        "tier": config.tier, "quantization": detect_quantization(model.name),
        "size_bytes": size, "size_gb": round(size / 1024 ** 3, 3),
        "ctx_size": config.ctx_size, "variant": config.variant,
        "parallel": config.parallel,
        "recommended_parallel": config.recommended_parallel,
        "recommended_backend": config.variant,
        "budget": plan, "errors": errors, "warnings": warnings,
        "runtime_protocol": RUNTIME_PROTOCOL_VERSION,
        "catalog": translation_model_profiles(settings.get("model_root"),
                                               settings.get("custom_model")),
    }


class LlamaServerRuntime:
    """Small supervised-process adapter around the shared server argv contract."""

    def __init__(self, config, transport=None, popen=None, sleep=time.sleep):
        self.config = config
        self.transport = transport or UrllibHttpTransport()
        self.popen = popen or subprocess.Popen
        self.sleep = sleep
        self.proc = None
        self.port = None
        self.client = None
        self._log = None

    def start(self):
        if self.client is not None:
            return self.client
        self.port = pick_local_port()
        server = ServerConfig(
            exe=self.config.exe, model=self.config.model, variant=self.config.variant,
            ctx_size=self.config.ctx_size, tier=self.config.tier,
            gpu_layers=self.config.gpu_layers, parallel=self.config.parallel,
            temperature=self.config.temperature, top_p=self.config.top_p,
            top_k=self.config.top_k, repetition_penalty=self.config.repetition_penalty)
        argv = build_server_argv(server, self.port)
        self._log = tempfile.TemporaryFile(prefix="zhv_llama_", mode="w+b")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        self.proc = self.popen(
            argv, stdout=self._log, stderr=subprocess.STDOUT,
            creationflags=creationflags)
        base_url = "http://127.0.0.1:%d" % self.port
        self.client = LlamaServerClient(base_url, self.config.model_id, self.transport)
        deadline = time.monotonic() + self.config.startup_timeout
        last_error = ""
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                last_error = "llama-server exited %s" % self.proc.returncode
                break
            try:
                self.client.health(timeout=2.0)
                return self.client
            except Exception as exc:
                last_error = str(exc)
                self.sleep(0.2)
        self.close()
        raise TranslationError("TRANSLATION_RUNTIME_FAILED",
                               "翻译运行时启动失败：%s" % last_error[-300:])

    def close(self):
        proc, self.proc = self.proc, None
        self.client = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
        log, self._log = self._log, None
        if log is not None:
            log.close()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_exc_info):
        self.close()
        return False


class LlamaTranslationProvider:
    name = "llama.cpp"

    def __init__(self, config, client=None, server=None):
        self.config = config
        self.server = server
        self.client = client or server.client
        if self.client is None:
            raise ValueError("LlamaTranslationProvider 需要 client 或已启动 server")
        self.model_id = config.model_id
        self.parallel = config.parallel
        self.retries = config.retries

    def translate(self, request):
        source_lang = normalize_source_language(request.source_lang)
        if source_lang in ("auto", "text"):
            source_lang = detect_text_lang(request.text) or source_lang
        system = TRANSLATION_SYS_PROMPT_EN if source_lang == "en" else TRANSLATION_SYS_PROMPT
        target = "简体中文" if request.target_lang in ("chs", "zh") else str(request.target_lang)
        if self.config.prompt_mode == "hymt3":
            user = ("将以下文本翻译为%s，注意只需要输出翻译后的结果，"
                    "不要额外解释：\n\n%s" % (target, request.text))
        elif source_lang not in ("", "auto", "text"):
            names = {"ru": "俄语", "en": "英语", "uk": "乌克兰语"}
            user = "将下面的%s文本翻译为%s：\n%s" % (
                names.get(source_lang, source_lang), target, request.text)
        else:
            user = "将下面文本翻译为%s：\n%s" % (target, request.text)
        max_tokens = budget_max_tokens(len(request.text), self.config.ctx_size)
        if self.config.max_tokens:
            max_tokens = min(max_tokens, self.config.max_tokens)
        text = self.client.chat_completion(
            [{"role": "system", "content": system},
             {"role": "user", "content": user}],
            temperature=self.config.temperature, max_tokens=max_tokens,
            timeout=self.config.timeout)
        text, _wrappers = strip_output_wrappers(text, request.text)
        return TranslationResult(
            text=text, source_text=request.text, provider=self.name,
            model=self.config.model_id, request_id=request.request_id)

    def close(self):
        if self.server is not None:
            self.server.close()


def build_provider(settings=None, transport=None, hardware=None):
    """Build the default provider; injected providers bypass process creation."""
    config = resolve_translation_config(settings, hardware=hardware)
    model = Path(config.model)
    if not model.is_file() or model.suffix.lower() != ".gguf":
        raise TranslationError("TRANSLATION_MODEL_MISSING",
                               "翻译 GGUF 不存在：%s" % model)
    try:
        with open(model, "rb") as handle:
            valid_header = handle.read(4) == b"GGUF"
    except OSError as exc:
        raise TranslationError("TRANSLATION_MODEL_INVALID",
                               "无法读取翻译 GGUF：%s" % exc) from exc
    if not valid_header:
        raise TranslationError("TRANSLATION_MODEL_INVALID",
                               "翻译模型不是有效 GGUF：%s" % model)
    server = None
    if config.base_url:
        client = LlamaServerClient(config.base_url, config.model_id,
                                   transport or UrllibHttpTransport())
    else:
        server = LlamaServerRuntime(config, transport=transport)
        client = server.start()
    return LlamaTranslationProvider(config, client=client, server=server)


def _result_text(result):
    if isinstance(result, TranslationResult):
        return str(result.text or "")
    if isinstance(result, dict):
        return str(result.get("text") or "")
    return str(getattr(result, "text", result) or "")


def _translate_one(provider, request, source_lang, retries, retry_delay, cancel,
                   stop, sleep):
    last_error = None
    last_issues = []
    for attempt in range(1, retries + 2):
        if (cancel is not None and cancel.is_set()) or stop.is_set():
            raise TranslationCancelled()
        try:
            result = provider.translate(request)
            candidate, _wrappers = strip_output_wrappers(_result_text(result), request.text)
            issues = translation_quality_issues(request.text, candidate, source_lang)
            if not issues:
                request_id = request.request_id
                provider_name = getattr(provider, "name", type(provider).__name__)
                model = getattr(provider, "model_id", "")
                if isinstance(result, TranslationResult):
                    request_id = result.request_id or request_id
                    provider_name = result.provider or provider_name
                    model = result.model or model
                elif isinstance(result, dict):
                    request_id = str(result.get("request_id") or request_id)
                    provider_name = str(result.get("provider") or provider_name)
                    model = str(result.get("model") or model)
                return {
                    "text": candidate, "request_id": request_id,
                    "attempts": attempt,
                    "provenance": {
                        "provider": provider_name, "model": model,
                        "runtime_protocol": RUNTIME_PROTOCOL_VERSION,
                        "quality_gate": QUALITY_GATE_VERSION,
                    },
                }
            last_issues = issues
            last_error = TranslationQualityError("译文未通过质量闸门", issues)
        except TranslationCancelled:
            raise
        except Exception as exc:
            last_error = exc
            last_issues = []
        if attempt <= retries:
            delay = retry_delay * (2 ** (attempt - 1))
            if cancel is not None:
                if cancel.wait(delay):
                    raise TranslationCancelled()
            elif stop.wait(delay):
                raise TranslationCancelled()
    if isinstance(last_error, TranslationQualityError):
        raise last_error
    raise TranslationError(
        "TRANSLATION_PROVIDER_FAILED",
        "翻译请求失败：%s: %s" % (type(last_error).__name__, last_error),
        {"request_id": request.request_id, "attempts": retries + 1})


def _atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".zhv_translate_", suffix=".tmp",
                                     dir=str(path.parent))
    os.close(fd)
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, allow_nan=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _translate_manifest_impl(manifest_file, output_file, provider, *, parallel=None,
                             retries=None, retry_delay=None, cancel=None, progress=None,
                             request_id_factory=None, settings=None):
    """Translate unique source lines concurrently and atomically emit a manifest.

    Deduplication key is source language plus normalized source text.  The output
    deliberately retains ``zh-voice-dialogue/1`` so the existing TTS adapter can
    consume it unchanged.  Any exhausted provider/quality failure aborts the
    whole output commit rather than emitting a partially translated manifest.
    """
    manifest_file = Path(manifest_file).expanduser().resolve()
    output_file = Path(output_file).expanduser().resolve()
    if output_file == manifest_file:
        raise ValueError("翻译输出不能覆盖台词 manifest")
    source = load_manifest(str(manifest_file))
    output = copy.deepcopy(source)
    entries = output["entries"]
    settings = translation_settings(settings)
    checkpoint_path = Path(str(output_file) + ".progress.json")
    source_hash = hashlib.sha256(manifest_file.read_bytes()).hexdigest()
    settings_hash = hashlib.sha256(json.dumps(
        settings, ensure_ascii=False, sort_keys=True, default=str,
    ).encode("utf-8")).hexdigest()
    checkpoint = {
        "source_manifest_sha256": source_hash,
        "settings_sha256": settings_hash,
        "provider": getattr(provider, "name", type(provider).__name__),
        "model": getattr(provider, "model_id", ""),
        "completed": {},
    }
    if checkpoint_path.is_file():
        try:
            previous = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            if (previous.get("source_manifest_sha256") == source_hash
                    and previous.get("settings_sha256") == settings_hash
                    and previous.get("provider") == checkpoint["provider"]
                    and previous.get("model") == checkpoint["model"]
                    and isinstance(previous.get("completed"), dict)):
                checkpoint["completed"] = previous["completed"]
        except (OSError, ValueError, TypeError):
            pass
    completed_results = checkpoint["completed"]
    provider_parallel = int(getattr(provider, "parallel", 1) or 1)
    selected_parallel = provider_parallel if parallel in (None, "", "auto") else int(parallel)
    if not 1 <= selected_parallel <= PARALLEL_CAP:
        raise ValueError("翻译并发必须在 1..%d" % PARALLEL_CAP)
    selected_retries = int(getattr(provider, "retries", 2) if retries is None else retries)
    if selected_retries < 0 or selected_retries > 10:
        raise ValueError("翻译重试次数必须在 0..10")
    selected_delay = max(0.0, float(getattr(provider, "retry_delay", 0.25)
                                    if retry_delay is None else retry_delay))
    factory = request_id_factory or (lambda: "zhv-tr-" + uuid.uuid4().hex)
    groups = {}
    candidates = []
    for index, entry in enumerate(entries):
        if entry.get("status") != "transcribed":
            continue
        original = str(entry.get("source_text") or entry.get("text") or "")
        language = normalize_source_language(entry.get("source_lang") or settings.get("source_lang") or "auto")
        key = translation_dedup_key(original, language)
        entry["source_text"] = original
        if not original.strip():
            raise TranslationQualityError("台词 %s 缺少原文" % entry.get("sid", index),
                                          [{"code": "empty_source", "message": "原文为空"}])
        if language == "zh" or (language in ("auto", "text") and has_cjk(original)):
            entry.update(
                text=original, status="transcribed", translation_request_id="already-target",
                translation_dedup_key=key, translation_reused=False,
                translation_provenance={"provider": "deterministic",
                                        "reason": "already_target",
                                        "quality_gate": QUALITY_GATE_VERSION})
            continue
        group = groups.get(key)
        if group is None:
            group = {"indices": [], "text": original, "source_lang": language,
                     "request_id": factory()}
            groups[key] = group
        group["indices"].append(index)
        candidates.append((key, group))
    def apply_group_result(key, group, result):
        for index in group["indices"]:
            entry = entries[index]
            reused = index != group["indices"][0]
            entry.update(
                text=result["text"], status="transcribed", error="",
                translation_request_id=result["request_id"],
                translation_dedup_key=key, translation_reused=reused,
                translation_provenance=dict(result["provenance"],
                                            attempts=result["attempts"]))

    jobs = []
    resumed = 0
    for key, group in groups.items():
        previous_result = completed_results.get(key)
        if isinstance(previous_result, dict) and previous_result.get("text"):
            apply_group_result(key, group, previous_result)
            resumed += 1
        else:
            jobs.append((key, group))
    completed = 0
    quality_failed = 0
    quality_failed_requests = 0
    failure = None
    stop = threading.Event()
    if jobs:
        with ThreadPoolExecutor(max_workers=selected_parallel,
                                thread_name_prefix="zhv-translate") as executor:
            futures = {}
            for key, group in jobs:
                request = VoiceTranslationRequest(
                    group["text"], group["source_lang"], TARGET_LANGUAGE,
                    group["request_id"])
                future = executor.submit(
                    _translate_one, provider, request, group["source_lang"],
                    selected_retries, selected_delay, cancel, stop, time.sleep)
                futures[future] = (key, group)
            try:
                for future in as_completed(futures):
                    key, group = futures[future]
                    try:
                        result = future.result()
                    except TranslationQualityError as exc:
                        # 产品策略（语音工坊）：单行质量失败标记 failed 并继续，
                        # 不中止整体——失败行 TTS 自动跳过（游戏保留原声）。
                        issues = exc.args[1] if len(exc.args) > 1 else []
                        err = "质量闸门: " + "; ".join(
                            "%s(%s)" % (i.get("code"), i.get("message"))
                            for i in issues) or str(exc)
                        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
                        for index in group["indices"]:
                            entries[index].update(
                                status="failed", error=err[:300],
                                translation_dedup_key=key, updated=stamp)
                        quality_failed += len(group["indices"])
                        quality_failed_requests += 1
                        continue
                    except Exception as exc:
                        stop.set()
                        if failure is None:
                            failure = (key, group, exc)
                        continue
                    apply_group_result(key, group, result)
                    completed_results[key] = result
                    _atomic_json(checkpoint_path, checkpoint)
                    completed += 1
                    resolved = completed + quality_failed
                    if progress is not None:
                        progress(resolved, len(jobs), key)
            finally:
                if cancel is not None and cancel.is_set():
                    stop.set()
        if ((failure is not None and isinstance(failure[2], TranslationCancelled))
                or (cancel is not None and cancel.is_set())):
            raise TranslationCancelled()
        if failure is not None:
            _key, group, exc = failure
            if isinstance(exc, TranslationError):
                exc.data = {
                    **exc.data, "dedup_key": _key,
                    "entry_sids": [entries[index].get("sid") for index in group["indices"]],
                }
                raise exc
            raise TranslationError("TRANSLATION_PROVIDER_FAILED", str(exc),
                                   {"dedup_key": _key}) from exc
    if jobs and provider is not None and (completed + quality_failed) != len(jobs):
        raise TranslationError("TRANSLATION_PROVIDER_FAILED", "存在未完成的翻译请求")
    config = getattr(provider, "config", None)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    output["updated"] = now
    output["provider"] = getattr(provider, "name", type(provider).__name__)
    output["translation"] = {
        "runtime_protocol": RUNTIME_PROTOCOL_VERSION,
        "quality_gate": QUALITY_GATE_VERSION,
        "target_lang": TARGET_LANGUAGE,
        "tier": getattr(config, "tier", settings.get("tier", "custom")),
        "model": getattr(config, "model", settings.get("custom_model", "")),
        "model_id": getattr(config, "model_id", ""),
        "variant": getattr(config, "variant", settings.get("variant", "injected")),
        "ctx_size": getattr(config, "ctx_size", settings.get("ctx_size", 0)),
        "parallel": selected_parallel, "retries": selected_retries,
        "quality_failed": quality_failed,
        "quality_failed_requests": quality_failed_requests,
        "unique_requests": len(jobs),
        "deduplicated_entries": sum(len(group["indices"]) - 1 for group in groups.values()),
        "source_manifest_sha256": hashlib.sha256(manifest_file.read_bytes()).hexdigest(),
    }
    # Validate before the atomic replace so a gate defect can never publish a file.
    for entry in entries:
        if entry.get("status") == "transcribed" \
                and entry.get("translation_provenance", {}).get("reason") != "already_target":
            if not entry.get("translation_request_id") \
                    or not entry.get("translation_provenance"):
                raise TranslationError("GATE_OUTPUT_INVALID", "翻译产物缺少 provenance/request_id")
            issues = translation_quality_issues(entry.get("source_text") or "",
                                                entry.get("text") or "",
                                                entry.get("source_lang"))
            if issues:
                raise TranslationError("TRANSLATION_QUALITY_FAILED",
                                       "翻译产物复检失败", {"issues": issues})
    _atomic_json(output_file, output)
    # Re-read through the existing TTS consumer's schema gate after publishing.
    load_manifest(str(output_file))
    if checkpoint_path.exists():
        checkpoint_path.unlink()
    return {
        "manifest_file": str(output_file), "total": len(entries),
        # Only requests that actually produced an accepted translation count as
        # translated. Requests that exhausted the quality gate are reported
        # separately and must not inflate this number.
        "translated": resumed + completed,
        "resumed": resumed,
        "quality_failed_requests": quality_failed_requests,
        "deduplicated_entries": output["translation"]["deduplicated_entries"],
        "already_target": sum(entry.get("translation_request_id") == "already-target"
                              for entry in entries),
        "failed": sum(entry.get("status") == "failed" for entry in entries),
        "pending": sum(entry.get("status") == "pending" for entry in entries),
        "parallel": selected_parallel, "retries": selected_retries,
        "cancelled": False,
    }


class _ManifestOnlyProvider:
    name = "deterministic"
    parallel = 1
    retries = 0
    config = None

    def close(self):
        pass


def translate_manifest(manifest_file, output_file, provider=None, *, parallel=None,
                       retries=None, retry_delay=None, cancel=None, progress=None,
                       request_id_factory=None, settings=None, hardware=None):
    """Public lifecycle boundary: close only providers created by this call."""
    settings = translation_settings(settings)
    if Path(manifest_file).expanduser().resolve() == Path(output_file).expanduser().resolve():
        raise ValueError("翻译输出不能覆盖台词 manifest")
    if parallel not in (None, "", "auto") and not 1 <= int(parallel) <= PARALLEL_CAP:
        raise ValueError("翻译并发必须在 1..%d" % PARALLEL_CAP)
    if retries is not None and not 0 <= int(retries) <= 10:
        raise ValueError("翻译重试次数必须在 0..10")
    owned = provider is None
    if provider is None:
        source = load_manifest(str(manifest_file))
        needs_provider = False
        for entry in source.get("entries", []):
            if entry.get("status") != "transcribed":
                continue
            text = str(entry.get("source_text") or entry.get("text") or "")
            language = normalize_source_language(entry.get("source_lang") or "auto")
            if language != "zh" and not (language in ("auto", "text") and has_cjk(text)):
                needs_provider = True
                break
        provider = build_provider(settings, hardware=hardware) if needs_provider \
            else _ManifestOnlyProvider()
    try:
        return _translate_manifest_impl(
            manifest_file, output_file, provider, parallel=parallel, retries=retries,
            retry_delay=retry_delay, cancel=cancel, progress=progress,
            request_id_factory=request_id_factory, settings=settings)
    finally:
        if owned:
            provider.close()


__all__ = [
    "LlamaServerRuntime", "LlamaTranslationProvider", "QUALITY_GATE_VERSION",
    "RUNTIME_PROTOCOL_VERSION", "TranslationCancelled", "TranslationError",
    "TranslationProvider", "TranslationQualityError", "TranslationRuntimeConfig",
    "UrllibHttpTransport", "VoiceTranslationRequest", "build_provider",
    "normalize_source_language", "normalize_source_text", "preflight_translation_model",
    "recommend_translation_plan", "resolve_translation_config", "translation_dedup_key",
    "translate_manifest", "translation_quality_issues",
    "translation_settings",
]
