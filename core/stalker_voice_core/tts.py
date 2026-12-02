# -*- coding: utf-8 -*-
"""Qwen3-TTS 适配、角色参考音选择、批量合成与输出质量门禁。

重依赖仅在本模块延迟加载。``synthesize_manifest`` 的四个位置参数保持兼容；
自动参考音、批量与质量重试均通过新增关键字参数启用。
"""
from __future__ import annotations

try:
    import audioop
except ImportError:  # Python 3.13+：标准库 audioop 已移除，用 audioop-lts 兼容包
    try:
        import audioop_lts as audioop  # type: ignore[no-redef]
    except ImportError as _exc:
        raise ImportError(
            "当前 Python 缺少 audioop（3.13+ 已移除标准库实现）。"
            "请安装 audioop-lts：pip install audioop-lts"
        ) from _exc
import csv
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
import tempfile
import time
import wave
from collections import OrderedDict
from pathlib import Path

from .text import load_manifest as load_dialogue_manifest

TTS_MANIFEST_FORMAT = "zh-voice-tts/1"
TTS_QUALITY_FORMAT = "zh-voice-tts-quality/1"
TTS_REFERENCES_FORMAT = "zh-voice-tts-references/1"
DEFAULT_BATCH_SIZE = 8
DEFAULT_QUALITY_RETRIES = 2
DEFAULT_SILENCE_DBFS = -45.0
_REFERENCE_TARGET_DURATION = 2.0
_REFERENCE_DURATION_WEIGHT = 0.1
_TTS_MARKUP = re.compile(r"%c\[[^\]]*\]")
# TTS 崩溃模式护栏（2026-11-30 社区实测教训）：
# ① Markdown 标记会被模型朗读出来（**加粗**/#/`代码`/[链接]()）；
# ② 表情符号可能触发异常读音；
# ③ 同字符超长重复是"无限循环合成"的已知触发器，折叠到安全长度；
# ④ 控制字符/零宽字符剥离。
_MD_MARKUP = re.compile(
    r"\[([^\]]*)\]\([^)]*\)"      # [文本](链接) → 文本（组1）
    r"|(\*\*|__)(.+?)\2"          # **加粗** / __加粗__ → 内容（组3）
    r"|(\*|_)([^*_\n]+)\4"        # *斜体* / _斜体_ → 内容（组5）
    r"|~~(.+?)~~"                 # ~~删除线~~ → 内容（组6）
    r"|`+([^`]*)`+"               # `代码` → 内容（组7）
    r"|^#{1,6}\s+"                # 行首标题符
    r"|https?://\S+",             # 裸链接 → 移除
    re.MULTILINE)
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF"
    "\U00002B00-\U00002BFF\U0000FE00-\U0000FE0F\U0000200D]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u2028\u2029]")
_REPEAT_RUN = re.compile(r"(.)\1{5,}")
_MAX_TTS_CHARS = 300

# 从临时验证脚本提炼的对话文件名映射；只包含角色知识，不包含游戏路径。
DIALOGUE_ROLE_MAP = {
    "bar_bar_barmen_start": "bar_bar_barmen",
    "cit_doctor_hello_dialog": "cit_doctor",
    "cit_doctor_main_dialog": "cit_doctor",
    "dialog_natasha_after_home": "natasha",
    "escape_trader_jobs": "escape_trader",
    "escape_trader_start_dialog": "escape_trader",
    "first_meet_shepot": "shepot",
    "info_sentence_goblin_done_dialog": "goblin",
    "natasha_start_story": "natasha",
    "natasha_unknown_sms": "natasha",
    "oso_chernobyl_crush": "oso",
    "oso_death_truck": "oso",
    "oso_osoznanie_start": "oso",
    "oso_stalker": "oso",
    "oso_what_about_me": "oso",
    "oso_what_is_the_zone": "oso",
    "oso_what_next": "oso",
    "oso_who_are_you": "oso",
    "oso_why_chernobyl": "oso",
    "shepot_gg_second_dialog": "shepot",
    "valentine_vstrecha_pripyat": "valentine",
    "yantar_general_ucheniy_talk_start": "yantar_general",
    "yantar_help_scientist": "yantar_scientist",
}

SPECIAL_ROLE_MAP = {
    "announcer": "announcer",
    "computer": "computer",
    "doctor": "doctor",
    "female": "female",
    "male": "male",
    "monster": "monster",
    "mutant": "mutant",
    "narrator": "narrator",
    "npc": "npc",
    "player": "player",
    "protagonist": "protagonist",
    "radio": "radio",
    "unknown": "unknown",
    "zombie": "zombie",
}


class TTSNotConfigured(RuntimeError):
    """TTS provider 或模型未配置。"""


class TTSCancelled(RuntimeError):
    """TTS 合成被调用方取消。"""


class TTSQualityError(RuntimeError):
    """TTS 输出未通过质量门禁。"""


def _sha1_file(path):
    digest = hashlib.sha1(usedforsecurity=False)
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha1_text(value):
    return hashlib.sha1(
        str(value).encode("utf-8"), usedforsecurity=False
    ).hexdigest()


