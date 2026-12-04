# STALKER AI Translate Suite

单一仓库维护共享翻译核心、术语库和六个产品：2.x 离线插件、1.9.x 兼容插件、
Hermes MCP、通用在线 MCP/CLI、通用翻译技能、中文语音工坊。
核心与资产只保留一份源，发布时生成独立分享包。

仓库：<https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x>

> **项目总览**：全项目现状、进度与文档索引见 [`PROJECT_STATUS.md`](PROJECT_STATUS.md)（六产品矩阵 / 迭代主线 / 审计证据 / 历史快照终态对照 / 真相源速查）。

## 产品矩阵

| 产品 | 当前版本 | 状态 |
|---|---|---|
| 2.x 离线桌面插件 | 2.0.32 | active |
| 1.9.x 兼容离线插件 | 1.9.29 | active |
| Hermes MCP | 1.1.14 | active（共享 core，完整离线作业） |
| 通用在线 MCP / CLI | 0.3.4 | active（OpenAI 兼容、stdio、共享全链） |
| 通用翻译技能 | 0.3.3 | active（知识技能+七薄命令：plan/extract/merge/validate/preview/review/polish，与 2.x 共享全链） |
| 中文语音工坊 | 0.3.11 | active（**tkui 原生界面/防幻听五件套/显存自适应多路/翻译硬件最优路数/质量失败不中止/断网翻译内置**；三组件 CPU/CUDA12/Vulkan） |

未发布生态强化已覆盖在线 MCP 幂等/取消/结构化输出、PyPI 自包含分发、共享 core 人工编辑保护与增量重译、技能 preview/review/polish、TMX/CSV、默认关闭 OTel、CI LQA 报告，以及 PO/XLIFF/SRT/ASS/JSON/VDF/Ren'Py/Unreal locres 八种格式适配器。

## 统一发布列车

当前列车：`suite-v1.0.0`（独立语义化套件版本，不再使用日期命名），已发布 GitHub Release（六产品 12 资产）。此前的 `suite-v2026.12.03`、`suite-v2026.11.30` 保留作历史快照。总清单与资产哈希见
[`release_train.json`](release_train.json) 和 [`RELEASE_TRAIN.md`](RELEASE_TRAIN.md)。

> 命名口径：套件版本与六个产品版本、共享 core 版本相互独立。产品迭代（如语音工坊 0.3.11）只更新套件版本内的资产；发布列车名不再带日期，避免“同一天多个版本共用同一个名字”的混淆。

```powershell
python tools/release.py --build   # 构建六个 active 产品并生成总清单
python tools/release.py --check   # 校验版本、兼容矩阵与资产哈希
python tools/release.py --tag --dry-run   # 查看本地 tag 命令
python tools/release.py --tag     # 仅工作区干净时创建本地 tag
```

脚本不会自动推送或创建 GitHub Release（本次 suite-v1.0.0 的 Release 由
`gh release create` 发布）。旧 1.9.x 与 MCP 仓库（`stalker-localization-toolkit-ai-translate`、
`stalker-translate-mcp`）**已归档**并在各自 README 顶部引导至本单仓库；首个发布列车
[`suite-v2026.11.25`](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.25)
当时包含五个分享包，
[`suite-v2026.11.30`](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.30)
扩展为六合一；当前
[`suite-v1.0.0`](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v1.0.0)
为六合一（含中文语音工坊 0.3.11，共享 core 1.0.4）。

## 2.x 插件迭代

完整明细（修复清单、证据与量化结果）见 [`CHANGELOG.md`](CHANGELOG.md)。

| 版本 | 摘要 |
|---|---|
| **2.0.32**（2026.12.03 列车） | 同步 core 1.0.4：`translate_file` 改为唯一临时文件写入 + 原子替换，消除多进程写同一目标的 `.part` 竞态；发布包与清单同步重建。 |
| **2.0.32**（2026.11.30 列车，[GitHub Release](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.30)） | 共享 core 升至 1.0.3，修复 IWP 双轮审计确认的 12 项代码缺陷（不重译、不改译文产物）：基础设施故障（引擎未运行/断线）与模型输出不合格分流，整批作废而非「保留原文」落盘；取消只在文件边界生效，消除「账本有记录但输出缺失」；cfgxml 回写恢复源 XML 注释；源继承非法 XML 不再误判为输出回归；custom 档 provenance 绑定真实模型名；闸门重试耗尽记录 needs_review 并点名；第二轮补齐 InfrastructureError 连锁缺口（会话词表/启动自检/GUI 线程捕获）与 failed_strings 并发加锁。11 项回归、test_all 全绿、六产品同步重建。 |
| **2.0.30**（2026.11.27 列车） | Hy-MT3 Q4_K_M/Q8_0 双正式档，MT2-1.8B 保持默认基线；8192 上下文与官方采样，Q4/Q8 真实 CUDA 冒烟通过。扫描按真实可译文件/条目/字符估算总体及每路 ETA，多路显示次线性吞吐和显存；同源 A/B Q4 约 1.94×、Q8 约 1.67× MT2。新增 Termbase v3 治理/TBX/TMX、数字型号保真、统一筛选追踪、round-trip/provenance、360 条 LQA 金标与 SARIF/JUnit；词库由 24455 精简到 21581。 |
| **2.0.29**（2026.11.25 列车） | 五合一单仓库归库并首次 GitHub Release（suite-v2026.11.25）：两轮深度审计全修复（未定义名/调用点/只读化/畸形 XML 告警/锁退避/CI 加固/XML 非法字符，见 MONOREPO_DEEP_AUDIT_20261125.md）；wzyddg 解析器来源注释补全；`strip_output_wrappers` 输出外壳剥离（代码栅栏/"译文："前缀/引号包裹）接入单条+批量出口——小模型提示词不可依赖时由代码硬闸门兜底；术语库健康门 10 项回归纳入 CI；测试 34/34 全绿、ruff F821=0、bandit High=0。 |
| **2.0.28** | 小模型交付可靠性修复：纯符号/零变化文本不再生成文件或记账，旧账本按 pipeline + SHA-256 强制迁移；取消/异常/写盘失败均撤销完成记录，生成 ID 定义表按文件事务落盘并补齐中断恢复；终检升级为结构化硬门禁（悬空 ID、占位符损坏、漏译、硬术语次数、语义方向冲突），失败不再显示「全部完成」；补齐严格 token 序列、提示词串入、多语言字段保真和原子替换并发保护。新增 60 项真实解析器/假模型边界回归，21 个测试文件全绿，发布一致性 25/25 |
| 2.0.27 | 术语库交叉一致性审计（新方法，弃用旧脚本）：同源跨类冲突 15 组全部统一（Loners→独行者、Wolf→狼、Cap→帽子、Mama's Beads→妈妈的念珠、Generator→发电机 等）、中文半角标点 1087 条规范化、俄英同源（Мамины бусы 系列）对齐；交叉审计 S1/S4a 归零，两仓四副本同步，测试 20/20 全绿 |
| 2.0.26 | 术语库深度审查与优化：16 个 MOD / 1623 文件 / 64.2 MB 全量词频扫描 + 人工复核，新增「高频硬词」分类 51 条并挂入 canon 层（主产地名格变补位：Зона 主语单数、Припяти/Болотах/Кордоне/Агропроме/Янтаре/Радаре/Юпитере/Лощина 四格变；英文地名、CNPP/ЧАЭС 机组、Lab X-8/10/16/18、固定物品与 UI）；修正 9 处错译（Russian→俄语、НИИ→研究所、Director→主管、Darkscape→幽暗地带、Исполнитель желаний→许愿石、Крота→鼹鼠、Шурупа→螺丝、Стрелка 三格变→史特列洛克，删除 S.T.A.L.K.E.R.→潜行者）；词库 24456→24455（13 分类），本机用户层同步写入 51 条；测试 20/20 全绿 |
| 2.0.25 | aera MOD 审计（188 文件 / 36138 应译条目）+ 人工对照包按 id 全量比对驱动的修复（不做 A/B 开关）：ident 假跳过修复（`_name/_descr/_text/_title` 等 id 后缀豁免，2206 条找回）；强制术语长文阈值（≥600 字符走分段链，1.8B 长文保不住占位符）；上下文串入切片级兜底；字面换行收敛 11 条；CHS 人工对照收割 1932 条入「人工对照」硬层（P1/P2/P4）；口语化提示词锚例（P6）；审计/清单工具口径修正。词库 22524→24456，测试 20/20 全绿，全 MOD 重放零漂移 |
| 2.0.24 | IWP 已翻译产物全量深度审计（186 文件 / 18978 应译条目）驱动的 6 项修复：批量对话路径补齐占位符掩码/还原/数字/粘连/错位校验（P0，实测 `%c[default]→%c[默认]` 等 16 条运行期破坏全部来自该无掩码旁路）；「（原文数字/型号 …）」注记退役（年代误报 38 条清零 + 定向重试 + 裸数字兜底 + 型号数字双注记修复）；短名回显新增定名指令兜底；粘连残词（克里门enko 类）新增确定性闸门；未解析引用报告收紧；汉字间空格收敛。全 MOD 重放零漂移，测试 19/19 全绿 |
| 2.0.23 | 界面选项精简：11 个勾选逐项核对后，5 个「关闭只有坏处」的收编为内部固定开启（引用层/完整补丁/TM-lite/会话词表/高频专名），1 个实验键移出 UI，保留 5 个各挂一行开关后果说明；强制术语/保护专名出厂默认改为开；引用层无文本表自动回退整目录模式（原先警告后终止）；词库 22524 条，测试 18/18 全绿 |
| 2.0.22 | 三轮随机文件测试（678 文件）+ 全 MOD 全文件测试（1600 文件 / 24 万条目）：GAMMA/Gunslinger 软层 13946 条整体退役（逐条语义抽检明确错率约 31%）、硬层子串替换加固（半中半英写出 112→0）、title 长句豁免找回 23 条正文、藏宝点目录豁免找回 679 条、ogg/music 保护收窄、词库内容级修正 13 条、`termbase_lookup` 带引号键 50 条不可达修复；词库 22524 条，测试 16/16 全绿 |
| 2.0.21 | 全库确定性错误清理 14 条 + 垃圾过滤三处口径修正 + 闸门豁免色码内数字 + 专名保护硬层子串替换；词库 36472 |
| 2.0.20 | 多源语料收割（Gunslinger / CoP 官中 / NS2016 / wiki / GAMMA），词库 21065→36323；`termbase_lookup` O(N)→O(1)（3.656→0.125 ms） |
| 2.0.19 | 人工汉化语料收割 1.2 万+ 术语对，NS7 官方译名为权威 |
| 2.0.18 | 出口级换行对齐 + 型号语境窗口放宽 + 品牌词库 |
| 2.0.17 | 新译文复核 3 处修复（调试正则误伤 / 标题误伤 / 占位符闸门兜底） |
| 2.0.16 | st_characters 97 条人物绰号核实收录 + 11 处误译纠正 |
| 2.0.15 及更早 | 见 [`CHANGELOG.md`](CHANGELOG.md) |

