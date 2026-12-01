# -*- coding: utf-8 -*-
"""worker 侧 ASR 适配器；重依赖只在本模块延迟加载。"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
from dataclasses import dataclass


class ASRNotConfigured(RuntimeError):
    pass


class ASRCancelled(RuntimeError):
    pass


@dataclass(frozen=True)
class ASRResult:
    text: str
    language: str = ""
    confidence: float = 0.0


class FasterWhisperProvider:
    name = "faster_whisper"

    def __init__(self, model=None, compute_type=None, device=None):
        self.model = model or os.environ.get("STALKER_VOICE_ASR_MODEL", "").strip()
        if not self.model:
            raise ASRNotConfigured(
                "未配置 STALKER_VOICE_ASR_MODEL；请指向 faster-whisper 模型目录")
        self.device = device or os.environ.get("STALKER_VOICE_ASR_DEVICE", "").strip()
        self.compute_type = compute_type or os.environ.get(
            "STALKER_VOICE_ASR_COMPUTE_TYPE", "").strip()
        try:
            import ctranslate2
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise ASRNotConfigured(
                "worker 环境未安装 faster-whisper；请在语音 worker 专用环境安装") from exc
        if not self.device:
            self.device = "cuda" if ctranslate2.get_cuda_device_count() else "cpu"
        if not self.compute_type:
            self.compute_type = "float16" if self.device == "cuda" else "int8"
        self._model = WhisperModel(self.model, device=self.device,
                                   compute_type=self.compute_type)

    def transcribe(self, path, language=None, cancel=None):
        if cancel is not None and cancel.is_set():
            raise ASRCancelled("cancelled")
        beam = int(os.environ.get("STALKER_VOICE_ASR_BEAM_SIZE", "1") or 1)
        # 防幻听五件套（游戏语音实测："Marth1"/"Mark the one" 类幻听）：
        # ① 不携带前文上下文——Whisper 上下文延续是幻听循环的最大来源
        # ② 低置信度段直接丢弃（宁缺毋滥，交给失败/人工复核）
        # ③ 静音/非语音判定阈值
        # ④ 压缩比检测（同字符重复循环兜底）
        # ⑤ 热词表（游戏术语/编号，经 STALKER_VOICE_ASR_HOTWORDS 注入）
        segments, _info = self._model.transcribe(
            path, language=language, vad_filter=True, beam_size=beam,
            condition_on_previous_text=False,
            log_prob_threshold=float(
                os.environ.get("STALKER_VOICE_ASR_LOGPROB", "-0.75")),
            no_speech_threshold=float(
                os.environ.get("STALKER_VOICE_ASR_NOSPEECH", "0.6")),
            compression_ratio_threshold=float(
                os.environ.get("STALKER_VOICE_ASR_COMPRATIO", "2.4")),
            initial_prompt=os.environ.get("STALKER_VOICE_ASR_HOTWORDS", "") or None)
        texts = []
        confidence = []
        for segment in segments:
            if cancel is not None and cancel.is_set():
                raise ASRCancelled("cancelled")
            texts.append(str(segment.text).strip())
            value = getattr(segment, "avg_logprob", None)
            if isinstance(value, (int, float)):
                confidence.append(value)
        text = " ".join(part for part in texts if part).strip()
        if not text:
            raise RuntimeError("ASR 未识别到台词")
        return ASRResult(text=text, language=language or "",
                         confidence=sum(confidence) / len(confidence)
                         if confidence else 0.0)


class CommandASRProvider:
    name = "command"

    def __init__(self, command=None, timeout=None):
        self.command = command or os.environ.get("STALKER_VOICE_ASR_COMMAND", "").strip()
        if not self.command:
            raise ASRNotConfigured(
                "未配置 STALKER_VOICE_ASR_COMMAND；命令须支持 {audio} 占位符")
        self.argv_template = shlex.split(self.command, posix=True)
        self.timeout = float(timeout or os.environ.get(
            "STALKER_VOICE_ASR_TIMEOUT", "300"))

    def transcribe(self, path, language=None, cancel=None):
        if cancel is not None and cancel.is_set():
            raise ASRCancelled("cancelled")
        argv = [part.replace("{audio}", str(path)).replace(
            "{language}", str(language or "")) for part in self.argv_template]
        if not any("{audio}" in part for part in self.argv_template):
            argv.append(str(path))
        proc = subprocess.run(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", timeout=self.timeout,
            shell=False, check=False)
        if proc.returncode:
            raise RuntimeError("ASR 命令退出码 %d：%s" % (
                proc.returncode, proc.stderr.strip()[-300:]))
        raw = proc.stdout.strip()
        if not raw:
            raise RuntimeError("ASR 命令无输出")
        try:
            data = json.loads(raw)
        except ValueError:
            data = {"text": raw}
        if not isinstance(data, dict):
            data = {"text": str(data)}
        text = str(data.get("text") or "").strip()
        if not text:
            raise RuntimeError("ASR 结果缺少 text")
        value = data.get("confidence", 0.0)
        return ASRResult(
            text=text,
            language=str(data.get("language") or language or ""),
            confidence=float(value) if isinstance(value, (int, float)) else 0.0)


def auto_asr_workers(device):
    """按被识别 GPU 的可用显存自动决定 ASR 并行路数（任意硬件自适应）。

    whisper-small fp16 单实例实测约 0.7-0.9GB；按 1.1GB/路预留，
    上限 4 路（GPU 利用率饱和点，更多路只增显存不增吞吐）。
    CPU 模式 ctranslate2 自带多线程内部并行 → 1 路。
    可用 STALKER_VOICE_ASR_WORKERS 环境变量显式覆盖。
    """
    if str(device).lower() != "cuda":
        return 1
    try:
        import torch
        if not torch.cuda.is_available():
            return 1
        free, _total = torch.cuda.mem_get_info()
        free_gb = free / (1 << 30)
        return max(1, min(4, int(free_gb // 1.1)))
    except Exception:
        return 1


def build_provider():
    kind = os.environ.get("STALKER_VOICE_ASR_PROVIDER", "none").strip().lower()
    if kind == "faster_whisper":
        return FasterWhisperProvider()
    if kind == "command":
        return CommandASRProvider()
    raise ASRNotConfigured(
        "ASR 未配置；设置 STALKER_VOICE_ASR_PROVIDER=faster_whisper 或 command")
