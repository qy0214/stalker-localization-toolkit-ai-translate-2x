# NS7 汉语语音与产品下一阶段实施方案（2026-11-28）

## 1. 当前运行快照

### NS7 最终交付

- 总合成组：10,170，已完成 10,170。
- 音频路径：21,015，全部为 OGG。
- 最终验收：0 缺包、0 不可解码、0 时长超限、0 多余输出、0 未打包路径。
- ZIP：`C:\game\NS7\ZH_Voice_NS7_Full.zip`，约 1.06 GB。
- SHA-256：`b8e1b9eebeff17523eb1b575140e587a2bc8d0034972566f5d68f2c693e82694`。
- 41 条数字差异为警告，未阻断交付。
- GPU 已释放，可开始真实模型与硬件矩阵验证。

### 已完成的产品代码闭环

- 共享翻译 runtime 协议，不绑定主插件版本。
- SQLite 项目库、阶段租约、门禁、取消、恢复、诊断包。
- 全 MOD 资源发现、OGG/WAV、内容去重、xrkit 回退。
- 翻译阶段、模型量化/下载源/本地 GGUF 选择、译文硬闸门、断点 sidecar。
- TTS 角色参考音、角色＋文本去重、批量、动态降批、近静音重试。
- OGG/WAV 组包、时长拟合、全量解码验收、ZIP/SHA-256。
- 在线插件与 offline-base/CUDA12/CUDA13/Vulkan/full 组件化构建。
- 无 GPU 十阶段 E2E。
- 分层存档真实层序、effective 树、覆盖链、重复输出路径拒绝。
- OGSR、Anomaly、CryRay、OLR、OP 等本机结构识别。

## 2. 下一阶段目标

不再扩展新模型，集中完成三件事：

1. 让用户在全量完成前就能拿到可测试的 Preview MOD/ZIP。
2. 让不同引擎、不同 MOD 数据结构都能正确分层覆盖。
3. 用真实硬件、第二个 MOD 和真机听感把产品从 pending 推向 active。

## 3. 资源调度原则

- NS7 TTS 与最终交付已完成，GPU 已释放。
- 真实模型任务仍串行使用 GPU，避免多个模型进程争抢显存。
- 当前先执行 CPU 侧代码、审计和测试工作。
- IWP 模型重译、CPU/GPU 矩阵和长任务验证按任务顺序执行。

## 4. 工作流 A：增量预览发布（最高优先级）

对应任务：#94、#95。

### 4.1 后端

修改 `core/stalker_voice_core/pack.py`：

- 新增 `pack_incremental`。
- 每完成 N 个质量通过组发布一次，N 默认 100。
- 支持 20/50/100/200/自定义。
- 只编码新增或 WAV 哈希变化条目。
- 输出 `MODS/ZH_Voice_<名称>_Preview`。
- 可选版本快照 `ZH_Voice_<名称>_Partial_000100`。
- 生成预览 ZIP、SHA-256、`PREVIEW_INFO.json`。
- 失败、近静音、零时长条目不进入预览。

### 4.2 流水线

修改 `core/stalker_voice_core/pipeline.py`：

- 在 TTS 与最终 pack 之间增加 preview coordinator。
- TTS 每完成一个批次检查发布间隔。
- 预览发布使用暂存目录和原子替换。
- 磁盘不足时保留最新 Preview，暂停版本快照，不停止 TTS。
- 最终 validate/archive 仍只处理正式完整包。

### 4.3 项目状态

修改 `core/stalker_voice_core/project.py`：

- 记录 snapshot_index、coverage、发布哈希、失败/待处理数量。
- 支持崩溃后从最后一个快照继续。
- 预览与最终包互不覆盖。

### 4.4 UI

修改 `core/stalker_voice_core/webui.py` 与 `plugins/zh_voice/plugin.py`：

- 预览开关、间隔、模式、覆盖率。
- 打开 Preview MOD、复制 Preview ZIP。
- 暂停/恢复预览发布。
- 快照历史列表。

### 4.5 验收

- TTS 完成 20/100 条后，MODS 出现可测试 Preview。
- Preview 每条都通过质量门。
- 预览 ZIP 可复制到第二个游戏根并启用。
- 中途崩溃恢复后不重复编码。
- 最终包发布不破坏 Preview。

## 5. 工作流 B：引擎档案与高级加载规则

对应任务：#97。

### 5.1 fsgame 完整顺序

- 解析全部 `$arch_dir*$`、`$game_*$` 别名及 recurs 标志。
- 按 fsgame 行序建立来源层，不再只依赖文件系统遍历。
- 保存每层 rank、root、include/exclude、ext 过滤。

### 5.2 归档头

- 读取 `auto_load`、`entry_point`。
- 识别加密、自定义格式、无头默认 gamedata。
- `auto_load=false` 不自动进入有效树，除非用户显式选择。

### 5.3 IX-Ray addon

- 解析 `addon.init` 的 YAML 子集。
- 支持 `name`、`platform`、`depends`。
- 对 depends 做拓扑排序；缺依赖明确 blocked。
- 文件夹 addon 公共根先挂载，再挂载当前 `platforms/<platform>`。
- 归档 addon 不支持平台文件夹。

### 5.4 本地化与忽略规则

- `localization/en-US`、`ru-RU` 等包必须由用户选择语言，不能默认后者覆盖前者。
- 支持 `.xrignore` 物理扫描排除。
- 支持 MO2 `mods/Overwrite` 和优先级配置导入。
- 无法确定层序时显示来源链并要求确认，不静默猜测。

