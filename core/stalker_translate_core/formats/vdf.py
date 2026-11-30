"""Valve KeyValues (text VDF) adapter with a comment-aware recursive parser."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .base import (
    Document,
    Entry,
    FormatAdapter,
    FormatError,
    apply_patches,
    decode_text,
    extract_placeholders,
    validate_document,
    without_bom,
)


@dataclass(frozen=True)
class _Token:
    kind: str
    value: str
    start: int
    end: int
    quoted: bool = False


@dataclass
class _Node:
    key: str
    path: tuple[str, ...]
    start: int
    end: int
    value: str | None = None
    value_span: tuple[int, int] | None = None
    value_quoted: bool = False
    children: list[_Node] = field(default_factory=list)


def _unescape(raw: str) -> str:
    result: list[str] = []
    index = 0
    escapes = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
    while index < len(raw):
        if raw[index] == "\\" and index + 1 < len(raw):
            result.append(escapes.get(raw[index + 1], raw[index + 1]))
            index += 2
        else:
            result.append(raw[index])
            index += 1
    return "".join(result)


def _escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if text.startswith("//", index):
            newline = text.find("\n", index + 2)
            index = len(text) if newline < 0 else newline + 1
            continue
        if text.startswith("/*", index):
            end = text.find("*/", index + 2)
            if end < 0:
                raise FormatError("unterminated VDF block comment")
            index = end + 2
            continue
        if char in "{}":
            tokens.append(_Token(char, char, index, index + 1))
            index += 1
            continue
        start = index
        if char == '"':
            index += 1
            content_start = index
            while index < len(text):
                if text[index] == "\\":
                    index += 2
                    continue
                if text[index] == '"':
                    raw = text[content_start:index]
                    tokens.append(
                        _Token("string", _unescape(raw), start, index + 1, True)
                    )
                    index += 1
                    break
                index += 1
            else:
                raise FormatError(f"unterminated VDF string at character {start}")
            continue
        while (
            index < len(text) and not text[index].isspace() and text[index] not in '{}"'
        ):
            if text.startswith("//", index) or text.startswith("/*", index):
                break
            index += 1
        if index == start:
            raise FormatError(f"unexpected VDF character {text[index]!r}")
        tokens.append(_Token("bare", text[start:index], start, index))
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens = tokens
        self.index = 0

    def peek(self) -> _Token | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self, kind: str | None = None) -> _Token:
        token = self.peek()
        if token is None:
            raise FormatError("unexpected end of VDF input")
        if kind is not None and token.kind != kind:
            raise FormatError(f"expected {kind!r}, found {token.value!r}")
        self.index += 1
        return token

    def object(self, path: tuple[str, ...] = (), depth: int = 0) -> _Node:
        if depth > 100:
            raise FormatError("VDF nesting exceeds 100 levels")
        opening = self.take("{")
        node = _Node(path[-1] if path else "", path, opening.start, opening.end)
        while True:
            token = self.peek()
            if token is None:
                raise FormatError("unterminated VDF object")
            if token.kind == "}":
                node.end = self.take("}").end
                return node
            if token.kind not in ("string", "bare"):
                raise FormatError(f"invalid VDF key {token.value!r}")
            key = self.take().value
            if not key:
                raise FormatError("VDF keys cannot be empty")
            child_path = path + (key,)
            if any(child.key == key for child in node.children):
                raise FormatError(f"duplicate VDF key {key!r}")
            value = self.peek()
            if value is None:
                raise FormatError(f"VDF key {key!r} has no value")
            if value.kind == "{":
                child = self.object(child_path, depth + 1)
            elif value.kind in ("string", "bare"):
                scalar = self.take()
                child = _Node(
                    key,
                    child_path,
                    scalar.start,
                    scalar.end,
                    scalar.value,
                    (scalar.start, scalar.end),
                    scalar.quoted,
                )
            else:
                raise FormatError(f"VDF key {key!r} requires a value or object")
            node.children.append(child)


class VDFAdapter(FormatAdapter):
    name = "vdf"
    extensions = (".vdf",)

    def detect(self, data: str | bytes, filename: str = "") -> bool:
        if filename.lower().endswith(self.extensions):
            return True
        text = decode_text(data)
        return bool(re.search(r'(?m)^\s*"[^"\\]+"\s*\{', text))

    def parse(self, data: str | bytes, filename: str = "") -> Document:
        text, bom = without_bom(decode_text(data))
        tokens = _tokenize(text)
        parser = _Parser(tokens)
        if not tokens:
            raise FormatError("VDF input is empty")
        root_key = parser.take()
        if root_key.kind not in ("string", "bare"):
            raise FormatError("VDF root must be a named key")
        root = parser.object((root_key.value,))
        if parser.peek() is not None:
            raise FormatError("trailing data after VDF root object")
        entries: list[Entry] = []
        leaves: list[_Node] = []

        def visit(node: _Node) -> None:
            for child in node.children:
                if child.children:
                    visit(child)
                elif child.value is not None:
                    if child.value is None or child.value_span is None:
                        raise FormatError("VDF scalar has no value")
                    ordinal = len(entries)
                    entries.append(
                        Entry(
                            "\x00".join(child.path),
                            child.value,
                            child.value,
                            "\x00".join(child.path[:-1]),
                            extract_placeholders(child.value),
                            (
                                ("format", "vdf"),
                                ("filename", filename),
                                ("path", "\\".join(child.path)),
                                ("ordinal", str(ordinal)),
                            ),
                        )
                    )
                    leaves.append(child)

        visit(root)
        return self._document(
            entries,
            leaves,
            {"bom": bom, "source_text": text, "root": root_key.value},
        )

    def render(self, document: Document) -> str:
        if document.format != self.name:
            raise FormatError("VDFAdapter can only render VDF documents")
        if len(document.entries) != len(document.native):
            raise FormatError("VDF document entry structure has changed")
        issues = validate_document(document)
        if any(issue.severity == "error" for issue in issues):
            raise FormatError("; ".join(issue.message for issue in issues))
        patches: list[tuple[int, int, str]] = []
        for entry, leaf in zip(document.entries, document.native, strict=True):
            if entry.source != leaf.value:
                raise FormatError(f"VDF entry {entry.id!r} source has changed")
            if entry.target == leaf.value:
                continue
            if leaf.value_span is None:
                raise FormatError(f"VDF entry {entry.id!r} has no value span")
            if leaf.value_quoted or re.search(r'[\s{}"]', entry.target):
                rendered = f'"{_escape(entry.target)}"'
            else:
                rendered = entry.target
            patches.append((*leaf.value_span, rendered))
        result = apply_patches(document.metadata["source_text"], patches)
        return ("\ufeff" if document.metadata["bom"] else "") + result
