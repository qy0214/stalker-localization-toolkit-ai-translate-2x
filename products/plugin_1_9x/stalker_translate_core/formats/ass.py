"""Advanced SubStation Alpha dialogue adapter (ASS/SSA Events section)."""

from __future__ import annotations

import re

from .base import (
    Document,
    Entry,
    FormatAdapter,
    FormatError,
    ValidationIssue,
    apply_patches,
    decode_text,
    extract_placeholders,
    validate_document,
    without_bom,
)

_TIMESTAMP_RE = re.compile(r"^\d:\d{2}:\d{2}\.\d{2}$")


def _timestamp(value: str) -> int:
    if not _TIMESTAMP_RE.match(value):
        raise FormatError(f"invalid ASS timestamp {value!r}")
    hours, minutes, rest = value.split(":")
    seconds, centiseconds = rest.split(".")
    total = (int(hours) * 3600 + int(minutes) * 60 + int(seconds)) * 100
    total += int(centiseconds)
    if int(minutes) >= 60 or int(seconds) >= 60:
        raise FormatError(f"invalid ASS timestamp {value!r}")
    return total


class ASSAdapter(FormatAdapter):
    name = "ass"
    extensions = (".ass", ".ssa")

    def detect(self, data: str | bytes, filename: str = "") -> bool:
        if filename.lower().endswith(self.extensions):
            return True
        text = decode_text(data)
        return "[Events]" in text and bool(
            re.search(r"(?im)^Format:.*\bText\s*$", text)
        )

    def parse(self, data: str | bytes, filename: str = "") -> Document:
        text, bom = without_bom(decode_text(data))
        lines = text.splitlines(keepends=True)
        section = ""
        fields: list[str] | None = None
        entries: list[Entry] = []
        spans: list[tuple[int, int]] = []
        offset = 0
        for line_number, line in enumerate(lines, 1):
            line_start = offset
            offset += len(line)
            body = line.rstrip("\r\n")
            stripped = body.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                section = stripped[1:-1].strip().lower()
                continue
            if section == "events" and stripped.lower().startswith("format:"):
                if fields is not None:
                    raise FormatError("ASS Events section has multiple Format lines")
                fields = [item.strip() for item in stripped.split(":", 1)[1].split(",")]
                if len(fields) != len(set(fields)) or not {
                    "Start",
                    "End",
                    "Text",
                }.issubset(fields):
                    raise FormatError(
                        "ASS Format must uniquely contain Start, End, Text"
                    )
                continue
            if section == "events" and stripped.lower().startswith("dialogue:"):
                if fields is None:
                    raise FormatError("ASS Dialogue appears before its Format line")
                values = stripped.split(":", 1)[1].split(",", len(fields) - 1)
                if len(values) != len(fields):
                    raise FormatError(
                        f"ASS Dialogue line {line_number} has missing fields"
                    )
                record = dict(zip(fields, values, strict=True))
                start = _timestamp(record["Start"].strip())
                end = _timestamp(record["End"].strip())
                if end <= start:
                    raise FormatError(
                        f"ASS Dialogue line {line_number} has invalid timing"
                    )
                for numeric in ("Layer", "MarginL", "MarginR", "MarginV"):
                    if numeric in record and not record[numeric].strip().isdigit():
                        raise FormatError(
                            f"ASS Dialogue line {line_number}: invalid {numeric}"
                        )
                dialogue_text = values[-1]
                if not dialogue_text:
                    raise FormatError(f"ASS Dialogue line {line_number} has empty text")
                if dialogue_text.count("{") != dialogue_text.count("}"):
                    raise FormatError(
                        f"ASS Dialogue line {line_number}: unbalanced override braces"
                    )
                style = record.get("Style", "").strip()
                speaker = record.get("Name", "").strip()
                effect = record.get("Effect", "").strip()
                context = ", ".join(
                    item
                    for item in (
                        f"speaker: {speaker}" if speaker else "",
                        f"style: {style}" if style else "",
                        f"effect: {effect}" if effect else "",
                    )
                    if item
                )
                ordinal = len(entries)
                text_start = line_start + body.index(
                    dialogue_text, len(body) - len(dialogue_text)
                )
                entries.append(
                    Entry(
                        f"event:{ordinal}",
                        dialogue_text,
                        dialogue_text,
                        context,
                        extract_placeholders(dialogue_text),
                        (
                            ("format", "ass"),
                            ("filename", filename),
                            ("line", str(line_number)),
                            ("style", style),
                            ("speaker", speaker),
                        ),
                    )
                )
                spans.append((text_start, text_start + len(dialogue_text)))
        if fields is None:
            raise FormatError("ASS input has no Events Format line")
        if not entries:
            raise FormatError("ASS input has no Dialogue events")
        return self._document(
            entries,
            spans,
            {
                "bom": bom,
                "source_text": text,
                "format_fields": tuple(fields),
            },
        )

    def render(self, document: Document) -> str:
        if document.format != self.name:
            raise FormatError("ASSAdapter can only render ASS documents")
        if len(document.entries) != len(document.native):
            raise FormatError("ASS document event structure has changed")
        issues = validate_document(document)
        for entry in document.entries:
            if entry.target.count("{") != entry.target.count("}"):
                issues += (
                    ValidationIssue(
                        "ass_braces", "unbalanced override braces", entry.id
                    ),
                )
        if any(issue.severity == "error" for issue in issues):
            raise FormatError("; ".join(issue.message for issue in issues))
        source_text = document.metadata["source_text"]
        patches = []
        for entry, span in zip(document.entries, document.native, strict=True):
            if source_text[span[0] : span[1]] != entry.source:
                raise FormatError(f"ASS entry {entry.id!r} source has changed")
            patches.append((span[0], span[1], entry.target))
        rendered = apply_patches(source_text, patches)
        return ("\ufeff" if document.metadata["bom"] else "") + rendered

    def validate(self, value: Document | str | bytes) -> tuple[ValidationIssue, ...]:
        issues = super().validate(value)
        document = value if isinstance(value, Document) else None
        if document is not None:
            for entry in document.entries:
                if entry.target and entry.target.count("{") != entry.target.count("}"):
                    issues += (
                        ValidationIssue(
                            "ass_braces", "unbalanced override braces", entry.id
                        ),
                    )
        return issues
