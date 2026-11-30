"""Gettext PO adapter preserving comments, ordering and original text spans."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Any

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

_FIELD_RE = re.compile(
    r"^(msgctxt|msgid_plural|msgid|msgstr)(?:\[(\d+)\])?[ \t]+"
    r'("(?:[^"\\\r\n]|\\.)*")[ \t]*$'
)
_CONTINUATION_RE = re.compile(r'^[ \t]*("(?:[^"\\\r\n]|\\.)*")[ \t]*$')


@dataclass
class _Field:
    kind: str
    plural: int | None
    segments: list[tuple[int, int, str]] = field(default_factory=list)
    current: list[str] = field(default_factory=list)

    @property
    def value(self) -> str:
        return "".join(self.current)


@dataclass
class _Block:
    fields: dict[str, _Field] = field(default_factory=dict)
    comments: list[str] = field(default_factory=list)
    header: bool = False


def _unquote(raw: str) -> str:
    try:
        value = ast.literal_eval(raw)
    except (SyntaxError, ValueError) as exc:
        raise FormatError(f"invalid PO quoted string {raw!r}") from exc
    if not isinstance(value, str):
        raise FormatError("PO string literal did not decode to text")
    return value


def _quote(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _make_entry(block: _Block, ordinal: int, filename: str) -> list[Entry]:
    fields = block.fields
    if "msgid" not in fields:
        if fields:
            raise FormatError("PO entry is missing msgid")
        return []
    if "msgstr" not in fields and "msgstr[0]" not in fields:
        raise FormatError(f"PO msgid {fields['msgid'].value!r} is missing msgstr")
    plural_keys = {key for key in fields if key.startswith("msgstr[")}
    if plural_keys and "msgstr" in fields:
        raise FormatError("PO entry mixes singular msgstr and plural msgstr[n]")
    if plural_keys and "msgid_plural" not in fields:
        raise FormatError("PO msgstr[n] requires msgid_plural")
    indices = sorted(int(key[7:-1]) for key in plural_keys)
    if indices and indices != list(range(len(indices))):
        raise FormatError("PO plural indexes must be contiguous starting at zero")
    context = fields.get("msgctxt").value if "msgctxt" in fields else ""
    msgid = fields["msgid"].value
    base_id = f"{context}\x00{msgid}" if context else msgid
    provenance = [
        ("format", "po"),
        ("filename", filename),
        ("ordinal", str(ordinal)),
        ("msgid", msgid),
    ]
    if context:
        provenance.append(("msgctxt", context))
    if not indices:
        return [
            Entry(
                base_id,
                msgid,
                fields["msgstr"].value,
                context,
                extract_placeholders(msgid),
                tuple(provenance),
            )
        ]
    plural = fields["msgid_plural"].value
    entries = []
    for index in indices:
        source = msgid if index == 0 else plural
        key = (
            ("msgstr[0]" if "msgstr[0]" in fields else "msgstr")
            if index == 0
            else f"msgstr[{index}]"
        )
        target = fields[key].value if key in fields else ""
        entries.append(
            Entry(
                f"{base_id}\x00{index}",
                source,
                target,
                context or plural,
                extract_placeholders(source),
                tuple(provenance + [("plural_index", str(index))]),
            )
        )
    return entries


class POAdapter(FormatAdapter):
    name = "po"
    extensions = (".po", ".pot")

    def detect(self, data: str | bytes, filename: str = "") -> bool:
        if filename.lower().endswith(self.extensions):
            return True
        text = decode_text(data)
        return bool(re.search(r"(?m)^msgid\s+[\"']", text)) and bool(
            re.search(r"(?m)^msgstr(?:\[\d+\])?\s+[\"']", text)
        )

    def parse(self, data: str | bytes, filename: str = "") -> Document:
        text, bom = without_bom(decode_text(data))
        blocks: list[_Block] = []
        block = _Block()
        offset = 0
        for line_number, line in enumerate(text.splitlines(keepends=True), 1):
            body = line.rstrip("\r\n")
            try:
                if not body.strip():
                    if block.fields:
                        blocks.append(block)
                    block = _Block()
                elif body.startswith("#"):
                    block.comments.append(body)
                elif body.startswith("#~"):
                    # Obsolete entries are deliberately retained as raw comments.
                    block.comments.append(body)
                else:
                    match = _FIELD_RE.match(body)
                    continuation = _CONTINUATION_RE.match(body)
                    if match:
                        kind, plural_text, raw = match.groups()
                        key = kind if plural_text is None else f"{kind}[{plural_text}]"
                        if key in block.fields:
                            raise FormatError(f"duplicate PO field {key}")
                        if kind == "msgid" and "msgid" in block.fields:
                            blocks.append(block)
                            block = _Block()
                        current = block.fields.setdefault(
                            key,
                            _Field(kind, int(plural_text) if plural_text else None),
                        )
                        current.current.append(_unquote(raw))
                        start = offset + match.start(3) + 1
                        current.segments.append(
                            (start, start + len(raw) - 2, raw[1:-1])
                        )
                    elif continuation and block.fields:
                        raw = continuation.group(1)
                        current = list(block.fields.values())[-1]
                        current.current.append(_unquote(raw))
                        start = offset + continuation.start(1) + 1
                        current.segments.append(
                            (start, start + len(raw) - 2, raw[1:-1])
                        )
                    else:
                        raise FormatError("unrecognized PO syntax")
            except FormatError as exc:
                raise FormatError(f"PO line {line_number}: {exc}") from exc
            offset += len(line)
        if block.fields:
            blocks.append(block)
        if not blocks:
            raise FormatError("PO input contains no entries")
        entries: list[Entry] = []
        rendered: list[dict[str, Any]] = []
        metadata: dict[str, Any] = {"bom": bom, "source_text": text}
        for block in blocks:
            block.header = (
                "msgid" in block.fields
                and block.fields["msgid"].value == ""
                and "msgctxt" not in block.fields
            )
            if block.header:
                header = block.fields.get("msgstr")
                if header:
                    metadata["header"] = header.value
                    for match in re.finditer(
                        r"(?m)^([\w-]+):\s*(.*?)\s*$", header.value
                    ):
                        metadata[match.group(1).lower().replace("-", "_")] = (
                            match.group(2)
                        )
                continue
            new_entries = _make_entry(block, len(entries), filename)
            entries.extend(new_entries)
            native_block = {
                key: {
                    "spans": [(start, end) for start, end, _ in value.segments],
                    "value": value.value,
                }
                for key, value in block.fields.items()
            }
            rendered.extend([native_block] * len(new_entries))
        return self._document(entries, rendered, metadata)

    def render(self, document: Document) -> str:
        if document.format != self.name:
            raise FormatError("POAdapter can only render PO documents")
        if len(document.entries) != len(document.native):
            raise FormatError("PO document entry structure has changed")
        issues = validate_document(document)
        if any(issue.severity == "error" for issue in issues):
            raise FormatError("; ".join(issue.message for issue in issues))
        patches: list[tuple[int, int, str]] = []
        for entry, block in zip(document.entries, document.native, strict=True):
            plural_text = entry.provenance_dict.get("plural_index")
            expected_source = block["msgid"]["value"]
            if plural_text is not None and int(plural_text) > 0:
                expected_source = block["msgid_plural"]["value"]
            if entry.source != expected_source:
                raise FormatError(f"PO entry {entry.id!r} source has changed")
            plural_index = int(plural_text) if plural_text is not None else None
            key = f"msgstr[{plural_index}]" if plural_index is not None else "msgstr"
            native_field = block.get(key)
            if not native_field:
                raise FormatError(f"PO entry {entry.id!r} has no render field")
            patches.extend(
                self._field_patches(
                    entry.id, native_field["spans"], native_field["value"], entry.target
                )
            )
        rendered = apply_patches(document.metadata["source_text"], patches)
        return ("\ufeff" if document.metadata["bom"] else "") + rendered

    @staticmethod
    def _field_patches(
        entry_id: str,
        spans: list[tuple[int, int]],
        old_value: str,
        value: str,
    ) -> list[tuple[int, int, str]]:
        if value == old_value:
            return []
        if not spans:
            raise FormatError(f"PO entry {entry_id!r} has an empty field")
        escaped = _quote(value)
        patches = [(spans[0][0], spans[0][1], escaped)]
        patches.extend((start, end, "") for start, end in spans[1:])
        return patches
