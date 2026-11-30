# -*- coding: utf-8 -*-
"""TBX / TMX / CSV 术语交换；不替代项目内 JSON 主格式。"""
from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

CSV_FIELDS = (
    "source", "target", "id", "context", "terms", "provenance", "status",
    "source_lang", "target_lang",
)
_TMX_FIELDS = (
    "id", "context", "terms", "provenance", "status",
    "source_lang", "target_lang",
)


def _write(root: ET.Element, path: str | Path) -> None:
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(str(path), encoding="utf-8", xml_declaration=True)


def _term_text(value: object) -> str:
    if value is None:
        raise ValueError("source and target terms are required")
    text = str(value)
    if not text.strip():
        raise ValueError("source and target terms must not be empty")
    return text


def _iter_entries(
    entries: Mapping[str, str] | Iterable[Mapping[str, Any]],
    details: Mapping[str, Mapping] | None = None,
) -> Iterable[tuple[str, str, dict[str, Any]]]:
    """Accept legacy pair mappings or row lists without collapsing duplicates."""
    if isinstance(entries, Mapping):
        for raw_source, target in entries.items():
            source = _term_text(raw_source)
            meta = dict((details or {}).get(raw_source) or {})
            yield source, _term_text(target), meta
        return
    for row in entries:
        if not isinstance(row, Mapping):
            raise TypeError("exchange rows must be mappings")
        if "source" not in row or "target" not in row:
            raise ValueError("exchange rows require source and target")
        raw_source = row["source"]
        source = _term_text(raw_source)
        meta = {key: value for key, value in row.items()
                if key not in ("source", "target")}
        override = (details or {}).get(raw_source)
        if override is None:
            override = (details or {}).get(source)
        if override:
            meta.update(dict(override))
        yield source, _term_text(row["target"]), meta


def _encode_prop(value: object) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _decode_prop(kind: str, text: str) -> object:
    if kind != "terms" or not text:
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Plain CSV/TMX producers may use a single term instead of JSON.
        return text


def export_tbx(
    entries: Mapping[str, str],
    path: str | Path,
    details: Mapping[str, Mapping] | None = None,
) -> None:
    root = ET.Element("martif", {"type": "TBX-Basic", "xml:lang": "en"})
    header = ET.SubElement(root, "martifHeader")
    desc = ET.SubElement(header, "fileDesc")
    statement = ET.SubElement(desc, "fileStmt")
    ET.SubElement(statement, "name").text = "STALKER AI Translate termbase"
    text = ET.SubElement(root, "text")
    body = ET.SubElement(text, "body")
    for index, (source, target) in enumerate(entries.items(), 1):
        concept = ET.SubElement(body, "conceptEntry", {"id": "term-%d" % index})
        meta = dict((details or {}).get(source) or {})
        if meta.get("status"):
            ET.SubElement(concept, "descrip", {"type": "status"}).text = str(
                meta["status"])
        for lang, term in (("ru", source), ("zh-Hans", target)):
            language = ET.SubElement(concept, "languageSet", {"lang": lang})
            tig = ET.SubElement(language, "tig")
            ET.SubElement(tig, "term").text = str(term)
            if lang == "ru" and meta.get("provenance"):
                ET.SubElement(tig, "note").text = str(meta["provenance"])
    _write(root, path)


def import_tbx(path: str | Path) -> list[dict]:
    root = ET.parse(str(path)).getroot()
    result = []
    for concept in root.iter("conceptEntry"):
        terms = {}
        meta = {"id": concept.get("id") or ""}
        for descrip in concept.findall("descrip"):
            if descrip.get("type"):
                meta[descrip.get("type")] = (descrip.text or "").strip()
        for language in concept.findall("languageSet"):
            lang = language.get("lang") or ""
            tig = language.find("tig")
            term = tig.find("term") if tig is not None else None
            if term is not None and term.text:
                terms[lang] = term.text.strip()
            if tig is not None:
                note = tig.find("note")
                if note is not None and note.text:
                    meta["provenance"] = note.text.strip()
        source = terms.get("ru") or terms.get("en")
        target = terms.get("zh-Hans") or terms.get("zh")
        if source and target:
            result.append({"source": source, "target": target, **meta})
    return result


