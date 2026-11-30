"""Explicit registry for localization format adapters."""

from __future__ import annotations

from collections.abc import Mapping

from .base import Document, Entry, FormatAdapter, FormatError, ValidationIssue


class FormatRegistry:
    """A deterministic, replaceable registry keyed by canonical format name."""

    def __init__(self, adapters: Mapping[str, FormatAdapter] | None = None) -> None:
        self._adapters: dict[str, FormatAdapter] = {}
        for name, adapter in (adapters or {}).items():
            self.register(name, adapter)

    def register(self, name: str, adapter: FormatAdapter) -> None:
        if not isinstance(name, str) or not name.strip():
            raise FormatError("format name must be a non-empty string")
        if not isinstance(adapter, FormatAdapter):
            raise FormatError("adapter must implement FormatAdapter")
        if adapter.name != name:
            raise FormatError(
                f"registry key {name!r} does not match adapter name {adapter.name!r}"
            )
        self._adapters[name] = adapter

    def get(self, name: str) -> FormatAdapter:
        try:
            return self._adapters[name]
        except KeyError as exc:
            raise FormatError(f"unsupported format {name!r}") from exc

    def names(self) -> tuple[str, ...]:
        return tuple(self._adapters)

    def detect(self, data: str | bytes, filename: str = "") -> FormatAdapter:
        """Detect by strong content first, then filename, then adapter priority."""
        matches = []
        for adapter in self._adapters.values():
            try:
                if adapter.detect(data, filename):
                    matches.append(adapter)
            except FormatError:
                # Detection is a claim, not validation. A binary payload should
                # not fail merely because a text adapter cannot decode it.
                continue
        if not matches:
            suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            raise FormatError(
                f"unrecognized localization format ({suffix or 'no suffix'})"
            )
        if len(matches) > 1:
            # An extension is the strongest disambiguator for generic JSON/VDF.
            suffix = (
                "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            )
            by_suffix = [adapter for adapter in matches if suffix in adapter.extensions]
            if len(by_suffix) == 1:
                return by_suffix[0]
            names = ", ".join(adapter.name for adapter in matches)
            raise FormatError(f"ambiguous localization format: {names}")
        return matches[0]


def _default_registry() -> FormatRegistry:
    # Imported here so adapters can import the base contract without a cycle.
    from .ass import ASSAdapter
    from .json_localization import JSONLocalizationAdapter
    from .locres import LocresAdapter
    from .po import POAdapter
    from .renpy import RenPyAdapter
    from .srt import SRTAdapter
    from .vdf import VDFAdapter
    from .xliff import XLIFFAdapter

    adapters = (
        ASSAdapter(),
        JSONLocalizationAdapter(),
        LocresAdapter(),
        POAdapter(),
        RenPyAdapter(),
        SRTAdapter(),
        VDFAdapter(),
        XLIFFAdapter(),
    )
    return FormatRegistry({adapter.name: adapter for adapter in adapters})


registry = _default_registry()


def detect_format(data: str | bytes, filename: str = "") -> str:
    return registry.detect(data, filename).name


def parse_document(
    data: str | bytes,
    filename: str = "",
    *,
    format: str | None = None,
) -> Document:
    adapter = registry.get(format) if format else registry.detect(data, filename)
    return adapter.parse(data, filename)


def extract_entries(
    document: Document,
    translations: Mapping[str, str] | None = None,
    *,
    format: str | None = None,
) -> tuple[Entry, ...]:
    adapter = registry.get(format) if format else registry.get(document.format)
    return adapter.extract(document, translations).entries


def render_document(
    document: Document,
    *,
    format: str | None = None,
) -> str | bytes:
    adapter = registry.get(format) if format else registry.get(document.format)
    return adapter.render(document)


def validate_document_data(
    value: Document | str | bytes,
    *,
    format: str | None = None,
) -> tuple[ValidationIssue, ...]:
    if isinstance(value, Document):
        adapter = registry.get(format or value.format)
    elif format:
        adapter = registry.get(format)
    else:
        adapter = registry.detect(value)
    return adapter.validate(value)


__all__ = [
    "FormatRegistry",
    "detect_format",
    "extract_entries",
    "parse_document",
    "registry",
    "render_document",
    "validate_document_data",
]
