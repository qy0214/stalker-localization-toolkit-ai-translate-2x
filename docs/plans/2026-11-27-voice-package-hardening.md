# 2026-11-27 语音工坊离线包与在线插件强化路线图

## 结论

当前“在线轻量插件 + Windows x64 完全离线包”双轨方向正确。未发现成熟、完全同类的 STALKER 原声→ASR→汉语→Qwen3-TTS→X-Ray/JSGME 开源全链； closest analogues 是 Skyrim 的 ImmersiveChineseVoice 和通用 Tauri/FastAPI 语音工作站 Voicebox。我们的差异化优势是真实 X-Ray 解包/组包、宿主约定适配和内置运行时的完全离线包。

下一阶段重点不是增加更多模型，而是提高可分发性、可恢复性和可验证性。

## P0：下一个离线版发布前

1. **签名信任链与许可门禁**
   - 发布 `manifest.json + manifest.sig`，客户端内置可信根公钥；镜像上的 `.sha256` 仅作便利校验。
   - 必需组件缺 SHA-256、LICENSE、NOTICE、模型卡时构建失败。
   - 建立 code/models/tokenizer/Python packages/CUDA/cuDNN/ffmpeg/xrkit/JSGME/生成音频/参考音的独立权利清单。
   - JSGME 与 X-Ray 上游许可未确认前，不把“已署名”当作再分发授权。

2. **动态磁盘预算与安全解压**
   - 删除固定 5GB 门槛，改为：压缩包 + 解压总量 + 暂存副本 + 回滚预留 + 安全余量。
   - 解压前校验单文件大小、总大小、条目数、压缩比、保留名、ADS、路径长度和 reparse point。
   - 使用全新受控暂存目录，失败不破坏旧安装。

3. **固定模型与发布快照**
   - 模型 URL 使用完整 commit，不使用 `main/master`。
   - 所有运行必需文件记录 SHA-256；一次发布只允许同一签名快照。
   - 上游下载中更新时，客户端不得混用两个 revision。

4. **断网实证**
   - 在干净 VM 或防火墙阻断环境运行：解包→ASR→TTS→OGG→组包。
   - 确认 Python、torch、CUDA/cuDNN、ffmpeg、xrkit、JSGME、Qwen、Whisper 全部来自包内相对路径。
   - 记录包哈希、硬件、Windows 版本、路径含空格/中文和离线启动结果。

## P1：2–6 周

1. **统一下载器**
   - 强 `ETag + If-Range`；精确校验 `Content-Range` 起点。
   - 有限超时、指数退避与抖动、`Retry-After`、字节上限。
   - 暂时中断保留同源 `.part`；跨源前确认表示身份相同。
   - 90% 中断恢复只补下载约 10%；ETag 变化、错误 206 起点、416、截断、同尺寸篡改全部拒绝。

2. **无本机网络偏置的测速**
   - Allowlist 与地区/代理偏好分离；默认官方源，用户可显式选镜像或自动模式。
   - 使用 8–32MB 持续样本，记录 TTFT、持续吞吐、Range 支持和失败率。
   - 不再用 76B/4KB 小样本的延迟代表 GB 模型吞吐。
   - 同一 lockfile 在官方源、国内镜像和无代理环境安装后，所有产物 SHA-256 一致。

3. **硬件矩阵与真实推理门**
   - 区分“设备存在”“CUDA/cuDNN 可加载”“实际模型推理成功”。
   - 建议顺序：CUDA 13 → CUDA 12.4 → CPU；GPU 必须确认真实 offload。
   - 覆盖 CPU-only、驱动 525–579、580+、4/6/8GB VRAM、baseline x64、Windows 10/11。
   - 离线默认提供 CPU wheel；CUDA 作为可选加速组件，避免所有用户携带不需要的运行库。

4. **错误码与诊断包**
   - 至少定义 `E_CUDNN_MISSING`、`E_MODEL_HASH_MISMATCH`、`E_NETWORK_SOURCE_UNAVAILABLE`、`E_GAME_VERSION_UNSUPPORTED`、`E_VOICE_CONSENT_MISSING`、`E_PACK_CONFLICT`、`E_WORKER_CRASH`、`E_DISK_SPACE_LOW`。
   - 每个错误包含阶段、可能原因、安全恢复动作和部分产物是否可用。
   - 诊断包只含版本、哈希、硬件/运行时探针、失败行 ID 和脱敏日志，不含密钥或原始语音。

## P2：6–12 周

1. **组件化与块级复用**
   - 轻量在线插件。
   - `runtime-win-x64-cpu.zip`。
   - 可选 `accelerator-win-x64-cu124.zip`。
   - `models/<repo>@<commit>.zip`。
   - `tools-win-x64.zip`。
   - 签名总清单与方便使用的 `offline-full-win-x64-cpu.zip`。
   - 未变模型/运行时更新传输 0 字节；差分收益低于完整包时自动关闭差分。

2. **STALKER 专项质量门**
   - 统计俄/英游戏台词的 ASR WER/CER，覆盖无线电滤波、口音、专名、重叠和静音。
   - 统计中文发音、说话人相似度、时长拟合、响度、削波和掉字。
   - 每条提供试听、重生成、保留原声和人工批准；输出覆盖率报告。

3. **可观测性**
   - 只记录默认关闭的元数据：下载成功率、恢复率、重传字节、镜像分布、硬件降级率、解压失败原因、离线启动成功率。
   - 不记录密钥、完整源文、完整译文或原始语音。

## 明确不采纳

- 不把运行时下载包装成“完全离线”。
- 不使用 PyInstaller `onefile` 封装数 GB 运行时。
- 不照搬 GPL/AGPL/无许可证项目代码。
- 不以通用 benchmark 代替 STALKER 真实音频与真机验收。
- 不默认管理员权限或关闭杀毒软件。

## 参考

- ImmersiveChineseVoice: https://github.com/bensenx/ImmersiveChineseVoice
- Voicebox: https://github.com/jamiepine/voicebox
- OpenXRay: https://github.com/OpenXRay/xray-16
- whisper.cpp: https://github.com/ggml-org/whisper.cpp
- faster-whisper: https://github.com/SYSTRAN/faster-whisper
- Qwen3-TTS: https://github.com/QwenLM/Qwen3-TTS
- Python Build Standalone: https://github.com/astral-sh/python-build-standalone
- PyInstaller operating mode: https://pyinstaller.org/en/stable/operating-mode.html
- PyTorch Get Started: https://pytorch.org/get-started/locally/
- Hugging Face Hub download guide: https://huggingface.co/docs/huggingface_hub/guides/download
- RFC 9110 Range: https://www.rfc-editor.org/rfc/rfc9110.html#name-range
- The Update Framework: https://theupdateframework.io/docs/security/
- Microsoft ZIP/TAR best practices: https://learn.microsoft.com/en-us/dotnet/standard/io/zip-tar-best-practices