### 1.9.x 兼容插件迭代

| 版本 | 摘要 |
|---|---|
| **1.9.29**（2026.12.03 列车） | 同步 core 1.0.4 的并发写文件竞态修复，旧构造签名与数据根兼容不变。 |
| **1.9.29**（2026.11.30 列车，[GitHub Release](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.30)） | 同步 core 1.0.3 双轮 12 项缺陷修复：基础设施故障（引擎未运行/断线）整批作废不落盘、取消只在文件边界生效、cfgxml 恢复源 XML 注释、InfrastructureError 连锁缺口（会话词表/启动自检/GUI 兜底）与 failed_strings 并发加锁；旧构造签名与数据根兼容保持不变。 |
| **1.9.27**（2026.11.27 列车） | 同步 core 1.0.2：完整 round-trip/provenance、Termbase v3、数字型号保真、统一筛选与 21581 条精简词库；旧构造签名和数据根兼容保持不变。 |
| **1.9.26**（2026.11.25 列车） | 纳入五合一单仓库（products/plugin_1_9x），切换共享 `OfflineTranslationJob` 完整作业，保留旧构造签名与数据根闸门；同步 core 1.0.1 全部修复和 `strip_output_wrappers` 出口外壳剥离。旧独立仓库已归档并引导至本库（[Release](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.25)）。 |
| **1.9.25** | 小模型交付可靠性：零变化不落盘、旧账本强制迁移、取消/异常/写盘失败不记完成、生成 ID 事务、终检硬门禁与 54 项交付回归。 |
| 1.9.24 | 同步 2.0.27 术语交叉审计：15 组同源冲突统一、1087 条中文标点规范化。 |
| 1.9.23 | 同步 2.0.26 术语深度审查：51 条高频硬词、9 处错译修正。 |
| 1.9.22 | 同步 2.0.25 aera 审计：ident 假跳过修复、长文分段、上下文兜底、1932 条人工对照术语。 |
| 1.9.21 | 同步 2.0.24 IWP 深审：批量占位符防护、错位检测、保真注记退役、粘连残词闸门。 |
| 1.9.20 | 同步 2.0.23：界面选项精简、引用层无文本表自动回退。 |
| 1.9.19 | 同步 2.0.22：软层退役、子串替换加固、title/藏宝点/ogg 守卫修正、数据根兼容式闸门。 |
| 1.9.18 及更早 | 筛选器同步、全库错误清理、多源语料收割与词库扩充，详见 [`CHANGELOG.md`](CHANGELOG.md)。 |

### Hermes MCP 迭代

| 版本 | 摘要 |
|---|---|
| **1.1.14**（2026.12.03 列车） | 同步 core 1.0.4 的并发写文件竞态修复。 |
| **1.1.14**（2026.11.30 列车，[GitHub Release](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.30)） | 同步 core 1.0.3 双轮 12 项缺陷修复（InfrastructureError 全链捕获、取消文件边界、cfgxml 注释恢复、源继承 XML 误报、provenance 真实模型名、needs_review 点名、并发加锁）。 |
| **1.1.12**（2026.11.27 列车） | 同步 core 1.0.2 的回写校验、溯源、术语策略与筛选追踪；修复带颜色码玩家文本被误判为标识符，管线账本断言升级为 runtime fingerprint。 |
| **1.1.11**（2026.11.25 列车） | 纳入五合一单仓库并删除过渡内核，完整作业改由共享 core 提供。`translate_mod` 异步化，新增 `translation_plan/job_status/job_cancel`、MCP 取消通知、本地令牌控制端点与进度页暂停/继续/停止；无 elicitation 时安全回退 1.8B 单路。进度改用全局分母且运行中封顶 99%，只显示验收译文；排除嵌套旧输出，新增相邻条目污染、人物名一致性、英文碎片终检；端点 429/5xx/断连指数退避，UTF-8 日志，`allowed_roots` 文件边界。旧独立仓库已归档并引导至本库（[Release](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.25)）。 |
| **1.1.10** | 修复中断悬空 ID、零变化输出、占位符损坏、漏译和完成状态误报；增加语义方向、硬术语终检、问题文件重译与旧账本迁移。 |
| 1.1.9 | 修复进度页回归，统一 MCP 主线，清理旧 CLI 支线。 |
| 1.1.8 | 首次调用时同时选择 1.8B/7B 模型与并发路数。 |
| 1.1.7 | 工具行进度、浏览器实时进度页与 MCP 日志通知。 |
| 1.1.6 | 修复管理员权限启动内核导致 Hermes 桌面端连接失败。 |
| 1.1.5 | 单技能安装、禁用危险工具集、加入常驻规则。 |
| 1.1.2 | 安装后自动重启 Hermes，修复 YAML UTF-8 读写。 |
| 1.1.1 | 实时进度板、暂停/继续/停止、断点续译。 |
| 1.0.0 | 独立仓库交付、Hermes 注册与首个 stdio MCP 冒烟测试。 |