### 5.5 验收

- NS7、Anomaly、CryRay、IX-Ray addon、MO2 VFS 各有合成夹具。
- 同路径覆盖只保留 winner。
- 来源链可完整追溯。
- 错误层序在预检阶段被阻断。

## 6. 工作流 C：IWP 当前快照整改

对应任务：#84–#87。

### 6.1 可立即执行（CPU）

- 统一 provenance canonicalization 与哈希契约。
- 重算或隔离 585 条口径不符。
- 恢复 35 个 XML 注释变化文件。
- 为 51 个源非法 XML 建立 sidecar 说明。
- 增加 request_id、模型、量化、提示词、slot、重试次数记录。

### 6.2 NS7 TTS 完成后执行（GPU）

- 重译 231 条明确未译。
- 修复 10 条污染/换行/占位符条目。
- 全量重跑 `tools/audit_iwp_deep.py`。

### 6.3 验收

- BLOCK=0。
- 明确未译=0。
- 占位符/字面换行硬失败=0。
- 输出 XML 回归=0。
- 元素/属性/PI/注释顺序一致=100%。
- provenance 按统一契约匹配=100%，legacy 项明确隔离。
- 旧 325/20 仅作为历史证据。

## 7. 工作流 D：NS7 最终交付（已完成）

对应任务：#73、#74，均已完成。

- 10,170/10,170 组合成。
- 21,015 个 OGG 全部生成。
- 0 缺包、0 不可解码、0 时长超限、0 多余输出、0 未打包路径。
- ZIP 与 SHA-256 已生成并核验。
- 41 条数字差异为警告，未阻断交付。

## 8. 工作流 E：真实硬件与长任务验证

对应任务：#90、#91、#93。

### 8.1 CPU 离线

- 干净 Windows 环境。
- 完全断网。
- offline-base 解压即用。
- 路径含中文、空格、非系统盘。
- 完整十阶段流程。

### 8.2 GPU 矩阵

- CUDA 12。
- CUDA 13。
- Vulkan。
- 4/6/8GB 显存。
- 真实模型加载、GPU offload、显存预算、降级。

### 8.3 长任务

- 真实 GGUF/Whisper/Qwen。
- 翻译质量和 TTS 音色抽检。
- 显存峰值。
- 断点恢复。
- 失败重试。
- 长时间运行稳定性。

## 9. 工作流 F：第二 MOD 与真机验收

对应任务：#92、#62。

- 选择与 NS7 不同结构的 MOD，优先 Anomaly 或 CryRay。
- 完整跑发现→解包→翻译→TTS→组包→验收。
- 真实单 NPC JSGME 启用。
- 真机听感、时长、音量、音色一致性。
- 记录问题并进入下一轮修复。

## 10. 排期与依赖

### 阶段 1：当前 CPU 侧工作

- 工作流 A：增量预览后端与 UI。
- 工作流 B：fsgame、addon、本地化规则。
- 工作流 C：provenance/XML 元数据整改。
- #98 NS7 层序与探测器资源冲突修复。
- 所有单元测试、合成夹具、无 GPU E2E。

### 阶段 2：GPU 已释放

- 工作流 D 已完成。
- 串行执行工作流 C 的模型重译、工作流 E。

### 阶段 3：真实硬件与第二 MOD

- CPU/GPU 矩阵。
- 第二个 MOD 全流程。
- 真机单 NPC 听感。
- 发布候选包。

### 阶段 4：发布门

- 双产物清单、哈希、许可文件。
- 0 关键缺陷。
- 产品从 pending 转 active。

## 11. 风险与控制

| 风险 | 控制 |
|---|---|
| GPU 争抢导致 OOM | 真实模型任务串行，NS7 TTS 优先 |
| 预览包被误认为完整包 | `PREVIEW_INFO.json` 明确 coverage/is_final |
| 层序猜错导致旧音频复活 | 来源链 manifest，冲突时要求确认 |
| 本地化包互相覆盖 | 用户选择语言，默认不自动合并 |
| IX-Ray addon 依赖缺失 | 拓扑排序，缺依赖 blocked |
| 预览频繁编码影响 TTS | 默认 100，单编码进程，可暂停 |
| 磁盘不足 | 保留最新 Preview，暂停版本快照 |
| IWP 旧口径误当当前缺陷 | 以二次深审当前快照为准 |
| 真机听感未验证 | pending 不转 active |

## 12. 下一步立即执行清单

1. 实现 #94 增量预览后端。
2. 实现 #95 预览 UI 与跨电脑 E2E。
3. 实现 #97 高级引擎规则。
4. 执行 #84–#86 的 CPU 侧 IWP 整改。
5. 等待 #73 TTS 完成并自动执行 #74。
6. GPU 释放后执行 #87、#90、#91、#93。
7. 第二 MOD 与真机验收 #92、#62。

## 13. 记录位置

- 总进度：`docs/plans/2026-11-28-voice-and-iwp-master-plan.md`
- 产品方案：`docs/plans/2026-11-28-zh-voice-product-implementation.md`
- 增量预览：`docs/plans/2026-11-28-incremental-preview-packaging.md`
- 引擎结构：`docs/research/2026-11-28-stalker-mod-layered-filesystems.md`
- 会话记忆：`.sessions/SESSION_2026-11-28-ns7-voice-next-phase.md`
