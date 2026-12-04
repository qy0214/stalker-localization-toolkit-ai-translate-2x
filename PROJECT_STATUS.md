# 项目总览与进度索引（STALKER Localization Toolkit · AI Translate 2x）

> **性质**：全项目的**单一现状视图**——把 README / CHANGELOG / versions / 发布列车 / 审计报告 / 会话快照 / 记忆中的进度压到一处。
> **口径**：以 `versions.json` + `release_train.json` + `README.md` 为真相源；`docs/plans/`、`.sessions/`、`audit-reports/archive/` 是**当时的决策/证据快照**，不代表现状。
> **更新**：2026-12-04（发布列车 `suite-v1.0.0`，语音工坊 0.3.11 / core 1.0.4）。

---

## 1. 六产品现状矩阵

| 产品 | 版本 | 状态 | 交付物 | 备注 |
|---|---|---|---|---|
| 2.x 离线桌面插件 | 2.0.32 | active | 插件包 + 安装包装包（2 资产） | core 1.0.4；IWP 双轮 12 项缺陷已修 |
| 1.9.x 兼容离线插件 | 1.9.29 | active | 插件包 + manifest（2 资产） | 已切共享 core 完整作业 |
| Hermes MCP | 1.1.14 | active | 独立包 + manifest（2 资产） | 已去过渡内核，全链共享 core |
| 通用在线 MCP / CLI | 0.3.4 | active | 独立包 + manifest（2 资产） | OpenAI 兼容 / stdio / 共享全链；修复短路径下 output_path 安全边界被绕过 |
| 通用翻译技能 | 0.3.3 | active | 技能包 + manifest（2 资产） | **知识技能 + 七薄命令**（plan/extract/merge/validate/preview/review/polish） |
| 中文语音工坊 | 0.3.11 | active | 在线插件包 + manifest（2 资产） | 三组件离线包（CPU/CUDA12/Vulkan）外部分发（已升 0.3.11）；tkui 原生界面；CI 收口 + 存档自然序 |

- 统一发布列车：`suite-v1.0.0`（独立语义化套件版本，不再使用日期命名；旧 `suite-v2026.12.03` 与 `suite-v2026.11.30` 保留作历史快照），共 **12 资产**（6 产品 × 2）。
- 共享 core：`1.0.4`；旧 `stalker-translate-mcp`、`stalker-localization-toolkit-ai-translate` 两库已归档。
- 12 个发布制品 SHA-256 与 `release_train.json` 逐项复算一致（2026-12-02 校验）。

## 2. 版本迭代主线（摘要）

