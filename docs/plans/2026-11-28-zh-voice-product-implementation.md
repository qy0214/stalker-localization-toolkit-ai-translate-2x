# STALKER 汉语语音产品落地方案（2026-11-28）

## 1. 目标与边界

本方案把现有 `zh_voice` 从“六页手工向导”升级为面向所有 X-Ray / IX-Ray 潜行者游戏及 MOD 的汉语语音产品。

产品必须同时满足：

- 两个交付形态：在线插件、独立离线分享包。
- 同一核心、同一项目格式、同一流程、同一质量报告。
- 面向任意 MOD，不绑定 NS7。
- 默认分页引导，不强制完全一键；每一步满足门禁后才能进入下一步。
- 自动探测硬件、网络、磁盘和依赖，但允许用户覆盖自动选择。
- 复用主汉化插件当前版本的翻译模型与运行时能力，不另造第二套翻译器。
- 翻译模型量化档位、ASR 模型、下载源、本地模型均由用户选择。
- 任意阶段可暂停、取消、修复、断点续跑。
- 源游戏只读，输出先暂存、验收后原子切换。

非目标：

- 不承诺一个二进制包支持所有操作系统和所有 GPU。
- 不把“设备存在”当作“推理可用”。
- 不自行量化或修改上游模型权重。
- 不静默丢弃失败条目。
- 不修改游戏源文件。

## 2. 当前基线

现有代码已经具备：

- 在线插件入口：`plugins/zh_voice/plugin.py`。
- 独立 Web UI：`core/stalker_voice_core/webui.py`。
- worker 心跳、取消和基础任务：`core/stalker_voice_core/worker.py`。
- 游戏体检、语音枚举、DB/SquashFS 解包：`detect.py`、`audio.py`、`extract.py`。
- ASR manifest：`text.py`、`asr.py`。
- Qwen3-TTS 合成：`tts.py`。
- OGG 组包：`pack.py`。
- 多源依赖与模型下载：`setup.py`、`sources.py`。
- 在线包和离线包构建：`tools/build_voice_plugin.py`、`tools/build_voice_offline.py`。
- 主汉化插件当前版本的翻译模型目录、硬件预算、动态并发和质量闸门：`core/stalker_translate_core/`、`plugins/ai_translate/plugin.py`。

当前主要缺口：

- 没有统一项目和持久化阶段状态。
- 没有正式翻译阶段。
- 扫描只认 OGG，资源包和 MOD 覆盖规则不完整。
- TTS 仍以逐条、手工参考音为主。
- 组包只支持 OGG，没有最终全量验收和 ZIP/SHA-256。
- 在线包与离线包尚未组件化。
- NS7 临时脚本中的关键能力尚未产品化。

## 3. 双产品架构

### 3.1 共享核心

两个产品共享以下模块：

- `stalker_voice_core.project`：项目与条目状态。
- `stalker_voice_core.pipeline`：阶段状态机、恢复、重试。
- `stalker_voice_core.discovery`：游戏/MOD/资源发现。
- `stalker_voice_core.extract`：资源适配器。
- `stalker_voice_core.translate`：翻译编排。
- `stalker_voice_core.tts`：角色与合成编排。
- `stalker_voice_core.quality`：文本、音频、组包质量门。
- `stalker_voice_core.pack`：MOD/ZIP 交付。
- `stalker_voice_core.diagnostics`：错误码、日志、诊断包。
- `stalker_translate_core.runtime`：从主汉化插件抽取的 llama-server 运行层。

### 3.2 在线插件

定位：轻量、可更新、按需下载。

必须包含：

- 插件 UI。
- 语音核心和翻译核心。
- 下载器与源管理。
- 环境探针。
- 错误码与诊断包。

不内置：

- Python runtime。
- CUDA/Vulkan 运行库。
- ASR/TTS/GGUF 模型。
- ffmpeg/xrkit/JSGME。

如果用户已安装兼容的主汉化插件翻译运行库，在线插件优先复用；否则下载语音产品自己的轻量运行库。

### 3.3 独立离线分享包

定位：无平台用户、离线环境、即拷即用。

推荐拆分为：

