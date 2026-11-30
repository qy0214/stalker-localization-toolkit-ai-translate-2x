# STALKER / X-Ray / IX-Ray MOD 分层文件系统调研（2026-11-28）

## 1. 结论

X-Ray 家族不是把多个数据包“合并成目录”，而是维护一张：

`规范化 logical path → 文件描述（VFS、偏移、大小、时间等）`

的映射表。后注册的同路径文件整文件替换先注册文件；未出现的路径继续回落到前层。

因此汉语语音产品的正确做法是：

1. 按引擎真实加载顺序处理来源层。
2. 只保留每个 logical path 的最终胜出者。
3. 被覆盖文件只记录 provenance，不再次解包进入音频树，也不进入 MOD。
4. 最终 `_index.csv`、`voice_manifest.json` 和磁盘输出禁止大小写不敏感的重复路径。

## 2. 核心事实

### 2.1 覆盖单位

【事实】覆盖单位是**整个文件**，不是 LTX section、XML 节点或音频内容字段。

- 后层缺少某文件，不会删除前层文件。
- 空文件不等于删除。
- 未发现通用 VFS 文件删除墓碑。
- 未发现通用运行时白名单/黑名单。

### 2.2 路径与顺序

【事实】路径注册时转小写，同路径再次注册会替换文件描述。

加载顺序主要来自：

- `fsgame.ltx` 行序。
- 同目录文件名字典序。
- 归档 `auto_load`。
- IX-Ray addon `depends`。
- 外部管理器（MO2）优先级。

自定义编号要注意字典序：`db10` 排在 `db2` 前，`sq_patch_10` 排在 `sq_patch_2` 前。不能擅自改成自然数排序。

### 2.3 配置层合并不是 VFS 合并

LTX 继承、DLTX、XMLOverride 的 section/node 删除或覆盖发生在配置解析层，不是文件系统层。不能把 `!![section]`、`!field`、`override="remove"` 当作 VFS 文件墓碑。

## 3. NS7 / OGSR 四层结构

本机实测四个包均为 SquashFS v4/LZ4，内部直接是 `configs/`、`meshes/`、`sounds/` 等路径。

| 层 | 文件 | 条目数 | 与前一活跃层同路径重叠 |
|---|---|---:|---:|
| 1 | `gamedata.sq_base` | 83,845 | — |
| 2 | `gamedata.sq_base_configs` | 14,976 | 4 |
| 3 | `gamedata.sq_patch` | 1,151 | 1 |
| 4 | `gamedata.sq_patch_2` | 491 | 16 |

正确顺序：

```text
gamedata.sq_base
→ gamedata.sq_base_configs
→ gamedata.sq_patch
→ gamedata.sq_patch_2
→ 松散 gamedata
```

关键结论：

- `base_configs` 不是独立 configs 命名空间，而是第二覆盖层。
- 这些名字不是 OGSR 硬编码角色，而是分发者利用字典序制造的优先级。
- 改名会改变顺序。
- 松散 `gamedata` 与 configs 包重叠 14,953 个路径，优先级更高。
- 归档内部若错误再包一层 `gamedata/`，逻辑路径会变成 `gamedata/gamedata/...`，无法覆盖预期文件。

本机证据：

- `C:\game\OGSR-Engine\ogsr_engine\xrCore\LocatorAPI.cpp:189-197`：同路径更新描述。
- `LocatorAPI.cpp:382-391`：根 DB/SquashFS 映射到 gamedata。
- `LocatorAPI.cpp:400,538-543`：文件名字典序处理。
- `LocatorAPI.cpp:1316-1333`：外部 MOD 扫描 `*.xdb*` / `*.xsq*`。
- `C:\game\NS7-MT-TEST\README-测试环境.md:23-36`：四层硬链接合并顺序。

## 4. 本机 C:\game 结构样本

| 根目录 | 引擎/表现 | 存档布局 | 发现结果 |
|---|---|---|---|
| `NS7` | OGSR 风格启动器 | 根 `sq_base/base_configs/patch/patch_2` | 4 层，顺序正确 |
| `NS` | OGSR | 根 `sq_base/sq_patch` | 2 层 |
| `OGSR_GA/OGSR Gunslinger Addon` | OGSR x64 | `gamedata.db_base_*`、`db_xpatch`、`db_xxlocale`、嵌套 `gamedata/`、`localization/*` | 已识别 14 个包 |
| `S.T.A.L.K.E.R` | X-Ray 系 | `gamedata.db0..dbc` | 已识别 11 个包 |
| `OP` | X-Ray fork | `gamedata.db_levels_#*`、`db_meshes_#*`、`db_sounds_#*`、`db_textures_#*`、`dbb_base`、`dbc_update*` | 已识别 19 个包 |
| `STALKER-OLR25` | OLR | `gamedata.dbd*`、`dbe/dbk/.../dby` | 已识别 18 个包 |
| `ANTHOLOGY/Anomaly-1.5.3-Anthology 2.1` | Anomaly | `db/{configs,levels,meshes,sounds,textures,...}` | 已识别 19 个包 |
| `Call_of_Chernobyl_I.W.P...` | CryRay | `database/{config,maps,patch,resource,sound}` | 已识别 54 个包 |

