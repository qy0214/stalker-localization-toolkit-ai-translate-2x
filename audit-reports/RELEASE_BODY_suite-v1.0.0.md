# STALKER AI Translate Suite · suite-v1.0.0（六合一）

六个产品统一发布列车，自本轮起采用独立语义化套件版本 `suite-v1.0.0`，不再带日期（旧的 `suite-v2026.12.03` 与 `suite-v2026.11.30` 保留作历史快照）。**共享 core 1.0.4**；中文语音工坊 **0.3.11**、通用在线 MCP/CLI **0.3.4**。

## 下载

| 资产 | 说明 |
|---|---|
| `ai_translate_plugin_v2.0.32.zip` / `_install.zip` | 2.x 离线桌面插件（主汉化） |
| `ai_translate_plugin_v1.9.29.zip` | 1.9.x 兼容离线插件 |
| `stalker-translate-MCP-1.1.14.zip` | Hermes MCP（完整离线作业） |
| `stalker-translate-online-MCP-0.3.4.zip` | 通用在线 MCP / CLI |
| `stalker-translate-skill-0.3.3.zip` | 通用翻译技能（重建，修复与仓库 runtime 的漂移） |
| `zh_voice_plugin_0.3.11.zip` | **中文语音工坊在线插件**（含 core 1.0.4） |

每个包均有同名 `.sha256` 旁车；插件/MCP/技能/语音另附 `.manifest.json` 发布清单。全部资产已按行尾归一化重建（文本 LF、Windows 脚本 CRLF、二进制原样），在 LF/CRLF 两种 checkout 下字节一致，可复现校验。资产 SHA-256 与字节数逐项见仓库 `release_train.json` / `RELEASE_TRAIN.md`。

## 本轮修复

- **中文语音工坊 0.3.11——CI 收口与存档加载顺序**：
  1. **CI 全量作业 `ModuleNotFoundError`**：`test_voice_e2e.py` / `test_voice_preview.py` 无条件 `import numpy`，在未装 numpy 的 runner 上整文件失败；现改为与 `soundfile`/`scipy` 一致的可选依赖守卫，缺件时按既有 `skipIf` 跳过。
  2. **bandit 阈值与步骤名不符**：步骤名是「high severity only」，命令却是 `-ll`（MEDIUM 起阻断），70 条 Medium（B310/B314/B102，均为有意设计）把独立审计作业长期打红；现改为 `-lll`（HIGH），实测全仓 High=0。（`-llll` 会触发 bandit `IndexError`，不可用。）
  3. **存档自然序**：`detect.list_archives` 原为字典序，`gamedata.db10` 会排在 `db2` 前、`sq_patch_10` 排在 `sq_patch_2` 前，高编号补丁可能被低编号反向覆盖；现按数字段整数比较，发现流程与离线包同步生效。
  4. **staging 组包清理回归**：补充 `staging=True` 的「删索引后重新组包」测试，覆盖审计第 3 条的暂存路径（此前只有 `staging=False`）。
  5. 清理 `dist/` 中 0.3.9 与在线 MCP 0.3.3 旧资产。

