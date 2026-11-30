"""XLIFF 1.2 trans-unit and 2.0 unit/segment adapter using ElementTree."""

from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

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

_NAMESPACES = {
    "urn:oasis:names:tc:xliff:document:1.2": ("1.2", "trans-unit"),
    "urn:oasis:names:tc:xliff:document:2.0": ("2.0", "unit"),
}


@dataclass
class _NativeEntry:
    parent: ET.Element
    source: ET.Element
    target: ET.Element | None
    version: str
    namespace: str


def _q(namespace: str, name: str) -> str:
    return f"{{{namespace}}}{name}" if namespace else name


def _text(element: ET.Element) -> str:
    return "".join(element.itertext())


def _inline_target(
    target: ET.Element, source: ET.Element, translation: str, entry_id: str
) -> None:
    """Preserve XLIFF inline placeholder elements when a translation changes."""
    for child in list(target):
        target.remove(child)
    target.text = None
    if not translation:
        return
    children = list(source)
    if not children:
        target.text = translation
        return
    tokens: list[str] = []
    for child in children:
        token = _text(child)
        if not token or extract_placeholders(token) != (token,):
            raise FormatError(
                f"XLIFF entry {entry_id!r}: unsupported non-placeholder inline markup"
            )
        tokens.append(token)
    token_set = set(tokens)
    pattern = re.compile(
        "("
        + "|".join(
            re.escape(token) for token in sorted(token_set, key=len, reverse=True)
        )
        + ")"
    )
    queues = {
        token: [child for child in children if _text(child) == token]
        for token in token_set
    }
    last: ET.Element | None = None
    for part in pattern.split(translation):
        if part in token_set:
            if not queues[part]:
                raise FormatError(
                    f"XLIFF entry {entry_id!r}: inline tag used too often"
                )
            last = copy.deepcopy(queues[part].pop(0))
            last.tail = None
            target.append(last)
        elif part:
            if last is None:
                target.text = (target.text or "") + part
            else:
                last.tail = (last.tail or "") + part
    if any(queues.values()):
        raise FormatError(f"XLIFF entry {entry_id!r}: translation lost an inline tag")


class XLIFFAdapter(FormatAdapter):
    name = "xliff"
    extensions = (".xlf", ".xliff")

    def detect(self, data: str | bytes, filename: str = "") -> bool:
        if filename.lower().endswith(self.extensions):
            return True
        text = decode_text(data)
        return "<xliff" in text and ("trans-unit" in text or "<unit" in text)

    def parse(self, data: str | bytes, filename: str = "") -> Document:
        text, bom = without_bom(decode_text(data))
        if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            raise FormatError("XLIFF DTD/entity declarations are not supported")
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise FormatError(f"malformed XLIFF XML: {exc}") from exc
        namespace = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
        if namespace not in _NAMESPACES:
            raise FormatError(f"unsupported XLIFF namespace {namespace!r}")
        version, unit_tag = _NAMESPACES[namespace]
        if root.get("version") != version:
            raise FormatError(
                f"unsupported XLIFF version {root.get('version')!r}; expected {version}"
            )
        units = list(root.iter(_q(namespace, unit_tag)))
        if not units:
            raise FormatError("XLIFF input contains no translation units")
        entries: list[Entry] = []
        native: list[_NativeEntry] = []
        for unit_index, unit in enumerate(units):
            unit_id = unit.get("id")
            if not unit_id:
                raise FormatError(f"XLIFF unit {unit_index + 1} has no id")
            notes = [
                "".join(note.itertext()).strip()
                for note in unit.iter(_q(namespace, "note"))
                if "".join(note.itertext()).strip()
            ]
            context_values = [unit.get("resname", ""), *notes]
            context = " | ".join(value for value in context_values if value)
            if version == "1.2":
                parents = [unit]
            else:
                segments = list(unit.iter(_q(namespace, "segment")))
                parents = segments or [unit]
            for segment_index, parent in enumerate(parents):
                source = parent.find(_q(namespace, "source"))
                if source is None:
                    raise FormatError(f"XLIFF unit {unit_id!r} has no source")
                target = parent.find(_q(namespace, "target"))
                source_text = _text(source)
                entry_id = (
                    unit_id
                    if len(parents) == 1
                    else (f"{unit_id}\x00{parent.get('id', segment_index)}")
                )
                entries.append(
                    Entry(
                        entry_id,
                        source_text,
                        _text(target) if target is not None else "",
                        context,
                        extract_placeholders(source_text),
                        (
                            ("format", "xliff"),
                            ("filename", filename),
                            ("version", version),
                            ("unit_id", unit_id),
                            ("ordinal", str(len(entries))),
                            ("segment", str(segment_index)),
                        ),
                    )
                )
                native.append(_NativeEntry(parent, source, target, version, namespace))
        return self._document(
            entries,
            {"root": root, "entries": native},
            {"bom": bom, "version": version, "namespace": namespace},
        )

    def render(self, document: Document) -> str:
        if document.format != self.name:
            raise FormatError("XLIFFAdapter can only render XLIFF documents")
        if len(document.entries) != len(document.native["entries"]):
            raise FormatError("XLIFF document unit structure has changed")
        issues = validate_document(document)
        if any(issue.severity == "error" for issue in issues):
            raise FormatError("; ".join(issue.message for issue in issues))
        for entry, item in zip(
            document.entries, document.native["entries"], strict=True
        ):
            if _text(item.source) != entry.source:
                raise FormatError(f"XLIFF entry {entry.id!r} source has changed")
        root = copy.deepcopy(document.native["root"])
        # Native entries are rebound by unit/segment order after the deep copy.
        namespace = document.metadata["namespace"]
        version = document.metadata["version"]
        unit_tag = _NAMESPACES[namespace][1]
        units = list(root.iter(_q(namespace, unit_tag)))
        rebound: list[_NativeEntry] = []
        for unit in units:
            if version == "1.2":
                parents = [unit]
            else:
                segments = list(unit.iter(_q(namespace, "segment")))
                parents = segments or [unit]
            for parent in parents:
                source = parent.find(_q(namespace, "source"))
                if source is None:
                    raise FormatError("XLIFF source disappeared during rendering")
                rebound.append(
                    _NativeEntry(
                        parent,
                        source,
                        parent.find(_q(namespace, "target")),
                        version,
                        namespace,
                    )
                )
        for entry, item in zip(document.entries, rebound, strict=True):
            target = item.target
            if target is None:
                target = ET.SubElement(item.parent, _q(item.namespace, "target"))
            if entry.target == entry.source and list(item.source):
                target_copy = copy.deepcopy(item.source)
                target_copy.tag = _q(item.namespace, "target")
                parent = target
                container = parent
                # Replace in place so target attributes such as state survive.
                position = list(container).index(target)
                container.remove(target)
                for key, value in target.attrib.items():
                    target_copy.set(key, value)
                container.insert(position, target_copy)
                target = target_copy
            else:
                _inline_target(target, item.source, entry.target, entry.id)
            if entry.target and entry.target != entry.source:
                target.set("state", "translated")
        ET.register_namespace("", namespace)
        xml = ET.tostring(root, encoding="unicode", xml_declaration=True)
        return ("\ufeff" if document.metadata["bom"] else "") + xml + "\n"

    def validate(self, value: Document | str | bytes) -> tuple[ValidationIssue, ...]:
        issues = super().validate(value)
        document = value if isinstance(value, Document) else None
        if document is not None:
            try:
                rendered = self.render(document)
                reparsed = self.parse(rendered)
                issues += validate_document(reparsed)
            except FormatError as exc:
                issues += (ValidationIssue("render", str(exc)),)
        return issues