def _atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=".zhv_tts_", suffix=".tmp", dir=str(path.parent)
    )
    os.close(fd)
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True,
                      allow_nan=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def load_tts_manifest(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or data.get("_format") != TTS_MANIFEST_FORMAT:
        raise ValueError("TTS manifest 格式不符")
    if not isinstance(data.get("entries"), list):
        raise ValueError("TTS manifest entries 必须是数组")
    return data


def clean_tts_text(value):
    """移除游戏标记/Markdown/表情/控制字符并折叠空白，供角色+文本去重与模型输入共用。

    TTS 崩溃模式护栏：Markdown 会被朗读、同字符超长重复触发无限循环合成。
    超长文本（>%d 字符）不在此截断——由调用方以 needs_review 标记人工复核。
    """ % _MAX_TTS_CHARS
    text = _TTS_MARKUP.sub("", str(value or ""))
    text = _MD_MARKUP.sub(r"\1\3\5\6\7", text)
    text = _EMOJI.sub("", text)
    text = _CONTROL.sub("", text)
    text = _REPEAT_RUN.sub(r"\1\1\1", text)
    text = text.replace("\\n", " ").replace("\n", " ")
    return " ".join(text.split())


def tts_text_needs_review(text):
    """原始文本超长（>%d 字符）即标记人工复核——判断基于清洗前的输入：
    自回归 TTS 长文本有跳字/幻觉风险；超长重复即使被折叠安全化，也说明
    源数据异常，应人工确认而非静默合成。""" % _MAX_TTS_CHARS
    return len(str(text or "")) > _MAX_TTS_CHARS


def _normalise_role(value):
    return str(value or "").strip().replace("\\", "/").lower()


def _mapped_role(value, role_map):
    normalised = _normalise_role(value)
    if not normalised:
        return ""
    direct = role_map.get(normalised)
    if direct:
        return _normalise_role(direct)
    stem = Path(normalised).stem
    for source in sorted(role_map, key=len, reverse=True):
        if stem == source or stem.startswith(source + "_"):
            return _normalise_role(role_map[source])
    return normalised


def infer_role(entry, role_map=None):
    """推断稳定角色名，支持显式角色、对话固定映射与常见特殊角色。

    ``role_map`` 可扩展或覆盖固定对话映射。路径推断不依赖任何游戏安装路径。
    """
    entry = entry or {}
    mapping = dict(DIALOGUE_ROLE_MAP)
    mapping.update({_normalise_role(key): value
                    for key, value in (role_map or {}).items()})
    explicit = _normalise_role(entry.get("role") or entry.get("character"))
    if explicit and explicit not in {"unknown", "none", "n/a"}:
        mapped = _mapped_role(explicit, mapping)
        return SPECIAL_ROLE_MAP.get(mapped, mapped)

    relative = str(
        entry.get("audio") or entry.get("source_audio") or ""
    ).replace("\\", "/")
    parts = [part for part in relative.split("/") if part]
    if "characters_voice" in parts:
        index = parts.index("characters_voice") + 1
        parts = parts[index:]
    elif parts and parts[0].lower() in {"sounds", "sound"}:
        parts = parts[1:]
    if not parts:
        return "unknown"

    if parts[0].lower() == "dialogs":
        stem = Path(parts[-1]).stem.lower()
        mapped = _mapped_role(stem, mapping)
        if mapped != stem:
            return "dialogs/%s" % mapped
        prefix = stem.rsplit("_", 1)[0]
        return "dialogs/%s" % (mapping.get(prefix, prefix) or "unknown")

    if len(parts) >= 3:
        return "%s/%s" % (parts[0].lower(), parts[1].lower())
    if len(parts) == 2:
        if parts[0].lower() == "natasha":
            return "natasha"
        stem = Path(parts[1]).stem.lower()
        if parts[0].lower() == "scenario":
            for prefix in ("pri_kot", "talk_kurier", "who_is_strelok"):
                if stem.startswith(prefix + "_"):
                    return "scenario/%s" % prefix.split("_")[-1]
        return "%s/%s" % (parts[0].lower(), stem.split("_")[0])
    role = Path(parts[0]).stem.lower()
    mapped = _mapped_role(role, mapping)
    return SPECIAL_ROLE_MAP.get(mapped, mapped or "unknown")


def _safe_relative(value):
    text = str(value or "").replace("\\", "/")
    path = Path(text)
    return bool(text) and not path.is_absolute() and ".." not in path.parts


def _source_audio_path(audio_root, entry):
    if not audio_root:
        return None
    root = Path(audio_root).expanduser().resolve()
    relative = str(entry.get("audio") or entry.get("source_audio") or "")
    candidates = []
    if _safe_relative(relative):
        candidates.extend((root / relative, root / "sounds" / relative))
    for key in ("source_path", "audio_path", "full_path"):
        value = entry.get(key)
        if value:
            candidates.append(Path(value).expanduser())
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            continue
        if resolved.is_file():
            return resolved
    return None


def _probe_duration(path):
    path = Path(path)
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as handle:
                rate = handle.getframerate()
                return handle.getnframes() / rate if rate else 0.0
        except (wave.Error, EOFError, OSError):
            pass
    try:
        import soundfile
        return float(soundfile.info(str(path)).duration)
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def _asr_confidence(entry):
    for key in ("asr_confidence", "confidence"):
        value = entry.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if math.isfinite(number):
                return number
    return -1.0


def _reference_score(entry, path):
    duration = _probe_duration(path)
    if duration is not None and not math.isfinite(duration):
        duration = None
    confidence = _asr_confidence(entry)
    duration_penalty = (
        abs(duration - _REFERENCE_TARGET_DURATION) * _REFERENCE_DURATION_WEIGHT
        if duration is not None else 0.0
    )
    return confidence - duration_penalty, duration


def _role_reference_path(refs_dir, role):
    if not refs_dir:
        return None
    root = Path(refs_dir)
    names = [role, role.replace("/", "__"), role.replace("/", "_"),
             role.rsplit("/", 1)[-1]]
    for name in names:
        if not _safe_relative(name):
            continue
        for extension in (".wav", ".ogg", ".mp3", ".flac"):
            candidate = root / (name + extension)
            if candidate.is_file():
                return candidate.resolve()
    return None


def _load_persisted_references(path):
    if not path or not Path(path).is_file():
        return {}
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    if data.get("_format") == TTS_REFERENCES_FORMAT:
        data = data.get("references", {})
    if not isinstance(data, dict):
        return {}
    return {str(role): Path(value) for role, value in data.items()
            if isinstance(value, str) and Path(value).is_file()}


def select_reference_audio(candidates, *, refs_dir=None, audio_root=None,
                           references_file=None, role_map=None):
    """选择并持久化角色参考音，返回角色、路径与评分元数据。

    refs_dir 中与角色同名的文件优先；否则按 ASR 置信度与接近 2 秒时长评分。
    """
    references_file = Path(references_file) if references_file else None
    persisted = _load_persisted_references(references_file)
    selected = {}
    metadata = {}
    by_role = OrderedDict()
    for entry in candidates:
        role = infer_role(entry, role_map=role_map)
        by_role.setdefault(role, []).append(entry)

    for role, entries in by_role.items():
        manual = _role_reference_path(refs_dir, role)
        if manual is not None:
            selected[role] = manual
            metadata[role] = {"path": str(manual), "source": "refs_dir",
                              "score": None, "duration": None}
            continue
        if role in persisted:
            selected[role] = persisted[role]
            metadata[role] = {"path": str(persisted[role]),
                              "source": "persisted", "score": None,
                              "duration": None}
            continue
        scored = []
        for entry in entries:
            path = _source_audio_path(audio_root, entry)
            if path is None:
                continue
            score, duration = _reference_score(entry, path)
            scored.append((score, str(path), duration, entry.get("sid", "")))
        if scored:
            score, path, duration, sid = max(
                scored, key=lambda item: (item[0], item[1])
            )
            selected[role] = Path(path)
            metadata[role] = {
                "path": path, "source": "audio_root", "score": score,
                "duration": duration, "source_sid": sid,
            }

    if references_file is not None:
        _atomic_json(references_file, {
            "_format": TTS_REFERENCES_FORMAT,
            "references": {role: str(path) for role, path in selected.items()},
        })
    return selected, metadata


def _resolve_reference(entry, refs_dir=None, *, role=None, audio_root=None,
                       references=None):
    """兼容旧调用：显式 ref_audio 优先，其次角色文件，最后自动选择结果。"""
    explicit = str(entry.get("ref_audio") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path.resolve()
    role = role or infer_role(entry)
    manual = _role_reference_path(refs_dir, role)
    if manual is not None:
        return manual
    if references and role in references:
        path = Path(references[role])
        if path.is_file():
            return path.resolve()
    if audio_root:
        return _source_audio_path(audio_root, entry)
    return None


def dynamic_batch_size(text_length, max_batch=DEFAULT_BATCH_SIZE):
    """按最长句动态降批，短句上限默认为 8。"""
    max_batch = max(1, int(max_batch))
    length = max(0, int(text_length))
    if length > 600:
        return 1
    if length > 120:
        return 2
    if length > 60:
        return 4
    return max_batch


def tts_token_cap(text_length):
    """返回单条长度对应的生成 token 上限。"""
    length = max(0, int(text_length))
    cap = 4096 if length > 600 else 2048
    return min(cap, max(128, length * 3 + 64))


def plan_tts_batches(items, max_batch=DEFAULT_BATCH_SIZE):
    """将同角色待合成项按长度排序并规划动态批次。"""
    ordered = list(items)
    batches = []
    offset = 0
    while offset < len(ordered):
        first_length = len(str(ordered[offset].get("text") or ""))
        limit = 600 if first_length > 120 else (
            120 if first_length > 60 else None
        )
        size = dynamic_batch_size(first_length, max_batch=max_batch)
        end = offset + 1
        while end < len(ordered) and end - offset < size:
            length = len(str(ordered[end].get("text") or ""))
            if limit is not None and length > limit:
                break
            end += 1
        batches.append(ordered[offset:end])
        offset = end
    return batches


def _empty_cuda_cache():
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except (ImportError, AttributeError, RuntimeError):
        pass


class QwenTTSProvider:
    name = "qwen3_tts"

    def __init__(self, model=None, device=None, dtype=None,
                 attn_implementation=None):
        self.model = model or os.environ.get(
            "STALKER_VOICE_TTS_MODEL", ""
        ).strip()
        if not self.model:
            raise TTSNotConfigured(
                "未配置 STALKER_VOICE_TTS_MODEL；请指向 Qwen3-TTS-12Hz-0.6B-Base"
            )
        self.device = device or os.environ.get(
            "STALKER_VOICE_TTS_DEVICE", ""
        ).strip()
        self.dtype_name = dtype or os.environ.get(
            "STALKER_VOICE_TTS_DTYPE", ""
        ).strip()
        self.attn_implementation = attn_implementation or os.environ.get(
            "STALKER_VOICE_TTS_ATTN", ""
        ).strip() or "sdpa"
        try:
            import torch
            import soundfile
            from qwen_tts import Qwen3TTSModel
        except ImportError as exc:
            raise TTSNotConfigured(
                "TTS worker 环境缺少 torch/soundfile/qwen-tts；"
                "请使用独立 Python 3.12 环境"
            ) from exc
        if not self.device:
            self.device = "cuda:0" if torch.cuda.is_available() else "cpu"
        if not self.dtype_name:
            self.dtype_name = (
                "bfloat16" if self.device.startswith("cuda") else "float32"
            )
        dtype_map = {
            "bfloat16": torch.bfloat16,
            "float16": torch.float16,
            "float32": torch.float32,
        }
        if self.dtype_name not in dtype_map:
            raise TTSNotConfigured("未知 STALKER_VOICE_TTS_DTYPE：%s" % self.dtype_name)
        kwargs = {
            "device_map": self.device,
            "dtype": dtype_map[self.dtype_name],
            "attn_implementation": self.attn_implementation,
        }
        self._model = Qwen3TTSModel.from_pretrained(self.model, **kwargs)
        self._soundfile = soundfile
        self._prompts = {}

    def _prompt(self, ref_audio, ref_text, use_x_vector):
        prompt_key = (str(ref_audio), str(ref_text or ""), use_x_vector)
        prompt = self._prompts.get(prompt_key)
        if prompt is None:
            prompt = self._model.create_voice_clone_prompt(
                ref_audio=str(ref_audio), ref_text=ref_text,
                x_vector_only_mode=use_x_vector,
            )
            self._prompts[prompt_key] = prompt
        return prompt

    def synthesize(self, text, ref_audio, output_path, ref_text=None,
                   language="Chinese", x_vector_only_mode=False,
                   non_streaming_mode=True, do_sample=False,
                   max_new_tokens=None):
        use_x_vector = bool(
            x_vector_only_mode or not str(ref_text or "").strip()
        )
        prompt = self._prompt(ref_audio, ref_text, use_x_vector)
        tokens = int(max_new_tokens or tts_token_cap(len(str(text))))
        wavs, sample_rate = self._model.generate_voice_clone(
            text=str(text), language=language or "Chinese",
            voice_clone_prompt=prompt,
            non_streaming_mode=bool(non_streaming_mode),
            do_sample=bool(do_sample), max_new_tokens=tokens,
        )
        if not wavs:
            raise RuntimeError("Qwen3-TTS 未返回音频")
        self._soundfile.write(str(output_path), wavs[0], sample_rate)
        return str(output_path)

    def synthesize_batch(self, items, *, language="Chinese",
                         x_vector_only_mode=False, non_streaming_mode=True,
                         do_sample=False, max_new_tokens=None):
        """非流式批量合成；批量或单条写入失败时逐条回退。

        ``items`` 为字典数组，每项支持 text、ref_audio、output_path、ref_text。
        返回与输入等长的路径数组；失败项为 ``None``，不会丢弃同批成功项。
        """
        items = list(items or [])
        results = [None] * len(items)
        groups = OrderedDict()
        for index, item in enumerate(items):
            ref_text = item.get("ref_text")
            use_x_vector = bool(
                x_vector_only_mode or not str(ref_text or "").strip()
            )
            key = (str(item.get("ref_audio") or ""), str(ref_text or ""),
                   use_x_vector)
            groups.setdefault(key, []).append(index)

        for (ref_audio, ref_text, use_x_vector), indexes in groups.items():
            batch = [items[index] for index in indexes]
            try:
                prompt = self._prompt(ref_audio, ref_text or None, use_x_vector)
                longest = max(len(str(item.get("text") or "")) for item in batch)
                tokens = int(max_new_tokens or tts_token_cap(longest))
                wavs, sample_rate = self._model.generate_voice_clone(
                    text=[str(item.get("text") or "") for item in batch],
                    language=language or "Chinese", voice_clone_prompt=prompt,
                    non_streaming_mode=bool(non_streaming_mode),
                    do_sample=bool(do_sample), max_new_tokens=tokens,
                )
                if len(wavs) != len(batch):
                    raise RuntimeError(
                        "批量 TTS 返回数量不符：%d/%d" % (len(wavs), len(batch))
                    )
                for item, waveform in zip(batch, wavs):
                    self._soundfile.write(
                        str(item["output_path"]), waveform, sample_rate
                    )
                for index, item in zip(indexes, batch):
                    results[index] = str(item["output_path"])
            except TTSCancelled:
                raise
            except Exception:
                _empty_cuda_cache()
                for index, item in zip(indexes, batch):
                    try:
                        results[index] = self.synthesize(
                            item.get("text", ""), item.get("ref_audio", ""),
                            item["output_path"], ref_text=item.get("ref_text"),
                            language=language,
                            x_vector_only_mode=x_vector_only_mode,
                            non_streaming_mode=non_streaming_mode,
                            do_sample=do_sample,
                            max_new_tokens=max_new_tokens,
                        )
                    except TTSCancelled:
                        raise
                    except Exception:
                        results[index] = None
        return results


class CommandTTSProvider:
    name = "command"

    def __init__(self, command=None, timeout=None):
        self.command = command or os.environ.get(
            "STALKER_VOICE_TTS_COMMAND", ""
        ).strip()
        if not self.command:
            raise TTSNotConfigured("未配置 STALKER_VOICE_TTS_COMMAND")
        self.argv_template = shlex.split(self.command, posix=True)
        self.timeout = float(
            timeout or os.environ.get("STALKER_VOICE_TTS_TIMEOUT", "600")
        )

    def synthesize(self, text, ref_audio, output_path, ref_text=None,
                   language="Chinese", x_vector_only_mode=False):
        values = {
            "text": str(text), "ref_audio": str(ref_audio),
            "ref_text": str(ref_text or ""),
            "language": str(language or "Chinese"), "output": str(output_path),
        }
        argv = []
        for part in self.argv_template:
            for key, value in values.items():
                part = part.replace("{%s}" % key, value)
            argv.append(part)
        proc = subprocess.run(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", timeout=self.timeout,
            shell=False, check=False,
        )
        if proc.returncode:
            raise RuntimeError("TTS 命令退出码 %d：%s" % (
                proc.returncode, proc.stderr.strip()[-300:]
            ))
        if not Path(output_path).is_file() or Path(output_path).stat().st_size == 0:
            raise RuntimeError("TTS 命令未生成有效输出文件")
        return str(output_path)


def build_provider():
    kind = os.environ.get("STALKER_VOICE_TTS_PROVIDER", "qwen3_tts").strip().lower()
    if kind == "qwen3_tts":
        return QwenTTSProvider()
    if kind == "command":
        return CommandTTSProvider()
    raise TTSNotConfigured("未知 STALKER_VOICE_TTS_PROVIDER：%s" % kind)


def inspect_tts_output(path, silence_dbfs=DEFAULT_SILENCE_DBFS):
    """检测空文件、零时长、解码失败与近静音，返回可 JSON 化指标。"""
    path = Path(path)
    result = {
        "status": "failed", "reason": "", "duration": None,
        "rms_dbfs": None, "peak_dbfs": None,
    }
    if not path.is_file():
        result["reason"] = "missing_output"
        return result
    if path.stat().st_size == 0:
        result["reason"] = "empty_output"
        return result

    try:
        if path.suffix.lower() == ".wav":
            with wave.open(str(path), "rb") as handle:
                channels = handle.getnchannels()
                width = handle.getsampwidth()
                rate = handle.getframerate()
                frames = handle.getnframes()
                if channels <= 0 or width <= 0 or rate <= 0:
                    raise wave.Error("invalid WAV parameters")
                result["duration"] = frames / rate
                peak = 0
                energy = 0.0
                count = 0
                while True:
                    chunk = handle.readframes(65536)
                    if not chunk:
                        break
                    peak = max(peak, audioop.max(chunk, width))
                    energy += audioop.rms(chunk, width) ** 2 * len(chunk)
                    count += len(chunk)
                if count:
                    rms = math.sqrt(energy / count)
                    full_scale = float(1 << (8 * width - 1))
                    result["rms_dbfs"] = (
                        20.0 * math.log10(rms / full_scale) if rms else None
                    )
                    result["peak_dbfs"] = (
                        20.0 * math.log10(peak / full_scale) if peak else None
                    )
        else:
            import soundfile
            import numpy as np
            samples, rate = soundfile.read(str(path), dtype="float32")
            if samples.size == 0 or rate <= 0:
                raise ValueError("empty audio")
            frames = int(samples.shape[0]) if samples.ndim else int(samples.size)
            result["duration"] = float(frames / rate)
            peak = float(np.max(np.abs(samples)))
            rms = float(np.sqrt(np.mean(np.square(samples))))
            result["rms_dbfs"] = (
                20.0 * math.log10(rms) if rms else None
            )
            result["peak_dbfs"] = (
                20.0 * math.log10(peak) if peak else None
            )
    except Exception as exc:
        result["reason"] = "decode_failed"
        result["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        return result

    if result["duration"] is None or result["duration"] <= 0:
        result["reason"] = "zero_duration"
    elif result["rms_dbfs"] is None or result["rms_dbfs"] <= silence_dbfs:
        result["reason"] = "near_silence"
    else:
        result["status"] = "ok"
    return result


def _write_index(path, rows):
    """原子写 _index.csv（0.3.7：强杀/中断不留下半截或只剩表头的文件）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".zhv_index_", suffix=".tmp",
                                     dir=str(path.parent))
    os.close(fd)
    try:
        with open(temporary, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["wav", "sound", "char", "line"])
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def _batch_item(task, reference):
    return {
        "sid": task["sid"], "text": task["text"],
        "ref_audio": str(reference),
        "output_path": str(task["output"]),
        "ref_text": task["entry"].get("source_text")
        or task["entry"].get("ref_text"),
    }


def _invoke_batch(provider, items, *, language, x_vector_only_mode, cancel=None):
    batch_method = getattr(provider, "synthesize_batch", None)
    if callable(batch_method):
        return batch_method(
            items, language=language,
            x_vector_only_mode=x_vector_only_mode,
        )
    for item in items:
        if cancel is not None and cancel.is_set():
            raise TTSCancelled()
        try:
            provider.synthesize(
                item["text"], item["ref_audio"], item["output_path"],
                ref_text=item.get("ref_text"), language=language,
                x_vector_only_mode=x_vector_only_mode,
            )
        except TTSCancelled:
            raise
        except Exception as exc:
            item["_synthesis_error"] = "%s: %s" % (
                type(exc).__name__, str(exc)[:300]
            )
            _remove_output(item["output_path"])
    return [item["output_path"] for item in items]


def _is_oom(exc: BaseException) -> bool:
    text = "%s %s" % (type(exc).__name__, exc)
    return "out of memory" in text.lower() or "OOM" in type(exc).__name__


def _release_vram():
    """尽力释放 CUDA 缓存；无 torch/无 CUDA 时静默跳过。"""
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _synthesize_one(provider, item, *, language, x_vector_only_mode):
    """单条合成，带 OOM 降级重试：显存溢出时清缓存重试一次，
    仍失败则抛出（由批次失败隔离接住，不阻断整体任务）。"""
    try:
        provider.synthesize(
            item["text"], item["ref_audio"], item["output_path"],
            ref_text=item.get("ref_text"), language=language,
            x_vector_only_mode=x_vector_only_mode,
        )
    except Exception as exc:
        if not _is_oom(exc):
            raise
        _release_vram()
        try:
            provider.synthesize(
                item["text"], item["ref_audio"], item["output_path"],
                ref_text=item.get("ref_text"), language=language,
                x_vector_only_mode=x_vector_only_mode,
            )
        except Exception:
            raise RuntimeError(
                "OOM 降级重试仍失败（sid=%s）：%s"
                % (item.get("sid") or item.get("output_path"), exc)) from exc


def _remove_output(path):
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass


def synthesize_manifest(manifest_file, wav_dir, refs_dir, provider, *,
                        language="Chinese", x_vector_only_mode=False,
                        auto_reference=False, audio_root=None, role_map=None,
                        batch_size=DEFAULT_BATCH_SIZE,
                        quality_retries=DEFAULT_QUALITY_RETRIES,
                        silence_dbfs=DEFAULT_SILENCE_DBFS,
                        cancel=None, progress=None):
    """合成台词 manifest，并保持旧四位置参数调用兼容。

    新增能力：
    - ``auto_reference``/``audio_root``：角色文件优先，否则评分选择原音；
    - 角色+清洗后文本去重，重复台词共享 WAV 但保留全部索引行；
    - provider 的 ``synthesize_batch`` 接口与动态批次；
    - 近静音、零时长和解码失败自动重合成，并写质量报告。
    """
    manifest_file = Path(manifest_file).expanduser().resolve()
    wav_dir = Path(wav_dir).expanduser().resolve()
    refs_dir = Path(refs_dir).expanduser().resolve() if refs_dir else None
    if not manifest_file.is_file():
        raise ValueError("台词 manifest 不存在：%s" % manifest_file)
    wav_dir.mkdir(parents=True, exist_ok=True)
    source = load_dialogue_manifest(manifest_file)
    if source.get("_format") != "zh-voice-dialogue/1":
        raise ValueError("输入不是台词 manifest")
    audio_root = Path(audio_root).expanduser().resolve() if audio_root else (
        Path(source["audio_root"]).expanduser().resolve()
        if source.get("audio_root") else None
    )
    quality_retries = max(0, int(quality_retries))
    batch_size = max(1, int(batch_size))
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    tts_manifest_path = wav_dir / "tts_manifest.json"
    references_file = wav_dir / "tts_references.json"
    quality_report_file = wav_dir / "tts_quality_report.json"

    if tts_manifest_path.is_file():
        tts_manifest = load_tts_manifest(tts_manifest_path)
    else:
        tts_manifest = {
            "_format": TTS_MANIFEST_FORMAT,
            "provider": getattr(provider, "name", type(provider).__name__),
            "created": now, "updated": now, "entries": [],
        }
    by_sid = {str(entry["sid"]): entry for entry in tts_manifest["entries"]}
    candidates = [
        entry for entry in source.get("entries", [])
        if entry.get("status") == "transcribed" and entry.get("text")
    ]
    tasks = OrderedDict()
    candidate_lines = {}
    for line_number, entry in enumerate(candidates, 2):
        role = infer_role(entry, role_map=role_map)
        text = clean_tts_text(entry["text"])
        candidate_lines[str(entry.get("sid") or "")] = line_number
        key = (role, text)
        if key not in tasks:
            sid = str(entry.get("sid") or "")
            tasks[key] = {
                "sid": sid, "role": role, "text": text, "entry": entry,
                "content_sids": [], "output": wav_dir / (sid + ".wav"),
            }
        tasks[key]["content_sids"].append(str(entry.get("sid") or ""))

    references = {}
    reference_metadata = {}
    if auto_reference:
        references, reference_metadata = select_reference_audio(
            candidates, refs_dir=refs_dir, audio_root=audio_root,
            references_file=references_file, role_map=role_map,
        )

    for task in tasks.values():
        sid = task["sid"]
        record = by_sid.get(sid)
        if record is None:
            record = {
                "sid": sid, "sound": task["entry"].get("audio", ""),
                "character": task["role"], "status": "pending",
                "wav": task["output"].name, "error": "", "text_sha1": "",
                "ref_sha1": "", "updated": now,
            }
            by_sid[sid] = record
            tts_manifest["entries"].append(record)
        wav_name = str(record.get("wav") or task["output"].name)
        if not _safe_relative(wav_name) or Path(wav_name).name != wav_name:
            wav_name = task["output"].name
            record["wav"] = wav_name
        task["output"] = wav_dir / wav_name
        task["record"] = record
        record.update(
            sound=task["entry"].get("audio", ""), character=task["role"],
            content_sids=task["content_sids"],
            duplicate_count=max(0, len(task["content_sids"]) - 1),
        )

    quality_entries = {}
    validated_outputs = set()
    resumed = 0
    cancelled = False
    pending_by_role = OrderedDict()
    for task in tasks.values():
        if cancel is not None and cancel.is_set():
            cancelled = True
            break
        record = task["record"]
        text_hash = _sha1_text(task["text"])
        reference = _resolve_reference(
            task["entry"], refs_dir, role=task["role"], audio_root=audio_root,
            references=references,
        )
        quality = {
            "sid": task["sid"], "role": task["role"],
            "content_sids": task["content_sids"], "status": "pending",
            "attempts": 0, "retries": 0, "issues": [],
            "wav": task["output"].name,
        }
        quality_entries[task["sid"]] = quality
        if reference is None:
            error = "reference audio not found"
            record.update(status="failed", error=error, text_sha1=text_hash,
                          ref_sha1="", updated=now)
            quality.update(status="failed", error=error)
            continue
        task["reference"] = reference
        ref_hash = _sha1_file(reference)
        task["text_hash"] = text_hash
        task["ref_hash"] = ref_hash
        if (record.get("status") == "generated" and task["output"].is_file()
                and record.get("text_sha1") == text_hash
                and record.get("ref_sha1") == ref_hash):
            inspection = inspect_tts_output(task["output"], silence_dbfs)
            if inspection["status"] == "ok":
                resumed += 1
                validated_outputs.add(task["sid"])
                quality.update(status="generated", quality=inspection)
                continue
            quality["issues"].append({
                "attempt": 0, "reason": inspection["reason"],
                "duration": inspection.get("duration"),
                "rms_dbfs": inspection.get("rms_dbfs"),
            })
        record.update(status="pending", error="", text_sha1=text_hash,
                      ref_sha1=ref_hash, updated=now)
        pending_by_role.setdefault(task["role"], []).append(task)

    def update_progress():
        nonlocal cancelled
        if progress is not None:
            done = sum(len(task["content_sids"]) for task in list(tasks.values())
                       if task["sid"] in quality_entries
                       and quality_entries[task["sid"]]["status"]
                       in {"generated", "failed"})
            try:
                progress(min(done, len(candidates)), len(candidates),
                         task["record"]["sound"])
            except Exception:
                if cancel is None or not cancel.is_set():
                    raise
                cancelled = True

    def run_quality_attempt(task, item):
        if cancel is not None and cancel.is_set():
            raise TTSCancelled()
        quality = quality_entries[task["sid"]]
        quality["attempts"] += 1
        quality["retries"] += 1
        _remove_output(task["output"])
        _synthesize_one(provider, item, language=language,
                        x_vector_only_mode=x_vector_only_mode)

    for role_items in pending_by_role.values():
        for batch in plan_tts_batches(role_items, max_batch=batch_size):
            if cancel is not None and cancel.is_set():
                cancelled = True
                break
            items = [_batch_item(task, task["reference"]) for task in batch]
            for item in items:
                _remove_output(item["output_path"])
            try:
                try:
                    _invoke_batch(
                        provider, items, language=language,
                        x_vector_only_mode=x_vector_only_mode, cancel=cancel,
                    )
                except TTSCancelled:
                    raise
                except Exception:
                    if callable(getattr(provider, "synthesize_batch", None)):
                        for task, item in zip(batch, items):
                            try:
                                _synthesize_one(
                                    provider, item, language=language,
                                    x_vector_only_mode=x_vector_only_mode,
                                )
                            except TTSCancelled:
                                raise
                            except Exception as exc:
                                item["_synthesis_error"] = "%s: %s" % (
                                    type(exc).__name__, str(exc)[:300]
                                )
                                _remove_output(task["output"])
            except TTSCancelled:
                for task in batch:
                    record = task["record"]
                    quality = quality_entries[task["sid"]]
                    inspection = inspect_tts_output(task["output"], silence_dbfs)
                    if inspection["status"] == "ok":
                        validated_outputs.add(task["sid"])
                        record.update(
                            status="generated", error="",
                            text_sha1=task["text_hash"],
                            ref_sha1=task["ref_hash"], updated=now,
                        )
                        quality.update(status="generated", attempts=1,
                                       quality=inspection, error="")
                    else:
                        record.update(
                            status="pending", error="",
                            text_sha1=task["text_hash"],
                            ref_sha1=task["ref_hash"], updated=now,
                        )
                        quality["status"] = "pending"
                        _remove_output(task["output"])
                cancelled = True
                break
            for task, item in zip(batch, items):
                record = task["record"]
                quality = quality_entries[task["sid"]]
                last_error = ""
                if item.get("_synthesis_error"):
                    last_error = item["_synthesis_error"]
                    record.update(
                        status="failed", error=last_error,
                        text_sha1=task["text_hash"],
                        ref_sha1=task["ref_hash"], updated=now,
                    )
                    quality.update(
                        status="failed", attempts=1, error=last_error,
                        issues=[{"attempt": 1, "reason": "synthesis_failed",
                                 "error": last_error}],
                    )
                    _remove_output(task["output"])
                    update_progress()
                    continue
                for attempt in range(1, quality_retries + 2):
                    if attempt > 1:
                        try:
                            run_quality_attempt(task, item)
                        except TTSCancelled:
                            record.update(
                                status="pending", error="",
                                text_sha1=task["text_hash"],
                                ref_sha1=task["ref_hash"], updated=now,
                            )
                            quality["status"] = "pending"
                            cancelled = True
                            break
                        except Exception as exc:
                            last_error = "%s: %s" % (
                                type(exc).__name__, str(exc)[:300]
                            )
                            quality["issues"].append({
                                "attempt": attempt, "reason": "synthesis_failed",
                                "error": last_error,
                            })
                            continue
                    quality["attempts"] = quality.get("attempts", 0) + (
                        1 if attempt == 1 else 0
                    )
                    inspection = inspect_tts_output(task["output"], silence_dbfs)
                    if inspection["status"] == "ok":
                        validated_outputs.add(task["sid"])
                        record.update(
                            status="generated", error="",
                            text_sha1=task["text_hash"],
                            ref_sha1=task["ref_hash"], updated=now,
                        )
                        quality.update(status="generated", quality=inspection,
                                       error="")
                        break
                    quality["issues"].append({
                        "attempt": attempt, "reason": inspection["reason"],
                        "duration": inspection.get("duration"),
                        "rms_dbfs": inspection.get("rms_dbfs"),
                    })
                    last_error = inspection["reason"]
                else:
                    record.update(
                        status="failed", error=last_error or "TTS quality failed",
                        text_sha1=task["text_hash"],
                        ref_sha1=task["ref_hash"], updated=now,
                    )
                    quality.update(status="failed", error=last_error)
                    _remove_output(task["output"])
                update_progress()
                if cancelled:
                    break
            if cancelled:
                break
        if cancelled:
            break

    rows = []
    for task in tasks.values():
        record = task["record"]
        if record.get("status") != "generated":
            continue
        if task["sid"] not in validated_outputs:
            inspection = inspect_tts_output(task["output"], silence_dbfs)
            if inspection["status"] != "ok":
                reason = inspection["reason"]
                record.update(status="failed", error=reason, updated=now)
                quality = quality_entries.setdefault(task["sid"], {
                    "sid": task["sid"], "role": task["role"],
                    "content_sids": task["content_sids"], "status": "failed",
                    "attempts": 0, "retries": 0,
                    "issues": [{"attempt": 0, "reason": reason}],
                    "wav": task["output"].name, "error": reason,
                })
                quality.update(status="failed", error=reason)
                _remove_output(task["output"])
                continue
            validated_outputs.add(task["sid"])
            quality_entries.setdefault(task["sid"], {
                "sid": task["sid"], "role": task["role"],
                "content_sids": task["content_sids"], "status": "generated",
                "attempts": 0, "retries": 0, "issues": [],
                "wav": task["output"].name, "quality": inspection,
            })
        for content_sid in task["content_sids"]:
            entry = task["entry"]
            rows.append({
                "wav": task["output"].name,
                "sound": entry.get("audio", ""),
                "char": task["role"],
                "line": candidate_lines.get(content_sid, 2),
            })
            if len(task["content_sids"]) > 1:
                # 每行必须映射回自己的原音，而不是代表条目的原音。
                original = next(
                    (item for item in candidates
                     if str(item.get("sid") or "") == content_sid), None
                )
                if original is not None:
                    rows[-1]["sound"] = original.get("audio", "")

    tts_manifest["entries"].sort(key=lambda entry: str(entry["sid"]))
    tts_manifest["updated"] = now
    tts_manifest["provider"] = getattr(provider, "name", type(provider).__name__)
    tts_manifest["generated"] = sum(
        entry["status"] == "generated" for entry in tts_manifest["entries"]
    )
    tts_manifest["failed"] = sum(
        entry["status"] == "failed" for entry in tts_manifest["entries"]
    )
    tts_manifest["resumed"] = resumed
    tts_manifest["cancelled"] = cancelled
    tts_manifest["deduplicated"] = len(candidates) - len(tasks)
    _atomic_json(tts_manifest_path, tts_manifest)
    _write_index(wav_dir / "_index.csv", rows)

    for task in tasks.values():
        if task["sid"] not in quality_entries:
            quality_entries[task["sid"]] = {
                "sid": task["sid"], "role": task["role"],
                "content_sids": task["content_sids"], "status": "pending",
                "attempts": 0, "retries": 0, "issues": [],
                "wav": task["output"].name,
            }
    current_quality = [quality_entries[task["sid"]] for task in tasks.values()]
    generated = sum(item["status"] == "generated" for item in current_quality)
    failed = sum(item["status"] == "failed" for item in current_quality)
    report = {
        "_format": TTS_QUALITY_FORMAT, "updated": now,
        "total": len(candidates), "groups": len(tasks),
        "deduplicated": len(candidates) - len(tasks),
        "generated": generated, "failed": failed, "resumed": resumed,
        "cancelled": cancelled, "index_rows": len(rows),
        "quality_retries": quality_retries,
        "silence_dbfs": silence_dbfs,
        "retried": sum(item["retries"] > 0 for item in current_quality),
        "references": reference_metadata,
        "entries": current_quality,
    }
    _atomic_json(quality_report_file, report)
    return {
        "wav_dir": str(wav_dir), "index_file": str(wav_dir / "_index.csv"),
        "manifest_file": str(tts_manifest_path),
        "quality_report_file": str(quality_report_file),
        "references_file": str(references_file) if auto_reference else None,
        "total": len(candidates), "groups": len(tasks),
        "deduplicated": len(candidates) - len(tasks),
        "generated": generated, "failed": failed, "resumed": resumed,
        "cancelled": cancelled,
    }
