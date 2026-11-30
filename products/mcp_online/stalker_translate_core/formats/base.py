"""Shared contracts for stdlib-only localization format adapters."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any


class FormatError(ValueError):
    """Raised when input cannot be parsed or rendered without data loss."""


@dataclass(frozen=True)
class ValidationIssue:
    """A deterministic validation finding suitable for CLI/UI display."""

    code: str
    message: str
    entry_id: str = ""
    severity: str = "error"

    @property
    def ok(self) -> bool:
        return self.severity != "error"


@dataclass(frozen=True)
class Entry:
    """One translatable string, independent of its on-disk representation."""

    id: str
    source: str
    target: str = ""
    context: str = ""
    placeholders: tuple[str, ...] = ()
    provenance: tuple[tuple[str, str], ...] = ()

    @property
    def provenance_dict(self) -> dict[str, str]:
        return dict(self.provenance)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise FormatError("entry id must be a non-empty string")
        if not isinstance(self.source, str) or not isinstance(self.target, str):
            raise FormatError(f"entry {self.id!r}: source and target must be strings")
        if not self.placeholders:
            object.__setattr__(self, "placeholders", extract_placeholders(self.source))
        if self.placeholders and tuple(self.placeholders) != extract_placeholders(
            self.source
        ):
            raise FormatError(f"entry {self.id!r}: placeholders do not match source")


@dataclass(frozen=True)
class Document:
    """Ordered entries plus private adapter state needed for safe rendering."""

    format: str
    entries: tuple[Entry, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    native: Any = None

    def __post_init__(self) -> None:
        entries = tuple(self.entries)
        if not all(isinstance(entry, Entry) for entry in entries):
            raise FormatError("document entries must be Entry instances")
        ids = [entry.id for entry in entries]
        duplicates = sorted(key for key, count in Counter(ids).items() if count > 1)
        if duplicates:
            raise FormatError(f"duplicate entry ids: {', '.join(duplicates)}")
        object.__setattr__(self, "entries", entries)
        object.__setattr__(self, "metadata", dict(self.metadata))

    def extract(self, translations: Mapping[str, str] | None = None) -> Document:
        """Return a translated copy; unknown IDs and bad placeholders fail fast."""
        if translations is None:
            translations = {}
        unknown = sorted(set(translations) - {entry.id for entry in self.entries})
        if unknown:
            raise FormatError(f"unknown entry ids: {', '.join(unknown)}")
        entries = []
        for entry in self.entries:
            if entry.id not in translations:
                entries.append(entry)
                continue
            target = translations[entry.id]
            if not isinstance(target, str):
                raise FormatError(f"entry {entry.id!r}: translation must be a string")
            updated = replace(entry, target=target)
            issues = validate_entry(updated)
            if any(issue.severity == "error" for issue in issues):
                raise FormatError(
                    f"entry {entry.id!r}: translation rejected: placeholder "
                    + "; ".join(issue.message for issue in issues)
                )
            entries.append(updated)
        return replace(self, entries=tuple(entries))


# Longest/most specific constructs must precede their shorter relatives.
_PLACEHOLDER_PATTERNS = (
    r"\{\{[^{}]+\}\}",
    r"\{\{[A-Za-z_][\w.-]*(?::[^{}]+)?\}\}",
    r"\{[A-Za-z_][\w.-]*(?::[^{}]+)?\}",
    r"\{\d+(?:,\s*(?:number|plural|selectordinal|select)[^{}]*)?\}",
    r"\$\$[A-Za-z_][\w.]*\$\$",
    r"\$\{[^{}]+\}",
    r"\$[A-Za-z_][\w.]*",
    r"\[[A-Za-z_][\w.]*\]",
    r"\{\\[^{}]*\}",
    r"<(?:ph|g|x|bx|ex|bpt|ept|it)\b[^>]*>",
    r"</(?:ph|g|x|bx|ex|bpt|ept|it)>",
    r"</[A-Za-z][^>]*>",
    r"<[A-Za-z][^>/]*?(?:/[^>]*|)>",
    (
        r"%(?:\d+\$)?[-+#0 ']*(?:\d+|\*)?(?:\.(?:\d+|\*))?"
        r"(?:hh|ll|[hljztL])?[diouxXeEfFgGaAcspn%]"
    ),
    r"%%",
)
_PLACEHOLDER_RE = re.compile("|".join(f"(?:{item})" for item in _PLACEHOLDER_PATTERNS))


def extract_placeholders(text: str) -> tuple[str, ...]:
    """Extract common printf, ICU, .NET, Ren'Py, XML and ASS tokens in order."""
    return tuple(_PLACEHOLDER_RE.findall(text))


