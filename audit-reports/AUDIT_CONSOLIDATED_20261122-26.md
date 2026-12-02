# 审计报告合并版（2026-11-22 ~ 11-26，49 份 → 1 份）

> **性质**：历史快照的**结论合并与索引**，不是当前状态声明。原始 49 份报告完整保留于 `archive/20261122-26/`，可逐份回查。
> **生成**：2026-12-02 项目库整理。合并范围 = 目录下 11月22–26日产生的全部 49 个文件（48 份 mtime 早于 11-27 共 10,130,598 字节 + `MT3_AB_5EN_5RU_20261126.md` 于 11-27 01:25 落盘但文件名归属 11-26 批次）。
> **去重校验**：SHA-256 逐一比对，48 份中 43 份唯一、**5 份为完全相同副本**（见文末）。

---

## 一、六类主题结论

### A. 代码与发布工程（3 份）

`MONOREPO_DEEP_AUDIT_20261125.md` 是这批中信息密度最高的一份：项目自带测试全绿，但独立审计层发现自带测试未覆盖的真实缺陷。

| 编号 | 发现 | 终态 |
|---|---|---|
| P0-1 | `xray.py` 常量名不一致，cp1251 路径下乱码检测 `NameError` | 已修（常量统一 + 5 项回归） |
| P0-2 | `project.py` 增量重跑调用未定义的 `_files_equal` | 已修（统一 `files_equal` + 2 条路径回归） |
| P0-3 | `release.py --check` 在比对前写盘，校验恒真且污染工作区 | 已修（`--check` 纯只读） |
| P1-1 | CI 只覆盖 11/30 测试文件 | 已修（`test_all.py` 动态发现 31 个 + 3.11/3.12/3.13 矩阵） |
| P1-2 | README 发布哈希陈旧 | 已修（13 处按位刷新） |
| P1-4 | wzyddg 上游 `license: null` 代码随 5 个包分发 | **未决**（外部授权，代码层已署名，无法靠改码消除） |
| P1-5/6/7/8 | CI action 未 pin、路径沙箱、畸形 XML 静默成功、并发锁崩溃 | 已修（解析失败显式告警 + 锁退避重试） |
| P2-1 | best-effort `except: pass` 部分保留 | 部分修 |

终审：34/34 测试文件全绿；ruff F821 = 0、bandit High = 0、Hypothesis 7 属性全过；五包隔离重建 SHA-256 与 `dist/` 完全一致；五个 zip 无绝对路径、`..`、重复条目、`__pycache__`；llama.cpp b11612 六个官方哈希与 `RELEASE_MANIFEST.md` 一致。

`code_review_report.md` 为自动静态审查：9206 行代码、152 项（1 严重 / 114 一般 / 37 优化），注释覆盖率 3.83%。其"严重"项（plugin.py:3491 字符串拼 SQL）经上下文核对是正则字面量误报，非真实注入点。

`AUDIT_PRETEST_2013.txt`：2013 预测试行尾与条目基线（CRLF 65 / LF 85，对比 18,742 条）。

### B. 术语库治理与数据快照（17 份）

- **全量与交叉审计**：`AUDIT_FULL_20261123.md`（canon_sentence 17 条 medium）、`TERMBASE_CROSS_AUDIT_20261124.md`（同源跨类冲突 0、同译多源 41 组、词干族不一致 1743 组、译文无中文 4 组、源=译 1 组、未译嫌疑 7 组）。
- **九维度深审**：`TERMBASE_DEEP_AUDIT_*.json` 四份内容完全相同。结论：真缺陷仅 `_meta.case_sensitive` 10 条失效引用（已清理）；229 条占位符为正确源样保留、4 条 no-CJK 为合法转写（КПК→PDA 等）；重复键/跨类冲突为 0。
- **软层升硬**：`SOFT_PROMOTE_20261124.md` 人工复核 51 条建议升硬（多为地名俄语格变，如 `Зона`→禁区 624 次、`Red Forest`→红森林 479 次）；明确不建议升硬的是人物名、整句对话、UI 短标签、形容词格变；顺带发现 9 条数据错误（`Russian`→中文、`НИИ`→南部建筑群等）。候选全集见 `SOFT_PROMOTE_CANDIDATES_20261124.csv`（2195 行）。
- **清理与覆盖率**：`PURGE_20261123.md` + `purged_backup_20261123.json` 清理 5 条错误翻译；`UNTRANSLATED_TERMS_20261123.csv` 215 条未译词；`SIM_TERM_COVERAGE_20261123.json` + `sim_term_coverage.py` 模拟 16 MOD 的 send 层（72,886 条 / 1095 万字符）：条目级直取已吃满，硬层词仅占 2.1% 字符，就地全量替换速度收益约 2%。
- **快照/收割**：`TERMBASE_V3_BACKUP`、`TERMBASE_COMPACT_BACKUP`、`GLOSSARY_BUILTIN_COMPACT_BACKUP` 为同一术语库三个时点快照；`CHS_HARVEST_20261124.csv`（1930 条人工译文）与 `HARVEST_CONFLICTS.md`（译法冲突清单：NS7 官方覆盖已写入词库，其余低权威级留人工复核）。