- `offline-base`：Python、核心、CPU 后端、ffmpeg、xrkit、基础模型。
- `offline-cuda12`：CUDA 12.4 加速组件。
- `offline-cuda13`：新驱动/CUDA 13 加速组件。
- `offline-vulkan`：AMD/Intel 加速组件。
- `offline-full`：以上组件合并包。

启动器根据真实探测选择可用后端。若加速组件缺失但有 CPU 后端，自动降级并提示耗时；若核心组件缺失，明确阻断。

### 3.4 版本与发布

- 共享核心版本独立记录。
- 在线插件与离线包使用同一产品版本。
- 发布列车同时产出：
  - `zh_voice_plugin_<version>.zip`
  - `zh_voice_offline_base_<version>.zip`
  - 可选加速包
  - `zh_voice_offline_full_<version>.zip`
  - 总清单与 SHA-256。
- 两个产物必须通过同一组 E2E 测试。

## 4. 支持矩阵

第一版正式支持：

- Windows 10/11 x64。
- CPU。
- NVIDIA CUDA 12.4。
- NVIDIA CUDA 13.4（驱动/计算能力满足时）。
- AMD/Intel Vulkan。
- 4/6/8GB 及以上显存。
- 8GB 及以上内存。
- 路径含中文、空格、非系统盘。
- 无管理员权限。
- 离线、在线、代理、自定义下载源。

不满足硬件条件时，产品必须：

1. 显示真实探测结果。
2. 给出可选降级方案。
3. 让用户确认后继续。
4. 不伪造“支持”或“已完成”。

## 5. 分页流程与门禁

默认流程为十页。提供“满足门禁后自动进入下一页”开关，但用户始终可以返回修改。

| 页面 | 用户必须选择 | 系统自动完成 | 门禁 |
|---|---|---|---|
| 1 项目与游戏 | 游戏 exe、游戏根目录、MOD 目录或压缩包 | 游戏识别、MOD 识别、项目命名 | 有效项目且存在语音资源 |
| 2 硬件与网络 | 自动/手动后端；在线/离线；源策略 | CPU/GPU/RAM/VRAM/磁盘/网络探测 | 后端通过真实小样推理；磁盘预算足够 |
| 3 依赖 | 官方源、镜像、自定义源、本地组件 | 下载、安装、版本校验、加载测试 | 必需依赖全部可用 |
| 4 模型 | 翻译/ASR/TTS 模型、量化档、下载源、本地文件 | 测速、下载、SHA-256、加载测试 | 所选模型完整且可加载 |
| 5 资源扫描 | 扫描整个游戏或指定 MOD；是否合并多个 MOD | 有效文件系统、补丁优先级、去重、语音分类 | 无关键路径/格式冲突 |
| 6 解包与索引 | 是否跳过已有散文件 | 解包、合并、音频清单、内容哈希 | 必需资源 100% 或明确跳过 |
| 7 文本与翻译 | 审核力度、是否允许保留原声 | 中文 XML/TM 复用、ASR、Hy-MT 翻译、质量闸门 | BLOCK=0 或用户明确接受保留 |
| 8 语音合成 | 音色策略、批量策略、失败处理 | 角色聚类、参考音、TTS、静音/时长检查 | 失败=0、近静音=0、零时长=0 |
| 9 组包与验收 | 输出 MOD 名、是否压缩 | OGG/WAV 组包、全量解码、覆盖率检查 | 缺包=0、不可解码=0、多余输出=0 |
| 10 交付 | 打开目录、复制哈希、查看启用说明 | ZIP、SHA-256、报告、诊断包 | 哈希与清单一致 |

### 5.1 页面状态

每页只有以下状态：

- `blocked`：前置条件不满足。
- `ready`：可执行。
- `running`：执行中。
- `done`：通过。
- `warning`：可继续但需用户确认。
- `failed`：必须修复或明确跳过。

### 5.2 错误卡

每个错误必须包含：

- 错误码。
- 发生阶段。
- 用户可理解的原因。
- 影响条目数。
- 是否影响最终交付。
- 一键重试。
- 一键修复。
- 跳过并保留原声。
- 导出脱敏诊断包。