### 通用在线 MCP / CLI 迭代

| 版本 | 摘要 |
|---|---|
| **0.3.3**（2026.12.03 列车） | 同步 core 1.0.4 的并发写文件竞态修复。 |
| **0.3.2**（2026.11.30 列车，[GitHub Release](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.30)） | 同步 core 1.0.3 双轮 12 项缺陷修复与发布列车接入。 |
| **0.3.1**（2026.11.27 列车） | 同步 core 1.0.2；项目回写接受 vendor 归一化的裸 `&` 源文，同时保留属性/注释/BOM/换行结构校验与条目溯源。 |
| **0.3.0** | 协议重铸：账本三命令整体退役（pending_entries/apply_batch 移除），换为知识技能薄工具 `plan_translation`/`extract_batch`/`merge_answers`——批次落紧凑 TSV（sid 短哈希，六十四位键零泄露），stdout 只回摘要；plan 内嵌规模熔断（unique>3000 建议引擎、>20000 判定 engine_required）。| 
| **0.2.2** | 批次协议两处关键修正：**同源多键折叠**（同一句在不同场景提示键只须作答一次，答任意键全键生效）与 **stale 清理**（本轮未再问起的旧 pending 键自动出清单，杜绝“循环至零”空转）。0.2.0 接入共享 core 全链（与 2.x 同源判定链/词库直取/运行期掩码/闸门回写/断点账本）、`pending_entries`/`apply_batch` 协议、core 提示词统一与 MCP stdout 隔离。 |
| **0.1.1**（2026.11.25 列车） | 纳入五合一单仓库，同步 core 1.0.1 全部修复与统一发布列车（tag suite-v2026.11.25）。 |
| **0.1.0** | 首个通用版本：OpenAI 兼容 Provider、stdio MCP、CLI、术语/缓存/预算/限流、质量闸门、X-Ray XML 项目任务、断点账本、取消/进度、输出校验与文件安全边界。 |

### 通用翻译技能迭代

| 版本 | 摘要 |
|---|---|
| **0.3.3**（2026.12.03 列车） | 同步 core 1.0.4 的并发写文件竞态修复，核心定译表随包重建。 |
| **0.3.2**（2026.11.30 列车，[GitHub Release](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v2026.11.30)） | 核心定译表随 core 1.0.3 重新生成；同步双轮 12 项缺陷修复。 |
| **0.3.1**（2026.11.27 列车） | 核心定译表随精简词库重新生成；共享 core 升级到 1.0.2，保留 plan/extract/merge 薄命令与规模熔断。 |
| **0.3.0** | 技能回归知识本体：随包 `GLOSSARY-CORE.md`（24455 条主库自动切出~650 条宇宙正字法：地名/阵营/怪物/硬词，约 2.6K token）；工作流三拍 `plan→extract→merge`，AI 不再见请求键/不再读整库/不再逐轮重吐清单；统一性三层执法=核心表(事前)+逐行hint(事中)+merge回填闸门(事后)；plan 报价含模式判定，大 MOD 对话硬翻在第一步被熔断。 |
| **0.2.2** | 发布三连修：0.2.0 包装层白名单漏转发 pending/apply-batch（用户第一步即报错，0.2.1 补齐）；0.2.2 修同源折叠与 stale 清理保证清单收敛。工作流定稿**对话 AI 批量协议**（收集 pending → 平台 AI 作答 → apply-batch → 填充遍，循环至 pending=0）：筛选/直取/掩码/回写全部程序侧完成，模型只答筛后残余、一遍过；SKILL.md 硬护栏改为「禁止本地小模型代答、技能不做 API 编排」（自动 API 需求指向通用在线 MCP 独立包）。 |
| **0.1.2**（未发布） | 护栏版 SKILL.md 重打包，因并入 0.2.0 回收产物。 |
| **0.1.1**（2026.11.25 列车） | 纳入五合一单仓库，同步 core 1.0.1 与统一发布列车（tag suite-v2026.11.25）。 |
| **0.1.0** | 首个通用技能包：平台中立工作流、MCP 优先/CLI 回退、跨平台包装脚本、内置运行时与独立分享包。 |

### 中文语音工坊迭代

