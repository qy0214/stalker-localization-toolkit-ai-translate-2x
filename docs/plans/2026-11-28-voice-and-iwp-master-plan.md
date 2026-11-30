# 汉语语音产品与 IWP 整改总实施计划（2026-11-28）

## 1. 总目标

同时推进两条工作流：

1. 把 `zh_voice` 升级为面向所有潜行者游戏/MOD 的双产品：在线插件＋独立离线分享包。
2. 用第二次独立深审纠正 IWP 旧口径，只修复当前快照真实缺陷，并建立可复现质量门。

详细设计：

- [汉语语音产品落地方案](2026-11-28-zh-voice-product-implementation.md)
- [IWP 当前快照整改方案](2026-11-28-iwp-remediation.md)
- [增量预览发布方案](2026-11-28-incremental-preview-packaging.md)
- [STALKER MOD 分层文件系统调研](../research/2026-11-28-stalker-mod-layered-filesystems.md)
- [下一阶段详细实施方案](2026-11-28-next-phase-implementation.md)
- [IWP 二次深审 JSON](../../audit-reports/IWP_DEEP_AUDIT_20261128.json)
- [IWP 二次深审 Markdown](../../audit-reports/IWP_DEEP_AUDIT_20261128.md)
- [NS7 启动崩溃诊断](../../audit-reports/NS7_CRASH_20261130.md)

## 2. 已确认的产品边界

- 两个产品共享核心、项目格式、流程、质量报告和测试。
- 默认分页门禁，不强制完全一键。
- 自动探测硬件/网络，但模型、量化、下载源、本地模型由用户选择。
- 不绑定主汉化插件版本，通过共享 runtime 协议协商。
- 面向所有 X-Ray/IX-Ray 游戏及 MOD，不绑定 NS7。
- 在线包轻量按需下载；离线包组件化并支持 CPU/CUDA/Vulkan。
- 源文件只读，输出暂存、验收后原子切换。
- 分层存档按真实加载顺序合并到同一 effective 树，只输出最终胜出文件；重复 logical path 禁止进入 MOD。
- TTS 默认每 100 个质量通过组发布一次可跨电脑测试的 Preview MOD/ZIP，最终包仍全量验收后发布。

## 3. 当前运行快照（2026-11-29）

- NS7 TTS 已完成：10,170/10,170 组合成，21,015 条音频路径。
- 最终 MOD：21,015 个 OGG，0 失败、0 缺包、0 不可解码、0 时长超限、0 多余输出。
- ZIP：`C:\game\NS7\ZH_Voice_NS7_Full.zip`，约 1.06 GB。
- SHA-256：`b8e1b9eebeff17523eb1b575140e587a2bc8d0034972566f5d68f2c693e82694`。
- 41 条数字差异为警告，未阻断交付，留待真机试听与后续复核。
- GPU 已释放，可开始真实模型与硬件矩阵验证。

## 4. 当前实施状态

| 任务 | 状态 | 结果 |
|---|---|---|
| 共享翻译运行时基础契约 | 已完成 | 协议、硬件/GGUF/预算、服务器配置、HTTP 客户端；7 项新测试及现有回归通过 |
| 语音项目持久化流水线 | 已完成 | SQLite WAL、租约、门禁、幂等、取消、恢复、诊断包；15 项新测试及全部语音回归通过 |
| 全 MOD 资源发现与解包 | 已完成 | 适配器、优先级、OGG/WAV、去重、xrkit 回退；16 项新测试通过 |
| 翻译与模型选择 | 已完成 | translate handler、量化/源/本地模型、模型页；96 项语音测试通过 |
| TTS 与组包质量门 | 已完成 | 角色参考音、批量、静音/时长重试、全量验收、ZIP/SHA-256；121 项语音测试通过 |
| 双产品构建与 E2E | 代码闭环完成 | 在线包、offline base/CUDA/Vulkan/full、无 GPU 十阶段 E2E；真实硬件/真机门仍 pending |
| 分层覆盖与存档顺序 | 已完成 | 真实层序、effective 树、覆盖链、嵌套布局、重复路径拒绝；高级引擎规则见 #97 |
| 增量预览发布 | 待开始 | 默认每 100 组发布 Preview MOD/ZIP，支持跨电脑测试；任务 #94–#95 |
| 高级引擎规则 | 待开始 | fsgame 别名、归档头、IX-Ray addon、本地化选择、xrignore、MO2；任务 #97 |
| IWP 二次深审 | 已完成 | 当前 BLOCK 251、WARN 1210；旧 325 中 127 仍有效、198 过期/修复 |
| IWP 当前快照整改 | 待开始 | 231 未译、10 污染/换行/占位符、35 注释文件、585 provenance 口径 |