| 日期 | 里程碑 |
|---|---|
| 2026.11.25 | 单仓库六产品骨架建立；首个列车 `suite-v2026.11.25`（五包）；共享 core 管线分 6 批迁入 |
| 2026.11.26 | 1.9.x 切共享作业；Hermes 1.1.11 可靠性加固；2.x Hy-MT3 Q4/Q8 内置正式档 |
| 2026.11.27 | 列车 core 1.0.2；Termbase v3；360 条 LQA 金标；语音工坊 0.1.0 骨架接入 |
| 2026.11.28 | 列车 core 1.0.3 / 2.0.31 / 1.9.28 / Hermes 1.1.13 / online·skill 0.3.2；IWP 双轮 12 项修复；NS7 语音全量 10,170 组交付 |
| 2026.11.30 | 语音工坊 0.3.1 转 active 接入列车（六合一、12 资产）；0.3.2 同日发布 TTS 护栏；`suite-v2026.11.30` 建立 |
| 2026.12.01 | 语音工坊 0.3.3：翻译引擎自动发现、mt3_q8 正式档、启动器双击修复 |
| 2026.12.02 | 语音工坊 0.3.4：tkui 原生界面、ASR 防幻听五件套、硬件自适应多路、质量失败不中止、断网翻译内置、移除 CUDA13 |
| 2026.12.02 | 语音工坊 0.3.6：离线启动 BAT 双击无反应修复（百分号写法 + ASCII/CRLF），在线包与离线包同步迭代 |
| 2026.12.02 | 语音工坊 0.3.7：全流程 BUG 修复（游戏根校验/索引原子写/取消语义/错误诊断/选档回退/通用 MOD 识别等 11 项），在线包与外部分发离线包均已升 0.3.7（SHA-256 80b6a562d59c…） |
| 2026.12.03 | 共享 core 1.0.4 修复 `translate_file` 固定 `.part` 竞态 + CI #97；语音工坊 0.3.8 五项并发/统计修复（归档 ZIP 原子写、重编码失败保旧音频、空列表清空、base bin/cuda DLL 搜索、translated 仅计成功）；列车递进 `suite-v2026.12.03`（六产品 12 资产，旧 11.30 保留作历史） |
| 2026.12.04 | 语音工坊 0.3.9 两项状态一致性修复（配置变更触发阶段级联失效重跑；组包镜像当前索引并清理旧音频）；审查提出的 WAV RMS 分母问题经实测证伪并加回归锁定正确口径 |
| 2026.12.04 | 语音工坊 0.3.10 + 在线 MCP 0.3.4：清零 CI 连续失败——修复在线 MCP 短路径下 output_path 安全边界被绕过、SHA-1 bandit 高危告警、9 处测试短路径断言误报 |
| 2026.12.04 | 语音工坊 0.3.11：CI 彻底收口——两处无条件 numpy 导入改为可选依赖守卫、bandit 改 `-lll` 仅阻断 High；存档枚举改自然序（db2 在 db10 前）；补 staging 组包清理回归；清理旧资产；Hermes 包行尾归一化并修复 `.pyd` 被误忽略，CI 跨 checkout 字节/条目一致 |

明细见 `CHANGELOG.md`；语音逐版见 README「中文语音工坊迭代」。

## 3. 审计与质量证据

三代审计方法互补、均可复跑（报告在 `audit-reports/`）：

| 代 | 工具 | 方法 |
|---|---|---|
| 第一代 | `tools/audit_deep_ast.py` 等 | 冷启动 venv / 解包验证 / AST 风险 / UI 契约 / SQLite 不变量 / 哈希交叉 |
| 第二代 | `tools/audit/cross_a..f.py` | 符号镜像 / 依赖闭环图 / 五源事实矩阵 / 环境变量三方 / 入口冒烟 / schema 生产-消费 |
| 第三代 | `tools/audit/tri_audit.py` | 调用参数 vs core 签名 / README 声明可达性 / zip↔manifest 闭包 / 时间因果 / 发布态 / 隐私边界 |

- 最新正式报告：`audit-reports/THIRD_GEN_AUDIT_20261202.md`（六方法全 PASS）、`FULL_DEEP_AUDIT_20261202.md`。
- 门禁：`python tools/check.py`、`python tools/test_all.py`、`python tools/release.py --check`。
- 旧报告 49 份（11月22–26日）已合并为 `audit-reports/AUDIT_CONSOLIDATED_20261122-26.md`，原件归档 `audit-reports/archive/20261122-26/`（5 份 SHA 重复副本已标注，未删除）。
- 验证策略：随机 20 文件 × 2 轮即可，不做全量重复验证。

## 4. 项目库布局与清理约定

| 目录 | 性质 | 处理 |
|---|---|---|
| `core/`、`plugins/`、`products/`、`skills/`、`skill/` | 单一源码与产品入口 | 保留；修复优先落共享 core |
| `dist/` | 12 个发布制品 + 语音在线包 | 保留；离线包 7.7GB 外部分发不入库 |
| `audit-reports/` | 审计证据（38 现行 + 49 归档） | 保留；结论已合并索引 |
| `docs/plans/`、`docs/research/` | 方案/研究快照 | 保留作决策追溯，不作现状依据（见第 5 节） |
| `.sessions/` | 会话决策快照（gitignore） | 保留；被两份 plan 引用，不移动 |
| `.workbuddy/platform-src`、`platform-250` | X-Ray 引擎源码 / 工具资料 | 审查资料，非缓存，不清理 |
| `tmp/` | 构建 staging（v3/v4 已清理） | 可清理；`zhv_cpu_env` 为测试 venv |
| `.git/` | 7.31GB 历史 | 含旧版 MCP zip，重写风险极高，不清理 |

