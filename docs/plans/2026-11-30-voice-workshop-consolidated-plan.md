# 语音工坊整体计划（重新梳理 · 2026-11-30）

## 0. 本文档的定位

整合以下全部来源，重新梳理语音工坊（`zh_voice 0.3.0 pending`）的整体计划：

- 计划：`2026-11-20-split-lib-and-download-strategy.md`、`2026-11-26-ecosystem-enhancements.md`、
  `2026-11-27-voice-package-hardening.md`、`2026-11-28-voice-and-iwp-master-plan.md`、
  `2026-11-28-zh-voice-product-implementation.md`、`2026-11-28-next-phase-implementation.md`、
  `2026-11-28-incremental-preview-packaging.md`
- 调研：`2026-11-28-stalker-mod-layered-filesystems.md`
- 会话记忆：`.sessions/SESSION_2026-11-28-ns7-voice-next-phase.md`
- 工作日志：`.workbuddy/memory/2026-11-23.md`、`2026-11-25.md`、`2026-11-26.md`、`2026-11-27.md`
- 今日证据：`audit-reports/ZH_VOICE_FULL_AUDIT_20261130.md`
- 用户本次明确口径：**翻译插件 2.0.31 冻结不动**

旧计划中 IWP 相关内容（重译 231 条、BLOCK=0 等）已由用户决议**彻底清除**：不重译、不碰译文产物，只修了插件代码（已完成）。本文档不再包含 IWP 任务。

## 1. 产品定位（不变）

- 两个交付形态：**在线轻量插件** + **独立离线分享包**，共享核心/项目格式/流程/质量报告。
- 面向所有 X-Ray / IX-Ray 游戏与 MOD，不绑定 NS7；不绑定主汉化插件版本，用 runtime protocol 协商。
- **铁律（2026-11-30 用户重申）：本工具面向任意用户/任意网络/任意环境/任意硬件，
  汉语化任意潜行者 MOD。产品设计与代码不得以开发机硬件（RTX 3060 6GB 等）为
  参考基准；本机硬件仅作为开发与测试资源，出现在风险控制描述中，绝不进入
  产品逻辑、默认值或文档口径。**
- 默认十页分页门禁；每步满足门禁才进入下一步；任意阶段可暂停/取消/修复/断点续跑。
- 源游戏只读，输出先 `.staging` 暂存、验收后原子切换。
- 不静默丢弃失败条目；设备存在 ≠ 推理可用；不伪造"支持"或"已完成"。

## 2. 真实进度（与计划对照，证据核实）

### 2.1 已完成并经独立核实

| 项 | 证据 |
|---|---|
| NS7 全量交付 | ZIP `C:\game\NS7\ZH_Voice_NS7_Full.zip` 实测 1.06 GB、SHA256 `b8e1b9…` 与计划一致；21,015 OGG + 1 manifest；`testzip=None`；failed=0 / long_duration=0（11-30 独立核对） |
| 双产品构建 | `zh_voice_plugin_0.3.0.zip`（1.1M）+ `zh_voice_offline_0.3.0.zip`（5.4G），SHA256 与记录逐字节一致 |
| 十阶段流水线 | `STAGE_ORDER` = discover→preflight→extract→index→text→translate→tts→pack→validate→archive；SQLite WAL/租约/门禁/恢复；11-30 补齐依赖后 `test_voice_e2e` 全链 OK |
| 核心能力 | 全 MOD 发现与有效文件系统、分层覆盖、翻译/模型选择、TTS 批量与近静音重试、组包全量验收、双产品组件化构建——均有代码与测试 |
| 抽样测试 | 11-30 随机 12/13 非 e2e：8 通过；4 个失败经依赖补齐后全部通过（translation 19 / tts 8 / tts_quality 21 / e2e 1 全 OK） |

### 2.2 未完成（计划里有、代码里没有）

