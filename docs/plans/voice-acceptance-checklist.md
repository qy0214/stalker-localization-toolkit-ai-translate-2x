# 语音工坊真机验收清单（pending → active 发布门）

对应计划 #90/#91/#93/#92/#62 与产品方案 §15 发布闸门。自动化探测用
`python tools/voice_hw_matrix.py`（输出 `audit-reports/VOICE_HW_MATRIX.json`）；
本清单覆盖自动化无法替代的**真机/听感**步骤，逐项通过后产品才可转 active。

## 前置状态（已达成）

- [x] NS7 全量包：21,015 OGG，SHA256 `b8e1b9…`（独立核实）
- [x] 双产物哈希一致；无 GPU 十阶段 E2E 通过（89 项语音回归）
- [x] 增量预览 #94/#95 已实现并通过 8 项专项回归
- [x] 高级引擎规则 #97 六项边界实现并通过 12 项回归
- [x] GPU 已释放（NS7 TTS 完成）

## E.1 CPU 断网验收（#90）

- [ ] 干净 Windows 环境（或防火墙全阻断 VM）解压 offline-base
- [ ] 完全断网下完整跑通 discover→preflight→extract→index→text→translate→tts→pack→validate→archive
- [ ] 路径含中文、空格、非系统盘各一次
- [ ] 无管理员权限完成全流程
- [ ] 离线包内 Python/torch/CUDA/ffmpeg/xrkit/JSGME/模型全部来自包内相对路径（用 procmon 或移除系统 PATH 复验）

## E.2 GPU 矩阵（#91，串行执行）

- [ ] CUDA 12.4：真实 Qwen3-TTS + Whisper 加载，确认 GPU offload（非 CPU 回退）
- [ ] CUDA 13（驱动满足时）：同上
- [ ] Vulkan（AMD/Intel 或 software fallback）：加载成功或明确 blocked
- [ ] 显存分档：4GB / 6GB / 8GB+ 各记录峰值显存与降级行为
- [ ] 每档记录：加载耗时、首条合成延迟、每批吞吐、显存峰值

## E.3 长任务稳定性（#93）

- [ ] ≥3 小时连续 TTS（可用大 MOD 台词子集），无内存泄漏/句柄泄漏
- [ ] 中途 kill worker 后 project_resume 恢复，不重复编码已完成条目
- [ ] 失败条目自动重试后 failed=0 或进入明确的 needs_review 清单
- [ ] 断电/崩溃注入：SQLite WAL 恢复，无半成品 MOD 发布

## E.4 NS7 真机听感（#62 前半）

- [ ] JSGME 启用 `ZH_Voice_NS7_Full`，游戏内单 NPC（建议 Wolf）对话全程可听
- [ ] 音量与原声一致（无爆音/削波/忽大忽小）
- [ ] 音色与角色匹配（参考音选择正确，无张冠李戴）
- [ ] 41 条数字差异逐条试听复核：时长比 >1.5 的条目确认无音调失真
- [ ] 启用/停用切换后原声完整恢复
- [ ] 抽 20 条试听记录听感评分与问题清单（附 sound 路径）

## E.5 第二 MOD 全流程（#92）

- [ ] 选与 NS7 不同结构的 MOD（优先 Anomaly 或 CryRay）
- [ ] 完整跑十阶段（含增量预览：每 100 组检查 MODS 出现 Preview）
- [ ] 分层覆盖：来源链可追溯，同 logical path 只保留 winner
- [ ] 最终 0 缺包、0 不可解码、0 近静音、0 多余输出、0 未解释失败

## E.6 发布门（F）

- [ ] 双产物清单、哈希、许可文件完整（含第三方署名）
- [ ] 0 关键缺陷（来自本轮全部测试与真机记录）
- [ ] `tools/test_all.py` 全绿、check/build/release 门禁全过
- [ ] 用户明确批准后：版本迭代、CHANGELOG、manifest pending→active

## 执行方式

1. 先跑 `python tools/voice_hw_matrix.py` 确认硬件/依赖/离线包状态。
2. 按 E.1→E.2→E.3 顺序串行（GPU 不并行）。
3. E.4/E.5 需要真实游戏与 JSGME，逐项勾选并记录证据
   （截图/录音/JSON 报告存 `audit-reports/`）。
4. 全部勾选后由用户确认，才执行 E.6 的版本迭代与发布。