排除目录：`MODS`、`_JSGME_MODS`、`backups`、`VOICE_SRC`、`ZH_VOICE_SRC`、`appdata/_appdata_`、存档目录、`.git`。避免把测试解包树、备份和存档误当资源层。

## 5. 引擎家族差异

### 5.1 原版 / OpenXRay

【事实】`fsgame.ltx` 逐行扫描别名，`recurs` 表示是否递归，不是简单的 gamedata 开关。默认顺序可概括为：

```text
根 gamedata.db*
→ mp\
→ levels\
→ resources\
→ localization\
→ patches\
→ gamedata\
→ gamedata 子目录别名
```

- 根 `db0 → db1 → ...` 后者覆盖前者。
- `patches/` 在基础包之后。
- 散装 `gamedata` 通常覆盖归档同路径。
- 不存在“所有 `.xdb` 一定高于 `.db`”的全局规则。
- SoC 常见单数 `config/`，CS/CoP 常见复数 `configs/`。
- OpenXRay/IX-Ray 支持归档头 `[header] auto_load=false` 与 `-auto_load_arch`。

### 5.2 OGSR

【事实】

- 支持 Legacy DB/XDB 与 SquashFS `.sq*`。
- SquashFS 通过文件头 `SQFS_MAGIC` 判断。
- 根 DB/SquashFS 统一映射到 gamedata。
- 支持 Anomaly 风格无命名限制归档，目录由 `$app_arch_root$` 指定。
- `mods` 中外部包主要扫描 `*.xdb*` / `*.xsq*`。
- `gamedata_unused.ltx` 是清理参考，不是白名单或删除器。

### 5.3 IX-Ray 1.6

【事实】

- 仍由 `fsgame.ltx` 定义资源路径。
- `mods` 别名默认非递归，主要接收根级 XDB 归档。
- 归档头 `entry_point` 决定映射位置；无头时默认 gamedata。
- 文件夹 addon 必须含 `addon.init`。
- `addon.init` 支持 `name`、`script`、`platform`、`depends`。
- `depends` 决定依赖先后；后挂载 addon 覆盖同路径。
- `platforms/<cop|cs|soc>/` 在本 addon 公共根之后挂载，只挂当前平台。
- 当前审计源码未发现 OGSR 式 SquashFS 支持。
- `.xrignore` 只排除物理目录扫描，不隐藏归档内已有文件。

### 5.4 Anomaly / Monolith 风格

【事实】`db/` 优先级低于散装 `gamedata/`；后者存在时使用后者文件。

### 5.5 CryRay、OLR、OP

本机确认了各自目录与存档命名，但尚未逐引擎核对 LocatorAPI 的完整排序实现。当前按“来源层＋路径字典序”处理并记录层序；遇到冲突时必须可人工覆盖顺序。

## 6. 分发容器与外部管理器

- ZIP / 7z / RAR 只是传输容器，X-Ray 不直接当资源包加载。
- JSGME 的 `MODS/<MOD>/...` 是镜像安装，不是 X-Ray VFS；同文件冲突由管理器处理。
- MO2 使用自己的 VFS，高优先级覆盖低优先级，`Overwrite` 最高；真实游戏文件保持不动。
- IX-Ray addons / OGSR 外部包是引擎原生加载形式，不等同于 JSGME/MO2 的 MODS。

## 7. 已落地的产品规则

- `discovery.py` 保存 `ordered_assets`，严格按来源层顺序返回存档。
- 所有存档层解包到同一 `VOICE_SRC/effective` 树，后层覆盖前层。
- 索引只物化 `DiscoveryResult.assets` 的最终胜出音频。
- `discovery_layers.json` 记录来源、层号、存档格式和覆盖链。
- `effective_audio_manifest.json` 记录 selected/overridden/duplicate groups。
- `_index.csv` 禁止大小写不敏感重复输出路径。
- 支持根目录、`bin/`、`db/`、`database/`、`resources/`、`localization/`、`patches/`、`ixr_addons/` 等嵌套布局。
- 支持 `.db`、`.db0..`、`.dba..`、`.dbd1`、`.dbb_base`、`.dbc_update`、`.db_base_*`、`.db_levels_#*`、`.xdb/.dbc`、`.sqfs/.sq_*`。

