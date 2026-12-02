# 语音工坊 0.3.7 全流程 BUG 修复实施方案

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or 执行实施方案 to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复 2026-12-02 静态审查发现的全部真实 BUG 与过时测试，使语音工坊在任意用户/设备/网络/安装位置下流程健壮，并将版本迭代到 0.3.7。

**Architecture:** 修复集中在五个边界：① tkui 作业入口与预检（路径/状态校验）；② tts.py 索引原子写；③ worker 取消语义；④ pack.py 错误信息；⑤ 硬件选档与离线路径解析；⑥ 引擎侧 detect.py；⑦ 过时测试断言。所有修复落在共享 core / 插件 / 测试，不改动 NS7 数据文件。

**Tech Stack:** Python 3.11+, tkinter, tempfile/os.replace 原子写, unittest

**Spec:** `audit-reports/FULL_DEEP_AUDIT_20261202.md`、`THIRD_GEN_AUDIT_20261202.md`、`PROJECT_STATUS.md`、本次会话静态审查结论（记忆 m-20261202-fa6830）

## Global Constraints

- 修 BUG 必须迭代版本号：`zh_voice 0.3.6 → 0.3.7`，同步 `versions.json`、`products/zh_voice/manifest.json`、`dist/` 资产、列车清单（列车 tag `suite-v2026.11.30` 不变）。
- 修复优先落共享 core；vendored 镜像需同步（`tools/sync_core.py`）。
- 门禁：`python tools/check.py`、`python tools/test_all.py`、`python tools/release.py --check` 全部 PASS。
- 启动器改动必须跑通 `tools/audit/launcher_smoke.py`（已纳入 check.py）。
- 验证策略：随机 20 文件 × 2 轮，不做全量重复验证。
- 不启动台词表（ASR）与 TTS 合成这两个耗时任务；只做静态/单测级验证。
- 本地提交后再远程同步（GitHub Data API，`tools/sync_tree_replay.py`）。

## Review Focus

- 游戏根输入为空 → 作业不得落到进程 CWD，必须明确拒绝（Task 1）
- TTS 中途强杀 → `_index.csv` 不得半截/只剩表头（Task 2）
- queued 作业取消 → 状态不得被线程覆盖成 done/cancelled（Task 3）
- 取消/失败作业 → UI 不得显示“完成/可进入组包”（Task 4）
- 组包前置缺失 → 错误信息必须说明具体原因（Task 5）
- 6GB 显卡 → 选档必须指向包内实际存在的模型文件（Task 6）
- 安装路径以空格结尾 → 不得被 rstrip 吞掉（Task 7）
- 只读/无写权限输出盘 → 任务入口必须明确拒绝并给错误码（Task 8）
- 晴空（CS）识别 → 附加证据判定必须能命中（Task 9）
- 预检写权限探测 → 必须探测真正写入的 `ZH_VOICE_WORK` 且不留临时文件（Task 10）
- 旧测试 pending 断言 → 必须随 active 状态更新（Task 11）

---

### Task 1: tkui 作业入口统一校验游戏根

**Files:**
- Modify: `core/stalker_voice_core/tkui.py:241-250, 296-310, 316-390, 476-530, 549-556`

**Interfaces:**
- Consumes: `game_root()` 返回 `self.game_var.get().strip().strip('"')`
- Produces: `_require_game_root() -> str | None`：为空或目录不存在时弹提示并返回 None，否则返回绝对路径字符串

- [ ] **Step 1: 编写失败测试 `tests/test_voice_tkui_paths.py`**
  覆盖：`_require_game_root` 在空值返回 None、不存在的路径返回 None、有效路径返回 resolve 后字符串、带引号路径被正确剥离。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 实现 `_require_game_root` 并在 job_scan/extract/text/translate/tts/pack 入口调用**
  空值时 `messagebox.showinfo("提示","请先在 ④ 选择游戏根目录")` 并返回；不再以相对路径继续。

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 2: `_index.csv` 原子写

**Files:**
- Modify: `core/stalker_voice_core/tts.py:740-760, 1199`
- Test: `tests/test_voice_index_atomic.py`

**Interfaces:**
- Consumes: `_write_index(path, rows)`
- Produces: 写入先落临时文件再 `os.replace`，异常时目标文件保持原样

- [ ] **Step 1: 编写失败测试**：模拟 `os.replace` 抛错时原 `_index.csv` 不被清空；正常写入后内容完整（表头+行数）。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 重写 `_write_index` 为 tempfile + os.replace（同 `_atomic_json` 模式）**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 3: worker queued 取消不被覆盖

**Files:**
- Modify: `core/stalker_voice_core/worker.py:95-110, 655-700`
- Test: `tests/test_voice_worker_cancel.py`

**Interfaces:**
- Consumes: `STATE.get_job(job_id)["status"]`
- Produces: `_dispatch` 开头若状态为 `cancelled` 直接 return，不启动 `_run_*`

- [ ] **Step 1: 编写失败测试**：入队后 cancel，dispatch 后状态仍为 cancelled 且作业函数未被调用。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 在 `_dispatch` 入口加 cancelled 检查；取消时写库 try/except 打印 stderr**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 4: tkui after 回调按结果分支

**Files:**
- Modify: `core/stalker_voice_core/tkui.py:387-389, 496-497, 549-556`
- Test: `tests/test_voice_tkui_status.py`

**Interfaces:**
- Consumes: `_run_job(label, work, after)` 的 `after` 回调收到 work() 返回值
- Produces: `after(result)` 按 `result.get("cancelled")`/`result.get("failed")` 分支输出不同状态