## 6. 面向所有 MOD 的资源模型

### 6.1 输入类型

- 原版游戏根目录。
- 任意 MOD 根目录。
- MOD 的 `gamedata`。
- 已解压目录。
- ZIP。
- 7z（可选依赖）。
- 多个 MOD 组合。

### 6.2 有效文件系统

按游戏加载顺序建立虚拟视图：

`基础游戏 < 游戏补丁 < MOD A < MOD B < 散装覆盖`

每个 `Asset` 记录：

- `logical_path`。
- `source_path`。
- `source_kind`。
- `source_priority`。
- `content_sha1`。
- `container` / `loose`。
- `extension`。
- `duration`。
- `sample_rate`。
- `channels`。
- `role`。
- `language`。
- `classification`：speech / non_speech / uncertain。
- `selected_source`。

#### 分层覆盖硬规则

- 存档必须按真实加载层顺序解包，不能按文件名排序代替层序。
- 所有存档层解包到同一 `effective` 树；后层同 logical path 覆盖前层。
- 索引只物化最终胜出文件，`overridden` 仅记录来源链，不进入音频树。
- `_index.csv` 与最终 manifest 禁止大小写不敏感的重复输出路径。
- 每层输出 `discovery_layers.json` 与 `effective_audio_manifest.json`，可追溯覆盖关系。
- 不支持删除墓碑的引擎按“后者同路径覆盖、未提及文件保留”处理；发现删除清单时单独适配，不猜测。

### 6.3 适配器

- `LooseTreeAdapter`。
- `DbAdapter`。
- `SquashFsAdapter`。
- `ZipModAdapter`。
- `SevenZipModAdapter`。
- `ExistingVoiceAdapter`。

SquashFS 必须同时支持：

- vendor 引擎。
- 桌面 `xrkit_cli.exe`。
- 包内 `xrkit_cli.exe`。
- 明确的工具缺失错误。

### 6.4 语音分类

不能只靠扩展名和目录名：

- 路径规则初筛。
- 音频可解码性检查。
- ASR/VAD 结果复核。
- 纯音乐、笑声、呼吸、拟声、武器/环境音标记保留原声。
- `reactions/music` 等目录不直接排除。
- 不确定条目进入待确认，不静默丢弃。

### 6.5 输出

- 默认输出 `ZH_Voice_<来源名>`。
- 支持单 MOD 输出。
- 支持多 MOD 合并输出，但必须显示覆盖关系。
- 检测其他语音 MOD 冲突。
- 保留游戏可识别的逻辑路径和大小写。
- 输出先写 `.staging`，验收通过后原子切换。

## 7. 翻译与模型选择

### 7.1 复用主汉化插件运行时

语音产品应使用主汉化插件当前版本的翻译能力，包括：

- Hy-MT2 / Hy-MT3 / 7B / 自定义 GGUF。
- CUDA / Vulkan / CPU。
- 动态显存估算与并发钳制。
- 术语库、数字型号保护、占位符校验、终检。
- provenance 与 LQA。

实现方式：

1. 将 `LlamaServer`、模型目录、硬件预算、GGUF 元数据读取抽到 `stalker_translate_core.runtime`。
2. 语音核心通过 `TextProviderPort` 调用。
3. 不在语音插件中复制主汉化插件的提示词、采样和终检逻辑。
4. 在线插件和离线包使用同一 runtime 版本。

### 7.2 模型卡片

| 模型 | 量化 | 体积 | 推荐场景 |
|---|---|---:|---|
| Hy-MT2 7B | Q4_K_M | 约 4.4GB | 长任务文本、最高质量 |
| Hy-MT2 1.8B | Q8_0 | 约 1.8GB | 稳定基线 |
| Hy-MT3 1.8B | Q8_0 | 约 1.8GB | 推荐替代档 |
| Hy-MT3 1.8B | Q4_K_M | 约 1.3GB | 速度/显存优先 |
| 自定义聊天模型 | GGUF | 不定 | 高级用户 |

每张卡片显示：