| 项 | 计划位置 | 核实结果 |
|---|---|---|
| **增量预览 #94/#95** | 最高优先级，多处计划点名 | `pack.py` 无 `pack_incremental`；`STAGE_ORDER` 无 `preview_pack`；UI 无预览入口 |
| **高级引擎规则 #97** | 工作流 B | 分层调研 §8 的 8 项边界（fsgame 全别名、归档头、addon.init、localization、xrignore、MO2 等）均未实现 |
| 真实硬件矩阵 #90/#91/#93 | 工作流 E | 未做（CPU 断网 / CUDA12/13 / Vulkan / 4-6-8GB / 长任务） |
| 第二 MOD + 真机听感 #92/#62 | 工作流 F | 未做（Anomaly 单 NPC 仅 staged，JSGME 启用/听感未完成；41 条数字差异待试听） |

### 2.3 今日审计新增缺陷（11-30）

- **D1【P0】** `plugins/zh_voice/plugin.py` 23 处 `F821: _label_set` 未定义——翻译插件有定义（3181 行），语音插件漏复制；NameError 在 `ui_call` 求参时抛出，内部 try 保护不到，23 条 UI 路径（worker 启动失败提示、状态栏、按钮）全部崩溃。
- **D2 已关闭**：Python 3.13 缺 `audioop`/`numpy`/`soundfile`/`scipy` 是纯环境依赖，补齐后全链 E2E 通过。仅需在产品文档注明"3.13 需装 audioop-lts"。
- **D3**：即 2.2 的增量预览。

## 3. 重新梳理后的阶段路线图

> **实施进度（2026-11-30 晚）**：阶段 A、B、C 的代码工作已全部完成并验证——
> A：D1 已修（`_label_set` 定义 + 4 项回归），README 已注明 3.13 依赖边界；
> B：增量预览后端/coordinator/worker/UI 全链实现，8 项专项回归 + TTS 模型可插拔 UI；
> C：`engine_rules.py` 六项边界实现，12 项回归；16 个语音测试文件 158 项全绿，
> `test_all.py` 50 文件零失败，三发布门禁通过。硬件矩阵脚本与真机验收清单就绪
> （`tools/voice_hw_matrix.py`、`docs/plans/voice-acceptance-checklist.md`）。
> 剩余：D/E 需用户真机执行（按清单），F 发布门在 E 全部勾选后开启。

以"pending → active"为主线，按依赖关系重排（合并重复计划，去掉已完成的 IWP 支线）：

### 阶段 A：代码正确性收口（CPU，先做）

1. **修 D1**（P0，最小改动）：在 `plugins/zh_voice/plugin.py` 补 `_label_set(w, text)` 定义（照搬 `plugins/ai_translate/plugin.py:3181`），加一条"23 处调用可解析"的回归。
2. **文档补版本边界**：README/产品文档注明 Python 3.13 需 `audioop-lts`；依赖清单补 numpy/soundfile/scipy。
3. 用独立 venv 复跑全量语音测试（本次只抽样，全量留作阶段门），确认 0 回归。

### 阶段 B：增量预览 #94/#95（CPU，计划最高优先级）

按 `2026-11-28-incremental-preview-packaging.md` 与 next-phase §4：

1. `pack.py`：新增 `pack_incremental`（间隔 20/50/100/200/自定义，默认 100；只编码新增/变化条目；`PREVIEW_INFO.json` 含 coverage/is_final；失败/近静音/零时长不进预览）。
2. `pipeline.py`：TTS 与最终 pack 之间加 preview coordinator，暂存校验 + 原子替换，磁盘不足保留最新 Preview 并暂停快照。
3. `project.py`：记录 snapshot_index、coverage、发布哈希、失败/待处理数量；崩溃后从最后快照继续；预览与最终包互不覆盖。
4. `webui.py` + `plugins/zh_voice/plugin.py`：预览开关/间隔/模式/覆盖率、打开 Preview MOD、复制预览 ZIP、暂停发布、快照历史。
5. 测试：间隔档位、只编码新增、原子替换回滚、ZIP/SHA256、失败条目隔离、磁盘不足、跨电脑布局、E2E 中途复制预览。
6. 验收：TTS 达 20/100 条后 MODS 出现可测试 Preview；每条过质量门；复制到第二游戏根路径与 manifest 一致；崩溃恢复不重复编码；最终包不破坏 Preview。

### 阶段 C：高级引擎规则 #97（CPU）

