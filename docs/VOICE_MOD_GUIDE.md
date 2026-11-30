# 语音工坊：任意 MOD 语音处理全流程指南

面向使用语音工坊（在线插件 / 完全离线包）处理**任意 X-Ray / IX-Ray 系 MOD** 的用户。
本文所有行为均对应工坊实际实现（`discovery.py` / `detect.py` / `extract.py` /
`engine_rules.py` / `pack.py`），不依赖特定 MOD。

## 一、总览：一条流水线

```text
MOD 包（任意形态）
   ↓ ①体检：识别游戏与 MOD 来源、JSGME 状态
   ↓ ②扫描语音：递归枚举全部 .ogg/.wav，分层覆盖取最终胜出者，内容去重
   ↓ ③解包：db/xdb 存档走 xrkit 解包到 VOICE_SRC（游戏根目录只读）
   ↓ ④台词：Whisper ASR 转写 → 共享运行时翻译成中文（质量闸门）
   ↓ ⑤合成：按角色参考音克隆音色，批量 TTS（支持增量预览）
   ↓ ⑥组包：WAV→OGG、按原路径写入 MODS/ZH_Voice_<名>/、验收、ZIP
   ↓ JSGME 启用 → 进入游戏生效
```

## 二、MOD 的语音文件在哪里？——不用找，工坊自动扫

X-Ray 系 MOD 的语音约定统一为：**游戏/MOD 的 `gamedata/` 目录下的一切
`.ogg` 与 `.wav` 文件**。常见落点包括（不同 MOD 命名习惯不同，但都在
`gamedata` 之下）：

- `gamedata/sounds/…`（主语音树，含 `voice/`、`dialogs/`、`ambient/` 等子树）
- `gamedata/voice/…`（部分 MOD 直接放 voice 树）
- `gamedata/scripts/` 里引用的任意音频路径

工坊②页扫描时**递归枚举 gamedata 下全部 `.ogg`/`.wav`**（`AUDIO_EXTENSIONS`），
按来源分层覆盖后输出语音清单——您不需要手动指定任何目录，也不需要知道
MOD 作者把文件放在哪。

来源优先级（决定"谁的文件是最终生效版本"，从低到高）：

| 优先级 | 来源 | 说明 |
|---|---|---|
| 0 | base | 游戏本体（gamedata.sq_base / 原版存档） |
| 10 | patch | 官方补丁存档 |
| 20 | gamedata / mod | 展开的 gamedata 目录 / zip·7z 分发的 MOD 包 |
| 100 万 | unpacked | 解包输出（VOICE_SRC） |
| 200 万 | loose | 散文件覆盖 |

同路径文件被多层覆盖时，工坊只取**最终胜出者**（与游戏运行时加载顺序一致），
并记录覆盖链——这就是"对任意 MOD 都能对准实际在播的语音"的机制。

## 三、MOD 包的六种形态与解法（③页解包）

工坊通过③页体检识别游戏类型（SoC / CS / CoP 特征：`bin\xrEngine.exe`、
`gamedata.dbc`、`gamedata.db0~db2` 等），并按 MOD 形态自动选择解法：

| MOD 形态 | 特征 | 工坊处理 |
|---|---|---|
| 目录式 | `MODS/<名>/gamedata/…` 直接展开 | 直接扫描，不解包 |
| zip / 7z 分发包 | `xxx.zip` / `xxx.7z`，内含 gamedata | 归档适配器按 gamedata/sounds 标记归位后扫描 |
| X-Ray 存档 | `.db` / `.db0~db9` / `.dbc` / `.xdb` 等 | **xrkit 解包**（支持 xdb、2947ru、2947ww、2945、2215、11xx 六种格式），只解语音路径 |
| 嵌套 db | 存档里再套存档（database 布局） | xrkit 递归发现嵌套包并逐层解 |
| MO2 管理 | Mod Organizer 的 `mods/` + `modlist.txt` | engine_rules 解析 MO2 层序，按优先级合成 effective 树 |
| IX-Ray addon | `addon.init` 声明依赖与路径 | engine_rules 解析 addon.init 并拓扑排序依赖 |

解包输出统一落到 `VOICE_SRC`（**只读源资源**：工坊绝不改写游戏根目录原文件）。

> 细节：工坊对存档/压缩包路径做严格净化（拒绝绝对路径、盘符、`..` 上跳），
> 解包只取语音清单内的路径，不触碰无关文件。

## 四、汉语化语音怎么挂载？——JSGME 标准目录

⑥页组包的输出就是 **JSGME 标准格式**：

```text
<游戏根>/MODS/ZH_Voice_<你的项目名>/
    gamedata/sounds/…        ← 与原 MOD 完全相同的相对路径，内容换成中文 OGG
    voice_manifest.json      ← 语音清单：原音/译文/时长/哈希/覆盖链
    _index.csv               ← 台词索引（可选）
    ZH_Voice_<名>.zip        ← 同内容 ZIP 与 SHA-256（便于分享）
```

挂载步骤：

1. 打开游戏根目录的 **JSGME.exe**；
2. 左侧列表选中 `ZH_Voice_<名>` → 点右箭头启用；
3. **启用顺序就是覆盖顺序**（后启用覆盖先启用）——语音包必须在原 MOD
   **之后**启用（工坊组包的相对路径与原 MOD 一致，后启用即覆盖其语音）；
4. 进游戏验证。

### 挂载后语音没生效？按序检查

1. JSGME 里语音包是否在原 MOD **之后**（下方）启用；
2. `fsgame.ltx` 的 `$game_sounds$` 是否启用（第三列 `true`）；
3. `gamedata/sounds/` 下是否存在同名同路径 OGG（对照 `voice_manifest.json`）；
4. 是否存在更高层（MO2 Overwrite / 后启用的其它包）覆盖了语音包。

### 时长红标（质量验收）

每条中文配音与原音时长比对，`duration_ratio > 1.5` 的条目会被红标
（工坊默认**拒绝写盘**这类超长音频，避免游戏内语音串台）——在⑤/⑥页可复核
重生成。

## 五、完全离线包用户的差异

- 不装在线插件：解压离线包 → 双击 `启动语音工坊.bat` → 直接进入④页开始的
  流程；ASR/翻译/合成/组包全部离线完成（内置 Whisper / llama-server /
  Hy-MT3 翻译模型 / Qwen3-TTS）。
- 解包用的游戏根：在④页填您的游戏安装目录（含 `fsgame.ltx` 的那一层），
  多 MOD 用户无需把 MOD 手动合并——工坊按②页来源分层自动合成。

## 六、常见问题

- **我的 MOD 是 7z 分发包且有很多子压缩包**：②页扫描会递归发现（深度 ≤4），
  逐个按 gamedata 标记归位；解不动的包会在③页报告具体错误。
- **两个 MOD 都改了同一条语音**：层序高者生效（工坊只合成胜出版本）；需要
  两个都合成时，分别建两个项目。
- **台词翻译想自己校对**：④页产出台词表与译文，直接编辑后重新进入⑤页即可，
  工坊不会覆盖人工修改。
- **挂载顺序与 JSGME**：JSGME 没有独立的层序配置，启用顺序即顺序——调整
  时先停用再按正确顺序重新启用。
