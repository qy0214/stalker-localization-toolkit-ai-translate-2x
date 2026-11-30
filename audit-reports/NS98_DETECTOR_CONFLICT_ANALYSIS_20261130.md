# #98 NS7 旧配置包晚期挂载与探测器模型/动画冲突分析（2026-11-30，只读审计）

## 1. 结论

冲突根因是 **`MODS/xxxxxxxxxx/` 目录混放了 4 个不同版本的包**（6月19日旧汉化、
S.T.A.L.K.E.R.NS.OGSR 汉化、"探测跳出"补丁、20260906 全量版），历史上旧汉化包被
启用过；当前游戏日志中反复出现
`!![CScriptBinder::reload] function [amk.bind_lc] not loaded!`——`amk.*` 是旧版
脚本命名空间，游戏内仍有对象（探测器/物品绑定）在引用旧版脚本函数。旧版探测器
脚本驱动新版 UI/模型/动画资源，即用户报告的"探测器模型/动画冲突"。

## 2. 证据链

### 2.1 版本混杂（MODS/xxxxxxxxxx/ 嵌套 4 个包）

| 嵌套包 | 与探测器相关内容 |
|---|---|
| `20260906/` | NS 2026-09-06 全量版（bin + gamedata），现行基线 |
| `NS OGSR 2026年6月19日版本汉化补丁/` | 旧汉化：`scripts/xr/xr_detector.script`（哈希 `b31da69c` ≠ 生效版 `5502af9a`） |
| `S.T.A.L.K.E.R.NS.OGSR 汉化/` | `scripts/dsh/dsh_anomaly_detector.script`（哈希 `0aa828c9` ≠ 生效版 `ad69d132`） |
| `探测跳出/` | `gamedata/items/detectors.ltx`——**路径错误**（正常应为 `configs/items/`），启用后不生效 |

### 2.2 JSGME 启用状态（!INSTLOGS install.log）

当前启用序：1300-300 → NS OGSR 9月6日汉化补丁 → ZH_Voice_NS7_Full → 传送生成器 →
体力负重。`xxxxxxxxxx/` 的嵌套包**不在启用列表**（嵌套目录 JSGME 不识别）——但
日志与哈希差异证明旧汉化历史上启用过；JSGME 停用时的备份恢复（!BACKUP）对
「新包不含、旧包引入」的文件**不会清理**，残留即冲突源。

### 2.3 游戏日志（_appdata_/logs/xray_Admin_2026-11-30_10-11-13.log）

- `!![CScriptBinder::reload] function [amk.bind_lc] not loaded!` × 多次——
  旧版命名空间缺失，是**旧配置包残留引用**的直接证据（amk.* 属旧 NS/AMK 体系，
  20260906 新版无此函数）。
- `dsh_*` 系（dsh_anomaly_detector 生态）正常在跑，`bioradar_uniq_display`
  （探测器显示脚本）在 on_update 队列中超时告警——探测器显示链在超载运行，
  与"模型/动画异常"的用户观感吻合。

## 3. 修复方案（引擎侧，不改 NS7 数据文件）

按约束（只修引擎侧/兼容侧，绝不改 NS7 数据文件）分三步：

1. **清理与归置（用户操作，5 分钟）**：
   - 把 `MODS/xxxxxxxxxx/` 整目录**移出 MODS**（如 `D:\NS7_archive\`）——4 个
     旧版本包混放在 MODS 内迟早误启用；
   - JSGME 里确认停用 6月19日旧汉化（若已启用）；
   - 「探测跳出」包路径错误（`items/`→`configs/items/`）——修正后再启用才有意义。
2. **任意 MOD 层序冲突审计工具（本工坊产出）**：用 #97 层序引擎写只读脚本
   `tools/mod_layer_conflict_audit.py`：对 MODS 各包 × 当前 gamedata 的
   detector 相关文件（scripts/configs/ui XML/meshes）逐文件比对哈希，输出
   「来源链 / 版本差异 / 生效版本归属」报告——把"哪一层赢的"从猜测变成证据。
3. **`amk.bind_lc` 兼容 stub（可选，需用户确认）**：新增一个兼容脚本
   `scripts/amk/bind_lc.script`（空实现 + 日志告警），让旧引用不再刷
   `not loaded`。这是**新增 MOD 侧兼容文件**，不动任何 NS7 原文件——是否引入
   由用户拍板（也可能用户更想找到引用源在 all.spawn 里清理，但那要改 spawn
   文件，违反"不改数据"约束，故默认不推荐）。

## 4. 与 #97 的关系

本冲突正是 #97 层序引擎要解决的问题实例：旧包晚期挂载 → effective 树 winner
错误。#97 的 `parse_fsgame_ltx`/`mo2_layer_order` 已能表达 JSGME 启用序
（install.log 时间序 = 层序），第 2 步审计工具即其落地应用。

## 5. 后续

- 第 2 步审计工具待用户确认后实现（只读，产出报告不改文件）。
- 模型/动画层面（.ogf/.ogga）当前未发现直接覆盖（OGSR mesh 在引擎 sq_base
  内），冲突主要走脚本/UI 链——游戏内若仍复现模型异常，需用户截图+复现步骤。
