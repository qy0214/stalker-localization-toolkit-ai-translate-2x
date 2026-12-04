# -*- coding: utf-8 -*-
"""通用资源发现与有效文件系统（只读、纯标准库）。

适配器把游戏根、任意 MOD、gamedata、已解包目录和 ZIP 统一成 ``Asset``。
相同 logical_path 按 ``base < patch < mod < unpacked < loose`` 覆盖；多个
MOD 按输入顺序后者覆盖前者。逻辑路径不区分大小写，但保留胜出条目的大小写。
7z 使用可选 ``py7zr``；未安装时在结果中明确返回 blocked，不在导入时失败。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
import hashlib
import importlib.util
import os
from pathlib import Path
import stat
from typing import Iterable
import zipfile

from . import audio, detect

SOURCE_PRIORITY = {
    "base": 0,
    "patch": 10,
    "gamedata": 20,
    "mod": 20,
    "unpacked": 1_000_000,
    "loose": 2_000_000,
}
AUDIO_EXTENSIONS = (".ogg", ".wav")


def source_priority(kind: str, index: int = 0) -> int:
    """返回来源优先级；同层后续来源更高。"""
    kind = (kind or "mod").lower()
    if kind not in SOURCE_PRIORITY:
        raise ValueError("未知来源类型: %s" % kind)
    base = SOURCE_PRIORITY[kind]
    return base + index if kind in ("mod", "gamedata", "loose") else base


def safe_logical_path(value: str) -> str | None:
    """规范化归档/文件系统路径；拒绝绝对路径、盘符、UNC 与任何 ``..``。"""
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    value = value.replace("\\", "/")
    if value.startswith("/") or (len(value) >= 2 and value[1] == ":"):
        return None
    parts = []
    for part in value.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or ":" in part:
            return None
        if part.endswith((" ", ".")):
            return None
        parts.append(part)
    return "/".join(parts) or None


def _hashes(path: str) -> tuple[str, str]:
    sha1 = hashlib.sha1(usedforsecurity=False)
    sha256 = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            sha1.update(chunk)
            sha256.update(chunk)
    return sha1.hexdigest(), sha256.hexdigest()


def _classification(logical_path: str) -> str:
    if logical_path.casefold().endswith(AUDIO_EXTENSIONS):
        return audio.classify_audio_path(logical_path)
    if detect.is_archive_path(logical_path):
        return "archive"
    return "resource"


@dataclass(frozen=True)
class Asset:
    """有效文件系统中的一个资源；hash 与音频字段可惰性填充。"""

    logical_path: str
    source_path: str
    source_kind: str
    source_priority: int
    source_name: str = ""
    container: str = "loose"
    extension: str = ""
    size: int = 0
    content_sha1: str = ""
    content_sha256: str = ""
    member_path: str = ""
    duration: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    role: str = ""
    language: str = ""
    classification: str = "resource"
    selected_source: bool = True

    @property
    def format(self) -> str:
        return self.extension.lstrip(".")

    def read_bytes(self) -> bytes:
        """读取当前条目，不把 logical_path 直接拼成磁盘输出路径。"""
        if self.container == "zip":
            if safe_logical_path(self.member_path) is None:
                raise ValueError("ZIP 条目路径不安全")
            with zipfile.ZipFile(self.source_path) as archive:
                return archive.read(self.member_path)
        if self.container == "7z":
            try:
                import py7zr
            except ImportError as exc:
                raise RuntimeError("读取 7z 需要可选依赖 py7zr") from exc
            if safe_logical_path(self.member_path) is None:
                raise ValueError("7z 条目路径不安全")
            with py7zr.SevenZipFile(self.source_path) as archive:
                return archive.read(targets=[self.member_path])[self.member_path]
        path = os.path.abspath(self.source_path)
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        with open(path, "rb") as handle:
            return handle.read()


@dataclass(frozen=True)
class SourceSpec:
    """声明一个来源；kind 可为 auto/base/patch/mod/gamedata/unpacked/loose。"""

    path: str | os.PathLike[str]
    kind: str = "auto"
    name: str = ""
    priority: int | None = None


class SourceAdapter(ABC):
    """来源适配器契约。实现只列出元数据；读取由 Asset/适配器负责。"""

    def __init__(self, spec: SourceSpec, index: int = 0):
        self.spec = spec
        self.path = os.path.abspath(os.fspath(spec.path))
        self.kind = _infer_kind(spec) if spec.kind == "auto" else spec.kind.lower()
        self.name = spec.name or Path(self.path).stem or self.kind
        self.priority = (spec.priority if spec.priority is not None
                         else source_priority(self.kind, index))
        self.issues: list[dict] = []

    @property
    def blocked(self) -> bool:
        return any(item.get("blocked") for item in self.issues)

    def _issue(self, code: str, message: str, *, blocked: bool = False,
               path: str = ""):
        item = {"source": self.name, "code": code, "message": message,
                "blocked": blocked}
        if path:
            item["path"] = path
        self.issues.append(item)

    @abstractmethod
    def list_assets(self, *, compute_hashes: bool = False) -> list[Asset]:
        raise NotImplementedError

    def read(self, asset: Asset) -> bytes:
        return asset.read_bytes()

    def status(self) -> dict:
        return {"name": self.name, "kind": self.kind, "path": self.path,
                "priority": self.priority, "blocked": self.blocked,
                "issues": list(self.issues)}


class LooseTreeAdapter(SourceAdapter):
    """游戏根/MOD/gamedata/已解包目录；符号链接不跟随。"""

    container = "loose"

    def _roots(self) -> list[tuple[str, str]]:
        base = self.path
        children = []
        try:
            children = sorted(os.listdir(base))
        except OSError as exc:
            self._issue("source_unreadable", str(exc), blocked=True)
            return []
        gamedata_dirs = [name for name in children
                         if name.lower().startswith("gamedata")
                         and os.path.isdir(os.path.join(base, name))
                         and not os.path.islink(os.path.join(base, name))]
        # 基础游戏只把根/bin 的存档当资源；散文件必须来自 gamedata。
        if not gamedata_dirs and self.kind == "base":
            return []
        if gamedata_dirs:
            return [(os.path.join(base, name), "") for name in gamedata_dirs]
        return [(base, "")]

    def _add_file(self, file_path: str, logical: str,
                  compute_hashes: bool) -> Asset | None:
        logical = safe_logical_path(logical)
        if logical is None:
            self._issue("unsafe_path", "拒绝不安全的相对路径", path=logical or "")
            return None
        try:
            size = os.path.getsize(file_path)
        except OSError as exc:
            self._issue("unreadable_file", str(exc), path=logical)
            return None
        sha1 = sha256 = ""
        if compute_hashes:
            try:
                sha1, sha256 = _hashes(file_path)
            except OSError as exc:
                self._issue("hash_failed", str(exc), path=logical)
        container = "archive" if detect.is_archive_path(logical) else self.container
        return Asset(logical, file_path, self.kind, self.priority, self.name,
                     container, Path(logical).suffix.lower(), size,
                     sha1, sha256, classification=_classification(logical))

    def list_assets(self, compute_hashes: bool = False) -> list[Asset]:
        self.issues.clear()
        assets: list[Asset] = []
        if not os.path.isdir(self.path):
            self._issue("source_missing", "目录不存在", blocked=True)
            return assets
        roots = self._roots()
        seen_paths = set()
        self._add_root_archives(assets, compute_hashes, seen_paths)
        for disk_root, prefix in roots:
            for dirpath, dirnames, filenames in os.walk(disk_root):
                dirnames[:] = sorted(name for name in dirnames
                                     if not os.path.islink(os.path.join(dirpath, name))
                                     and not name.lower().endswith(".git"))
                for filename in sorted(filenames):
                    full = os.path.join(dirpath, filename)
                    if os.path.islink(full) or not os.path.isfile(full):
                        continue
                    full_key = os.path.normcase(os.path.abspath(full))
                    if full_key in seen_paths:
                        continue
                    seen_paths.add(full_key)
                    rel = os.path.relpath(full, disk_root).replace("\\", "/")
                    logical = "/".join(part for part in (prefix, rel) if part)
                    asset = self._add_file(full, logical, compute_hashes)
                    if asset is not None:
                        assets.append(asset)
        return assets

    def _add_root_archives(self, assets: list[Asset], compute_hashes: bool,
                           seen_paths: set[str]):
        for relative in detect.list_archives(self.path, recursive=True):
            full = os.path.join(self.path, relative)
            full_key = os.path.normcase(os.path.abspath(full))
            if full_key in seen_paths:
                continue
            seen_paths.add(full_key)
            logical = relative.replace("\\", "/")
            asset = self._add_file(full, logical, compute_hashes)
            if asset is not None:
                assets.append(asset)


class ExistingVoiceAdapter(LooseTreeAdapter):
    """已解包 VOICE_SRC 的语义别名。"""


class ZipModAdapter(SourceAdapter):
    container = "zip"

    def list_assets(self, compute_hashes: bool = False) -> list[Asset]:
        self.issues.clear()
        if not os.path.isfile(self.path):
            self._issue("source_missing", "ZIP 不存在", blocked=True)
            return []
        assets = []
        try:
            with zipfile.ZipFile(self.path) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    member = safe_logical_path(info.filename)
                    if member is None:
                        self._zip_issue("unsafe_path", info.filename)
                        continue
                    mode = info.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        self._zip_issue("unsafe_path", info.filename)
                        continue
                    if info.flag_bits & 1:
                        self._zip_issue("encrypted_entry", info.filename, blocked=True)
                        continue
                    logical = _zip_logical_path(member)
                    sha1 = sha256 = ""
                    if compute_hashes:
                        try:
                            with archive.open(info) as handle:
                                one, two = (hashlib.sha1(usedforsecurity=False),
                                            hashlib.sha256())
                                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                                    one.update(chunk)
                                    two.update(chunk)
                            sha1, sha256 = one.hexdigest(), two.hexdigest()
                        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                            self._zip_issue("hash_failed", "%s (%s)" % (info.filename, exc))
                    assets.append(Asset(
                        logical, self.path, self.kind, self.priority, self.name,
                        self.container, Path(logical).suffix.lower(), info.file_size,
                        sha1, sha256, info.filename,
                        classification=_classification(logical)))
        except (OSError, zipfile.BadZipFile) as exc:
            self._issue("invalid_zip", str(exc), blocked=True)
        return assets

    def _zip_issue(self, code, filename, *, blocked=False):
        self._issue(code, "拒绝 ZIP 条目: %s" % filename,
                    blocked=blocked, path=filename)


class SevenZipModAdapter(SourceAdapter):
    container = "7z"

    def list_assets(self, compute_hashes: bool = False) -> list[Asset]:
        self.issues.clear()
        if importlib.util.find_spec("py7zr") is None:
            self._issue("dependency_missing",
                        "7z 适配器未启用：安装可选依赖 py7zr", blocked=True)
            return []
        if not os.path.isfile(self.path):
            self._issue("source_missing", "7z 不存在", blocked=True)
            return []
        assets = []
        try:
            import py7zr
            with py7zr.SevenZipFile(self.path) as archive:
                for info in archive.list():
                    name = info.filename
                    if getattr(info, "is_directory", False):
                        continue
                    member = safe_logical_path(name)
                    if member is None or getattr(info, "is_symlink", False):
                        self._issue("unsafe_path", "拒绝 7z 条目: %s" % name,
                                    path=name)
                        continue
                    logical = _zip_logical_path(member)
                    size = int(getattr(info, "uncompressed", 0) or 0)
                    sha1 = sha256 = ""
                    if compute_hashes:
                        data = archive.read(targets=[name])[name]
                        sha1 = hashlib.sha1(data, usedforsecurity=False).hexdigest()
                        sha256 = hashlib.sha256(data).hexdigest()
                    assets.append(Asset(
                        logical, self.path, self.kind, self.priority, self.name,
                        self.container, Path(logical).suffix.lower(), size,
                        sha1, sha256, name, classification=_classification(logical)))
            return assets
        except Exception as exc:
            self._issue("invalid_7z", str(exc), blocked=True)
            return []


def _zip_logical_path(member: str) -> str:
    parts = member.split("/")
    lowered = [part.casefold() for part in parts]
    for marker in ("gamedata", "sounds"):
        if marker in lowered:
            index = lowered.index(marker) + (1 if marker == "gamedata" else 0)
            parts = parts[index:]
            break
    return safe_logical_path("/".join(parts)) or member


def _infer_kind(spec: SourceSpec) -> str:
    suffix = Path(spec.path).suffix.lower()
    if suffix == ".zip":
        return "mod"
    if suffix == ".7z":
        return "mod"
    path = os.path.abspath(os.fspath(spec.path))
    name = os.path.basename(path).lower()
    if name.startswith("gamedata"):
        return "gamedata"
    if os.path.isdir(path):
        try:
            children = {item.lower(): item for item in os.listdir(path)}
        except OSError:
            children = {}
        if any(item.lower().startswith("gamedata") for item in children.values()):
            names = {item.casefold() for item in children.values()}
            if any(exe in names for exe, _kind in detect.GAME_EXE_HINTS):
                return "base"
            return "mod"
        if os.path.basename(os.path.dirname(path)).lower() == "mods":
            return "mod"
    return "unpacked"


def adapters_for(sources: Iterable[SourceSpec | str | os.PathLike[str] | SourceAdapter]
                 ) -> list[SourceAdapter]:
    adapters = []
    for index, source in enumerate(sources):
        if isinstance(source, SourceAdapter):
            adapters.append(source)
            continue
        spec = source if isinstance(source, SourceSpec) else SourceSpec(source)
        path = os.path.abspath(os.fspath(spec.path))
        if path.lower().endswith(".zip"):
            adapter = ZipModAdapter(spec, index)
        elif path.lower().endswith(".7z"):
            adapter = SevenZipModAdapter(spec, index)
        else:
            adapter = LooseTreeAdapter(spec, index)
        adapters.append(adapter)
    return adapters


@dataclass(frozen=True)
class DiscoveryResult:
    assets: tuple[Asset, ...] = ()
    overridden: tuple[Asset, ...] = ()
    blocked: tuple[dict, ...] = ()
    sources: tuple[SourceAdapter, ...] = field(default_factory=tuple, repr=False)
    ordered_assets: tuple[Asset, ...] = ()

    def resolve(self, logical_path: str) -> Asset | None:
        key = (logical_path or "").replace("\\", "/").casefold()
        return next((asset for asset in self.assets
                     if asset.logical_path.casefold() == key), None)

    @property
    def effective_fs(self) -> dict[str, Asset]:
        return {asset.logical_path: asset for asset in self.assets}


def discover(sources: Iterable[SourceSpec | str | os.PathLike[str] | SourceAdapter],
             *, compute_hashes: bool = False,
             ignore: "object | None" = None) -> DiscoveryResult:
    """合并来源并返回有效视图、被覆盖条目与明确的 blocked 原因。

    ignore（可选）：engine_rules.load_xrignore 的结果；命中排除模式的
    相对路径不进入有效视图（计划 #97：.xrignore 物理扫描排除）。
    """
    adapters = adapters_for(sources)
    winners: dict[str, Asset] = {}
    winner_ranks: dict[str, tuple[int, int]] = {}
    overridden: list[Asset] = []
    ordered_assets: list[Asset] = []
    blocked: list[dict] = []
    for source_index, adapter in enumerate(adapters):
        found = adapter.list_assets(compute_hashes=compute_hashes)
        blocked.extend(adapter.issues)
        for asset in found:
            if ignore is not None:
                from .engine_rules import is_ignored
                rel = os.path.relpath(asset.source_path,
                                      adapter.path).replace("\\", "/") \
                    if asset.source_path.startswith(adapter.path) \
                    else asset.logical_path
                if is_ignored(rel, ignore):
                    continue
            ordered_assets.append(asset)
            key = asset.logical_path.casefold()
            rank = (asset.source_priority, source_index)
            previous = winners.get(key)
            if previous is not None and rank < winner_ranks[key]:
                overridden.append(_with_selected(asset, False))
                continue
            if previous is not None:
                overridden.append(_with_selected(previous, False))
            winners[key] = _with_selected(asset, True)
            winner_ranks[key] = rank
    return DiscoveryResult(
        tuple(winners[key] for key in sorted(winners)), tuple(overridden),
        tuple(blocked), tuple(adapters), tuple(ordered_assets))


def _with_selected(asset: Asset, selected: bool) -> Asset:
    return replace(asset, selected_source=selected)


def discover_game(*, game_root=None, patch_roots=(), mod_roots=(),
                  gamedata_roots=(), unpacked_roots=(), zip_paths=(),
                  seven_zip_paths=(), compute_hashes: bool = False) -> DiscoveryResult:
    """便捷入口：把游戏加载顺序翻译成来源声明。"""
    specs: list[SourceSpec] = []
    if game_root is not None:
        specs.append(SourceSpec(game_root, "base", "base"))
    specs.extend(SourceSpec(path, "patch") for path in patch_roots)
    specs.extend(SourceSpec(path, "mod") for path in mod_roots)
    specs.extend(SourceSpec(path, "gamedata") for path in gamedata_roots)
    specs.extend(SourceSpec(path, "loose") for path in unpacked_roots)
    specs.extend(SourceSpec(path, "mod") for path in zip_paths)
    specs.extend(SourceSpec(path, "mod") for path in seven_zip_paths)
    return discover(specs, compute_hashes=compute_hashes)


__all__ = [
    "Asset", "SourceAdapter", "SourceSpec", "DiscoveryResult",
    "LooseTreeAdapter", "ExistingVoiceAdapter", "ZipModAdapter",
    "SevenZipModAdapter", "adapters_for", "discover", "discover_game",
    "safe_logical_path", "source_priority", "SOURCE_PRIORITY",
]
