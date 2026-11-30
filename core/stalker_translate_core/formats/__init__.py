"""Stdlib-only localization adapters and the unified format pipeline API."""

from .ass import ASSAdapter
from .base import (
    Document,
    Entry,
    FormatAdapter,
    FormatError,
    ValidationIssue,
    extract_placeholders,
    placeholder_counts,
    validate_document,
    validate_entry,
)
from .json_localization import JSONLocalizationAdapter
from .locres import LocresAdapter
from .pipeline import translate_document, translate_file
from .po import POAdapter
from .registry import (
    FormatRegistry,
    detect_format,
    extract_entries,
    parse_document,
    registry,
    render_document,
    validate_document_data,
)
from .renpy import RenPyAdapter
from .srt import SRTAdapter
from .vdf import VDFAdapter
from .xliff import XLIFFAdapter

__all__ = [
    "ASSAdapter",
    "Document",
    "Entry",
    "FormatAdapter",
    "FormatError",
    "FormatRegistry",
    "JSONLocalizationAdapter",
    "LocresAdapter",
    "POAdapter",
    "RenPyAdapter",
    "SRTAdapter",
    "VDFAdapter",
    "ValidationIssue",
    "XLIFFAdapter",
    "detect_format",
    "extract_entries",
    "extract_placeholders",
    "parse_document",
    "placeholder_counts",
    "registry",
    "render_document",
    "translate_document",
    "translate_file",
    "validate_document",
    "validate_document_data",
    "validate_entry",
]