## 8. 尚未实现的边界

1. 解析 `fsgame.ltx` 的完整别名顺序，而不只扫描三个变量。
2. 读取归档头 `auto_load`、`entry_point`、加密/自定义格式信息。
3. IX-Ray `addon.init` 的 YAML 子集、`depends` 拓扑排序、`platform` 过滤、`platforms/<platform>` 覆盖。
4. 多语言 `localization/en-US`、`ru-RU` 等包的选择；不能默认让后一个语言覆盖前一个。
5. `.xrignore` 物理扫描排除。
6. MO2 `mods/Overwrite` 与优先级配置导入。
7. 各 X-Ray fork 的自定义加载顺序需通过真实引擎日志校准。
8. 零售版不同地区/补丁/重打包 EXE 是否完全沿用相同 LocatorAPI，尚未逐一验证。

## 9. 对语音汉化的影响

- 只翻译最终有效音频路径，不翻译已被覆盖的旧音频。
- 同 logical path 在最终 MOD 中只能出现一次。
- 输出保留游戏逻辑路径，不带来源包名前缀。
- 源包、补丁、MOD、散装层只读。
- 无法确定层序时显示来源链并要求用户确认，不静默猜测。
- 本地化包、addon 平台包、归档头入口必须进入预检报告。

## 10. Sources

### 引擎源码与官方文档

- [OGSR LocatorAPI.cpp](https://github.com/OGSR/OGSR-Engine/blob/034e05a791f6c3d19debe24b40ac141eb9e6b609/ogsr_engine/xrCore/LocatorAPI.cpp)
- [OGSR File System Wiki](https://github.com/OGSR/OGSR-Engine/wiki/File-System)
- [OGSR 3.444 SquashFS 公告](https://github.com/OGSR/OGSR-Engine/releases/tag/3.444)
- [OpenXRay LocatorAPI.cpp](https://github.com/OpenXRay/xray-16/blob/e973013044fd9afcfa4eb214a811988d14b71a0d/src/xrCore/LocatorAPI.cpp)
- [OpenXRay fsgame.ltx](https://github.com/OpenXRay/xray-16/blob/e973013044fd9afcfa4eb214a811988d14b71a0d/res/fsgame.ltx)
- [IX-Ray fsgame.ltx](https://github.com/ixray-team/ixray-1.6-stcop/blob/3c6dc62347d252700616da926f63b7b6787dd73c/fsgame.ltx)
- [IX-Ray LocatorAPI.cpp](https://github.com/ixray-team/ixray-1.6-stcop/blob/3c6dc62347d252700616da926f63b7b6787dd73c/src/xrCore/LocatorAPI.cpp)
- [IX-Ray Addon System](https://github.com/ixray-team/ixray-1.6-stcop/blob/3c6dc62347d252700616da926f63b7b6787dd73c/docs/docs/main/en/addon-system/general-information.md)
- [IX-Ray xrAddons.cpp](https://github.com/ixray-team/ixray-1.6-stcop/blob/3c6dc62347d252700616da926f63b7b6787dd73c/src/xrCore/xrAddons.cpp)
- [IX-Ray DLTX](https://github.com/ixray-team/ixray-1.6-stcop/blob/3c6dc62347d252700616da926f63b7b6787dd73c/docs/docs/main/en/configs/dltx.md)
- [IX-Ray XMLOverride](https://github.com/ixray-team/ixray-1.6-stcop/blob/3c6dc62347d252700616da926f63b7b6787dd73c/docs/docs/main/en/configs/xml-override.md)

### MOD 结构与管理器

- [NS OGSR 公开资源索引](https://github.com/D1m0n93/NS_OGSR_Resourses/blob/Public/index.json)
- [Anomaly Modding Book：主目录](https://github.com/TheParaziT/anomaly-modding-book/blob/main/docs/getting-started/main-folders-and-files.md)
- [STEP Mod Organizer Guide](https://stepmodifications.org/wiki/Guide:Mod_Organizer)
- [JSGME ModDB](https://www.moddb.com/downloads/5-jsgme-modenabler)

## 11. 可信度说明

- 高可信：OGSR、OpenXRay、IX-Ray 源码与官方文档中的扫描、排序、覆盖、addon 挂载规则。
- 合理推断：零售版 SoC/CS/CoP 沿用相同 LocatorAPI 模型；具体 MOD 包名层级来自字典序。
- 未知：各地区/补丁/重打包零售 EXE 的完全一致性、具体 MOD 自定义 `fsgame.ltx`、其他 fork 的自定义墓碑或加载协议。