### C. 存量译文质量治理（7 份）

- `IWP_FULL_AUDIT_20261123.json` / `_20261125.json`：IWP 全量缺陷计数。CJK 校准后 trunc 1171→17 真缺陷、西里尔残留 308→2（306 条为合规专名豁免）、num_lost 51→5。
- `IWP_REWORK_LIST_20261125.json`：BLOCK 325（320 未译 + 3 占位符 + 2 西里尔长句）、WARN 337，为待重译工单。
- `AERA_FULL_AUDIT_20261123.json` / `_20261124.json`：AERA 全量审计，后者缺陷计数显著上升（latin_residue 2808、trunc 3062、cyr_residue 521）。
- `LQA_20261126.json` / `.sarif` / `.xml`：**同一结果三种格式**——360 案例，`ok=true`，failures=0，precision/recall/F1 与人工修正存活率均入库。

### D. 回放与抽样测试（11 份）

- `REPLAY_ALL_MODS*.txt` 三份：16 个 MOD 的条目回放统计（NS7 31131 条、NS7-SQ 基线 29918 已中文、OLR25 21981 条等）。其中 2024 与 2025 两份完全相同。
- `TEST_ALL_FILES_2022.txt` / `_2023.txt`：全量文件测试基线，两份完全相同。
- `TEST_RANDOM20_PER_MOD*.txt`、`TEST_RANDOM20_R2/R3.txt`：三轮随机 20 文件抽样（种子 672248003 / 773832423 / 20261123 / 314159），第三轮起显式排除前轮 `picks_round*.json`。
- `picks_round1/2/3.json`：三轮抽样清单，每 MOD 分别 20/40/60 条。

### E. 模型选型与评测（10 份）

- `AB_18B_VS_7B_20261124.md`：1.8B Q8 vs 7B Q4。质量 7B 明显优（未译 0 vs 1、残留英文 4 词 vs 50 词）；1.8B 快约 2.5 倍。**追加强制术语轮**：两档术语准确率均达 100%，1.8B 未译与术语残留被确定性修复；语法/口语化仍 7B 占优。结论：日常整 MOD 用 1.8B + 强制术语，终校用 7B。
- `SPEC_MATRIX_20261124.md`：30B-A3B 投机解码矩阵。三个 1.8B 草稿全部不可用（词表不兼容 / 依赖未合入的 Q2_0c 内核）；ngram 类投机计数器恒 0，未生效；30B 单独吞吐 2.90–10.26 tok/s（中位约 5.4）。
- `MT3_*_20261126.*`：5EN+5RU A/B、随机 10 条两轮、抽样 A/B、Q4/Q8 正式冒烟（两档启动自检均通过）。

### F. 无独立结论项（0 份）

上述五类已覆盖全部 48 份；`sim_term_coverage.py` 为 B 类结论的可复跑脚本。

---

## 二、完全重复副本（SHA-256 相同，共 5 份；基于 48 份严格口径）

| 保留原件 | 冗余副本 | 字节 |
|---|---|---|
| `TERMBASE_DEEP_AUDIT_20261125_1921.json` | `_1922.json`、`_1938.json`、`_20261126_2106.json` | 各 18,233 |
| `REPLAY_ALL_MODS.txt` | `REPLAY_ALL_MODS_2024.txt`、`REPLAY_ALL_MODS_2025.txt`（后两份彼此亦相同） | 各 33,036 |
| `TEST_ALL_FILES_2022.txt` | `TEST_ALL_FILES_2023.txt` | 各 5,644 |

冗余副本原始文件仍归档保留，未删除。

---

## 三、索引（49 份 → 主题）

