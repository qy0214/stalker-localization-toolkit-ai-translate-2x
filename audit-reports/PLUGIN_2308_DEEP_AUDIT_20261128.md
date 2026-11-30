# 2.0.30 插件第二轮深度审计与迭代修复（2026-11-28）

## 0. 方法与范围

- 目标：审计「刚落地的六项修复本身是否正确」+「2.0.30 插件/core 其它真缺陷」
- 独立证据：ruff F821/E9、bandit High、Explore 子代理独立审计（不采信项目自证）、
  实测 `ThreadPoolExecutor` 中 BaseException 行为、逐项代码复核
- 范围：`plugins/ai_translate/plugin.py` + `core/stalker_translate_core/*.py`（16440 行）
- 结果：**6 项新缺陷确认并全部迭代修复**；外部扫描无 F821、无 bandit High

## 1. 外部工具基线

| 工具 | 结果 |
|---|---|
| ruff `--select F,E9` | 无 F821（未定义名）；仅 F401 未使用 import / F841 未使用局部变量（无害，未动） |
| bandit `-lll` | 0 High |
| 独立 AST/并发审计 | 6 项高置信度发现（下表） |

## 2. 审计发现与迭代修复

### A1【最严重】InfrastructureError 穿透默认开启的「高频专名定译」，工作线程静默死亡
- 位置：`job.py:1637-1650`（`_build_session_glossary` / `_build_freq_names`）
- 根因：这两段在 job.run 的大 `try` **之前**，且只有 `except Exception`；
  `InfrastructureError` 继承 BaseException 穿透全部 4 层，GUI 线程未处理异常终止，
  `finally` 复位 UI 但用户**看不到任何错误**。
- 修复：两处加 `except InfrastructureError` → 置 `_infra_abort` + 日志 + `return False`

### A2【高】failed_strings 在 9 路 worker 中无锁 +=，丢失更新误判成功
- 位置：24 处裸 `self.failed_strings += 1`（single_text 7 / project 12 / table 3 / job 1）
- 根因：同对象其它计数都走 `_stat_lock`，唯独失败计数裸写；`x += 1` 三步非原子，
  9 路并发数千条目必然丢失更新 → `not self.failed_strings` 可能把带病批次判成功。
- 修复：新增 `_inc_failed()`（持 `_stat_lock`），23 处调用点全部替换

### A3【高】InfrastructureError 穿透引擎启动自检，UI 误报「引擎已运行」
- 位置：`plugin.py self_check()` 的 `probe()` 与两个 `except Exception`
- 根因：translate() 抛 infra error → 启动工作线程静默死亡 →
  `on_start.finally` 按 `is_running()`（进程仍存活）判 UI 为「已启动」。
- 修复：self_check 两处加 `except InfrastructureError` → 明确告警并返回 False

### A4【中高】并发循环先查 _cancelled() 把 infra 故障误报成「用户取消」
- 位置：`project.py:331-346`
- 根因：上一轮我把 `_infra_abort` 并入 `_cancelled()`，主线程先命中取消检查，
  专门捕获 `InfrastructureError` 的分支成死代码。
- 修复：循环开头先判 `_infra_abort.is_set()` 并报「基础设施故障」，再判取消

### A5【中】cfgxml 注释恢复失败被静默吞，且 cfgxml 不进 round-trip 校验
- 位置：`project.py:1175-1188`
- 根因：`except Exception: pass` 注释称「留给终检点名」，但 cfgxml 路径不进
  `_verify_table_roundtrip`，没有任何兜底。
- 修复：改为 `self.detail(... warn)` 显式告警

### A6【补强】job.run 与 GUI worker 顶层兜底
- `job.py` 大 try 加 `except InfrastructureError`（此前只有 finally）
- `plugin.py` 翻译工作线程加 `except InfrastructureError`（此前只有 except Exception）

## 3. 上一轮修复的复核结论

| 修复 | 复核 |
|---|---|
| InfrastructureError 继承 BaseException | 语义正确，但连锁缺口 A1/A3/A4/A6——本轮已全部补齐 |
| 取消只在文件边界生效 | 正确；`_cancelled()` 并入 infra_abort 后所有检查点自动生效 |
| 注释恢复 | 函数本身正确（实测只增注释行）；cfgxml 失败告警本轮补上（A5） |
| 源继承非法 XML 分类 | 正确；51 个源继承文件不误报 |
| provenance 模型绑定 | 正确；内置档行为不变，custom 档返回真实家族/量化或 stem |
| needs_review 记录 | 正确；初版过激改法（计入 failed_strings）已在上一轮回退，本轮确认口径 |

## 4. 验证

- 新增回归 `tests/test_2308_iwp_code_fixes.py` 扩至 11 项，全过：
  含 BaseException 穿透、`_inc_failed` 无裸写、`_cancelled` 合并 infra、
  job.run / GUI worker 捕获点、注释恢复只增行、model_id 推断
- `tools/test_all.py` 全绿（358 项插件回归 + core 61/42 + 交付闸门 60 + 分享包 30 等）
- 四份 vendored core 镜像同步、五产品重建、`check` / `build --check` / `release --check` 全 OK

## 5. 未决

- 未提交 / 未 tag / 未推送 / 未发布（遵守总计划纪律）
- IWP 译文产物未动；不重译
- F401/F841 未使用变量不在本轮范围（无功能影响）
