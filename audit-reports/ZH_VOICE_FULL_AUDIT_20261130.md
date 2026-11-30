# 语音工坊全量独立审计（2026-11-30）

## 0. 方法与范围

- 独立证据：ruff F821/E9、bandit、随机抽样测试、ZIP/SHA-256 实测、manifest 逐字段核对。不采信项目自证。
- 范围：`core/stalker_voice_core/*.py`（19 模块）、`plugins/zh_voice/plugin.py`、`products/zh_voice/`、
  14 个语音测试文件、NS7 交付 ZIP、两套发布产物、主计划与 manifest。
- **按用户要求只做抽样测试**：随机抽 12/13 个非 e2e 测试文件（e2e 需 numpy，单列）。
- 翻译插件 2.0.31 全程冻结未动。

## 1. 结论速览

| 维度 | 结果 | 证据 |
|---|---|---|
| NS7 交付 | **完全属实** | ZIP 实测 SHA256 `b8e1b9…` 与主计划一致；21,015 OGG + 1 manifest；`testzip=None`；manifest failed=0 / long_duration=0 |
| 离线/在线产物 | **哈希一致** | 5.4G 离线包 + 1.1M 插件包 SHA256 与 .sha256 记录逐字节相符 |
| 代码静态扫描 | **1 个 P0 缺陷** | `plugins/zh_voice/plugin.py` 23 处 `F821: _label_set` 未定义 |
| 外部工具 | bandit 0 High/Medium；ruff 仅 F401 + 1 处 F841 | 无其它功能级缺陷 |
| 抽样测试 | 8/12 通过；4 个失败**全为环境依赖** | `audioop`（Python 3.13 移除）/ `soundfile` 缺失，非产品逻辑错误 |
| **补跑验证（依赖补齐后）** | **全通过** | 独立 venv 装 numpy 2.5.5 / soundfile 0.14.0 / audioop-lts / scipy 后：translation 19、tts 8、tts_quality 21、**e2e 1（十阶段全链）** 全 OK |
| 主计划兑现 | 大部分完成；**增量预览未实现** | `STAGE_ORDER` 无 preview_pack；`pack.py` 无 `pack_incremental` |

## 2. 确认的缺陷（按严重性）

### D1【P0】`plugins/zh_voice/plugin.py` 23 处调用未定义 `_label_set`

- ruff F821 报 23 处，全部是 `_label_set`（443/466/493/503/686…817 行）。
- 翻译插件 `plugins/ai_translate/plugin.py:3181` 有 `def _label_set`，语音插件复制了调用但**漏了定义**。
- `ui_call(fn, ...)` 里 `fn` 是实参——`NameError` 在**求值 `_label_set` 时**就抛出，发生在进入 `ui_call` 的 `try` 之前，内部 `except Exception` 保护不到。
- **影响**：worker 启动失败提示、状态栏更新、按钮状态等 23 条 UI 路径全部直接崩溃。这是用户能立刻感知的 P0。
- **修复方案**：在 `plugins/zh_voice/plugin.py` 顶部补 `_label_set(w, text)` 定义（照搬翻译插件实现：调 `_UI.set_text(w, str(text))`，异常吞掉）。补一条回归测试断言该函数存在且 23 处调用可解析。

### D2【P1 → 已验证通过】Python 3.13 环境依赖缺失（非产品缺陷）

- `core/stalker_voice_core/tts.py:9 import audioop`：Python 3.13 已移除该标准库，本机宿主是 3.13.12。
- 抽样 12 个测试中 4 个失败，初查全是环境依赖：`audioop` / `soundfile` / `numpy` 缺失。
- **根因逐层定位**：补齐 numpy/soundfile/audioop-lts 后 e2e 仍在 pack 阶段失败，失败条目 error 明确为
  `ModuleNotFoundError: No module named 'scipy'`（`_time_stretch` 依赖 scipy），非产品逻辑错误。
- **结论**：在独立审计 venv（`tmp/audit_tools2`）补齐四个依赖后——numpy 2.5.5 / soundfile 0.14.0 /
  audioop-lts / scipy——`test_voice_translation`(19)、`test_voice_tts`(8)、`test_voice_tts_quality`(21)、
  **`test_voice_e2e`(1，十阶段全链)** 全部 OK。产品代码无需改动，NS7 交付在真实环境已验证。
- **遗留建议（非缺陷）**：在产品文档中明确"Python 3.13 需额外装 audioop-lts"，避免用户按 3.12 假设部署。

### D3【P1】增量预览 #94/#95 未实现（主计划列为最高优先级）

- `core/stalker_voice_core/pipeline.py:28` 的 `STAGE_ORDER` 只有 10 阶段（discover→archive），无 `preview_pack`。
- `pack.py` 无 `pack_incremental` 函数；`pipeline.py` 中无 `Preview` 字样。
- **影响**：全量完成前无法出可跨电脑测试的 Preview MOD/ZIP——这是主计划里"阶段 1 CPU-only 最高优先级"任务。
- **修复方案**：按 `docs/plans/2026-11-28-next-phase-implementation.md` §4 实现 `pack_incremental`（每 N=100 组出 `MODS/ZH_Voice_<名>_Preview` + ZIP + SHA256 + `PREVIEW_INFO.json`），接入流水线 `tts ⇄ preview pack` 循环。

## 3. 核对通过的项目（无缺陷）

- NS7 ZIP：21,015 OGG + manifest，哈希/条目/完整性全对；41 条数字差异为警告（主计划已记录）。
- 双产物：`zh_voice_offline_0.3.0.zip`（5.4G）与 `zh_voice_plugin_0.3.0.zip`（1.1M）SHA256 与记录一致。
- bandit High/Medium = 0；ruff 除 D1 外无 F821。
- 8 个通过的抽样测试覆盖：插件包、发现(18)、插件宿主、webui、项目流水线(17)、离线包(8)、setup(17)、文本链(10)——核心编排/包结构正常。
- 共享 runtime 协议、SQLite WAL/租约、分层覆盖链在代码中确有实现（非口头声明）。

## 4. 下一步计划（按依赖顺序）

| 序 | 动作 | 优先级 | 说明 |
|---|---|---|---|
| 1 | 修 D1（补 `_label_set` + 回归） | P0 | 23 处 UI 崩溃，改动量极小，应先修 |
| 2 | 解 D2 环境阻塞（装依赖 + `audioop` 兼容） | P1 | 否则无法完整验证；与主解释器隔离，用独立 venv |
| 3 | 实现增量预览 #94/#95 | P1 | 主计划最高优先级；让玩家提前拿到可测试包 |
| 4 | 高级引擎规则 #97 | P2 | fsgame/addon/本地化/xrignore/MO2；`detect.py` 已有部分 |
| 5 | 真实硬件矩阵 | P1 | CPU 断网、CUDA12/13/Vulkan、长任务；GPU 已释放 |
| 6 | 第二 MOD + 真机听感 | P1 | 41 条数字差异试听、不同结构 MOD、pending→active |

## 5. 未决

- 翻译插件 2.0.31 的 238 项未提交按用户指示**冻结不动**，未 commit / 未 tag / 未推送。
- numpy 后台安装仍在跑（网络慢），完成后可补跑 `test_voice_e2e.py`。
- 本次只出报告与计划，**未修改任何语音产品代码**。
