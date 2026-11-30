"""SubRip (SRT) adapter retaining cue numbering, timing and line endings."""

from __future__ import annotations

import re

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

_TIMING_RE = re.compile(
    r"^(\d{2,}):([0-5]\d):([0-5]\d),(\d{3})"
    r"[ \t]+-->[ \t]+"
    r"(\d{2,}):([0-5]\d):([0-5]\d),(\d{3})"
    r"(?:[ \t]+.*)?$"
)


def _milliseconds(parts: tuple[str, ...]) -> int:
    hours, minutes, seconds, millis = (int(part) for part in parts)
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _timing(line: str) -> tuple[int, int]:
    match = _TIMING_RE.match(line)
    if not match:
        raise FormatError(f"invalid SRT timestamp {line!r}")
    start = _milliseconds(match.groups()[:4])
    end = _milliseconds(match.groups()[4:])
    if end <= start:
        raise FormatError("SRT cue end must be later than its start")
    return start, end


class SRTAdapter(FormatAdapter):
    name = "srt"
    extensions = (".srt",)

    def detect(self, data: str | bytes, filename: str = "") -> bool:
        if filename.lower().endswith(self.extensions):
            return True
        text = decode_text(data)
        return bool(re.search(r"(?m)^\d+\s*\r?\n\d{2,}:\d\d:\d\d,\d{3}\s+-->", text))

    def parse(self, data: str | bytes, filename: str = "") -> Document:
        text, bom = without_bom(decode_text(data))
        lines = text.splitlines(keepends=True)
        groups: list[list[tuple[int, str]]] = []
        current: list[tuple[int, str]] = []
        offset = 0
        for line in lines:
            if not line.strip():
                if current:
                    groups.append(current)
                    current = []
            else:
                current.append((offset, line))
            offset += len(line)
        if current:
            groups.append(current)
        if not groups:
            raise FormatError("SRT input contains no cues")
        entries: list[Entry] = []
        spans: list[tuple[int, int]] = []
        seen_ids: set[str] = set()
        for ordinal, group in enumerate(groups, 1):
            if len(group) < 3:
                raise FormatError(f"SRT cue {ordinal} is missing text")
            for position in range(2, len(group) - 1):
                if (
                    group[position][1].strip().isdigit()
                    and "-->" in group[position + 1][1]
                ):
                    raise FormatError("SRT cues must be separated by a blank line")
            index = group[0][1].strip()
            if not index.isdigit() or int(index) <= 0:
                raise FormatError(f"invalid SRT cue index {index!r}")
            if index in seen_ids:
                raise FormatError(f"duplicate SRT cue index {index}")
            seen_ids.add(index)
            timing = group[1][1].rstrip("\r\n")
            _timing(timing)
            body = "".join(line for _, line in group[2:])
            if body.endswith("\r\n"):
                body = body[:-2]
            elif body.endswith(("\r", "\n")):
                body = body[:-1]
            if not body:
                raise FormatError(f"SRT cue {index} has empty text")
            content_start = group[2][0]
            content_end = content_start + len(body)
            entries.append(
                Entry(
                    index,
                    body,
                    body,
                    timing,
                    extract_placeholders(body),
                    (
                        ("format", "srt"),
                        ("filename", filename),
                        ("ordinal", str(ordinal)),
                        ("timecode", timing),
                    ),
                )
            )
            spans.append((content_start, content_end))
        return self._document(
            entries,
            spans,
            {"bom": bom, "source_text": text, "cue_count": len(entries)},
        )

    def render(self, document: Document) -> str:
        if document.format != self.name:
            raise FormatError("SRTAdapter can only render SRT documents")
        if len(document.entries) != len(document.native):
            raise FormatError("SRT document cue structure has changed")
        issues = validate_document(document)
        if any(issue.severity == "error" for issue in issues):
            raise FormatError("; ".join(issue.message for issue in issues))
        source_text = document.metadata["source_text"]
        patches = []
        for entry, span in zip(document.entries, document.native, strict=True):
            if source_text[span[0] : span[1]] != entry.source:
                raise FormatError(f"SRT entry {entry.id!r} source has changed")
            patches.append((span[0], span[1], entry.target))
        rendered = apply_patches(source_text, patches)
        return ("\ufeff" if document.metadata["bom"] else "") + rendered
