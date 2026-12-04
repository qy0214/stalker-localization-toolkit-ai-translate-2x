# STALKER AI Translate Suite · suite-v2026.12.03（六合一）

六个产品统一发布列车，按迭代日期递进（上一列车 `suite-v2026.11.30` 保留作历史快照）。**共享 core 1.0.4**；中文语音工坊 **0.3.10**、通用在线 MCP/CLI **0.3.4**。

## 下载

| 资产 | 说明 |
|---|---|
| `ai_translate_plugin_v2.0.32.zip` / `_install.zip` | 2.x 离线桌面插件（主汉化） |
| `ai_translate_plugin_v1.9.29.zip` | 1.9.x 兼容离线插件 |
| `stalker-translate-MCP-1.1.14.zip` | Hermes MCP（完整离线作业） |
| `stalker-translate-online-MCP-0.3.4.zip` | 通用在线 MCP / CLI |
| `stalker-translate-skill-0.3.3.zip` | 通用翻译技能 |
| `zh_voice_plugin_0.3.10.zip` | **中文语音工坊在线插件**（含 core 1.0.4） |

每个包均有同名 `.sha256` 旁车；插件/MCP/技能/语音另附 `.manifest.json` 发布清单。资产 SHA-256 与字节数逐项见仓库 `release_train.json` / `RELEASE_TRAIN.md`。

## 本轮修复

- **在线 MCP/CLI 0.3.4——短路径安全边界修复**：`output_path` 用已 `resolve()` 的输出路径与**未** `resolve()` 的输入目录比较，在 Windows 8.3 短路径（如 CI 的 `C:\Users\RUNNER~1\...`）下二者字符串不同，导致「输出目录不能等于输入目录或成为其祖先」这条防护**静默失效**。现将输入目录一并 resolve 后再比较。
- **中文语音工坊 0.3.10**——CI 门禁清零：内容指纹用途的 SHA-1 统一标注 `usedforsecurity=False`（消除 bandit B324 高危告警）；9 处测试路径断言改为 `resolve()` 归一化比较，修复 CI 短路径（`RUNNER~1`）下的误报失败。
- **中文语音工坊 0.3.9**——状态一致性两项：
  1. **配置变更触发重跑**：此前项目配置（游戏目录、MOD 来源、参考音等）变更后，已完成阶段一律复用旧产物——阶段完成时记录的 `config_hash` 从未被比对。现改为运行前比对，失配阶段及其**下游级联失效重跑**，旧产物不再冒充当前配置的结果。
  2. **组包镜像当前索引**：组包启用 staging 时复制现有 MOD 并按当前 `_index.csv` 更新，但清单中已删除的条目与对应旧音频仍会残留并被发布。现改为镜像当前索引——不在索引中的旧条目从 manifest 移除、旧音频删除并清理空目录。
- **中文语音工坊 0.3.8**——并发/统计五项：归档与预览 ZIP 固定 `<target>.part` 改唯一临时文件 + 原子替换；重编码失败只清理本次新建目标（保留上一次成功音频）；`upsert_items([])` 显式清空该阶段旧条目；选独立加速组件时无条件加入 base 根 `bin/cuda` DLL 搜索目录；翻译 `translated` 只计成功请求，质量失败单列 `quality_failed_requests`。
- **共享 core 1.0.4**：`formats.translate_file` 并发写同一目标时不再共用固定 `.part`——唯一临时文件 + `os.replace` 原子替换 + Windows 锁退避；同步 4 份 vendored core。CI #97 三类失败已修。
- 离线包内共享 core 亦为 **1.0.4**，各轮修复的 core 文件与仓库逐字节一致。

## 中文语音工坊亮点（0.3.10）

- **tkui 原生界面**：零浏览器依赖，tkinter 优先 → WebUI 降级；固定端口 51047 + 自动弹浏览器
- **ASR 防幻听五件套** + 源语言固定下拉：低置信丢弃、非语音阈值、压缩比、热词注入
- **显存自适应多路**：ASR 1.1GB/路上限 4；翻译按 90% 显存预算硬件最优（6GB 卡 7 槽）
- **质量失败不中止**：失败行标记跳过、TTS 保原声
- **断网翻译内置**：llama-server + Hy-MT3-1.8B-Q8_0 走正式 mt3_q8 档
- **TTS 可插拔**：本机 0.6B 基线可换更大权重或任意本地 TTS 引擎（如 GPT-SoVITS）
- 六页向导：环境 → 依赖 → 模型 → 解包/台词 → 合成 → 组包；增量预览与崩溃护栏
- 高级引擎规则：fsgame 完整层序 / IX-Ray addon.init 依赖排序 / MO2 层序 / `.xrignore`
- NS7 全量实证：10,170 组真实合成、21,015 条 OGG、0 失败

## 完全离线包（另有分发）

`zh_voice_offline_full_0.3.10.zip`（约 8.2GB，8,236,947,327 字节，SHA-256 `3c99b5dcfa1241ed12ca3d7fea09a416e941a4dbb1cfb82d26b1759e4c626fc8`，46867 文件）三组件 CPU/CUDA12/Vulkan，内含 Python/torch/Qwen3-TTS 0.6B/Whisper/翻译引擎与模型/ffmpeg/xrkit/JSGME/tkinter，解压双击即用、零联网。**超出 GitHub 单文件上限，通过网盘或直接拷贝分发**；启动 BAT 冒烟与离线预检均为 ready。

## 已知边界

- 语音 TTS 真机听感与第二个 MOD 全流程验收仍在进行中；Vulkan 组件硬件推理验收持续进行。
- 上一列车 `suite-v2026.11.30` 的 Release 与资产保留作历史快照，不再更新。
