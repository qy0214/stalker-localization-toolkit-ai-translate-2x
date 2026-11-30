# 汉语语音增量预览发布方案（2026-11-28）

## 1. 背景与目标

当前 NS7 流程是全部 TTS 完成后统一组包，优点是成品完整，缺点是等待数小时后才能在另一台电脑测试。

新流程改为：

- TTS 每完成可配置数量（默认 100，可选 20/50/100/200/自定义）就发布一次预览包。
- 预览包直接进入 `MODS`，可随时复制到其他电脑启用测试。
- 最终包仍在全部完成后验收、原子发布。
- 失败、近静音、零时长条目永不进入预览或最终包。

## 2. 背景音结论

本次抽查 5 条 NS7 原音均为单声道 44.1kHz，生成语音为单声道 24kHz。STALKER 的 NPC 语音通常是干声，场景音乐、环境音和混响由游戏音频层另行处理，不写入每条语音文件。

因此：

- 汉语替换语音继续保持干声是正确的。
- 不为每条语音强行添加背景音乐。
- 若某 MOD 原音本身含明显环境底噪，后续可增加“保留环境底噪”可选实验功能，但默认关闭，避免引入噪声和音色漂移。

## 3. 当前流程与新流程

### 当前流程

`ASR → 翻译 → 全部 TTS → 全量组包 → 验收 → 最终 MOD`

问题：

- 中途无法真机试听。
- 一台电脑完成后才能复制。
- 组包错误发现较晚。

### 新流程

`ASR → 翻译 → TTS 批次 → 增量编码 → 预览快照发布 → 持续循环 → 全量验收 → 最终原子发布`

预览包允许不完整，但每一条已收录音频必须通过质量门。

## 4. 用户配置

模型页或组包页增加：

| 配置 | 默认 | 说明 |
|---|---|---|
| 启用增量预览 | 是 | 关闭后退回全量组包 |
| 发布间隔 | 100 | 每完成 N 个新合成组发布一次 |
| 预览模式 | latest | `off/latest/versioned` |
| 预览目录 | `MODS/ZH_Voice_<名称>_Preview` | 最新可测试快照 |
| 版本快照保留数 | 3 | 仅 versioned 模式生效 |
| 同时编码任务数 | 1 | 避免与 TTS 抢占 CPU |
| 预览 ZIP | 是 | 便于复制到其他电脑 |
| 预览哈希校验 | 是 | 每个快照生成 SHA-256 |

推荐档位：

- 20：最快试听，磁盘和编码开销较高。
- 100：默认，兼顾时效与开销。
- 200：大 MOD 或较慢硬盘。
- 自定义：高级用户。

## 5. 目录布局

```text
游戏根/
  MODS/
    ZH_Voice_<名称>_Preview/          # 最新预览，持续原子替换
    ZH_Voice_<名称>_Partial_000100/   # 可选版本快照
    ZH_Voice_<名称>_Partial_000200/
    ZH_Voice_<名称>/                  # 最终包，全部完成后发布
  ZH_VOICE_PREVIEW/
    ZH_Voice_<名称>_Preview_000100.zip
    ZH_Voice_<名称>_Preview_000100.zip.sha256
    PREVIEW_INFO.json
```

预览包 ZIP 内：

```text
ZH_Voice_<名称>_Preview/
  gamedata/sounds/...
  voice_manifest.json
  PREVIEW_INFO.json
```

## 6. 预览清单

`PREVIEW_INFO.json` 至少包含：

- `project_id`
- `snapshot_index`
- `packed_groups`
- `total_groups`
- `coverage`
- `is_final`
- `source_manifest_sha256`
- `tts_quality_report_sha256`
- `created_at`
- `runtime_protocol`
- `model/tier/quantization`
- `failed_groups`
- `pending_groups`

`voice_manifest.json` 每条增加：

- `preview_snapshot`
- `content_sha1`
- `output_sha256`
- `quality_status`
- `packed_at`

测试者能明确知道“这是部分预览”，不会误认为完整汉化。

## 7. 增量编码算法

1. TTS 每完成一组且通过质量门，写入 `_index.csv` 和持久化项目库。
2. 累计新增质量通过组达到 `pack_interval`。
3.  pack coordinator 读取新增/变化条目。
4. 仅编码没有输出或 WAV 哈希变化的条目。
5. 在 `.staging` 目录更新音频与 manifest。
6. 对本次快照做结构校验：
   - 路径安全。
   - 文件非空。
   - 可解码。
   - 非近静音。
   - 时长合理。
