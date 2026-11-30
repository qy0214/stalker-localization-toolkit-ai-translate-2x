# -*- coding: utf-8 -*-
"""stalker_voice_core —— 潜行者中文语音工坊共享内核（M3/TTS）。

宿主只加载薄插件壳；torch、ASR、TTS 与 ffmpeg 均在独立 worker 中运行。
已实现体检、扫描、xrkit 解包、ASR 台词 manifest、Qwen3-TTS/命令合成、
JSGME 组包，以及环境/依赖/模型的多源安装。
"""

__version__ = "0.3.0"

PROTOCOL_VERSION = 1

__all__ = ["__version__", "PROTOCOL_VERSION"]