- 模型用途。
- 量化档。
- 权重体积。
- 内存/显存估算。
- 可用后端。
- 推荐并发。
- 上下文。
- 下载源。
- 本地缓存。
- 加载测试结果。

### 7.3 ASR 与 TTS

- ASR 提供 `tiny/base/small/medium` 等等级，默认 `small`。
- TTS 第一版使用官方 Qwen3-TTS 0.6B Base。
- 不自行量化 TTS 权重。
- 上游发布官方量化或更小权重后，再纳入同一模型页。

### 7.4 下载源

每个模型独立选择：

- Hugging Face 官方。
- HF Mirror。
- ModelScope。
- 自定义 URL。
- 本地文件。
- 本地目录。
- 完全离线。

自动测速只排序，不删除其他来源。跨源续传必须验证资源身份，不能把不同文件的 `.part` 拼接。

## 8. 持久化项目与恢复

### 8.1 数据模型

推荐 SQLite，JSON manifest 作为导入导出格式。

- `Project`：游戏/MOD、阶段、配置快照。
- `Asset`：资源与内容哈希。
- `TextItem`：原文、译文、来源、置信度、审核状态。
- `TTSItem`：角色、参考音、文本哈希、WAV、质量指标。
- `PackItem`：输出路径、哈希、时长比、状态。
- `Event`：阶段、错误码、request_id、时间。

### 8.2 恢复规则

- 每个阶段幂等。
- 已完成条目按内容哈希跳过。
- 源文件变化时失效对应条目。
- 模型或提示词变化时记录新配置快照。
- worker 重启后从项目数据库恢复。
- 取消时保存当前条目边界。
- 崩溃后不加载半成品 MOD。

## 9. TTS 产品化

迁移 NS7 临时脚本已验证的能力：

- 角色自动识别与合并。
- 固定对话角色映射。
- `ozvuchka`、`scenario` 文件名前缀拆角色。
- 娜塔莎等特殊角色统一音色。
- 按 ASR 置信度和时长选择参考音。
- 参考音持久化。
- 按“角色＋中文台词”去重。
- 非流式批量合成。
- 短句 batch 8，长句动态降批。
- 动态 token 上限。
- 单条失败自动回退。
- 近静音、零时长、解码失败自动重合成。

质量指标：

- RMS。
- Peak。
- Clipping。
- Duration。
- 与原音时长比。
- 空输出。
- 近静音。

## 10. 组包与验收

### 10.1 音频

- OGG Vorbis，44.1kHz，单声道，q6。
- WAV PCM16，22.05kHz，单声道。
- 保留原 `.wav` 路径。
- SoundFile 优先，FFprobe 回退。
- 超长配音自动时间拉伸，仍超限则重做或阻断。

### 10.2 验收

- 全量解码。
- 非零时长。
- 非近静音。
- 期望路径全部存在。
- 无多余输出。
- 无路径冲突。
- 译文汉字/西里尔/数字型号/占位符检查。
- 覆盖率报告。
- 保留原声清单。

### 10.3 交付

- MOD 目录。
- ZIP。
- SHA-256。
- `voice_manifest.json`。
- `delivery_summary.json`。
- `failed_items.json`。
- `preserved_original.json`。
- 脱敏诊断包。

### 10.4 增量预览发布

默认启用“边合成边发布预览”：

- 每完成 100 个质量通过组发布一次，可配置 20/50/100/200/自定义。
- 最新预览写入 `MODS/ZH_Voice_<名称>_Preview`，可选保留版本快照。
- 每个预览生成 ZIP、SHA-256 和 `PREVIEW_INFO.json`，便于复制到其他电脑测试。
- 只编码新增或变化条目；失败、近静音、零时长条目不进入预览。
- 预览通过暂存校验后原子替换；最终包仍在全量验收后发布到正式 MOD 名。
- 详细设计见 [增量预览发布方案](2026-11-28-incremental-preview-packaging.md)。
- 分层覆盖与引擎结构依据见 [STALKER MOD 分层文件系统调研](../research/2026-11-28-stalker-mod-layered-filesystems.md)。

## 11. 错误码

至少定义：