| 文件 | 类 | 一句话 |
|---|---|---|
| AB_18B_VS_7B_20261124.md | E | 1.8B vs 7B A/B + 强制术语轮 |
| AERA_FULL_AUDIT_20261123.json | C | AERA 全量审计（早期） |
| AERA_FULL_AUDIT_20261124.json | C | AERA 全量审计（缺陷上升） |
| AUDIT_FULL_20261123.md | B | 术语库全量审计 v2 |
| AUDIT_PRETEST_2013.txt | A | 2013 预测试行尾/条目基线 |
| CHS_HARVEST_20261124.csv | B | 1930 条人工译文收割 |
| GLOSSARY_BUILTIN_COMPACT_BACKUP_20261126_231752.json | B | 内置词表紧凑快照 |
| HARVEST_CONFLICTS.md | B | 人工译文冲突清单 |
| IWP_FULL_AUDIT_20261123.json | C | IWP 全量审计早期 |
| IWP_FULL_AUDIT_20261125.json | C | IWP 全量审计（CJK 校准后） |
| IWP_REWORK_LIST_20261125.json | C | BLOCK 325 / WARN 337 工单 |
| LQA_20261126.json | C | LQA 360 案例主结果 |
| LQA_20261126.sarif | C | LQA SARIF 格式 |
| LQA_20261126.xml | C | LQA JUnit 格式（failures=0） |
| MONOREPO_DEEP_AUDIT_20261125.md | A | 五合一深审 P0/P1/P2 与终审 |
| MT3_AB_5EN_5RU_20261126.json | E | MT3 5EN+5RU A/B 数据 |
| MT3_AB_5EN_5RU_20261126.md | E | Hy-MT2/MT3 五英五俄源文逐条对照（11-27 01:25 落盘，归 11-26 批次） |
| MT3_FORMAL_Q4_Q8_SMOKE_20261126.json | E | Q4/Q8 正式冒烟结果 |
| MT3_FORMAL_Q4_Q8_SMOKE_20261126.log | E | 同上，启动日志 |
| MT3_RANDOM10_2ROUNDS_20261126.json | E | 随机 10 条两轮 |
| MT3_SAMPLING_AB_20261126.json | E | 抽样 A/B |
| PURGE_20261123.md | B | 5 条错误翻译清理说明 |
| REPLAY_ALL_MODS.txt | D | 16 MOD 回放基线 |
| REPLAY_ALL_MODS_2024.txt | D | 同上（副本） |
| REPLAY_ALL_MODS_2025.txt | D | 同上（副本） |
| SIM_TERM_COVERAGE_20261123.json | B | send 层术语覆盖率模拟结论 |
| SOFT_PROMOTE_20261124.md | B | 51 条升硬建议（人工复核） |
| SOFT_PROMOTE_CANDIDATES_20261124.csv | B | 2195 行升硬候选 |
| SPEC_MATRIX_20261124.md | E | 30B 投机解码矩阵 |
| TERMBASE_COMPACT_BACKUP_20261126_231752.json | B | 术语库紧凑快照 |
| TERMBASE_CROSS_AUDIT_20261124.md | B | 术语库交叉一致性 |
| TERMBASE_DEEP_AUDIT_20261125_1921.json | B | 九维度深审（保留原件） |
| TERMBASE_DEEP_AUDIT_20261125_1922.json | B | 同上（副本） |
| TERMBASE_DEEP_AUDIT_20261125_1938.json | B | 同上（副本） |
| TERMBASE_DEEP_AUDIT_20261126_2106.json | B | 同上（副本） |
| TERMBASE_V3_BACKUP_20261126_221031.json | B | 术语库 V3 快照 |
| TEST_ALL_FILES_2022.txt | D | 全量文件测试基线 |
| TEST_ALL_FILES_2023.txt | D | 同上（副本） |
| TEST_RANDOM20_PER_MOD.txt | D | 随机 20 文件测试（种子 672248003） |
| TEST_RANDOM20_PER_MOD_2024.txt | D | 随机 20（种子 773832423） |
| TEST_RANDOM20_R2.txt | D | 第二轮（种子 20261123） |
| TEST_RANDOM20_R3.txt | D | 第三轮（种子 314159） |
| UNTRANSLATED_TERMS_20261123.csv | B | 215 条未译词 |
| code_review_report.md | A | 自动静态审查 152 项 |
| picks_round1.json | D | 第一轮抽样清单（20/Mod） |
| picks_round2.json | D | 第二轮（40/Mod） |
| picks_round3.json | D | 第三轮（60/Mod） |
| purged_backup_20261123.json | B | 被清理 5 条的原文备份 |
| sim_term_coverage.py | B | 覆盖率模拟可复跑脚本 |

---

## 四、回查方式

原始报告按原名存放于 `audit-reports/archive/20261122-26/`。若需核实某结论，按上表索引取对应文件；报告内引用的 `tmp/` 中间数据多为当时的临时目录，可能已随项目清理回收，以本报告记录的数值为准。
