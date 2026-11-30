# -*- coding: utf-8 -*-
"""Shared deterministic and path-safe helpers for zh_voice packages."""
from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

_CHUNK_SIZE = 1024 * 1024
_ZIP_TIMESTAMP = (2026, 1, 1, 0, 0, 0)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_archive_path(value: str | Path) -> str:
    """Return a canonical relative ZIP path, rejecting traversal and ADS paths."""
    text = str(value)
    if not text or "\x00" in text or "\\" in text:
        raise ValueError("不安全或非 POSIX 的包路径：%r" % value)
    windows = PureWindowsPath(text)
    posix = PurePosixPath(text)
    if windows.drive or posix.is_absolute() or text.startswith("/"):
        raise ValueError("包路径不能是绝对路径：%r" % value)
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts) or any(":" in part for part in parts):
        raise ValueError("包路径含穿越、空段或 ADS：%r" % value)
    return posix.as_posix()


def iter_payload_files(root: str | Path, *, excluded_top=()):
    """Yield safe payload paths and reject symlinks instead of following them."""
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError("组件目录不存在：%s" % root)
    excluded = set(excluded_top)

    def fail_walk(error):
        raise error

    for current, directories, files in os.walk(
        root, followlinks=False, onerror=fail_walk,
    ):
        current_path = Path(current)
        directories.sort()
        files.sort()
        for name in list(directories):
            path = current_path / name
            if path.is_symlink():
                raise ValueError("组件不能包含符号链接目录：%s" % name)
            if current_path == root and name in excluded:
                directories.remove(name)
                continue
            if name == "__pycache__":
                directories.remove(name)
        for name in files:
            path = current_path / name
            if path.is_symlink():
                raise ValueError("组件不能包含符号链接文件：%s" % name)
            if path.suffix.lower() == ".pyc":
                continue
            relative = path.relative_to(root).as_posix()
            safe_archive_path(relative)
            if relative.split("/", 1)[0] in excluded:
                continue
            yield path, relative


def canonical_digest(payload) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def assert_no_private_paths(data: bytes, private_paths=()) -> None:
    """Keep builder/account paths out of generated manifests and launchers."""
    text = data.decode("utf-8", errors="ignore")
    for path in private_paths:
        if not path:
            continue
        candidates = {str(path), str(path).replace("\\", "/")}
        for candidate in candidates:
            if candidate and candidate in text:
                raise ValueError("包元数据泄漏了构建路径：%s" % candidate)


def write_zip(output: str | Path, entries, extra_entries=(), *, compresslevel=1,
              progress=None) -> None:
    """Atomically write sorted entries without source paths or host timestamps.

    ``entries`` contains ``(source_path, archive_path)`` pairs. ``extra_entries``
    contains ``(archive_path, bytes)`` pairs. Payload hashes are recorded by the
    caller; this helper only controls the physical archive representation.
    """
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".part")
    combined = []
    seen = set()
    for source, archive_path in entries:
        archive_path = safe_archive_path(archive_path)
        if archive_path in seen:
            raise ValueError("包路径重复：%s" % archive_path)
        seen.add(archive_path)
        combined.append((Path(source), archive_path, None))
    for archive_path, data in extra_entries:
        archive_path = safe_archive_path(archive_path)
        if archive_path in seen:
            raise ValueError("包路径重复：%s" % archive_path)
        seen.add(archive_path)
        combined.append((None, archive_path, bytes(data)))
    combined.sort(key=lambda item: item[1])
    try:
        with zipfile.ZipFile(
            temporary, "w", compression=zipfile.ZIP_DEFLATED,
            compresslevel=compresslevel, allowZip64=True,
        ) as archive:
            for index, (source, archive_path, data) in enumerate(combined, 1):
                info = zipfile.ZipInfo(archive_path, date_time=_ZIP_TIMESTAMP)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 0
                info.external_attr = 0o600 << 16
                if source is None:
                    archive.writestr(info, data)
                else:
                    info.file_size = source.stat().st_size
                    with open(source, "rb") as handle, archive.open(info, "w") as target:
                        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
                            target.write(chunk)
                if progress is not None:
                    progress(index, len(combined), archive_path)
        os.replace(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()


def write_sha256_sidecar(path: str | Path) -> str:
    path = Path(path)
    digest = sha256_file(path)
    path.with_suffix(path.suffix + ".sha256").write_bytes(
        ("%s  %s\n" % (digest, path.name)).encode("ascii")
    )
    return digest