| 版本 | 摘要 |
|---|---|
| **0.3.11**（2026.12.04） | 一次收口 CI 与存档加载顺序：① 语音 E2E/增量预览测试的 `numpy` 改为与 `soundfile`/`scipy` 一致的可选依赖守卫，缺件时跳过而非整文件 `ModuleNotFoundError`，修复 CI 全量作业；② bandit 门禁改为仅 High（`-lll`），与步骤名「high severity only」一致，70 条 Medium（B310/B314/B102，均属有意设计）不再误阻断；③ **存档枚举改自然序**：`gamedata.db2` 排在 `db10` 前、`sq_patch_2` 排在 `sq_patch_10` 前，修正高编号存档被低编号反向覆盖；④ 补 `staging=True` 组包清理回归，锁死删索引后重新打包不残留旧音频；⑤ 清理 dist 中 0.3.9 与在线 MCP 0.3.3 旧资产；⑥ **全部发布包行尾归一化**：新增 `tools/normalize.py`，2.x/1.9.x/Hermes/在线 MCP/技能生成器打包与校验统一归一化（文本折 LF、Windows 安装脚本转 CRLF、二进制原样），修复 CI（LF checkout）与本机（CRLF）之间 zip 与清单哈希漂移导致的 Build check 失败；⑦ **`.pyd` 被误忽略**：`.gitignore` 的 `*.py[cod]` 连带忽略 `.pyd` 原生扩展，Hermes 内置运行时 21 个 `.pyd` 未入库，CI checkout 后打包条目缺失；改为 `*.py[co]` 并补入 21 个运行时扩展。在线包与三组件离线完整包同步升 0.3.11。 |
| **0.3.10**（2026.12.04） | CI 门禁与短路径安全边界修复：① 内容指纹用的 SHA-1 统一标注 `usedforsecurity=False`，消除 bandit 高危告警（CI 独立审计作业此前因此长红）；② 多处测试路径断言改为 `resolve()` 归一化比较，修复 Windows 8.3 短路径（CI 的 `RUNNER~1`）下的误报失败。在线包与三组件离线完整包同步升 0.3.10。 |
| **0.3.9**（2026.12.04） | 两项状态一致性修复：① 项目配置（游戏目录/MOD 来源/参考音等）变更后，已完成阶段不再复用旧产物——按阶段快照的 `config_hash` 比对，失配阶段及其下游级联失效重跑，避免结果与当前配置不一致；② 组包改为**镜像当前 `_index.csv`**：已不在索引中的旧条目从 manifest 移除、对应旧音频一并删除，不再把上次生成的旧语音发布进 MOD。另附 WAV RMS/dBFS 换算回归（16/32-bit、单/双声道已知振幅实测精确，锁死正确口径，防止误判近静音）。 |
| **0.3.8**（2026.12.03） | 五项并发/统计修复：① `pack.py` 归档与预览 ZIP 的固定 `<target>.part` 改唯一临时文件 + 原子替换 + Windows 锁退避（与 core 1.0.4 同修法）；② 重编码失败只清理本次新建目标，保留上一次成功音频；③ `upsert_items([])` 显式清空该阶段旧条目；④ 选独立加速组件时无条件把 base 根 `bin/cuda` 加入 DLL 搜索目录（CUDA12 转写 DLL 不再漏）；⑤ 翻译 `translated` 只计成功请求（resumed+completed），质量失败单列 `quality_failed_requests`。含修复后的 core 1.0.4；在线包与三组件离线完整包同步升 0.3.8。 |
| **0.3.7**（2026.12.02） | 全流程 BUG 修复：游戏根空值不再误落进程 CWD；`_index.csv` 原子写；queued 取消不被覆盖；UI 取消/失败不误报完成；组包错误按 TTS 产物状态给出具体原因；6GB/12GB 选档回退到包内实际模型；root 不吞尾空格；输出盘写权限预检；ASR 取消事件透传；`detect_game` 改通用证据模型（任意 MOD/引擎 fork，`C:\GAME` 11 个真实样本全识别）。在线包与三组件离线完整包已同步升 0.3.7。 |
| **0.3.6**（2026.12.02） | 修复启动 BAT 尾反斜杠吞并 `--root`：`%~dp0` 尾斜杠转义闭引号，cmd/CRT 把 `--backend auto --launch` 并入 root，预检报 `OFFLINE_MANIFEST_INVALID`；模板增加显式去尾斜杠。新增 BAT 可执行冒烟门禁并接入 `tools/check.py`，实测 cmd→Python argv 与离线预检均通过。 |
| **0.3.5**（2026.12.02） | 修复离线包启动 BAT 双击无反应：生成器百分号转义残留 （`%%%%I`）导致 cmd 报「此时不应有 %%I。」立即退出，叠加 UTF-8 中文注释/提示与 chcp 行解析错位；模板改为纯 ASCII + CRLF + `%%I`/`%%~fI`。在线包与三组件离线包同步迭代。 |
| **0.3.4**（2026.12.02） | **tkui 原生界面**（零浏览器依赖，tkinter 优先→WebUI 降级；固定端口 51047+自动弹浏览器）；**ASR 防幻听五件套**（condition_on_previous_text=False/低置信丢弃/非语音阈值/压缩比/热词注入）+ 源语言固定下拉；**显存自适应多路**（ASR 按可用显存 1.1GB/路、翻译按 90% 预算硬件最优——6GB 卡 4 路转写 + 7 槽翻译）；**质量失败不中止**（失败行标记跳过，TTS 保原声）；启动器 cd/d 修复（双击闪退）；**断网翻译内置**（llama-server + Hy-MT3-1.8B-Q8_0 走正式 mt3_q8 档）；移除 CUDA13 组件（只用 CUDA12）；在线 worker DLL 路径修复；WebUI 体检报告化 + 进度卡片 + 目录选择器；第二代全量深审计六法。 |
| **0.3.3**（2026.12.01） | **在线插件翻译引擎自动发现**：`discover_llama_server` 按序探测主汉化插件已装引擎（%LOCALAPPDATA%\…\ai_translate\bin\<variant>/）→ 环境变量 → PATH；③页新增引擎路径输入（留空=自动）；离线包翻译改走共享 core 正式 **mt3_q8 档**（hymt3 提示词/官方采样/provenance 全正确——此前 env 直指会绕过档位表）；启动器尾反斜杠转义修复（双击闪退）+ 失败 pause；离线包内置 llama-server + Hy-MT3-1.8B-Q8_0（9.5GB 断网全流程）。 |
| **0.3.2**（2026.11.30） | **TTS 崩溃模式护栏**：Markdown/表情/控制字符清洗（`**加粗**`、`#`、链接语法会被模型朗读）；同字符超长重复折叠（无限循环合成触发器）；CUDA OOM 自动清缓存降级重试一次，失败进批次隔离不阻断；原始文本超 300 字符标记人工复核（自回归长文本跳字/幻觉风险）；转 active 接入发布列车与 GitHub Release。 |
| **0.3.1**（2026.11.30） | 阶段 A/B/C 全量落地并转 active 接入列车：**增量预览 #94/#95**（每 N 个质量通过组发布可跨电脑测试的 Preview MOD+ZIP，失败/近静音隔离、原子替换、versioned 快照、磁盘不足降级）；**高级引擎规则 #97**（fsgame 完整别名/存档头不猜测/IX-Ray addon.init 拓扑排序/本地化包选择/`.xrignore`/MO2 层序，接入发现流程）；**TTS 模型可插拔**（qwen3_tts/command 双适配器，0.6B 基线可换任意权重/引擎）；六页流程真机修复（CUDA 阿里云镜像、安装失败 pip 摘要、UI 默认 Python 走 resolve_python、Python 3.14 无 torch wheel 显式警告、测速全败诊断）；audioop 3.13 兼容层；离线包升级四组件架构（CPU/CUDA12/CUDA13/Vulkan，7.2GB，国内镜像构建）；全量深审六项全新手段（冷启动 158 项全绿/产物解压/自写 AST/契约比对/SQLite 六不变量/哈希交叉）发现并修复 file_count 歧义；CHANGELOG 与验收清单齐备。 |
| **0.3.0**（2026.11.27–11.29） | 六页插件向导与独立 Web UI 首版；NS7 全量实证交付（10,170 组真实合成、21,015 条 OGG、0 失败，真机 GPU 合成/Whisper ASR/OGG 组包全链通过）；双产物架构首次交付（在线插件 + 离线分享包）；两轮深度审计（IWP 独立交叉审 + 真实硬件矩阵探测）。 |
| **0.3.0 之前**（2026.11.26 起） | 产品定位确立（任意用户/任意网络/任意环境/任意硬件，汉语化任意潜行者 MOD，不绑定单一 MOD）；语音链路技术验证（Qwen3-TTS 克隆、faster-whisper ASR、xrkit 解包、WAV→OGG、JSGME 组包与时长红标）。 |

## 2.x 插件功能

- 内置四档本地模型（Hy-MT2-7B Q4_K_M、Hy-MT2-1.8B Q8_0、Hy-MT3-1.8B Q8_0/Q4_K_M），也支持自选任意 GGUF；MT2-1.8B 为默认速度/质量基线，Q8 为推荐替代档，Q4 为速度优先档。
- 四种后端：CPU / CUDA 12.4 / CUDA 13.4 / Vulkan，自动检测硬件并推荐档位。
- 多路翻译按显存（GPU）或内存（CPU）动态生成 1..16 路，每档带显存、相对吞吐与 ETA；扫描后按真实可译文件/条目/字符给出总体时间范围和每路工作份额。
- 八道译后闸门（占位符 / 换行 / 粗口 / 完整性 / 残留源文 / 长度比 / 回显等），收尾输出「提示词体检」遥测。
- 随包术语库 21581 条（13 分类）：canon 4169 / names 4341 / reference 13053 / technical 18；内置只读层 + 用户覆盖层，含技术精确表与软提示层，另有会话词表与 TM-lite 精确复用。2026-11-27 按 17 个真实语料源、316736 条正文使用审计净精简 2874 条，回归必备别名与策略词受永久保护。
- 场景批处理：连续短对话按上下文批量翻译，失败回退逐条；中文去翻译腔后处理。
- 完成账本 + 原子写盘：输入或输出 SHA-256 变化即重译；取消、异常、写盘失败与终检硬失败均不记为完成，生成 ID 定义表与正文按文件保持一致，失败时保留源文供复核。
- 模型与 llama.cpp 运行库不随包分发：自动测速选源、按官方 SHA-256 校验、断点续传、失败换源。
- 跟随宿主：小文本请求走 `api.host.http_*`、中小产物走 `api.host.http_download`、GB 级模型走自建流式管道；UI 回调走 `api.ui.post`，老宿主自动回退，不引入第三方 Python 依赖。