## 5. 语音产品工作流

### 5.1 共享地基

- `stalker_translate_core.runtime`：稳定协议与运行能力。
- `stalker_voice_core.project`：持久化项目与条目。
- `stalker_voice_core.pipeline`：阶段门禁与恢复。
- `stalker_voice_core.diagnostics`：错误码与脱敏诊断包。

### 5.2 业务阶段

`discover → preflight → extract → index → text → translate → tts ⇄ preview pack → validate → archive`

其中 `preview pack` 默认每 100 个质量通过组运行一次，输出 `MODS/ZH_Voice_<名称>_Preview` 与预览 ZIP；最终 `validate/archive` 仍只处理正式完整包。

未实现阶段必须明确 blocked，不得伪造成功。

### 5.3 双产品构建

- 在线插件：代码＋下载器，不含 runtime/模型。
- offline-base：Python、CPU、核心工具、基础模型。
- offline-cuda12 / offline-cuda13 / offline-vulkan：可选加速组件。
- offline-full：合并包。
- 两者使用同一版本、协议、测试和金标。

## 6. IWP 工作流

### 6.1 当前硬缺陷

- 231 条明确未译。
- 10 条字面换行不一致。
- 10 条占位符不一致，与换行问题高度重叠。
- 共 251 个 BLOCK 实例，56 个文件。

### 6.2 校准后的风险

- 585 条 provenance 哈希不符：主要是表示/规范化口径，降为 WARN；文件后改或管线不匹配才升级 BLOCK。
- 172 条短标签候选、171 条型号、144 条数字：规则复核，不自动判错。
- 51 个源非法 XML：源继承，不误报为输出回归。
- 35 个注释变化文件：恢复或 sidecar 说明。

### 6.3 旧报告处理

- 旧 325：127 当前有效，198 过期/修复。
- 旧 20 张 XML：无逐项证据，废弃为当前口径。
- 旧报告保留历史价值，不进入当前发布门禁。

## 7. 依赖与顺序

```text
共享运行时 ───────────────┐
                          ├─ 翻译与模型选择 ── TTS/组包质量门 ── 双产品 E2E
项目流水线 ── 全 MOD 发现 ─┘

IWP 快照冻结 ── 当前 BLOCK 修复 ── XML 元数据恢复 ── provenance 统一 ── 深审归零
```

## 8. 推荐排期

### 阶段 1：当前 CPU 侧工作

- 实现 #94–#95 增量 Preview 后端、UI 与跨电脑 E2E。
- 实现 #97 fsgame/addon/本地化高级规则。
- 执行 #84–#86 IWP CPU 侧整改。
- 执行 #98 NS7 层序与探测器资源冲突修复。

### 阶段 2：GPU 已释放

- NS7 #74 已完成组包、验收、归档。
- 串行执行 #87 IWP 重译与深审归零。
- 执行 #90、#91、#93 真实 CPU/GPU/长任务验证。

### 阶段 3：第二 MOD 与真机

- 执行 #92、#62。
- 第二个不同结构 MOD 全流程。
- 真机单 NPC 听感、时长、音量、音色一致性。

### 阶段 4：发布门

- 双产物清单、哈希、许可文件。
- 0 关键缺陷。
- 产品从 pending 转 active。

详细任务、文件级改动和验收标准见 [下一阶段详细实施方案](2026-11-28-next-phase-implementation.md)。

## 9. 总验收门

### 9.1 语音产品

- 在线插件完整 E2E 通过。
- offline-base 完整 E2E 通过。
- 至少一种 GPU 加速包通过。
- CPU 回退通过。
- 断网、自定义源、自定义 GGUF 通过。
- NS7 全量金标通过。
- 第二个不同结构 MOD 通过。
- 任意阶段崩溃可恢复。
- 0 缺包、0 不可解码、0 近静音、0 未解释失败。

### 9.2 IWP

- 当前深审 BLOCK=0。
- 明确未译=0。
- 占位符/字面换行硬失败=0。
- 输出 XML 回归=0。
- 元素/属性/PI/注释顺序一致=100%。
- provenance 按统一契约匹配=100%，legacy 项明确隔离。
- 旧 325/20 标记为历史证据。

## 10. 记录与维护

- 实施方案变更直接更新本文件及两份详细方案。
- 审计脚本更新后必须重跑 `--self-test` 和全量深审。
- 每次修复保留快照哈希、request_id、模型/量化/提示词版本和验收报告。
- 不提交 git、不打 tag、不发布，除非用户明确要求。
