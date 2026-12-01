# 全量深审计报告（第二代·交叉比对）— 2026-12-02

范围：全仓库六产品代码与所有相关文件。方法与 2026-11-30 第一代深审
（冷启动 venv / 解包验证 / AST 风险扫描 / UI-契约 / SQLite 不变量 / 哈希交叉）
**完全不同**，全部为本次新写（沉淀于 `tools/audit/cross_*.py`，可复跑）。

## 六种新方法与结果

### ① 符号级镜像等价（cross_a_symbol_mirror.py）
AST 解析 vendored 副本与 core 源的**签名/类成员/常量**深比对——哈希只证字节一致，
本方法证语义结构一致（哈希碰撞或生成器错误的兜底层）。
**50 个镜像文件 × 3 组镜像：0 漂移。**

### ② 依赖闭环图（cross_b_dependency_graph.py）
全库 347 个 .py 的 import 静态图：幽灵导入 / core 两包循环依赖 / core→plugins 层泄漏。
**零幽灵、零循环、零泄漏。**

### ③ 五源事实矩阵（cross_c_fact_matrix.py）
versions.json ↔ compatibility.json ↔ release_train.json ↔ dist 实际文件
↔ README 引用，版本号/SHA-256/资产数机器交叉。
- 12 项列车资产 SHA 逐个复算一致；六产品版本三方一致
- **抓到并修复 1 处真缺陷**：README 在线语音插件包 SHA 仍为旧构建
  `534059ae…` → 已刷新为实际 `1754e82a…`
- 8 项"未匹配"内部哈希（入口/server/CLI/技能表）经 manifest 权威值与
  zip 内成员实测**全部正确**（虚惊排除）

### ④ 环境变量三方审计（cross_d_envvars.py）
37 个 `STALKER_VOICE_*` 变量的定义点 / 读取点 / 文档声明 三方比对。
- 定义-读取闭环：`set_never_read` = 0（全部被消费）
- **抓到并修复文档缺口**：27 个用户可调变量未文档化 → 已在
  `docs/VOICE_MOD_GUIDE.md` 新增「环境变量参考」（ASR/翻译/TTS/启动 四组表）

### ⑤ 六产品入口冒烟（cross_e_entry_smoke.py）
全部产品入口零副作用启动：**12/12 通过**——
2.x 插件核心 / 1.9x 入口 / Hermes server / online server+cli 包 / skill CLI /
voice worker / webui+offline / tkui（沙箱无 tkinter 记 skip，包内已验证）/
voice 全链模块 / 共享 core 全模块 / 六产品清单加载。
（测试装置自身修正：GBK 输出解码、脚本目录 sys.path、online 入口的
模块级 `SystemExit(main())` 属设计——改测 vendored 包成员。）

### ⑥ Manifest schema 生产-消费交叉（cross_f_manifest_schema.py）
dialogue / component / plugin 三族 manifest 的字段**写入 vs 读取**漂移检测。
- component/plugin 族零漂移
- dialogue 族 2 个疑似漂移（translation_provenance / translation_request_id）
  逐个人工复核：均为 `.update(keyword=…)` 形态产出（AST 字面量启发式的
  已知盲区）——**零真实漂移**；启发式盲区已记录

## 审计结论

| 方法 | 结果 | 修复动作 |
|---|---|---|
| ① 符号级镜像 | ✓ 0 漂移 | — |
| ② 依赖闭环图 | ✓ 0 幽灵/循环/泄漏 | — |
| ③ 五源事实矩阵 | 1 处 SHA 陈旧 | README 已刷新（1754e82a…） |
| ④ 环境变量三方 | 27 变量未文档化 | VOICE_MOD_GUIDE 已补参考表 |
| ⑤ 入口冒烟 | ✓ 12/12 | — |
| ⑥ Schema 交叉 | ✓ 0 真实漂移 | — |

全部修复已本地提交；门禁（release --check / check.py）全绿。
本审计器沉淀于 `tools/audit/`，与第一代 `tools/audit_deep_ast.py` 互补，
可随发版复跑。