## 2.x 界面说明

插件只在工具集的**一个工具页内**再分页：`① 硬件 / ② 环境 / ③ 模型 / ④ 引擎 / ⑤ 翻译 / ⑥ 术语（可选）`，不额外注册宿主工具页。

![AI 翻译插件界面（翻译进行中）](docs/images/ai_translate_progress.png)

- ⑥ 只放附加提示词与强制术语，不影响前五步；`文件类型` 默认「auto 自动识别全部」。
- ⑤ 翻译页勾选只留真正需取舍的 5 项，每项下挂一行开/关后果说明：
  强制术语（开=词库命中强制回填译名，关=只作软提示）、保护专名/歌名/型号
  （开=整条跳过模型只做子串替换）、只译被引用条目（开=省请求，关=全量更保险）、
  翻译脚本/XML 字面文本（关=脚本里写死的文字不翻）、先预览（试运行不写盘）。
  引用层识别 / 完整补丁 / TM-lite / 会话词表 / 高频专名定译已收编为内部固定
  行为，不再提供开关（关闭只有坏处）。
- 底部进度条常驻：下载按字节推进，翻译按本轮处理文件数推进；旁边两行给出
  `阶段：翻译中 12/87 · configs\items\x.ltx` 与 `已翻译 12 / 87 个文件（14%），条目 345 条`。
  分母是自动识别出的真实可译文件数；扫描时同时显示条目/字符规模、各档时间范围，
  翻译中按实际文件进度更新 ETA。
- `查看日志（弹窗）`：日志不占页面高度；完整日志在
  `%LOCALAPPDATA%\STALKER Localization Toolkit\ai_translate\logs\translate_run.log`。

## 2.x 插件安装

把 `dist/ai_translate_plugin_v2.0.32.zip` 解压到工具集的 `plugins/` 目录：

```text
<工具集目录>\plugins\ai_translate\plugin.py
                          \stalker_translate_core\...
                          \assets\{xray_pkg.zip, stalker_termbase.json,
                                   glossary_builtin.json, THIRD_PARTY_NOTICES.txt}
```

重启工具集后在工具页打开「AI 翻译」。本插件是**目录插件**，入口固定为 `plugin.py`，
目录名 `ai_translate` 即插件 id。

插件包不含模型、运行库、配置与日志；首次运行按硬件选档下载并按官方 SHA-256 校验，
不一致就删除并自动换源。运行数据默认落在：

```text
%LOCALAPPDATA%\STALKER Localization Toolkit\ai_translate\{bin, models, downloads, logs}
```

绿色版：在 `plugin.py` 同目录放一个空的 `portable.txt`，数据改写插件目录；
只读安装位置自动回落 `%LOCALAPPDATA%`。

### Hy-MT3 正式双档

- Q8_0 为推荐替代档，Q4_K_M 为速度/显存优先档；两者均为手动可选，MT2-1.8B 保持默认基线。
- 统一使用 8192 token 质量窗与官方采样：`temperature=0.7 / top_p=0.6 / top_k=20 / repetition_penalty=1.05`，输出上限 4096。
- 同源 10 条（5 英 5 俄、4515 字符）A/B：MT2 25.70s、Q4 13.27s（约 1.94×）、Q8 15.41s（约 1.67×）；三模型硬终检通过。有限样本只用于速度建议，不宣称全面质量领先。
- Q4/Q8 均通过真实 CUDA 启动、33 层上卡、EOS、单句、批量和占位符冒烟；随机 10 文件 × 2 轮保持轮间不重复，不做全量翻译。
- 扫描估时会按真实可译文件/条目/字符给出各档总体及每路 ETA；显存和文本难度变化会影响实际时间。
- 证据：[A/B 报告](audit-reports/MT3_AB_5EN_5RU_20261126.md)、
  [随机两轮](audit-reports/MT3_RANDOM10_2ROUNDS_20261126.json)、
  [正式冒烟](audit-reports/MT3_FORMAL_Q4_Q8_SMOKE_20261126.json)、
  [IWP 估时](audit-reports/MT3_ETA_IWP_20261126.json)。

## 1.9.x 兼容插件

### 功能

- 适用于 **STALKER Localization Toolkit 1.1.0 Hub**，界面为旧版六步骤页。
- 使用同一共享 core 与 21581 条术语库，支持文本 XML、cfgxml、ltx、脚本、引用层、会话词表、TM-lite、占位符/数字/换行/上下文/语义闸门。
- 支持 1.8B/7B 本地模型、CPU/CUDA/Vulkan、动态多路、断点续译和完成账本。
- 1.9.19 起采用兼容式数据根：默认 `%LOCALAPPDATA%`；老用户插件目录已有模型/配置时保持原样，不强制重新下载。

### 安装

1. 解压 `dist/ai_translate_plugin_v1.9.29.zip`。
2. 将包内 `plugins/` 整个覆盖到工具集 1.1.0 目录（与 `STALKER Localization Toolkit 1.1.0.exe` 同级）。
3. 确认结构：

```text
<工具集目录>\plugins\
    ai_translate.py
    stalker_translate_core\
    ai_translate_assets\
        xray_pkg.zip
        stalker_termbase.json
        glossary_builtin.json
        THIRD_PARTY_NOTICES.txt
```

4. 重启工具集，在顶部打开「AI 翻译」。
5. 首次运行选择硬件、后端和模型；模型与 llama.cpp 运行库不随包分发，会按官方 SHA-256 自动下载校验。

## Hermes MCP

### 功能

- 面向 Hermes Agent 的 stdio MCP 插件，工具为 `check_env`、`translation_plan`、`translate_mod`、`job_status`、`job_cancel`、`translate_text`。
- 自动读取 Hermes 本地模型端点与 API Key；支持 1.8B/7B 模型和并发路数选择，不支持弹窗的客户端自动使用 Hy-MT2-1.8B 单路安全默认值。
- `translate_mod` 异步返回 `job_id`；支持 MCP 取消通知、任务取消工具、浏览器暂停/继续/停止、全局进度、日志通知、断点续译、问题文件重译和终检。
- 共享 core 提供完整离线翻译作业、术语资产与 X-Ray 解析器；不包含过渡内核。

### 安装

1. 解压 `dist/stalker-translate-MCP-1.1.14.zip`。
2. Windows 双击 `install-plugin.cmd`；安装器会复制插件、启用工具、安装技能并尝试重启 Hermes。
3. 完全退出并重新打开 Hermes，确认工具列表出现 `check_env`、`translation_plan`、`translate_mod`、`job_status`、`job_cancel`、`translate_text`。
4. 不需要单独安装 Python 或模型，包内带便携 Python；模型端点由 Hermes 管理。

手动安装：把解压目录复制到 `<HermesHome>\plugins\stalker-translate`，在 Hermes `config.yaml` 的 `plugins.enabled` 中加入 `stalker-translate`，然后完全退出并重启 Hermes。
安装器会关闭当前 profile 的 `terminal/file/browser/code_execution/computer_use` 工具集；需要恢复时删除 `config.yaml` 中 `agent.disabled_toolsets` 对应项及 `SOUL.md` 的标记段。

## 通用在线 MCP / CLI

### 功能

- 适用于任何支持 **MCP stdio** 的客户端，也提供独立 CLI。
- 第一版支持 OpenAI 兼容 Chat Completions；不绑定具体云厂商。
- MCP 工具：`check_env`、`scan_project`、`translate_text`、`translate_project`、`job_status`、`job_cancel`、`validate_output`、`glossary_lookup`。
- CLI 命令：`check`、`scan`、`translate-text`、`translate`、`status`、`cancel`、`validate`、`glossary`、`serve`。
- 支持术语直取、SQLite 缓存、RPM/TPM 限流、token/费用预算、占位符/换行/中文/回显闸门、元数据审计、X-Ray XML 断点任务与输出校验。
- 密钥只从环境变量读取；文件访问受 `allowed_roots`、realpath、防覆写与大小/数量限制。

