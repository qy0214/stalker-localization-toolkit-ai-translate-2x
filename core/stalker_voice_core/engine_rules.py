# -*- coding: utf-8 -*-
"""高级引擎加载规则（计划 #97，2026-11-30）。

对齐 docs/research/2026-11-28-stalker-mod-layered-filesystems.md §8 的
尚未实现边界。设计原则：

- 只做「确定的事」：无法确定时显式 unknown/issue 交给上层预检报告，
  绝不静默猜测层序（调研 §9：无法确定层序时显示来源链并要求确认）。
- 不修改 discovery.py 核心循环：本模块输出层序/排除/依赖信息，
  由调用方转换为 SourceSpec 顺序与过滤规则。
- 全部纯函数 + 显式数据结构，便于合成夹具测试。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

__all__ = [
    "FsgameEntry", "ArchiveHeader", "AddonInit", "XrIgnore",
    "parse_fsgame_ltx", "read_archive_header", "parse_addon_init",
    "sort_addons", "select_localization", "load_xrignore",
    "parse_modlist_txt", "mo2_layer_order", "is_ignored",
]


# --------------------------------------------------------------------------
# 1. fsgame.ltx 完整别名顺序
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class FsgameEntry:
    alias: str            # $game_data$ 等，不带 $$
    used: bool            # 第 1 列：是否加入搜索（VFS）
    recurs: bool          # 第 2 列：是否递归
    raw_path: str         # 未展开的原始段
    paths: tuple[str, ...]  # 别名展开后的搜索路径段（| 分隔，去空段）
    rank: int             # 行序 rank（0 起，按文件出现顺序）


_ALIAS_DEF = re.compile(
    r"^\s*\$([A-Za-z0-9_]+)\$\s*=\s*([^|]*)\|([^|]*)\|(.*)$")
_ALIAS_REF = re.compile(r"\$([A-Za-z0-9_]+)\$")


def parse_fsgame_ltx(path) -> list[FsgameEntry]:
    """按行序解析 fsgame.ltx 的别名定义（调研 §8.1）。

    只解析「$alias$ = used|recurs|path」形态；注释与空行跳过；
    路径里的 $别名$ 引用按已定义别名展开（未定义的保留原文并继续，
    不猜测）。返回按文件行序排列的条目。
    """
    entries: list[FsgameEntry] = []
    by_alias: dict[str, FsgameEntry] = {}

    def expand(raw: str) -> str:
        def repl(match):
            name = match.group(1)
            entry = by_alias.get(name)
            return entry.paths[0] if entry else match.group(0)
        return _ALIAS_REF.sub(repl, raw)

    with open(path, "r", encoding="cp1251", errors="replace") as handle:
        for line in handle:
            if ";" in line:
                line = line.split(";", 1)[0]
            match = _ALIAS_DEF.match(line)
            if not match:
                continue
            alias, used_raw, recurs_raw, raw_path = match.groups()
            used = used_raw.strip().lower() == "true"
            recurs = recurs_raw.strip().lower() == "true"
            # 第 4 段按 | 分割为多个搜索路径（fsgame 多路径语义），
            # 引用先前别名展开；本行首个别名在后续行可被引用。
            segments = [segment.strip() for segment in raw_path.split("|")
                        if segment.strip()]
            entry = FsgameEntry(
                alias=alias, used=used, recurs=recurs,
                raw_path=raw_path.strip(),
                paths=tuple(expand(segment) for segment in segments),
                rank=len(entries))
            entries.append(entry)
            by_alias.setdefault(alias, entry)
    return entries


# --------------------------------------------------------------------------
# 2. 归档头 auto_load / entry_point
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ArchiveHeader:
    path: str
    entry_point: str
    auto_load: bool | None    # None = 无法确定（不猜测）
    format: str               # db/db0/dba/unknown/encrypted
    total_size: int | None
    issues: tuple[str, ...] = ()

    def as_dict(self):
        return {"path": self.path, "entry_point": self.entry_point,
                "auto_load": self.auto_load, "format": self.format,
                "total_size": self.total_size, "issues": list(self.issues)}


_DB_SUFFIXES = (".db", ".db0", ".db1", ".db2", ".db3", ".db4", ".db5",
                ".db6", ".db7", ".db8", ".db9", ".dba", ".dbb", ".dbc",
                ".dbd", ".xdb", ".sqf", ".squ", ".sqfs")


def read_archive_header(path) -> ArchiveHeader:
    """读取 X-Ray 存档头（调研 §8.2：auto_load / entry_point）。

    已知格式（.db/.db0../.dba/.xdb 等）：头 4 字节 LE 总大小 + 4 字节
    LE 头大小 + 描述块（以 \\0 结尾的 entry_point 路径）。
    解析失败/非已知后缀时返回 format=unknown 且 auto_load=None，
    由预检报告显式点名——不猜测是否自动加载。
    """
    path = Path(path)
    suffix = path.suffix.lower()
    issues: list[str] = []
    if suffix not in _DB_SUFFIXES:
        issues.append("未知存档后缀 %s，按 unknown 处理" % suffix or "unknown")
        return ArchiveHeader(str(path), "", None, "unknown", None,
                             tuple(issues))
    try:
        with open(path, "rb") as handle:
            head = handle.read(2048)
        if len(head) < 8:
            issues.append("存档头部不足 8 字节")
            return ArchiveHeader(str(path), "", None, "unknown",
                                 path.stat().st_size, tuple(issues))
        import struct
        total_size, header_size = struct.unpack_from("<II", head, 0)
        desc = head[8:8 + header_size]
        entry_point = desc.split(b"\x00", 1)[0].decode("cp1251",
                                                       errors="replace").strip()
        if not entry_point:
            issues.append("存档头 entry_point 为空")
        # auto_load 由 fsgame.ltx 是否列出该存档决定，此处不判定。
        return ArchiveHeader(str(path), entry_point, None,
                             suffix.lstrip("."), total_size, tuple(issues))
    except (OSError, struct.error) as exc:
        issues.append("存档头解析失败：%s" % exc)
        return ArchiveHeader(str(path), "", None, "unknown", None,
                             tuple(issues))


# --------------------------------------------------------------------------
# 3. IX-Ray addon.init 与依赖拓扑排序
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class AddonInit:
    path: str
    name: str
    platform: str
    depends: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()


def parse_addon_init(path) -> AddonInit:
    """解析 IX-Ray addon.init 的 YAML 子集（调研 §8.3）。

    支持 name / platform / depends（'- ' 列表项）；其它键忽略；
    非 YAML 子集形态（缺 name）记 issue，不猜测。
    """
    path = Path(path)
    issues: list[str] = []
    name = ""
    platform = ""
    depends: list[str] = []
    in_depends = False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return AddonInit(str(path), "", "", (), ("读取失败：%s" % exc,))
    for line in lines:
        if not line.strip() or line.strip().startswith("#"):
            continue
        if line.startswith("  ") or line.startswith("\t"):
            item = line.strip()
            if in_depends and item.startswith("- "):
                depends.append(item[2:].strip().strip("'\""))
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        value = value.strip().strip("'\"")
        in_depends = False
        if key == "name":
            name = value
        elif key == "platform":
            platform = value
        elif key == "depends":
            in_depends = True
            if value:
                depends.append(value)
    if not name:
        issues.append("addon.init 缺少 name 字段")
    return AddonInit(str(path), name, platform, tuple(depends),
                     tuple(issues))


def sort_addons(addons: list[AddonInit]) -> tuple[list[AddonInit], list[str]]:
    """按 depends 拓扑排序（被依赖者先挂载）；缺依赖显式 blocked。

    返回 (有序列表, blocked 原因列表)。循环依赖/缺依赖不猜测顺序。
    """
    by_name = {}
    for addon in addons:
        if addon.name:
            by_name.setdefault(addon.name, addon)
    blocked: list[str] = []
    missing_dep_sources: set[str] = set()
    for addon in addons:
        for dep in addon.depends:
            if dep not in by_name:
                label = addon.name or addon.path
                blocked.append("%s 缺少依赖 %s" % (label, dep))
                missing_dep_sources.add(label)
    resolved: list[AddonInit] = []
    remaining = dict(enumerate(a for a in addons if a.name))
    progress = True
    placed = set()
    while remaining and progress:
        progress = False
        for index in list(remaining):
            addon = remaining[index]
            if all(dep in placed for dep in addon.depends):
                resolved.append(addon)
                placed.add(addon.name)
                del remaining[index]
                progress = True
    for index in remaining:
        addon = remaining[index]
        label = addon.name or addon.path
        if label in missing_dep_sources:
            continue  # 缺依赖已点名，不再重复报循环
        blocked.append("%s 存在循环依赖或依赖未满足" % label)
    return resolved, blocked


# --------------------------------------------------------------------------
# 4. 本地化包选择
# --------------------------------------------------------------------------
def select_localization(roots, language: str) -> dict:
    """从 localization/<lang> 候选里按用户语言选择（调研 §8.4）。

    规则：只选 language 匹配的包；language 为空/无匹配时**不返回任何
    包**并把候选列入 unresolved——绝不让后一个语言包默认覆盖前一个。
    """
    candidates = []
    for root in roots:
        root = Path(root)
        loc = root / "localization"
        if not loc.is_dir():
            continue
        for child in sorted(loc.iterdir()):
            if child.is_dir():
                candidates.append({"language": child.name.lower(),
                                   "path": str(child)})
    language_key = (language or "").strip().lower()
    selected = [item for item in candidates
                if not language_key or item["language"] == language_key]
    return {
        "selected": selected if language_key else [],
        "candidates": candidates,
        "unresolved": candidates if not language_key else
        [item for item in candidates if item["language"] != language_key],
    }


# --------------------------------------------------------------------------
# 5. .xrignore 物理扫描排除
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class XrIgnore:
    patterns: tuple[str, ...] = ()

    def matches(self, rel_path: str) -> bool:
        normalized = rel_path.replace("\\", "/")
        return any(fnmatch(normalized, pattern)
                   or fnmatch(normalized.lower(), pattern.lower())
                   for pattern in self.patterns)


def load_xrignore(root) -> XrIgnore:
    """读取目录下全部 .xrignore（含子目录），合并排除模式。

    每行一个 glob 模式（相对所在 .xrignore 目录），'#' 注释与空行跳过。
    """
    root = Path(root)
    patterns: list[str] = []
    if not root.is_dir():
        return XrIgnore()
    for ignore_file in sorted(root.rglob(".xrignore")):
        base = ignore_file.parent
        try:
            lines = ignore_file.read_text(encoding="utf-8",
                                          errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            text = text.replace("\\", "/")
            if base == root:
                patterns.append(text)
            else:
                prefix = base.relative_to(root).as_posix()
                patterns.append("%s/%s" % (prefix, text))
    return XrIgnore(tuple(dict.fromkeys(patterns)))


def is_ignored(rel_path: str, ignore: XrIgnore) -> bool:
    return ignore.matches(rel_path)


# --------------------------------------------------------------------------
# 6. MO2 Overwrite 与优先级导入
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Mo2Layer:
    name: str
    rank: int
    is_overwrite: bool = False


def parse_modlist_txt(path) -> list[str]:
    """解析 MO2 modlist.txt：'#' 注释跳过，'+' 启用、'-' 禁用。

    返回按文件顺序排列的**启用** MOD 名（禁用项不入层序）。
    """
    enabled: list[str] = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            if text.startswith("+"):
                enabled.append(text[1:].strip())
    return enabled


def mo2_layer_order(profile_root, overwrite_root=None) -> dict:
    """按 MO2 语义建立层序：modlist 顺序（低→高）+ Overwrite 最高层。

    profile_root 指向 profiles/<name>/（含 modlist.txt）；
    overwrite_root 指向 mods/Overwrite（始终最后覆盖）。
    """
    modlist = Path(profile_root) / "modlist.txt"
    layers: list[Mo2Layer] = []
    if modlist.is_file():
        for rank, name in enumerate(parse_modlist_txt(modlist)):
            layers.append(Mo2Layer(name=name, rank=rank))
    if overwrite_root is not None:
        layers.append(Mo2Layer(name="Overwrite", rank=len(layers),
                               is_overwrite=True))
    return {"layers": layers,
            "overwrite": layers[-1] if layers and layers[-1].is_overwrite
            else None}
