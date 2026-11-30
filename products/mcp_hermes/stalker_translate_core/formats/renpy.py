"""Ren'Py dialogue/menu string adapter with old/new translation-block support."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass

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

_LABEL_RE = re.compile(r"^\s*label\s+([A-Za-z_]\w*)\s*:\s*(?:#.*)?$")
_TRANSLATE_RE = re.compile(
    r"^\s*translate\s+([A-Za-z][\w-]*)\s+([A-Za-z_][\w.]*)\s*:\s*(?:#.*)?$"
)
_STRING_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?:(?P<prefix>old|new)\s+|"
    r'(?P<character>[A-Za-z_]\w*)\s+)?(?P<quote>"""|\'\'\'|"|\')'
)


@dataclass
class _String:
    value: str
    start: int
    end: int
    quote: str
    next_line: int


def _closing(text: str, quote: str, start: int) -> int:
    index = start
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text.startswith(quote, index):
            return index
        index += 1
    return -1


def _read_string(
    lines: list[str], offsets: list[int], line_index: int, match: re.Match[str]
) -> _String:
    line = lines[line_index]
    quote = match.group("quote")
    opening = match.start("quote")
    raw = line
    consumed = 1
    closing = _closing(raw, quote, opening + len(quote))
    while closing < 0 and len(quote) == 3 and line_index + consumed < len(lines):
        raw += lines[line_index + consumed]
        consumed += 1
        closing = _closing(raw, quote, opening + len(quote))
    if closing < 0:
        raise FormatError(f"unterminated Ren'Py string on line {line_index + 1}")
    tail = raw[closing + len(quote) :].strip()
    if tail and not tail.startswith(("#", ":")) and not tail.startswith(" if "):
        raise FormatError(f"unsupported Ren'Py string suffix on line {line_index + 1}")
    literal = raw[opening : closing + len(quote)]
    try:
        value = ast.literal_eval(literal)
    except (SyntaxError, ValueError) as exc:
        raise FormatError(f"invalid Ren'Py string on line {line_index + 1}") from exc
    if not isinstance(value, str):
        raise FormatError("Ren'Py literal is not text")
    content_start = offsets[line_index] + opening + len(quote)
    content_end = offsets[line_index] + closing
    return _String(value, content_start, content_end, quote, line_index + consumed)


def _encode(value: str, quote: str) -> str:
    delimiter = quote[0]
    return (
        value.replace("\\", "\\\\")
        .replace(delimiter, "\\" + delimiter)
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


class RenPyAdapter(FormatAdapter):
    name = "renpy"
    extensions = (".rpy",)

    def detect(self, data: str | bytes, filename: str = "") -> bool:
        if filename.lower().endswith(self.extensions):
            return True
        text = decode_text(data)
        return bool(re.search(r"(?m)^\s*label\s+\w+\s*:", text)) and bool(
            re.search(r"""(?m)^\s*(?:\w+\s+)?["']""", text)
        )

    def parse(self, data: str | bytes, filename: str = "") -> Document:
        text, bom = without_bom(decode_text(data))
        lines = text.splitlines(keepends=True)
        offsets: list[int] = []
        offset = 0
        for line in lines:
            offsets.append(offset)
            offset += len(line)
        entries: list[Entry] = []
        patches: list[tuple[int, int, str, str, str]] = []
        label = "_global"
        translate_label = ""
        translate_indent = -1
        pending_old: _String | None = None
        ordinal = 0
        line_index = 0
        while line_index < len(lines):
            body = lines[line_index].rstrip("\r\n")
            label_match = _LABEL_RE.match(body)
            translate_match = _TRANSLATE_RE.match(body)
            if label_match:
                if pending_old is not None:
                    raise FormatError(
                        f"Ren'Py old string has no matching new in {label}"
                    )
                label = label_match.group(1)
                translate_label = ""
                pending_old = None
                ordinal = 0
                line_index += 1
                continue
            if translate_match:
                if pending_old is not None:
                    raise FormatError("Ren'Py old string has no matching new")
                translate_label = translate_match.group(2)
                translate_indent = len(body) - len(body.lstrip(" \t"))
                pending_old = None
                line_index += 1
                continue
            stripped = body.strip()
            if translate_label and stripped and not stripped.startswith("#"):
                indent = len(body) - len(body.lstrip(" \t"))
                if indent <= translate_indent:
                    if pending_old is not None:
                        raise FormatError("Ren'Py old string has no matching new")
                    translate_label = ""
                    pending_old = None
            match = _STRING_RE.match(body)
            if not match:
                line_index += 1
                continue
            try:
                string = _read_string(lines, offsets, line_index, match)
            except FormatError as exc:
                raise FormatError(str(exc)) from exc
            prefix = match.group("prefix")
            character = match.group("character") or ""
            current_label = translate_label or label
            if prefix == "old":
                if not translate_label or pending_old is not None:
                    raise FormatError("Ren'Py old must be inside a translate block")
                pending_old = string
                line_index = string.next_line
                continue
            elif prefix == "new":
                if not translate_label or pending_old is None:
                    raise FormatError("Ren'Py new has no matching old string")
                source = pending_old.value
                target = string.value
                native_string = string
                pending_old = None
            else:
                if translate_label:
                    raise FormatError(
                        "only old/new pairs are supported inside Ren'Py translate blocks"
                    )
                source = target = string.value
                native_string = string
            entry_id = f"{current_label}:{ordinal}"
            entries.append(
                Entry(
                    entry_id,
                    source,
                    target,
                    ", ".join(
                        item
                        for item in (
                            f"label: {current_label}",
                            f"speaker: {character}" if character else "",
                        )
                        if item
                    ),
                    extract_placeholders(source),
                    (
                        ("format", "renpy"),
                        ("filename", filename),
                        ("label", current_label),
                        ("ordinal", str(ordinal)),
                        ("speaker", character),
                    ),
                )
            )
            patches.append(
                (
                    native_string.start,
                    native_string.end,
                    native_string.value,
                    native_string.quote,
                    source,
                )
            )
            ordinal += 1
            line_index = string.next_line
        if pending_old is not None:
            raise FormatError("Ren'Py old string has no matching new at end of file")
        if not entries:
            raise FormatError("Ren'Py input contains no supported dialogue strings")
        return self._document(
            entries,
            patches,
            {"bom": bom, "source_text": text},
        )

    def render(self, document: Document) -> str:
        if document.format != self.name:
            raise FormatError("RenPyAdapter can only render Ren'Py documents")
        if len(document.entries) != len(document.native):
            raise FormatError("Ren'Py document string structure has changed")
        issues = validate_document(document)
        if any(issue.severity == "error" for issue in issues):
            raise FormatError("; ".join(issue.message for issue in issues))
        replacements = []
        for entry, (start, end, old, quote, source) in zip(
            document.entries, document.native, strict=True
        ):
            if source != entry.source:
                raise FormatError(f"Ren'Py entry {entry.id!r} source has changed")
            if entry.target != old:
                replacements.append((start, end, _encode(entry.target, quote)))
        rendered = apply_patches(document.metadata["source_text"], replacements)
        return ("\ufeff" if document.metadata["bom"] else "") + rendered