### 安装与配置

1. 解压 `dist/stalker-translate-online-MCP-0.3.4.zip`，要求 Python 3.11+。
2. 复制 `config.example.json` 为 `config.json`，填写：

```json
{
  "base_url": "http://127.0.0.1:8080/v1",
  "model": "your-model-name",
  "api_key_env": "STALKER_TRANSLATE_API_KEY",
  "allowed_roots": ["/absolute/path/to/mods"],
  "max_concurrency": 4,
  "rpm": 60,
  "tpm": 120000
}
```

将 `base_url`、`model` 和 `allowed_roots` 换成你的在线服务与本地 MOD 路径。

3. 设置密钥环境变量（不要写进配置文件）：

```powershell
$env:STALKER_TRANSLATE_API_KEY = "你的密钥"
python cli.py --config config.json check
python cli.py --config config.json scan "D:\mods\你的MOD"
python cli.py --config config.json translate "D:\mods\你的MOD"
```

4. MCP 客户端配置使用：

```json
{
  "mcpServers": {
    "stalker-translate-online": {
      "type": "stdio",
      "command": "python",
      "args": ["/absolute/path/to/server.py"],
      "env": {
        "STALKER_TRANSLATE_CONFIG": "/absolute/path/to/config.json",
        "STALKER_TRANSLATE_API_KEY": "你的密钥"
      }
    }
  }
}
```

## 通用翻译技能

### 功能

- 平台中立的技能说明与跨平台 Python 包装脚本。
- 平台支持 MCP 时直接调用在线 MCP 工具；不支持 MCP 时自动回退包内 CLI。
- 内置在线 MCP/CLI、共享 core 与术语资产，无需另行安装运行时。
- 提供检查、扫描、整目录翻译、单段翻译、校验、术语查询的标准工作流。

### 安装

1. 解压 `dist/stalker-translate-skill-0.3.3.zip`。
2. 将整个目录放入所用平台的技能目录（不同平台路径不同）。
3. 编辑包内 `runtime/config.example.json` 并保存为 `runtime/config.json`，配置 Provider、模型、`allowed_roots` 和密钥环境变量。
4. 直接使用技能，或运行：

```text
python scripts/stalker_translate.py --config runtime/config.json check
python scripts/stalker_translate.py --config runtime/config.json translate-text "Привет, сталкер."
python scripts/stalker_translate.py --config runtime/config.json translate "<MOD目录>"
```

脚本会依次查找 `STALKER_TRANSLATE_ONLINE_CLI`、已安装 CLI、技能包内置 runtime 和源码树 CLI。

## 中文语音工坊

- 第六成员 [`products/zh_voice/manifest.json`](products/zh_voice/manifest.json)，版本 0.3.11，状态 **active**（已接入统一发布列车 suite-v1.0.0，GitHub Release 已发布；含 core 1.0.4、并发/统计五修、状态一致性两修、CI 收口与存档自然序修复）；单一源码为 `plugins/zh_voice/` 与 `core/stalker_voice_core/`。158 项测试 + 冷启动环境验证 + 全量深审六项手段通过；真机听感与第二 MOD 验收持续推进。

- 交付边界：**插件形态全程在线**，只提供多源测速与下载，不内置 runtime/模型；**独立分享包全程离线**，三组件架构（offline-base CPU 运行时 + offline-cuda12 加速组件 + offline-vulkan 翻译后端），离线启动器按任意用户真实硬件自动选后端（cuda12→vulkan→cpu），缺件明确 blocked 不伪造加速。
- 目标：以俄/英/乌原声为样本克隆音色，生成汉语语音并回写游戏语音树——面向任意 X-Ray/IX-Ray MOD，不绑定单一 MOD，不以开发机硬件为参考。
- 已实现六页插件向导（环境/依赖/模型/解包台词/TTS/组包）、独立本地 Web UI（`python -m stalker_voice_core.webui`）、worker 心跳/取消、xrkit 解包、ASR 台词 manifest、Qwen3-TTS/命令合成、WAV→OGG、JSGME 组包与时长红标、**增量预览**（每 N 个质量通过组发布可跨电脑测试的 Preview MOD+ZIP，失败/近静音条目不进预览）。
- **TTS 模型可插拔**：UI 可切换 qwen3_tts/command 适配器，本机基线 0.6B 仅是低门槛默认，硬件更好的用户可指向更大权重或接任意本地 TTS 引擎；设备/精度均可指定。
- 环境扫描、pip 多源、CUDA PyTorch 三档（cu126/cu128/cu130，阿里云镜像优先）、Qwen/Whisper 模型 7 源测速下载均已接入；测速只排序，失败源仍逐个回退；安装失败带 pip 输出摘要可定位根因（如 Python 3.14 无 torch wheel 的显式警告）。依赖安装固定 `av<19`。
- **Python 版本边界**：产品按 Python 3.12 设计。Python 3.13+ 需 `audioop-lts`（产品内置兼容层自动处理）；语音链路另需 `numpy`、`soundfile`、`scipy`。缺任一项时 worker 会以明确错误码报告，不会伪造成功。
- **断网翻译内置**：包内含 llama-server 引擎（CUDA）与 Hy-MT3-1.8B-Q8_0 翻译模型，ASR→翻译→合成→组包全流程零联网；双击启动器自动发现两者。
- NS7 全量实证：10,170 组真实合成、21,015 条 OGG、0 失败、双产物哈希独立核实；高级引擎规则六项边界（fsgame 完整别名顺序/存档头/IX-Ray addon.init 拓扑排序/本地化包选择/`.xrignore`/MO2 层序）已实现并接入发现流程。
- 两个产物已分离：在线插件代码包 [`dist/zh_voice_plugin_0.3.11.zip`](dist/zh_voice_plugin_0.3.11.zip)（约 1.2MB，不含 runtime/模型）；完全离线包 `dist/zh_voice_offline_full_0.3.11.zip`（约 8.2GB，SHA256 见旁车 `.sha256`，三组件 CPU/CUDA12/Vulkan + 断网翻译引擎与模型 + tkui 原生界面；超 GitHub 单文件上限，走网盘/直接拷贝分发）。

### 功能

- **六页向导**：①环境与 worker（自动扫描 Python/GPU/显存/磁盘/依赖/模型，worker Python 校验与 3.14 警告）→ ②依赖（CUDA torch 三档自动安装，多源回退，失败带 pip 摘要）→ ③模型（Qwen3-TTS/Whisper 7 源测速下载 + 翻译模型档位）→ ④解包/台词（体检→扫描语音→xrkit 解包→Whisper ASR 台词表→共享运行时翻译）→ ⑤合成（按角色参考音克隆，增量预览）→ ⑥组包（WAV→OGG、JSGME 组包、全量验收、ZIP+SHA-256）。
- **增量预览**：合成中每 20/50/100/200 组质量通过条目自动发布可跨电脑测试的 Preview MOD+ZIP；失败/近静音条目不进预览；原子替换 + versioned 快照。
- **TTS 可插拔**：qwen3_tts（0.6B 基线）与 command 适配器（接任意本地 TTS 引擎如 GPT-SoVITS）；设备/精度可指定。
- **TTS 崩溃护栏**：Markdown/表情/控制字符清洗、同字符重复折叠（防无限循环合成）、CUDA OOM 自动清缓存降级重试、超长文本人工复核。
- **高级引擎规则**：fsgame 完整别名层序、存档头 entry_point（不猜测）、IX-Ray addon.init 依赖拓扑排序、本地化包按语言选择、`.xrignore` 排除、MO2 层序。

