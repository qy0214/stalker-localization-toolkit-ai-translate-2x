# 全量深度审计报告（2026-11-30，全新手段六项）

本审计**不使用任何既有工具**（test_all/check/release 门禁、ruff/bandit、既有
审计报告全部不用），六项手段全部为新写的独立工具或全新视角，发现并修复
1 个真实缺陷、1 个语义歧义，其余全项通过。

## ① 冷启动环境验证（最接近任意用户）

新 Python 3.12 venv + 腾讯镜像只装产品声明依赖（torch/soundfile/scipy/numpy/
librosa/faster-whisper/qwen-tts/av），**零其它环境假设**跑全部语音测试：
**158 项全绿**（33.7s）。产物声明的依赖清单自洽，无隐藏依赖。

## ② 双产物用户视角独立验证

插件包解压到隔离目录（只依赖包内文件）：结构符合宿主插件目录约定
（`zh_voice/` 内 manifest+plugin.py+stalker_voice_core），全部 .py 在宿主
Python 3.13 语法兼容编译通过。
离线包抽查 7 项全 OK：启动器 bat（UTF-8 可用）、runtime/python.exe、双模型、
三加速组件 payload、base 无 NVIDIA 库混入、base torch 确认 CPU 版（+cu 后缀
核验）。

## ③ 自写 AST 深度分析器（107 个 .py 全扫）

- **bare except = 0**；broad `except Exception` 191 处（28 处静默 pass——
  抽样复核均为 UI/worker 线程纪律设计，有日志或 ui_call 保护，合理）。
- **shell=True 全库零出现**——26 处子进程调用全部列表参数，无 shell 注入面。
- eval/exec 高危 8 处逐个复核：vendor.py 的 compile/exec 是**固定 vendored
  zip**（THIRD_PARTY_NOTICES 署名）的内嵌源加载，非运行时用户输入；
  extract.py `__import__` 为延迟导入 vendored 引擎；其余在开发工具。全部合规。
- 无 pickle 反序列化、无 os.system/popen。

## ④ UI-后端契约比对（自写正则交叉）

worker 支持的 18 种任务 kind 全量枚举；webui 发起 7 种、插件发起 13 种——
**全部被 worker 支持，零未定义调用**。TTS payload 键（plugin/webui 发出 vs
worker 消费）零错位。

## ⑤ SQLite 状态一致性（SQL 直查不变量）

真实项目库走完整生命周期（create→init_stages→claim→complete × 22 阶段）后
直查：0 孤儿 stage、0 非 done、阶段序与 STAGE_ORDER 一致、config_hash 自算
自洽、快照计数=版本号、事件时间线单调。**六不变量全过**。

## ⑥ 数据流哈希交叉（不信任清单，全部自算）

- 插件包旁车 SHA-256 自算一致 ✓
- 离线包旁车 SHA-256 自算一致 ✓
- **发现缺陷：插件包 PLUGIN_PACKAGE_MANIFEST 声明 68 文件、zip 实际 69 条目**
  ——打包器把清单自身也写入但 file_count 只数载荷。无宿主消费者校验该字段
  （低风险），仍按最诚实语义修复：file_count 含清单自身，重建后声明 69 =
  实际 69，自洽 ✓。

## 结论与遗留

- 产品代码质量结论：依赖声明自洽、无注入面、无未定义调用、状态机一致、
  哈希链完整。**全部六项手段通过，1 缺陷 1 歧义当轮修复。**
- 遗留观察（不阻塞）：broad except 191 处属设计纪律，若未来重构可逐步收紧
  为窄异常；AST 分析器沉淀为 `tools/audit_deep_ast.py` 可重复运行。