- `E_GAME_NOT_FOUND`
- `E_GAME_VERSION_UNSUPPORTED`
- `E_RESOURCE_FORMAT_UNSUPPORTED`
- `E_EXTRACT_TOOL_MISSING`
- `E_DISK_SPACE_LOW`
- `E_NETWORK_SOURCE_UNAVAILABLE`
- `E_DEPENDENCY_VERSION_CONFLICT`
- `E_CUDA_INIT_FAILED`
- `E_VULKAN_INIT_FAILED`
- `E_MODEL_HASH_MISMATCH`
- `E_MODEL_LOAD_FAILED`
- `E_ASR_EMPTY`
- `E_TRANSLATION_BLOCKED`
- `E_TTS_SILENT`
- `E_PACK_CONFLICT`
- `E_VALIDATION_FAILED`
- `E_WORKER_CRASH`

每个错误绑定安全恢复动作。

## 12. 文件级实施清单

### 共享翻译核心

- 新增 `core/stalker_translate_core/runtime.py`。
- 从 `plugins/ai_translate/plugin.py` 抽取 llama-server 生命周期、硬件预算、GGUF 元数据。
- 保持主汉化插件现有行为不变。

### 语音核心

- 新增 `project.py`。
- 新增 `pipeline.py`。
- 新增 `discovery.py`。
- 新增 `translate.py`。
- 新增 `quality.py`。
- 新增 `diagnostics.py`。
- 扩展 `detect.py`、`audio.py`、`extract.py`。
- 扩展 `text.py`、`asr.py`、`tts.py`、`pack.py`。
- 扩展 `protocol.py`、`worker.py` 任务类型。

### UI

- 重写 `core/stalker_voice_core/webui.py` 为十页门禁流程。
- `plugins/zh_voice/plugin.py` 使用同一页面状态机。
- 高级参数默认折叠。
- 增加项目恢复列表。

### 构建

- 扩展 `tools/build_voice_plugin.py`。
- 重构 `tools/build_voice_offline.py` 为组件清单构建。
- 新增加速包构建入口。
- 发布清单增加双产物校验。

### 测试

- 项目状态机与恢复。
- 资源覆盖顺序。
- OGG/WAV。
- SquashFS/DB/ZIP/7z。
- 中文 XML/TM。
- 翻译质量闸门。
- TTS 静音/时长。
- 组包路径与冲突。
- 在线/离线一致。
- CPU/CUDA/Vulkan 降级。
- 断网、自定义源、自定义 GGUF。
- 崩溃注入与断点续跑。

## 13. 实施阶段

### P0：可分享闭环

1. 持久化项目与阶段状态机。
2. 全 MOD 发现、补丁优先级、OGG/WAV、内容去重。
3. 主汉化插件 runtime 抽取与翻译接入。
4. TTS 批量、角色参考音、近静音重试。
5. OGG/WAV 组包、全量验收、ZIP/SHA-256。
6. 十页门禁 UI。
7. 双产品构建与 E2E。

验收：

- 普通用户只需选择项目、后端、模型和下载源。
- 不手工安装 Python/CUDA/模型/ffmpeg/xrkit。
- NS7 全量金标通过。
- 至少另一个不同结构 MOD 通过。
- 任意阶段崩溃可恢复。
- 源文件只读。
- 最终 0 缺包、0 不可解码、0 静音、0 未解释失败。

### P1：兼容与易用

- 逐条试听、重生成、保留原声。
- MOD 冲突管理。
- 增量更新。
- 自定义源与自定义模型。
- 硬件自动调优。
- 诊断包。
- 已有汉语语音包复用。

### P2：质量与生态

- WER/CER 抽检。
- 音色相似度和响度统计。
- 社区翻译记忆。
- 多游戏模板。
- 组件差分更新。
- 可选匿名遥测，默认关闭。

## 14. 工作量与排期

| 工作包 | 预计 |
|---|---:|
| 项目状态、编排、门禁 UI | 6–8 人日 |
| 全 MOD 发现与解包 | 6–8 人日 |
| 主汉化插件 runtime 抽取与翻译接入 | 5–7 人日 |
| TTS 产品化 | 5–7 人日 |
| 组包、验收、诊断 | 5–7 人日 |
| 双产品组件化构建 | 3–5 人日 |
| E2E 与金标回归 | 5–7 人日 |