### 安装

> **任意 MOD 的语音在哪、包怎么解、汉语化怎么挂载**——完整图文流程见
> [`docs/VOICE_MOD_GUIDE.md`](docs/VOICE_MOD_GUIDE.md)（语音位置与分层覆盖 /
> 六种 MOD 包形态解法 / JSGME 挂载与层序 / 时长红标 / 常见问题）。

- **在线插件**（需网络，全程在线下载依赖与模型）：
  1. 从 [Releases](https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x/releases/tag/suite-v1.0.0) 下载 `zh_voice_plugin_0.3.11.zip`；
  2. 解压到宿主工具集 `plugins/` 目录，重启工具集；
  3. 按①→⑥页顺序执行；worker Python 请填 Python 3.12/3.13 的 `python.exe`（3.14 暂无 torch wheel）。
- **完全离线包**（任意网络/硬件，解压即用零联网）：
  1. 获取 `zh_voice_offline_full_0.3.11.zip`（约 8.2GB，SHA-256 见旁车 `.sha256`；超 GitHub 上限走网盘分发）；
  2. 解压到任意目录（支持中文/空格路径），双击 `启动语音工坊.bat`；
  3. 启动器按本机硬件自动选后端（CUDA12→Vulkan→CPU），无 N 卡回退 CPU 依然完整可用。


## 接入平台插件管理（注册表 / 检查更新 / 一键安装）

平台插件管理器只认一份线上注册表
（`ALittleHuman/STALKER-Localization-Toolkit-2.x-Network-Plugin/main/plugins.json`）。
联网能力自 BETA.249 起已内置于平台，不需要额外的「联网插件」。
**本插件条目尚未写入该注册表**，因此仅有平台的用户在插件管理里搜不到；打通三步：

```powershell
# 1) 改版本号 + 重建 zip/清单 + 打印可直接粘贴的注册表条目
python tools/release_plugin.py 2.0.32
# 2) 把安装包传成 GitHub Release 资产（tag = v<版本号>）
gh release create v2.0.32 dist/ai_translate_plugin_v2.0.32_install.zip --title "ai_translate 2.0.32"
# 3) 把第 1 步打印的条目追加进注册表 plugins 数组（需要该仓库写权限）
```

之后用户流程：平台 → 插件管理 → 检查插件更新 → 选中 ai_translate →
「现在下载并安装」→ 重启工具集。字段含义与已知限制见
[`docs/PLUGIN_REGISTRY.md`](docs/PLUGIN_REGISTRY.md)。

## 仓库结构

| 路径 | 说明 |
|---|---|
| `core/stalker_translate_core/` | 共享翻译核心：领域对象、端口、术语、资产、流水线指纹 |
| `assets/` | 唯一资产源：术语库、内置 glossary、X-Ray 解析器、来源声明 |
| `plugins/ai_translate/plugin.py` | 2.x 宿主适配器；`stalker_translate_core/` 为构建时 vendored 镜像 |
| `plugins/ai_translate/assets/` | 2.x 发布兼容镜像，由根 `assets/` 自动同步 |
| `products/` | 1.9.x、Hermes MCP、通用在线 MCP、zh_voice 的产品入口与 manifest |
| `plugins/zh_voice/` / `core/stalker_voice_core/` | 中文语音工坊单一源码：宿主壳与独立 worker 内核 |
| `skills/stalker-translate/` | 通用技能入口与 manifest |
| `versions.json` / `compatibility.json` | 产品版本与兼容矩阵 |
| `dist/stalker-translate-skill-0.3.3.zip` | 通用在线翻译技能包（含跨平台脚本与内置运行时） |
| `dist/stalker-translate-skill-0.3.3.manifest.json` | 技能说明/包装脚本/运行时/资产哈希清单 |
| `dist/stalker-translate-online-MCP-0.3.4.zip` | 通用在线 MCP/CLI 独立包（OpenAI 兼容、stdio、共享全链） |
| `dist/stalker-translate-online-MCP-0.3.4.manifest.json` | 在线 MCP/CLI server/core/资产哈希清单 |
| `dist/stalker-translate-MCP-1.1.14.zip` | Hermes MCP 独立分享包（含便携 Python、core、资产、技能） |
| `dist/stalker-translate-MCP-1.1.14.manifest.json` | Hermes MCP server/core/资产哈希清单（无过渡管线） |
| `dist/ai_translate_plugin_v1.9.29.zip` | 1.9.x 兼容插件独立分享包 |
| `dist/ai_translate_plugin_v1.9.29.manifest.json` | 1.9.x 入口/core/资产/包哈希清单 |
| `dist/ai_translate_plugin_v2.0.32.zip` | 可直接分发的 2.x 插件包 |
| `dist/ai_translate_plugin_v2.0.32_install.zip` | 平台安装包（顶层 `ai_translate/`） |
| `dist/zh_voice_plugin_0.3.11.zip` / `.manifest.json` | 中文语音工坊在线插件包与发布清单 |
| `dist/zh_voice_offline_full_0.3.11.zip` | 语音工坊完全离线包（三组件 CPU/CUDA12/Vulkan，外部分发，不入库） |
| `RELEASE_MANIFEST.md` / `release_manifest.json` | 发布清单（版本、哈希、一致性核对） |
| `CHANGELOG.md` | 各版本完整修复明细与证据 |
| `corpus/` | 收割用双语语料与退役软层留档（不随发布包分发） |
| `audit-reports/` | 审计报告与测试原始输出（可复跑核对） |
| `tests/` | 契约 / 功能回归 / 各版本专项 / 分享包一致性测试，`fake_host.py` 为严格宿主假件 |
| `tools/build.py` | 统一构建入口；六个 active 产品分别生成独立分享包 |
| `tools/release.py` | 统一发布列车：构建、总清单、哈希校验、本地 tag |
| `release_train.json` / `RELEASE_TRAIN.md` | 六产品版本、资产 SHA-256、兼容矩阵与旧仓库切换说明 |
| `tools/check.py` | 结构、版本、入口、core/资产镜像哈希门禁 |
| `tools/test_all.py` | 共享 core + 当前 active 产品回归 |
| `tools/sync_core.py` / `tools/sync_assets.py` | 把根 core/assets 同步到产品 vendored 镜像 |
| `tools/gen_release_manifest.py` | 重建 2.x zip 与清单，可做漂移门禁 |
| `tools/release_plugin.py` | 发版助手：改版本号 → 重建包 → 打印注册表条目 |
| `tools/test_random20_per_mod.py` | 每 MOD 随机 N 文件（或 `all` 全量）判定链重放测试，只读 |
| `tools/audit_termbase_full.py` | 词库全量深度审计（结构/质量/译文/软层/硬层/性能六层） |
| `tools/audit_iwp_full.py` | 已翻译产物全量深度审计（判定链复用插件本体，切片×条目双粒度） |
| `tools/harvest_untranslated_terms.py` | 从未译/残留审计收割待补译专名候选（只出报告不写词库） |
| `docs/PLUGIN_REGISTRY.md` | 接入平台插件管理说明 |
| `THIRD_PARTY_NOTICES.md` | 第三方来源、许可状态与致谢 |
| `.github/workflows/ci.yml` | CI：全量测试 + 发布清单门禁 |

## 版本与校验

