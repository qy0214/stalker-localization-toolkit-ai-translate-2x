"""JSON localization adapter for ordered nested objects and arrays."""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from .base import (
    Document,
    Entry,
    FormatAdapter,
    FormatError,
    ValidationIssue,
    decode_text,
    extract_placeholders,
    validate_document,
    without_bom,
)


def _reject_constant(value: str) -> None:
    raise FormatError(f"non-standard JSON number {value!r}")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise FormatError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _path_id(path: tuple[str | int, ...]) -> str:
    return "/" + "/".join(
        str(part).replace("~", "~0").replace("/", "~1") for part in path
    )


def _context(path: tuple[str | int, ...]) -> str:
    return _path_id(path[:-1]) if len(path) > 1 else ""


def _walk_strings(
    value: Any,
    path: tuple[str | int, ...],
    filename: str,
    paths: list[tuple[str | int, ...]],
) -> list[Entry]:
    entries: list[Entry] = []
    if isinstance(value, dict):
        for key, child in value.items():
            entries.extend(_walk_strings(child, path + (key,), filename, paths))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            entries.extend(_walk_strings(child, path + (index,), filename, paths))
    elif isinstance(value, str):
        paths.append(path)
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise FormatError("JSON contains an unpaired Unicode surrogate") from exc
        entries.append(
            Entry(
                _path_id(path),
                value,
                value,
                _context(path),
                extract_placeholders(value),
                (
                    ("format", "json"),
                    ("filename", filename),
                    ("path", _path_id(path)),
                ),
            )
        )
    return entries


def _get_path(root: Any, path: tuple[str | int, ...]) -> Any:
    current = root
    try:
        for part in path:
            if (
                isinstance(current, list)
                and isinstance(part, int)
                or isinstance(current, dict)
                and isinstance(part, str)
            ):
                current = current[part]
            else:
                raise FormatError("JSON document structure has changed")
    except (IndexError, KeyError) as exc:
        raise FormatError("JSON document structure has changed") from exc
    return current


def _set_path(root: Any, path: tuple[str | int, ...], value: str) -> None:
    current = root
    for part in path[:-1]:
        if (
            isinstance(current, list)
            and isinstance(part, int)
            or isinstance(current, dict)
            and isinstance(part, str)
        ):
            current = current[part]
        else:
            raise FormatError("JSON document structure has changed")
    last = path[-1]
    if (
        isinstance(current, list)
        and isinstance(last, int)
        or isinstance(current, dict)
        and isinstance(last, str)
    ):
        current[last] = value
    else:
        raise FormatError("JSON document structure has changed")


class JSONLocalizationAdapter(FormatAdapter):
    name = "json"
    extensions = (".json",)

    def detect(self, data: str | bytes, filename: str = "") -> bool:
        if filename.lower().endswith(self.extensions):
            return True
        text = decode_text(data).lstrip()
        return text.startswith(("{", "["))

    def parse(self, data: str | bytes, filename: str = "") -> Document:
        text, bom = without_bom(decode_text(data))
        try:
            root = json.loads(
                text,
                object_pairs_hook=_unique_object,
                parse_constant=_reject_constant,
            )
        except json.JSONDecodeError as exc:
            raise FormatError(
                f"JSON line {exc.lineno}, column {exc.colno}: {exc.msg}"
            ) from exc
        if not isinstance(root, (dict, list)):
            raise FormatError("JSON localization root must be an object or array")
        entries = _walk_strings(root, (), filename, paths := [])
        indent: int | None = None
        if re.search(r"(?m)^ {2}\S", text):
            indent = 2
        elif re.search(r"(?m)^ {4}\S", text):
            indent = 4
        return self._document(
            entries,
            {"root": root, "paths": paths},
            {
                "bom": bom,
                "indent": indent,
                "trailing_newline": text.endswith(("\r", "\n")),
            },
        )

    def render(self, document: Document) -> str:
        if document.format != self.name:
            raise FormatError("JSONLocalizationAdapter can only render JSON documents")
        if len(document.entries) != len(document.native["paths"]):
            raise FormatError("JSON document entry structure has changed")
        issues = validate_document(document)
        if any(issue.severity == "error" for issue in issues):
            raise FormatError("; ".join(issue.message for issue in issues))
        root = copy.deepcopy(document.native["root"])
        for entry, path in zip(document.entries, document.native["paths"], strict=True):
            if _get_path(root, path) != entry.source:
                raise FormatError(f"JSON entry {entry.id!r} source has changed")
            _set_path(root, path, entry.target)
        rendered = json.dumps(
            root, ensure_ascii=False, indent=document.metadata["indent"]
        )
        if document.metadata["trailing_newline"]:
            rendered += "\n"
        return ("\ufeff" if document.metadata["bom"] else "") + rendered

    def validate(self, value: Document | str | bytes) -> tuple[ValidationIssue, ...]:
        issues = super().validate(value)
        document = value if isinstance(value, Document) else None
        if document is not None:
            try:
                # Round-trip also verifies that native paths still resolve.
                self.render(document)
            except FormatError as exc:
                issues += (ValidationIssue("render", str(exc)),)
        return issues