- 清理走 Windows 回收站（`SHFileOperationW` + `FOF_ALLOWUNDO`），禁止永久删除；`.part` 扩展名回收站返回 `rc=120`，为待确认残留。
- 残留待二次确认项：`.workbuddy/platform-250/dl/*.part`（4 个 40 字节）、`cleanup-backup-20261116-1945`（5.85MB）、`.workbuddy/backup`（0.3MB）。

## 5. 历史快照终态对照（避免误读为现状）

| 快照 | 当时状态 | 现行终态 |
|---|---|---|
| `.sessions/SESSION_2026-11-25-shared-pipeline-migration.md` | 管线迁移分批验收、TranslationJob 未迁 | **已完成**：6 批全迁入 core，Hermes 去过渡内核，1.9.x 切共享作业 |
| `.sessions/SESSION_2026-11-25-skill-020-dual-track.md` | 技能 0.2.0 双轨批量协议 | **已被 0.3.0 知识技能重铸取代**：pending/apply-batch 命令已删除 |
| `.sessions/SESSION_2026-11-26-skill-030-knowledge-recast.md` | 知识技能三命令重铸 | **已发布 0.3.2**：七薄命令，GLOSSARY-CORE 随包 |
| `.sessions/SESSION_2026-11-28-ns7-voice-next-phase.md` | NS7 语音待验收、产品 pending | **已 active 0.3.6**：四组件/CUDA13 已被三组件取代，多数待办过期 |
| `docs/plans/2026-11-28-*.md` / `2026-11-30-*.md` / `voice-acceptance-checklist.md` | pending→active 发布门、full 组件方案 | **已被 0.3.7 现行口径覆盖**；保留作决策追溯 |
| IWP 325 条重译工单 | 全量待重译 | 二次深审后 **127 条仍有效、198 条过期/已修**；主体 ~20,600 句挂引擎轨待跑 |

## 6. 待办与开放风险

- **外部授权**：`THIRD_PARTY_NOTICES.md` 记录 wzyddg 上游 `license: null`，代码层已署名但无授权依据——无法靠改代码消除，属发布合规风险。
- **IWP 主体**：~20,600 句引擎轨重译待跑（等本地 8080 或廉价 API）；325 工单中 127 条有效项待处理。
- **真机验收**：语音工坊真机听感、第二 MOD、全硬件矩阵（按 `voice-acceptance-checklist.md` 快照，现产品已 active 但清单项仍需实机回补）。
- **残留清理**：3 项回收站拒绝的小文件待用户二次确认（见第 4 节）。
- **Hermes 桌面端**：真实硬停止是否发送 cancellation 未端到端验证（历史风险，未回补）。

## 7. 真相源速查

| 需要查 | 去哪里 |
|---|---|
| 产品版本 / 哈希 / 资产 | `versions.json`、`release_train.json`、`compatibility.json` |
| 当前状态与外部说明 | `README.md`、`RELEASE_TRAIN.md`、GitHub Release/About |
| 版本明细与修复证据 | `CHANGELOG.md`、`audit-reports/` |
| 语音实现与任意 MOD | `docs/VOICE_MOD_GUIDE.md`、`README.md` 语音段 |
| 长期结论与项目约定 | `.workbuddy/memory/MEMORY.md` |
| 决策追溯 | `docs/plans/`、`.sessions/`（见第 5 节终态对照） |