按分层调研 §8 与 next-phase §5：fsgame 全别名顺序 → 归档头 `auto_load`/`entry_point` → IX-Ray `addon.init` YAML 子集与 depends 拓扑排序 → 本地化包用户选择 → `.xrignore` → MO2 Overwrite/优先级。每种结构建合成夹具，来源链可追溯、错误层序预检阻断。

### 阶段 D：真实硬件与长任务 #90/#91/#93（GPU，串行）

GPU 已释放（NS7 完成）。按 next-phase §8 与 hardening P0/P1：
- 顺序：CUDA 13 → CUDA 12.4 → CPU；区分"设备存在 / CUDA 可加载 / 真实推理成功"。
- CPU-only 断网：干净 Windows、offline-base 解压即用、路径含中文/空格/非系统盘、完整十阶段。
- 显存 4/6/8GB、真实 GGUF/Whisper/Qwen、显存峰值、断点恢复、失败重试、长时间稳定性。
- 发布前 hardening 项：签名信任链、动态磁盘预算与安全解压、固定模型 commit、断网实证、统一下载器（ETag/If-Range）。

### 阶段 E：第二 MOD 与真机 #92/#62（GPU + 真机）

- 选与 NS7 不同结构的 MOD（优先 Anomaly 或 CryRay），完整跑发现→解包→翻译→TTS→组包→验收。
- 真实单 NPC JSGME 启用/停用；真机听感、时长、音量、音色一致性；41 条数字差异试听复核。
- 逐条试听/重生成/保留原声（P1），MOD 冲突管理、自定义源/GGUF。

### 阶段 F：发布门（pending → active）

产品方案 §15 与 master plan §9.1 的全部条件：在线插件 E2E、offline-base E2E、至少一种 GPU 包、CPU 回退、断网、自定义源、自定义 GGUF、NS7 金标、第二 MOD 金标、崩溃可恢复、双产物清单/哈希/许可完整、0 缺包/不可解码/近静音/未解释失败、0 关键缺陷。

## 4. 排期与依赖

```text
A 代码正确性 ──→ B 增量预览 ──→ C 引擎规则 ──┐
                                              ├─→ F 发布门
D 硬件矩阵 ──→ E 第二 MOD/真机 ────────────────┘
```

- A/B/C 为 CPU 侧，可先并行推进；D/E 用 GPU 且必须串行（本机 RTX 3060 6GB，显存紧张）。
- 工作量参考：B 约 7–11 人日（计划估值）；C、D、E 计划未给精确人日，按阶段门推进。
- 历史计划中的"阶段 1 在 NS7 TTS 完成前"前提已失效（NS7 已完成），A/B/C 现在就可做。

## 5. 风险与控制（沿用计划）

| 风险 | 控制 |
|---|---|
| GPU 争抢 OOM | 真实模型任务串行；本机 6GB 只跑舒适档 |
| 预览被误认为完整包 | `PREVIEW_INFO.json` 明确 coverage/is_final |
| 层序猜错致旧音频复活 | 来源链 manifest，冲突要求确认 |
| 本地化包互相覆盖 | 用户选语言，默认不自动合并 |
| 磁盘不足 | 保留最新 Preview，暂停快照，不停止 TTS |
| Python 3.13 依赖陷阱 | 文档注明 audioop-lts/scipy；E2E 前先校验依赖 |
| 真机听感未验证 | pending 不转 active |

## 6. 纪律与记录

- 不提交 git、不打 tag、不发布，除非用户明确要求（master plan §10）。
- 翻译插件 2.0.31 及其 238 项未提交改动**冻结不动**；本计划只涉及语音工坊。
- 每次修复保留快照哈希、request_id、模型/量化/提示词版本、验收报告。
- 实施方案变更直接更新本文档与相关计划；审计脚本更新后重跑 `--self-test` 与全量深审。

## 7. 建议的下一步（等用户拍板）

1. 先修 D1（P0，极小改动，立刻可做）。
2. 再做 B 增量预览（计划最高优先级、纯 CPU）。
3. 然后 C 引擎规则，之后 D/E 硬件与真机。

用户可指定从任一项开始；本次梳理只产出计划，未改任何产品代码。