- 2.x 插件版本：`ai_translate 2.0.32`　宿主插件 API：`1`
- 2.x 入口 SHA-256：`25ba3336b1e566cf5a062940ec8ca976d931f3ea5da907a61edd427738a9bf2a`
- 2.x 发布 zip SHA-256：`1e4804c9c4a76874479b02a93f577f6a3d9afd148bd6c24a1e7fecd9dd6e9c9b`
- 2.x 平台安装包 SHA-256：`979bebc71b3868e5ccfb084dd70bfa36833d9235c9a63098d6b912a475630966`
- 1.9.x 插件版本：`ai_translate 1.9.29`
- 1.9.x 入口 SHA-256：`d0cc7364dfc9dfd146b9ef412d86779c2011b5079cbfaf8a55ab91eda04a79bd`
- 1.9.x 发布 zip SHA-256：`b33c2cfa281c48624b0e37cee7d7a14302c10b061de726e10cadbc14078e0ac9`
- Hermes MCP 版本：`1.1.14`
- Hermes MCP server SHA-256：`e7935703d1da2e2ee568506fda7630b9ef2635928893242e28971e826b7db523`
- Hermes MCP 发布 zip SHA-256：`c407181d87c1a4c40ac27cfac47608b567adda1bcfbc4c2f63b95c3a80aa4639`
- 通用在线 MCP 版本：`0.3.4`
- 在线 MCP server SHA-256：`7231f74c7ce8db8ba2716f2b47d4de4e2507f3c5f0f29e7227c367c8d2ee3756`
- 在线 CLI SHA-256：`b5d47a4b8f872a3faee2c65f7636ed4e6e92736bb61806e24f586e7768687f66`
- 在线 MCP/CLI 发布 zip SHA-256：`4a1aeafcc65073c6481d4732a8b61f0c6ba2b3d7ea7a02b69bea589c537a3014`
- 在线翻译技能版本：`0.3.3`
- 中文语音工坊版本：`0.3.11`，**active**（已接入发布列车 suite-v1.0.0）
- 在线语音插件包 SHA-256：`f193c4f9a66bc4b4bb6fd4623dd1060dd17b8523f906c275e2aa4a816a5d31ac`
- 完全离线语音包 SHA-256：`0771cdd448758e05ecee3aa6cd6a40fc77f1b0745f938a5140c1934ba781323e`（0.3.11，三组件 46867 文件，含 core 1.0.4、并发/统计五修、状态一致性两修、CI 收口与存档自然序；启动 BAT 冒烟与离线预检 ready 均通过）
- 技能说明 SHA-256：`68c4d257d943a6c6ed40b1aa0c6fda72cb6bf8e9da26372d2ae4277c165ad27e`
- 技能核心定译表 SHA-256：`9329c9c5551496d32709956f0b18bd9889f56ad0095236a3c212a180a274dd17`
- 技能包装脚本 SHA-256：`25eb5522ac29a86ce2bbef9bef30409d49a3a7f479707811ca006984452e807e`
- 技能发布 zip SHA-256：`dc60c5b91f9fc4d8ab40572dcb0dbe7f9c48554997968ac8be691159344c0722`
- 术语规模：两张 JSON 各 **21581** 条、13 个分类、条目数一致；canon 4169 /
  names 4341 / reference 13053 / technical 18。使用审计与回滚备份见
  [`TERMBASE_COMPACTION_20261126.json`](audit-reports/TERMBASE_COMPACTION_20261126.json)。
- 下载链路官方哈希：llama.cpp `b11612` 的 6 个 Windows 包 + 4 个 HuggingFace 模型。

```powershell
Get-FileHash 'dist\ai_translate_plugin_v2.0.32.zip' -Algorithm SHA256
Get-FileHash 'dist\ai_translate_plugin_v1.9.29.zip' -Algorithm SHA256
Get-FileHash 'dist\stalker-translate-MCP-1.1.14.zip' -Algorithm SHA256
Get-FileHash 'dist\stalker-translate-online-MCP-0.3.4.zip' -Algorithm SHA256
Get-FileHash 'dist\stalker-translate-skill-0.3.3.zip' -Algorithm SHA256
Get-FileHash 'dist\zh_voice_plugin_0.3.11.zip' -Algorithm SHA256
Get-FileHash 'dist\zh_voice_offline_full_0.3.11.zip' -Algorithm SHA256
```

完整核对结果见 [`RELEASE_MANIFEST.md`](RELEASE_MANIFEST.md)。

## 开发与测试

```powershell
python tests/test_core_contracts.py       # 共享 core 契约
python tests/test_monorepo_layout.py      # 结构、版本、镜像哈希
python tests/test_zh_voice_shell.py        # 语音 worker/插件全链路
python tools/build_voice_plugin.py --output dist/zh_voice_plugin_0.3.11.zip  # 在线插件代码包
python tools/build_voice_offline.py --python-runtime <Python根> --worker-env <语音venv> --models <模型根> --bin <bin目录> --xrkit <xrkit目录> --output dist/zh_voice_offline_full_0.3.11.zip
python tools/check.py                     # Monorepo 总门禁
python tools/test_all.py                  # core + 当前 active 产品回归
python tests/test_1_9x_core_adapter.py    # 1.9.x 适配器与独立包
python tests/test_mcp_hermes_core_adapter.py # Hermes MCP 共享 core + stdio 全流程
python tests/test_online_service.py        # 在线 Provider/缓存/预算/质量
python tests/test_online_jobs.py           # 在线项目任务/断点/校验
python tests/test_online_mcp_cli.py        # 在线 MCP stdio + CLI + 独立包
python tests/test_skill.py                 # 通用技能包 + 跨平台包装脚本
python tests/test_release_train.py         # 六产品发布列车清单与哈希
python tools/build.py --product plugin_2x # 同步 core/assets 并重建 2.x 包
python tools/build.py --product plugin_1_9x   # 重建 1.9.x 独立包
python tools/build.py --product mcp_hermes    # 重建 Hermes MCP 独立包
python tools/build.py --product mcp_online    # 重建通用在线 MCP/CLI 独立包
python tools/build.py --product skill         # 重建通用翻译技能包
python tools/build.py --product all --check   # 校验全部 active 产品
python tools/release.py --check               # 校验六产品发布列车
python tools/test_random20_per_mod.py "" 0 "" all   # 全 MOD 全文件判定链重放
```

当前全量：30 个测试文件全绿（共享 core 12、Monorepo 结构 9、1.9.x 适配器 2、
Hermes MCP 适配器 1、在线服务 6、在线项目任务 2、在线 MCP/CLI 全流程 1、
技能包 1、发布列车 3、契约 67、功能回归 358、动态多路 42、提示词规则 46、
页签与宿主门面 34、分享包 30、2.0.28 交付闸门 60、2.0.24 专项 27、
2.0.25 专项 24，及各版本专项）；六个 active 产品构建门禁全部通过，2.x 发布一致性 25/25。
1.9.x 另用原仓库 10 个功能测试文件在新包临时仓库中全量回归通过。
2.0.28 新测试使用真实 X-Ray 解析器与临时文件，只在模型/宿主边界 programmable fake；
覆盖零变化输出、旧账本迁移、取消与写盘失败、生成 ID 事务、终检假绿、token 序列、
提示词串入、多语言字段、术语精确直取、同尺寸输出篡改、损坏定义表恢复和并发互斥。
测试统一 `sys.dont_write_bytecode = True`，不会把 `.pyc` 写进随包目录。

## 许可

本仓库自身代码按 **GPL-3.0** 分发，见 [`LICENSE`](LICENSE)。
第三方来源与许可状态见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)：
X-Ray 解析器参考 wzyddg/stalker_auto-trans-tool_remake（上游未声明许可证，版权归原作者）；
llama.cpp（MIT）与 Hy-MT 模型（Apache-2.0）均不随仓库分发；
术语库条目收割自 NS 汉化补丁（权威源）、GAMMA 汉化组、Gunslinger 人工汉化、
CoP 官方中文、ANTHOLOGY 汉化整合包与 bilibili wiki（均未声明开源许可证，只保留署名）。
该 GPL-3.0 许可不改变上述第三方组件的版权与授权状态。
