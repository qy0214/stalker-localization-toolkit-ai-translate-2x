"""Minimal Unreal .locres VersionCompact (version 1) parser/renderer.

The 16-byte magic, one-byte version, uint64 string-table offset, namespace/key
records and FString table follow Unreal's compact resource layout. Version 1
stores a source hash plus a string-table index per key. Other versions, legacy
resources, compression and optimized reference counts are rejected explicitly.
"""

from __future__ import annotations

import copy
import struct
from dataclasses import dataclass, field

from .base import (
    Document,
    Entry,
    FormatAdapter,
    FormatError,
    ValidationIssue,
    extract_placeholders,
    validate_document,
)

LOCRES_MAGIC = bytes.fromhex("0e147475674a03fc4a15909dc3377f1b")
SUPPORTED_VERSION = 1
_HEADER_SIZE = 25


class _Reader:
    def __init__(self, data: bytes, position: int = 0) -> None:
        self.data = data
        self.position = position

    def read(self, size: int) -> bytes:
        if size < 0 or self.position + size > len(self.data):
            raise FormatError("truncated .locres input")
        value = self.data[self.position : self.position + size]
        self.position += size
        return value

    def u8(self) -> int:
        return self.read(1)[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.read(4))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self.read(8))[0]

    def fstring(self) -> str:
        length = struct.unpack("<i", self.read(4))[0]
        if length == 0:
            return ""
        if length == -(2**31):
            raise FormatError("invalid .locres FString length")
        if length > 0:
            raw = self.read(length)
            if not raw.endswith(b"\0") or b"\0" in raw[:-1]:
                raise FormatError("invalid ASCII .locres FString terminator")
            try:
                return raw[:-1].decode("ascii")
            except UnicodeDecodeError as exc:
                raise FormatError(
                    "non-ASCII bytes in positive-length .locres FString"
                ) from exc
        size = -length * 2
        raw = self.read(size)
        if size % 2 or not raw.endswith(b"\0\0"):
            raise FormatError("invalid UTF-16 .locres FString terminator")
        try:
            value = raw[:-2].decode("utf-16le")
        except UnicodeDecodeError as exc:
            raise FormatError("invalid UTF-16 .locres FString") from exc
        if "\0" in value:
            raise FormatError("embedded NUL in .locres FString")
        return value


@dataclass
class _LocresKey:
    key: str
    source_hash: int
    string_index: int


@dataclass
class _LocresNamespace:
    name: str
    keys: list[_LocresKey] = field(default_factory=list)