7. 原子替换 `MODS/ZH_Voice_<名称>_Preview`。
8. 可选生成版本快照和预览 ZIP/SHA-256。
9. 更新项目事件与 UI 进度。

## 8. 原子发布与回滚

### 预览发布

- 构建目录：`MODS/.ZH_Voice_<名称>_Preview.staging`
- 校验通过后：
  - 旧 Preview 改名为 backup。
  - staging 改名为 Preview。
  - 删除 backup。
- 任一步失败恢复旧 Preview。

### 最终发布

- 使用同一 staging 机制。
- 全量验收通过后才发布 `MODS/ZH_Voice_<名称>`。
- 最终 ZIP 与 SHA-256 在最终目录稳定后生成。

### 失败条目

- 不进入 Preview。
- 记录在 `PREVIEW_INFO.json` 的 failed/pending 列表。
- 修复后自动补入下一个快照。

## 9. 跨电脑测试流程

1. 在本机打开 Preview MOD 或复制预览 ZIP。
2. 另一台电脑解压到游戏根 `MODS`。
3. 用 JSGME 启用 Preview。
4. 听音时以 `PREVIEW_INFO.json` 的 snapshot_index 为准。
5. 反馈问题记录到项目库，可按 `sound` 路径重生成。
6. 最终包发布后切换到正式 MOD。

预览包不包含模型、Python 或运行时，体积只含音频与清单，适合频繁复制。

## 10. UI 变化

组包页增加：

- “边合成边发布预览”开关。
- 发布间隔输入。
- 预览模式选择。
- 当前预览覆盖率。
- “打开预览 MOD”按钮。
- “复制预览 ZIP”按钮。
- “暂停预览发布”按钮。
- 预览快照历史列表。

进度示例：

`TTS 5,700/10,170 · 已发布预览 5,700/10,170（56.1%）· 快照 57`

## 11. 性能策略

- 默认单编码进程，FFmpeg 限制线程，避免影响 TTS。
- 只编码新增/变化条目。
- OGG 已压缩，预览 ZIP 使用 stored，减少重复压缩开销。
- 磁盘不足时保留最新 Preview，暂停版本快照，不停止 TTS。
- 用户可临时关闭预览发布，恢复后从项目库补齐。

## 12. 质量门

### 预览门

- 已收录文件必须可解码。
- 非零时长。
- 非近静音。
- 无路径冲突。
- manifest 与磁盘一致。

预览不要求 100% 覆盖率。

### 最终门

- 所有应译路径已打包。
- 0 缺包。
- 0 不可解码。
- 0 近静音。
- 0 多余输出。
- 0 时长超限。
- 0 未解释失败。

## 13. 当前 NS7 处理

当前正在运行的 NS7 临时流水线不在中途切换，避免破坏断点和正在写入的 manifest。

后续新产品默认启用增量预览。若当前 NS7 需要提前试听，可在 TTS 完成后或单独从现有 `_index.csv` 生成一次 Preview，不影响最终全量包。

## 14. 实施任务

1. 在 `pack.py` 增加 `pack_incremental` 与预览清单。
2. 在 `pipeline.py` 的 TTS/pack 之间增加可配置的 preview coordinator。
3. 项目库记录 snapshot、coverage、发布哈希和失败条目。
4. Web UI/宿主插件增加预览配置与打开/复制入口。
5. 增加测试：
   - 20/100/自定义间隔。
   - 只编码新增条目。
   - 原子替换与回滚。
   - 预览 ZIP/SHA-256。
   - 失败条目不进入预览。
   - 磁盘不足暂停预览。
   - 跨电脑解压布局。
6. E2E 验证运行中可随时复制 Preview 到第二个游戏根并启用。

## 15. 验收标准

- TTS 完成 20/100 条后，MODS 中出现可测试 Preview。
- Preview 每一条都通过质量门。
- 复制 Preview ZIP 到另一游戏根后路径与 manifest 一致。
- 中途崩溃恢复后不重复编码已完成条目。
- 最终包发布前，Preview 与最终包互不破坏。
- 全量最终验收仍为 0 缺包、0 不可解码、0 未解释失败。

## 16. 工作量

| 工作项 | 预计 |
|---|---:|
| 增量 pack 与预览清单 | 2–3 人日 |
| pipeline coordinator 与项目状态 | 2–3 人日 |
| UI 配置与预览入口 | 1–2 人日 |
| 测试与跨电脑 E2E | 2–3 人日 |

合计约 7–11 人日。
