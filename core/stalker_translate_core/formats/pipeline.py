# -*- coding: utf-8 -*-
"""High-level localization format pipeline built on the adapter registry."""
from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from .base import Document, FormatError, ValidationIssue, validate_document
from .registry import parse_document, render_document

Translator = Callable[[str, str, str], str]


def translate_document(
    document: Document,
    translator: Translator,
    *,
    source_lang: str = "auto",
    target_lang: str = "chs",
) -> Document:
    """Translate entries, then enforce placeholder and document validation."""
    translations: dict[str, str] = {}
    for entry in document.entries:
        if entry.target:
            continue
        value = translator(entry.source, source_lang, target_lang)
        if not isinstance(value, str):
            raise FormatError(f"entry {entry.id!r}: translator must return text")
        translations[entry.id] = value
    translated = document.extract(translations)
    issues = validate_document(translated)
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        raise FormatError("; ".join(
            f"{issue.entry_id or document.format}: {issue.message}"
            for issue in errors))
    return translated


def translate_file(
    path: str | Path,
    translator: Translator,
    *,
    output: str | Path | None = None,
    format: str | None = None,
    source_lang: str = "auto",
    target_lang: str = "chs",
) -> tuple[Document, str | bytes, tuple[ValidationIssue, ...]]:
    """Read, translate, validate and render one localization file.

    Returns the translated document, rendered payload and validation findings.
    When output is supplied, the rendered payload is written atomically.
    """
    source = Path(path)
    document = parse_document(source.read_bytes(), source.name, format=format)
    translated = translate_document(
        document, translator, source_lang=source_lang, target_lang=target_lang)
    rendered = render_document(translated)
    issues = validate_document(translated)
    if output is not None:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        # A fixed "<target>.part" name races when several workers translate the
        # same target: they overwrite or unlink each other's temp file. Create
        # a unique temp file in the destination directory and atomically
        # replace the target after the full payload has been written.
        descriptor, temporary_name = tempfile.mkstemp(
            prefix="." + target.name + ".", suffix=".part",
            dir=str(target.parent))
        temporary = Path(temporary_name)
        try:
            if isinstance(rendered, bytes):
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(rendered)
            else:
                with os.fdopen(descriptor, "w", encoding="utf-8",
                               newline="") as handle:
                    handle.write(rendered)
            # Windows may briefly lock the destination while another worker
            # finishes its own replace; retry instead of losing the payload.
            for attempt in range(6):
                try:
                    os.replace(temporary, target)
                    break
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.01 * (attempt + 1))
        finally:
            if temporary.exists():
                temporary.unlink()
    return translated, rendered, issues


__all__ = ["translate_document", "translate_file"]