def _encode_fstring(value: str) -> bytes:
    if "\0" in value:
        raise FormatError(".locres strings cannot contain NUL characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise FormatError(
            ".locres strings contain an unpaired Unicode surrogate"
        ) from exc
    terminated = value + "\0"
    if terminated.isascii():
        raw = terminated.encode("ascii")
        return struct.pack("<i", len(raw)) + raw
    raw = terminated.encode("utf-16le")
    return struct.pack("<i", -(len(raw) // 2)) + raw


class LocresAdapter(FormatAdapter):
    name = "locres"
    extensions = (".locres",)
    supported_version = SUPPORTED_VERSION

    def detect(self, data: str | bytes, filename: str = "") -> bool:
        if filename.lower().endswith(self.extensions):
            return True
        return isinstance(data, bytes) and data.startswith(LOCRES_MAGIC)

    def parse(self, data: str | bytes, filename: str = "") -> Document:
        if not isinstance(data, bytes):
            raise FormatError(".locres is binary; bytes input is required")
        if len(data) < _HEADER_SIZE:
            raise FormatError("truncated .locres header")
        if not data.startswith(LOCRES_MAGIC):
            raise FormatError(
                "invalid .locres magic (legacy resources are unsupported)"
            )
        version = data[16]
        if version != SUPPORTED_VERSION:
            raise FormatError(
                f"unsupported .locres version {version}; only VersionCompact "
                f"({SUPPORTED_VERSION}) is supported"
            )
        string_offset = struct.unpack("<Q", data[17:25])[0]
        if not _HEADER_SIZE <= string_offset <= len(data) - 4:
            raise FormatError("invalid .locres string-table offset")
        reader = _Reader(data, _HEADER_SIZE)
        namespace_count = reader.u32()
        if namespace_count > (string_offset - reader.position) // 8:
            raise FormatError("implausible .locres namespace count")
        namespaces: list[_LocresNamespace] = []
        entries: list[Entry] = []
        seen: set[tuple[str, str]] = set()
        for _ in range(namespace_count):
            namespace = reader.fstring()
            key_count = reader.u32()
            if key_count > (string_offset - reader.position) // 12:
                raise FormatError("implausible .locres key count")
            native_namespace = _LocresNamespace(namespace)
            namespaces.append(native_namespace)
            for _ in range(key_count):
                key = reader.fstring()
                source_hash = reader.u32()
                string_index = reader.u32()
                if (namespace, key) in seen:
                    raise FormatError(f"duplicate .locres key {namespace}/{key}")
                seen.add((namespace, key))
                native_namespace.keys.append(_LocresKey(key, source_hash, string_index))
        if reader.position != string_offset:
            raise FormatError(".locres key records overlap the string table")
        table = _Reader(data, string_offset)
        string_count = table.u32()
        if string_count > (len(data) - table.position) // 4:
            raise FormatError("implausible .locres string count")
        strings = [table.fstring() for _ in range(string_count)]
        if table.position != len(data):
            raise FormatError("trailing bytes after .locres string table")
        for namespace in namespaces:
            for key in namespace.keys:
                if key.string_index >= len(strings):
                    raise FormatError(
                        f".locres key {namespace.name}/{key.key} has invalid string index"
                    )
                source = strings[key.string_index]
                entries.append(
                    Entry(
                        f"{namespace.name}\x00{key.key}",
                        source,
                        source,
                        namespace.name,
                        extract_placeholders(source),
                        (
                            ("format", "locres"),
                            ("filename", filename),
                            ("namespace", namespace.name),
                            ("key", key.key),
                            ("source_hash", str(key.source_hash)),
                            ("string_index", str(key.string_index)),
                        ),
                    )
                )
        native = {
            "namespaces": namespaces,
            "strings": strings,
            "keys": [key for namespace in namespaces for key in namespace.keys],
        }
        return self._document(
            entries,
            native,
            {"version": version, "source_data": data},
        )

    def render(self, document: Document) -> bytes:
        if document.format != self.name:
            raise FormatError("LocresAdapter can only render .locres documents")
        if len(document.entries) != len(document.native["keys"]):
            raise FormatError(".locres document key structure has changed")
        issues = validate_document(document)
        if any(issue.severity == "error" for issue in issues):
            raise FormatError("; ".join(issue.message for issue in issues))
        expected = [
            (namespace.name, key, document.native["strings"][key.string_index])
            for namespace in document.native["namespaces"]
            for key in namespace.keys
        ]
        for entry, (namespace, key, source) in zip(
            document.entries, expected, strict=True
        ):
            if entry.id != f"{namespace}\x00{key.key}" or entry.source != source:
                raise FormatError(
                    f".locres entry {entry.id!r} source or order has changed"
                )
        namespaces = copy.deepcopy(document.native["namespaces"])
        flat_keys = [key for namespace in namespaces for key in namespace.keys]
        if all(entry.target == entry.source for entry in document.entries):
            return document.metadata["source_data"]
        strings = list(document.native["strings"])
        for entry, key in zip(document.entries, flat_keys, strict=True):
            if entry.target == entry.source:
                continue
            try:
                key.string_index = strings.index(entry.target)
            except ValueError:
                key.string_index = len(strings)
                strings.append(entry.target)
        keys_blob = bytearray(struct.pack("<I", len(namespaces)))
        for namespace in namespaces:
            keys_blob.extend(_encode_fstring(namespace.name))
            keys_blob.extend(struct.pack("<I", len(namespace.keys)))
            for key in namespace.keys:
                keys_blob.extend(_encode_fstring(key.key))
                keys_blob.extend(struct.pack("<II", key.source_hash, key.string_index))
        string_offset = _HEADER_SIZE + len(keys_blob)
        output = bytearray(LOCRES_MAGIC + bytes([SUPPORTED_VERSION]))
        output.extend(struct.pack("<Q", string_offset))
        output.extend(keys_blob)
        output.extend(struct.pack("<I", len(strings)))
        for value in strings:
            output.extend(_encode_fstring(value))
        return bytes(output)

    def validate(self, value: Document | str | bytes) -> tuple[ValidationIssue, ...]:
        issues = super().validate(value)
        document = value if isinstance(value, Document) else None
        if document is not None:
            try:
                reparsed = self.parse(self.render(document))
                issues += validate_document(reparsed)
            except FormatError as exc:
                issues += (ValidationIssue("render", str(exc)),)
        return issues