- [ ] **Step 1: 编写失败测试**：`after({"cancelled": True})` 不输出“完成”；`after({"failed": 3})` 输出失败数。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 改 after 回调为函数并分支输出；`_run_job` 捕获后统一 `job_error`**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 5: pack 错误信息增强

**Files:**
- Modify: `core/stalker_voice_core/pack.py:245-256`
- Test: `tests/test_voice_pack_errors.py`

**Interfaces:**
- Consumes: `wav_dir` 下 `tts_manifest.json` / `tts_quality_report.json`
- Produces: 缺 `_index.csv` 时按存在性生成具体错误文本（从未 TTS / 已取消 / 有失败 / 产物不一致 / 目录填错）

- [ ] **Step 1: 编写失败测试**：空目录 → “尚未运行 TTS”；manifest cancelled → “TTS 被取消”；manifest generated != index 行数 → “产物不一致”。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 实现 `_diagnose_missing_index(wav_dir) -> str`，在 pack 入口调用**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 6: 6GB 显卡选档回退

**Files:**
- Modify: `core/stalker_translate_core/runtime.py:216-247`、`core/stalker_voice_core/offline.py:335-350`、`core/stalker_voice_core/translate.py:318-362`
- Test: `tests/test_voice_hw_tier.py`

**Interfaces:**
- Consumes: `detect_hardware()["vram"]`、包内 GGUF 文件清单
- Produces: `resolve_translation_tier(model_root, vram) -> str`：当所选档位文件不在包内时回退到 `mt3_q8`

- [ ] **Step 1: 编写失败测试**：vram=6144 且 model_root 只有 `Hy-MT3-1.8B-Q8_0.gguf` → 返回 `mt3_q8`。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 实现回退并在 offline.preflight_offline 注入时调用**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 7: 尾空格路径不被吞

**Files:**
- Modify: `core/stalker_voice_core/offline.py:170-180`
- Test: `tests/test_voice_offline_paths.py`

**Interfaces:**
- Consumes: `--root` 传入字符串
- Produces: 仅剥离 cmd 产生的尾 `\"`，不剥离普通空格

- [ ] **Step 1: 编写失败测试**：`r'C:\voice \'` → `C:\voice `（尾空格保留）；`r'C:\voice\\"'` → `C:\voice`。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 实现精确剥离逻辑**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 8: 输出目录写权限预检

**Files:**
- Modify: `core/stalker_voice_core/worker.py:428-500, 391-425`
- Test: `tests/test_voice_worker_writable.py`

**Interfaces:**
- Consumes: payload 中 `wav_dir` / `output_file` 所在目录
- Produces: `_check_output_writable(path) -> str | None`，不可写返回错误码 `OUTPUT_DIR_NOT_WRITABLE`

- [ ] **Step 1: 编写失败测试**：只读目录（chmod 或非管理员）→ 返回错误码；可写目录 → None。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 实现并在 _run_tts/_run_translate/_run_pack 入口调用**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 9: CS 识别附加证据判定

**Files:**
- Modify: `core/stalker_voice_core/detect.py:100-125`
- Test: `tests/test_voice_detect_cs.py`

**Interfaces:**
- Consumes: `os.walk` 收集的文件名/目录名集合
- Produces: 正确识别 `bin\xrEngine.exe` 等 CS 附加证据

- [ ] **Step 1: 编写失败测试**：构造含 `bin/xrEngine.exe` 的目录树 → detect_game 返回 CS。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 用文件名+目录名组合成相对路径后比较，接受 / 与 \\**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 10: 预检写权限探测层级与临时文件清理

**Files:**
- Modify: `core/stalker_voice_core/tkui.py:270-300`
- Test: `tests/test_voice_tkui_precheck.py`

**Interfaces:**
- Consumes: `game_root()`
- Produces: 探测 `ZH_VOICE_WORK` 目录（不存在则尝试创建），`try/finally` 清理探针，`disk_usage` 失败写入 issues 而非静默 pass

- [ ] **Step 1: 编写失败测试**：探针失败后无残留文件；disk_usage 抛错时 issues 非空且文本不含 “NoneGB”。

- [ ] **Step 2: 运行测试确认失败**

- [ ] **Step 3: 实现 finally 清理与磁盘检查错误处理**

- [ ] **Step 4: 运行测试确认通过**

- [ ] **Step 5: 提交**

### Task 11: 更新过时测试与版本迭代 0.3.7

**Files:**
- Modify: `tests/test_monorepo_layout.py:60-70`、`versions.json`、`products/zh_voice/manifest.json`、`CHANGELOG.md`、`README.md`、`RELEASE_TRAIN.md`、`release_train.json`、`dist/` 资产（若需重建）、`docs/PROJECT_STATUS.md`（状态索引）
- Test: `python tools/check.py`、`python tools/test_all.py`、`python tools/release.py --check`

**Interfaces:**
- Consumes: Task 1-10 的全部改动
- Produces: zh_voice 0.3.7 active，列车资产哈希一致，三门禁全 PASS

- [ ] **Step 1: 更新测试断言为 active 与 0.3.7**

- [ ] **Step 2: 运行 test_all.py 确认全绿**

- [ ] **Step 3: 升版本 0.3.7 并重建/更新资产与哈希，同步真相源**

- [ ] **Step 4: 运行 check.py 与 release.py --check 确认通过**

- [ ] **Step 5: 提交**