P0 合计约 35–49 人日。两名开发并行约 5–7 周，一名开发约 8–10 周。

## 15. 发布闸门

产品从 `pending` 转为 `active` 前必须满足：

- 在线插件完整 E2E 通过。
- 离线 base 完整 E2E 通过。
- 至少一种 GPU 加速包通过。
- CPU 回退通过。
- 完全断网通过。
- 自定义源通过。
- 自定义 GGUF 通过。
- NS7 全量金标通过。
- 第二个 MOD 金标通过。
- 真实单 NPC 听感验收通过。
- 双产物清单、哈希、许可文件完整。

## 16. 实施进度（2026-11-28）

- 已完成：共享翻译运行时基础契约。
  - 新增稳定 `RUNTIME_PROTOCOL_VERSION`，不绑定主插件版本。
  - 共享硬件探测、GGUF 元数据、显存/并发预算、服务器配置与命令构造。
  - 新增可注入 HTTP 的 `LlamaServerClient`。
  - 主插件保留 WinHTTP 与 kill-on-close 等宿主特定生命周期。
  - 新增 7 项运行时契约测试；现有翻译与宿主回归全部通过。
- 已完成：语音项目持久化流水线。
  - SQLite WAL 项目库、阶段租约、门禁、幂等、取消、恢复。
  - 新增 `project_create/project_scan/project_run/project_resume/project_repair`。
  - 诊断包仅包含脱敏元数据。
  - 修复新 worker 启动不得抢活跃阶段租约的问题。
  - 新增 15 项项目流水线测试；全部语音测试与 44 项宿主链路通过。
- 已完成：全 MOD 资源发现与解包基础。
  - 新增 `discovery.py` 与有效文件系统优先级。
  - 支持 OGG/WAV、内容哈希去重、通用 SquashFS/DB 后缀。
  - 新增 xrkit CLI 回退、语音清单解包与 readback。
  - 新增 16 项资源发现测试；44 项宿主链路通过。
- 已完成：翻译阶段、模型量化/下载源选择和模型页接入。
  - 共享 llama.cpp runtime、并发预算、译文硬闸门、provenance/request_id。
  - 翻译 progress sidecar 支持失败后续跑，不重复已完成去重组。
  - 7B、MT2、MT3-Q8、MT3-Q4、自定义 GGUF 与多源/本地模型。
  - 96 项语音测试通过。
- 已完成：TTS 角色参考音、批量与近静音重试。
  - 角色推断、参考音评分、角色＋文本去重、非流式 batch 8。
  - 动态降批/token cap、近静音/零时长/解码失败重试。
  - 121 项语音测试通过。
- 已完成：组包、验收与归档基础。
  - OGG/WAV 原路径、时长拟合、近静音/超限拒绝。
  - 暂存原子发布、全量解码验收、ZIP/SHA-256。
  - 8 项组包测试、16 项流水线测试、44 项宿主链路通过。
- 已完成：双产品组件化构建与无 GPU E2E。
  - 在线轻量包、offline-base/CUDA12/CUDA13/Vulkan/full。
  - 硬件感知预检、协议/哈希校验、安全 ZIP。
  - 十阶段 E2E、130 项语音回归、61 项交付门禁通过。
  - 真实硬件、断网、真机与第二 MOD 验收仍待完成，产品保持 pending。
- 已规划：增量预览发布（任务 #94–#95）。
  - 默认每 100 个质量通过组发布一次 Preview MOD/ZIP。
  - 支持 20/50/100/200/自定义间隔、版本快照和跨电脑测试。
  - 当前 NS7 运行不在中途切换，后续产品默认启用。
- 已完成：分层覆盖与存档顺序修正（任务 #96）。
  - 存档按真实层序合并到同一 effective 树，只输出最终胜出文件。
  - 支持 OGSR、Anomaly、CryRay、OLR、OP 等本机布局与扩展存档后缀。
  - 高级 fsgame/addon/本地化规则拆为任务 #97。
