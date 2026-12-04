# -*- coding: utf-8 -*-
"""跨 checkout 的文本行尾归一化，保证发布包与清单字节可复现。

Git 在 Windows 与 Linux 上可能给出不同的工作区行尾（CRLF / LF）。
若打包和校验直接读工作区原始字节，同一份源码在不同机器上会得到不同
zip 哈希，清单也会在本地通过、在 CI 失败。

规则：
- 文本条目统一折成 LF；
- Windows 安装/启动脚本（.cmd/.bat/.ps1）再统一转回 CRLF，避免 cmd
  的 goto/chcp 在 LF 下出现兼容问题；
- 二进制资产（.zip/.exe/.dll/.pyd 等）原样保留，绝不改写。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

CRLF_SUFFIXES = (".cmd", ".bat", ".ps1")
TEXT_SUFFIXES = (
    ".py", ".pyi", ".md", ".json", ".txt", ".toml", ".cfg", ".ini",
    ".yaml", ".yml", ".html", ".htm", ".css", ".js", ".xml", ".csv",
    ".in", ".sh", ".sql", ".rst", ".ps1", ".cmd", ".bat",
)
TEXT_NAMES = {
    "license", "license.txt", "notice", "notice.txt", "version", "readme",
    "authors", "copying", "third_party_notices.md", "third_party_notices.txt",
}


def _basename(arcname: str) -> str:
    return arcname.replace("\\", "/").rsplit("/", 1)[-1].lower()


def is_text_entry(arcname: str) -> bool:
    name = _basename(arcname)
    if name in TEXT_NAMES:
        return True
    return name.endswith(TEXT_SUFFIXES)


def normalize_bytes(arcname: str, data: bytes) -> bytes:
    if not is_text_entry(arcname):
        return data
    data = data.replace(b"\r\n", b"\n")
    if _basename(arcname).endswith(CRLF_SUFFIXES):
        data = data.replace(b"\n", b"\r\n")
    return data


def read_entry(arcname: str, source: Path) -> bytes:
    return normalize_bytes(arcname, source.read_bytes())


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def entry_sha256(arcname: str, source: Path) -> str:
    """归一化后的条目哈希，与 zip 内实际内容严格对应。"""
    return sha256_bytes(read_entry(arcname, source))