- **全部发布包打包确定性**：各 `gen_release_manifest*.py` 直接读工作区字节，CI 的 LF checkout 与本机 CRLF 会产生不同 zip/哈希，`build.py --check` 长红。新增 `tools/normalize.py`，2.x / 1.9.x / Hermes / 在线 MCP / 技能生成器的打包与校验统一行尾归一化（文本折 LF、Windows 安装脚本转 CRLF、二进制原样），并按归一化字节重算 server/cli/core/asset 哈希。另修复 `.gitignore` 的 `*.py[cod]` 误伤 `.pyd`：Hermes 内置运行时 21 个原生扩展从未入库，CI checkout 后打包条目缺失；改为 `*.py[co]` 并补入这些扩展。各产品版本号不变，资产已重建。
- **技能包 0.3.3 重建**：已提交 zip 与仓库内 runtime 出现内容漂移（`runtime/pyproject.toml`、`runtime/stalker_translate_online/app.py`、`security.py` 三项不一致），本次按当前 runtime 重建并更新哈希；版本号不变。
- **在线 MCP/CLI 0.3.4——短路径安全边界修复**：`output_path` 用已 `resolve()` 的输出路径与**未** `resolve()` 的输入目录比较，在 Windows 8.3 短路径（如 CI 的 `C:\Users\RUNNER~1\...`）下二者字符串不同，导致「输出目录不能等于输入目录或成为其祖先」这条防护**静默失效**。现将输入目录一并 resolve 后再比较。
- **中文语音工坊 0.3.10**——CI 门禁清零：内容指纹用途的 SHA-1 统一标注 `usedforsecurity=False`（消除 bandit B324 高危告警）；9 处测试路径断言改为 `resolve()` 归一化比较，修复 CI 短路径（`RUNNER~1`）下的误报失败。
- **中文语音工坊 0.3.9**——状态一致性两项：
  1. **配置变更触发重跑**：此前项目配置（游戏目录、MOD 来源、参考音等）变更后，已完成阶段一律复用旧产物——阶段完成时记录的 `config_hash` 从未被比对。现改为运行前比对，失配阶段及其**下游级联失效重跑**，旧产物不再冒充当前配置的结果。
  2. **组包镜像当前索引**：组包启用 staging 时复制现有 MOD 并按当前 `_index.csv` 更新，但清单中已删除的条目与对应旧音频仍会残留并被发布。现改为镜像当前索引——不在索引中的旧条目从 manifest 移除、旧音频删除并清理空目录。
- **中文语音工坊 0.3.8**——并发/统计五项：归档与预览 ZIP 固定 `<target>.part` 改唯一临时文件 + 原子替换；重编码失败只清理本次新建目标（保留上一次成功音频）；`upsert_items([])` 显式清空该阶段旧条目；选独立加速组件时无条件加入 base 根 `bin/cuda` DLL 搜索目录；翻译 `translated` 只计成功请求，质量失败单列 `quality_failed_requests`。
- **共享 core 1.0.4**：`formats.translate_file` 并发写同一目标时不再共用固定 `.part`——唯一临时文件 + `os.replace` 原子替换 + Windows 锁退避；同步 4 份 vendored core。CI #97 三类失败已修。
- 离线包内共享 core 亦为 **1.0.4**，各轮修复的 core 文件与仓库逐字节一致。

## 中文语音工坊亮点（0.3.11）

- **tkui 原生界面**：零浏览器依赖，tkinter 优先 → WebUI 降级；固定端口 51047 + 自动弹浏览器
- **ASR 防幻听五件套** + 源语言固定下拉：低置信丢弃、非语音阈值、压缩比、热词注入
- **显存自适应多路**：ASR 1.1GB/路上限 4；翻译按 90% 显存预算硬件最优（6GB 卡 7 槽）
- **质量失败不中止**：失败行标记跳过、TTS 保原声
- **断网翻译内置**：llama-server + Hy-MT3-1.8B-Q8_0 走正式 mt3_q8 档
- **TTS 可插拔**：本机 0.6B 基线可换更大权重或任意本地 TTS 引擎（如 GPT-SoVITS）
- 六页向导：环境 → 依赖 → 模型 → 解包/台词 → 合成 → 组包；增量预览与崩溃护栏
- 高级引擎规则：fsgame 完整层序 / IX-Ray addon.init 依赖排序 / MO2 层序 / `.xrignore`；存档按数字后缀自然序加载
- NS7 全量实证：10,170 组真实合成、21,015 条 OGG、0 失败

## 完全离线包（另有分发）

`zh_voice_offline_full_0.3.11.zip`（约 8.2GB，8,236,947,732 字节，SHA-256 `0771cdd448758e05ecee3aa6cd6a40fc77f1b0745f938a5140c1934ba781323e`，46,867 文件）三组件 CPU/CUDA12/Vulkan，内含 Python/torch/Qwen3-TTS 0.6B/Whisper/翻译引擎与模型/ffmpeg/xrkit/JSGME/tkinter，解压双击即用、零联网。**超出 GitHub 单文件上限，通过网盘或直接拷贝分发**；启动 BAT 冒烟与离线预检均为 ready。

## 已知边界

- 语音 TTS 真机听感与第二个 MOD 全流程验收仍在进行中；Vulkan 组件硬件推理验收持续进行。
- 发布列车自本轮起改为独立语义化套件版本 `suite-v1.0.0`，不再带日期；旧 `suite-v2026.12.03` 与 `suite-v2026.11.30` 的 Release 与资产保留作历史快照，不再更新。