def export_tmx(
    entries: Mapping[str, str] | Iterable[Mapping[str, Any]],
    path: str | Path,
    source_lang: str = "ru",
    target_lang: str = "zh-Hans",
    details: Mapping[str, Mapping] | None = None,
) -> None:
    """Export TMX 1.4, retaining context, terms and provenance as unit props."""
    root = ET.Element("tmx", {"version": "1.4"})
    body = ET.SubElement(root, "body")
    for index, (source, target, meta) in enumerate(
            _iter_entries(entries, details), 1):
        unit = ET.SubElement(body, "tu", {
            "id": str(meta.get("id") or "tu-%d" % index),
        })
        for kind in _TMX_FIELDS:
            if kind == "id" or kind not in meta or meta[kind] is None:
                continue
            prop = ET.SubElement(unit, "prop", {"type": kind})
            prop.text = _encode_prop(meta[kind])
        for lang, value in (
            (str(meta.get("source_lang") or source_lang), source),
            (str(meta.get("target_lang") or target_lang), target),
        ):
            variant = ET.SubElement(unit, "tuv", {"xml:lang": lang})
            ET.SubElement(variant, "seg").text = value
    _write(root, path)


def import_tmx(path: str | Path) -> list[dict]:
    root = ET.parse(str(path)).getroot()
    result = []
    for unit in root.iter("tu"):
        variants = {}
        meta = {"id": unit.get("id") or ""}
        for prop in unit.findall("prop"):
            kind = prop.get("type") or ""
            if kind not in _TMX_FIELDS or kind == "id":
                continue
            value = _decode_prop(kind, "".join(prop.itertext()))
            if kind == "terms" and kind in meta:
                previous = meta[kind]
                meta[kind] = (previous if isinstance(previous, list) else [
                    previous]) + [value]
            else:
                meta[kind] = value
        for note in unit.findall("note"):
            kind = note.get("type") or "provenance"
            if kind in _TMX_FIELDS and kind != "id" and kind not in meta:
                meta[kind] = _decode_prop(kind, "".join(note.itertext()))
        for tuv in unit.findall("tuv"):
            lang = (tuv.get("{http://www.w3.org/XML/1998/namespace}lang")
                    or tuv.get("lang") or "")
            seg = tuv.find("seg")
            if seg is not None:
                variants[lang] = "".join(seg.itertext())
            for note in tuv.findall("note"):
                kind = note.get("type") or ""
                if kind in _TMX_FIELDS and kind != "id" and kind not in meta:
                    meta[kind] = _decode_prop(kind, "".join(note.itertext()))
        source_lang = str(meta.get("source_lang") or "")
        target_lang = str(meta.get("target_lang") or "")
        if not source_lang and variants:
            source_lang = next(iter(variants))
        if not target_lang and len(variants) >= 2:
            target_lang = list(variants)[1]
        source = variants.get(source_lang) or variants.get("ru") \
            or variants.get("en") or variants.get("*")
        target = variants.get(target_lang) or variants.get("zh-Hans") \
            or variants.get("zh") or variants.get("chs")
        if source and target:
            result.append({"source": source, "target": target, **meta})
    return result


def export_csv(
    entries: Mapping[str, str] | Iterable[Mapping[str, Any]],
    path: str | Path,
    *,
    source_lang: str = "ru",
    target_lang: str = "zh-Hans",
    details: Mapping[str, Mapping] | None = None,
) -> None:
    """Write UTF-8 BOM CSV for spreadsheet interoperability without data loss."""
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        for index, (source, target, meta) in enumerate(
                _iter_entries(entries, details), 1):
            row = {
                "source": source,
                "target": target,
                "id": str(meta.get("id") or "csv-%d" % index),
                "context": meta.get("context") or "",
                "terms": _encode_prop(meta.get("terms", [])),
                "provenance": meta.get("provenance") or "",
                "status": meta.get("status") or "",
                "source_lang": str(meta.get("source_lang") or source_lang),
                "target_lang": str(meta.get("target_lang") or target_lang),
            }
            writer.writerow(row)


def import_csv(path: str | Path) -> list[dict]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)):
            raise ValueError("CSV header contains duplicate columns")
        missing = {"source", "target"} - set(fields)
        if missing:
            raise ValueError("CSV requires source and target columns")
        result = []
        for line, raw in enumerate(reader, 2):
            if None in raw:
                raise ValueError("CSV row %d has unexpected columns" % line)
            if not any(str(value or "").strip() for value in raw.values()):
                continue
            source = _term_text(raw.get("source"))
            target = _term_text(raw.get("target"))
            row = {"source": source, "target": target}
            for kind in CSV_FIELDS[2:]:
                value = raw.get(kind)
                if value is None or value == "":
                    continue
                row[kind] = _decode_prop(kind, value)
            result.append(row)
    return result