def placeholder_counts(text: str) -> Counter[str]:
    return Counter(extract_placeholders(text))


def validate_entry(entry: Entry) -> tuple[ValidationIssue, ...]:
    """Check ID, source snapshot and placeholder multiplicity/count fidelity."""
    issues: list[ValidationIssue] = []
    if not entry.id:
        issues.append(ValidationIssue("empty_id", "entry id is empty"))
    if tuple(entry.placeholders) != extract_placeholders(entry.source):
        issues.append(
            ValidationIssue(
                "source_placeholders",
                "stored placeholders no longer match source",
                entry.id,
            )
        )
    if entry.target:
        missing = placeholder_counts(entry.source) - placeholder_counts(entry.target)
        extra = placeholder_counts(entry.target) - placeholder_counts(entry.source)
        if missing or extra:
            details = []
            if missing:
                details.append("missing " + repr(dict(missing)))
            if extra:
                details.append("unexpected " + repr(dict(extra)))
            issues.append(
                ValidationIssue(
                    "placeholder_mismatch",
                    "; ".join(details),
                    entry.id,
                )
            )
    return tuple(issues)


def validate_document(document: Document) -> tuple[ValidationIssue, ...]:
    issues: list[ValidationIssue] = []
    ids: Counter[str] = Counter()
    for entry in document.entries:
        ids[entry.id] += 1
        issues.extend(validate_entry(entry))
    for entry_id, count in ids.items():
        if count > 1:
            issues.append(
                ValidationIssue(
                    "duplicate_id", f"entry id occurs {count} times", entry_id
                )
            )
    return tuple(issues)


def decode_text(data: str | bytes) -> str:
    """Decode UTF-8 (with optional BOM) without replacing malformed bytes."""
    if isinstance(data, str):
        return data
    if not isinstance(data, bytes):
        raise FormatError("input must be str or bytes")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FormatError(f"input is not valid UTF-8: {exc}") from exc


def without_bom(text: str) -> tuple[str, bool]:
    if text.startswith("\ufeff"):
        return text[1:], True
    return text, False


def apply_patches(text: str, patches: Iterable[tuple[int, int, str]]) -> str:
    """Apply non-overlapping character spans from right to left."""
    ordered = sorted(patches, key=lambda patch: (patch[0], patch[1]), reverse=True)
    end = len(text)
    for start, stop, value in ordered:
        if not 0 <= start <= stop <= end:
            raise FormatError("overlapping or out-of-range render patch")
        text = text[:start] + value + text[stop:]
        end = start
    return text


class FormatAdapter(ABC):
    """Unified detect -> parse -> extract -> render -> validate contract."""

    name: str
    extensions: tuple[str, ...] = ()

    @abstractmethod
    def detect(self, data: str | bytes, filename: str = "") -> bool:
        """Return whether this adapter claims the input, without parsing it."""

    @abstractmethod
    def parse(self, data: str | bytes, filename: str = "") -> Document:
        """Parse input, raising FormatError for malformed/unsupported data."""

    def extract(
        self,
        document: Document,
        translations: Mapping[str, str] | None = None,
    ) -> Document:
        if document.format != self.name:
            raise FormatError(f"expected {self.name} document, got {document.format!r}")
        return document.extract(translations)

    @abstractmethod
    def render(self, document: Document) -> str | bytes:
        """Render a validated document, preserving adapter-native structure."""

    def validate(self, value: Document | str | bytes) -> tuple[ValidationIssue, ...]:
        """Return structured findings; malformed raw input becomes an error issue."""
        if isinstance(value, Document):
            if value.format != self.name:
                return (
                    ValidationIssue(
                        "wrong_format",
                        f"expected {self.name} document, got {value.format!r}",
                    ),
                )
            return validate_document(value)
        try:
            return self.validate(self.parse(value))
        except FormatError as exc:
            return (ValidationIssue("malformed", str(exc)),)

    def _document(
        self,
        entries: Iterable[Entry],
        native: Any,
        metadata: Mapping[str, Any] | None = None,
    ) -> Document:
        return Document(self.name, tuple(entries), metadata or {}, native)
