#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent, read-only, stdlib-only deep audit of an IWP translation overlay.

This tool deliberately does not import the plugin, existing QA tools, termbases, or
any function from tools/audit_iwp_full.py / tools/iwp_quality_gate.py.  Its primary
XML method is a tolerant byte-decoded event scanner which retains attribute order,
comments, processing instructions, CDATA and text-node boundaries.  Expat is used
only as a separate strict well-formedness check.  Lua strings are extracted by a
small stateful lexer and the remaining script is compared as a masked skeleton.

Default inputs are read-only.  Reports are written under this repository's
audit-reports directory; output paths inside the audited gamedata are rejected.
"""
from __future__ import annotations

import argparse
import codecs
import collections
import csv
import datetime as dt
import difflib
import hashlib
import json
import os
import platform
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

SCRIPT_VERSION = "1.0.0"
DEFAULT_GAME = Path(r"C:\Users\Admin\Desktop\IWP\gamedata")
REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_NAME = "translated_hy_mt2"
DEFAULT_OLD_REWORK = REPO / "audit-reports" / "IWP_REWORK_LIST_20261125.json"
DEFAULT_OLD_FULL = REPO / "audit-reports" / "IWP_FULL_AUDIT_20261125.json"

CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
LATIN_WORD = re.compile(r"[A-Za-z]+")
XML_ENTITIES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}
PLACEHOLDER_RE = re.compile(
    r"%c\[[^\]]*\]|%\d+\$[sdif]|%\([^)]+\)[sdif]|"
    r"%[-+0 #]*\d*(?:\.\d+)?[sdioxXeEfgG%]|"
    r"\$[A-Za-z_][A-Za-z0-9_]*|\$\$[A-Za-z_][A-Za-z0-9_]*\$\$|\{[^{}\n]{1,80}\}|"
    r"</?[A-Za-z_][^>\n]{0,120}>|\\n"
)
BRACKET_LABEL_RE = re.compile(r"\[[A-Za-z][^\]\n]{0,40}\]")
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])\d+(?:[.,]\d+)*(?:%|(?:[xX]\d+))?")
MODEL_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z][A-Za-z0-9_]*(?:[-_][A-Za-z0-9_]+)*\d[A-Za-z0-9_-]*|"
    r"\d+[A-Za-z][A-Za-z0-9_-]*)(?![A-Za-z0-9_])"
)
NOTE_RE = re.compile(r"原文|Original\s+text|译者注|翻译注|请翻译|重试翻译|翻译失败", re.I)


def iso_ns(ns: int) -> str:
    return dt.datetime.fromtimestamp(ns / 1_000_000_000).astimezone().isoformat(timespec="microseconds")


def iso_time(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="microseconds")


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def json_load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def relpos(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def excerpt(text: Any, limit: int = 240) -> str:
    value = "" if text is None else str(text)
    return value if len(value) <= limit else value[:limit] + "…"


def norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def xml_unescape(text: str) -> str:
    def sub(m: re.Match[str]) -> str:
        body = m.group(1)
        if body.startswith(("#x", "#X")):
            try:
                return chr(int(body[2:], 16))
            except (ValueError, OverflowError):
                return m.group(0)
        if body.startswith("#"):
            try:
                return chr(int(body[1:]))
            except (ValueError, OverflowError):
                return m.group(0)
        return XML_ENTITIES.get(body, m.group(0))
    return re.sub(r"&(#x[0-9A-Fa-f]+|#\d+|[A-Za-z]+);", sub, text)


def decode_bytes(raw: bytes) -> tuple[str, str, list[str]]:
    notes: list[str] = []
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig"), "utf-8-sig", notes
    if raw.startswith(codecs.BOM_UTF32_LE) or raw.startswith(codecs.BOM_UTF32_BE):
        return raw.decode("utf-32"), "utf-32", notes
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16"), "utf-16", notes
    head = raw[:512].decode("ascii", "ignore")
    match = re.search(r"<\?xml\b[^>]*\bencoding\s*=\s*['\"]([^'\"]+)", head, re.I)
    candidates = [match.group(1)] if match else []
    candidates.extend(["utf-8", "cp1251"])
    for enc in candidates:
        try:
            return raw.decode(enc), enc, notes
        except (UnicodeDecodeError, LookupError) as exc:
            notes.append(f"{enc}: {exc}")
    return raw.decode("cp1251", "replace"), "cp1251-replacement", notes + ["lossy decode"]


def encoding_profile(raw: bytes, text: str) -> dict[str, Any]:
    bom = "none"
    if raw.startswith(codecs.BOM_UTF8):
        bom = "utf-8"
    elif raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        bom = "utf-16"
    elif raw.startswith(codecs.BOM_UTF32_LE) or raw.startswith(codecs.BOM_UTF32_BE):
        bom = "utf-32"
    crlf = text.count("\r\n")
    remaining = text.replace("\r\n", "")
    return {
        "bom": bom,
        "crlf": crlf,
        "lf_only": remaining.count("\n"),
        "cr_only": remaining.count("\r"),
        "trailing_newline": text.endswith(("\n", "\r")),
        "nul_bytes": raw.count(b"\x00"),
    }


def tag_end(text: str, start: int) -> int:
    quote = ""
    bracket = 0
    i = start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "[":
            bracket += 1
        elif ch == "]" and bracket:
            bracket -= 1
        elif ch == ">" and not bracket:
            return i
        i += 1
    return -1


def parse_start_tag(token: str) -> tuple[str, list[tuple[str, str]], bool, list[str]]:
    inner = token[1:-1].rstrip("/").rstrip()
    match = re.match(r"([^\s/>]+)", inner)
    if not match:
        return "", [], token.endswith("/>"), ["missing tag name"]
    name = match.group(1)
    attrs: list[tuple[str, str]] = []
    anomalies: list[str] = []
    i = match.end()
    while i < len(inner):
        while i < len(inner) and inner[i].isspace():
            i += 1
        if i >= len(inner):
            break
        m = re.match(r"[^\s=/>]+", inner[i:])
        if not m:
            anomalies.append(f"unparsed attribute bytes at {i}")
            i += 1
            continue
        key = m.group(0)
        i += m.end()
        while i < len(inner) and inner[i].isspace():
            i += 1
        value = ""
        if i < len(inner) and inner[i] == "=":
            i += 1
            while i < len(inner) and inner[i].isspace():
                i += 1
            if i < len(inner) and inner[i] in "\"'":
                quote = inner[i]
                end = inner.find(quote, i + 1)
                if end < 0:
                    anomalies.append(f"unterminated attribute {key}")
                    value = inner[i + 1:]
                    i = len(inner)
                else:
                    value = inner[i + 1:end]
                    i = end + 1
            else:
                end = i
                while end < len(inner) and not inner[end].isspace():
                    end += 1
                value = inner[i:end]
                i = end
                anomalies.append(f"unquoted attribute {key}")
        else:
            anomalies.append(f"valueless attribute {key}")
        attrs.append((key, xml_unescape(value)))
    return name, attrs, token.endswith("/>"), anomalies


def scan_xml(raw: bytes) -> dict[str, Any]:
    """Tolerant event scanner; comments are tokens, never executable XML text."""
    text, encoding, decode_notes = decode_bytes(raw)
    events: list[tuple] = []
    entries: list[dict[str, Any]] = []
    anomalies: list[str] = list(decode_notes)
    stack: list[dict[str, Any]] = []
    child_counts: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    entry_stack: list[dict[str, Any]] = []
    text_stack: list[dict[str, Any] | None] = []
    i = 0
    while i < len(text):
        if text[i] != "<":
            end = text.find("<", i)
            if end < 0:
                end = len(text)
            value = xml_unescape(text[i:end])
            parent = stack[-1]["path"] if stack else ""
            if value:
                events.append(("text", parent, value))
                if text_stack and text_stack[-1] is not None:
                    text_stack[-1]["parts"].append(value)
            i = end
            continue
        if text.startswith("<!--", i):
            ends = [p for p in (text.find("-->", i + 4), text.find("--!>", i + 4)) if p >= 0]
            end = min(ends) + 3 if ends else len(text)
            if not ends:
                anomalies.append("unterminated XML comment")
            parent = stack[-1]["path"] if stack else ""
            events.append(("comment", parent, text[i:end]))
            i = end
            continue
        if text.startswith("<![CDATA[", i):
            end = text.find("]]>", i + 9)
            if end < 0:
                anomalies.append("unterminated CDATA")
                end = len(text)
            parent = stack[-1]["path"] if stack else ""
            value = text[i + 9:end]
            events.append(("cdata", parent, value))
            if text_stack and text_stack[-1] is not None:
                text_stack[-1]["parts"].append(value)
            i = min(len(text), end + 3)
            continue
        if text.startswith("<?", i):
            end = text.find("?>", i + 2)
            if end < 0:
                anomalies.append("unterminated processing instruction")
                end = len(text) - 2
            parent = stack[-1]["path"] if stack else ""
            raw_pi = text[i:end + 2]
            events.append(("pi", parent, raw_pi))
            i = end + 2
            continue
        if text.startswith("<!", i):
            end = tag_end(text, i + 2)
            if end < 0:
                anomalies.append("unterminated declaration")
                end = len(text) - 1
            parent = stack[-1]["path"] if stack else ""
            events.append(("declaration", parent, text[i:end + 1]))
            i = end + 1
            continue
        if text.startswith("</", i):
            end = tag_end(text, i + 2)
            if end < 0:
                anomalies.append("unterminated end tag; treated as text")
                events.append(("text", stack[-1]["path"] if stack else "", text[i:]))
                break
            token = text[i:end + 1]
            name = re.match(r"</\s*([^\s>]+)", token)
            name = name.group(1) if name else ""
            if stack and stack[-1]["tag"] == name:
                opened = stack.pop()
                events.append(("end", opened["path"], name))
                if entry_stack and entry_stack[-1]["path"] == opened["path"]:
                    ent = entry_stack.pop()
                    ent["text"] = "".join(ent["parts"])
                    entries.append(ent)
                if text_stack:
                    text_stack.pop()
            else:
                anomalies.append(f"mismatched end tag {name!r}; open={stack[-1]['tag'] if stack else None!r}")
                index = next((n for n in range(len(stack) - 1, -1, -1) if stack[n]["tag"] == name), -1)
                if index >= 0:
                    while len(stack) > index:
                        opened = stack.pop()
                        events.append(("end", opened["path"], opened["tag"]))
                        if entry_stack and entry_stack[-1]["path"] == opened["path"]:
                            ent = entry_stack.pop()
                            ent["text"] = "".join(ent["parts"])
                            entries.append(ent)
                        if text_stack:
                            text_stack.pop()
            i = end + 1
            continue
        if re.match(r"<[A-Za-z_]", text[i:]):
            end = tag_end(text, i + 1)
            if end < 0:
                anomalies.append("unterminated start tag; treated as text")
                events.append(("text", stack[-1]["path"] if stack else "", text[i:]))
                break
            token = text[i:end + 1]
            name, attrs, self_closing, parse_anomalies = parse_start_tag(token)
            anomalies.extend(parse_anomalies)
            parent = stack[-1]["path"] if stack else ""
            counts = child_counts[parent]
            index = counts[name]
            counts[name] += 1
            path = f"{parent}/{name}[{index}]" if parent else f"{name}[{index}]"
            events.append(("start", path, name, tuple(attrs)))
            if name == "string":
                ident = next((v for k, v in attrs if k == "id"), None)
                entry_stack.append({"id": ident, "path": path, "parts": [], "occurrence": index})
            if name == "text" and entry_stack and stack and stack[-1]["path"] == entry_stack[-1]["path"]:
                text_stack.append(entry_stack[-1])
            else:
                text_stack.append(None)
            if not self_closing:
                stack.append({"tag": name, "path": path})
            else:
                if text_stack:
                    text_stack.pop()
                if name == "string" and entry_stack and entry_stack[-1]["path"] == path:
                    ent = entry_stack.pop()
                    ent["text"] = "".join(ent["parts"])
                    entries.append(ent)
            i = end + 1
            continue
        # A bare '<' in XRay text is common (for example "value < 10").
        events.append(("text", stack[-1]["path"] if stack else "", "<"))
        i += 1
    for ent in entry_stack:
        ent["text"] = "".join(ent["parts"])
        ent["unclosed"] = True
        entries.append(ent)
    if stack:
        anomalies.append("unclosed elements: " + ",".join(x["tag"] for x in stack))
    return {
        "text": text,
        "encoding": encoding,
        "events": events,
        "entries": entries,
        "anomalies": anomalies,
        "profile": encoding_profile(raw, text),
    }


def strict_xml(raw: bytes) -> tuple[bool, str]:
    try:
        from xml.parsers import expat
        parser = expat.ParserCreate()
        parser.Parse(raw, True)
        return True, ""
    except Exception as exc:  # Expat exception types vary by Python build.
        return False, f"{type(exc).__name__}: {exc}"


def structural_events(scan: dict[str, Any]) -> list[tuple]:
    result = []
    for event in scan["events"]:
        if event[0] == "pi" and re.match(r"<\?xml\b", event[2], re.I):
            continue
        if event[0] in {"start", "end", "comment", "pi", "declaration", "cdata"}:
            result.append(event)
    return result


def placeholders(text: str) -> collections.Counter[str]:
    return collections.Counter(m.group(0) for m in PLACEHOLDER_RE.finditer(text))


def numeric_tokens(text: str) -> tuple[collections.Counter[str], collections.Counter[str]]:
    probe = PLACEHOLDER_RE.sub(" ", text)
    numbers = collections.Counter(NUMBER_RE.findall(probe))
    models = collections.Counter(MODEL_RE.findall(probe))
    return numbers, models


def prose_source(text: str) -> bool:
    probe = PLACEHOLDER_RE.sub(" ", text)
    words = re.findall(r"[A-Za-zА-Яа-яЁё]{2,}", probe)
    letters = sum(ch.isalpha() for ch in probe)
    return len(words) >= 2 and letters >= 12


def clear_untranslated_prose(text: str) -> bool:
    probe = norm_space(PLACEHOLDER_RE.sub(" ", text))
    words = re.findall(r"[A-Za-zА-Яа-яЁё]{2,}", probe)
    return len(probe) >= 24 or len(words) >= 5 or bool(re.search(r"[.!?。！？]", probe))


def number_equivalent(source: str, output: str) -> bool:
    left, right = source.replace(",", "."), output.replace(",", ".")
    if left == right:
        return True
    if re.fullmatch(r"\d+", left) and 0 <= int(left) <= 10:
        numerals = "零一二三四五六七八九十"
        if numerals[int(left)] in output:
            return True
    if "," in source and re.fullmatch(r"\d+", output) and left.replace(".", "").isdigit():
        if int(left.replace(".", "")) == int(output):
            return True
    if re.fullmatch(r"(?:18|19|20)\d{2}", left) and left[-2:] in output:
        return True  # Explicit year/decade rendering, e.g. 1990 -> 90 年代.
    return False


def missing_numbers(source: collections.Counter[str], output: collections.Counter[str]) -> collections.Counter[str]:
    result: collections.Counter[str] = collections.Counter()
    for token, count in source.items():
        consumed = 0
        for candidate, output_count in output.items():
            if number_equivalent(token, candidate):
                consumed += output_count
                if consumed >= count:
                    break
        if consumed < count:
            result[token] = count - consumed
    return result


def canonical_model(token: str) -> str:
    value = token.casefold()
    if len(value) > 4 and value.endswith("s"):
        value = value[:-1]
    return value


def missing_models(source: collections.Counter[str], output: collections.Counter[str]) -> collections.Counter[str]:
    available = collections.Counter()
    for token, count in output.items():
        available[canonical_model(token)] += count
    result: collections.Counter[str] = collections.Counter()
    for token, count in source.items():
        key = canonical_model(token)
        used = min(count, available[key])
        available[key] -= used
        if used < count:
            result[token] = count - used
    return result


def newline_style(profile: dict[str, Any]) -> str:
    if profile["crlf"] and not profile["lf_only"] and not profile["cr_only"]:
        return "CRLF"
    if profile["lf_only"] and not profile["crlf"] and not profile["cr_only"]:
        return "LF"
    if profile["cr_only"] and not profile["crlf"] and not profile["lf_only"]:
        return "CR"
    return "mixed" if profile["crlf"] + profile["lf_only"] + profile["cr_only"] else "none"


def mojibake_score(text: str) -> int:
    return len(re.findall(r"(?:[РС][А-Яа-яЁё]){3,}", text))


def cyrillic_prose_words(text: str) -> list[str]:
    common = {
        "и", "в", "во", "на", "это", "как", "что", "был", "была", "было", "его", "ее", "её",
        "или", "для", "при", "по", "из", "не", "да", "нет", "ты", "он", "она", "они", "мы", "вы",
        "тебе", "мне", "нас", "вам", "есть", "быть", "так", "ещё", "еще", "уже", "здесь", "там",
        "где", "когда", "почему", "потому", "если", "только", "очень", "можешь", "можно", "нужно",
        "надо", "будет", "теперь", "потом", "после", "перед", "между", "без", "под", "над", "через",
    }
    words = re.findall(r"[А-Яа-яЁё][А-Яа-яЁё'-]*", text)
    return [word for word in words if word.casefold() in common or
            (word.islower() and len(word) >= 10) or len(word) > 16]


def placeholder_only(text: str) -> bool:
    return not bool(re.search(r"[A-Za-zА-Яа-яЁё\u3400-\u9fff]", PLACEHOLDER_RE.sub("", text)))


def placeholder_skeleton(text: str) -> str:
    probe = PLACEHOLDER_RE.sub("<PH>", text)
    probe = NUMBER_RE.sub("<NUM>", probe)
    return norm_space(probe).casefold()


def lua_scan(raw: bytes) -> dict[str, Any]:
    """Stateful Lua lexer for short/long strings, comments and line numbers."""
    text, encoding, decode_notes = decode_bytes(raw)
    strings: list[dict[str, Any]] = []
    anomalies: list[str] = list(decode_notes)
    skeleton_parts: list[str] = []
    i = 0
    line = 1

    def advance(value: str) -> None:
        nonlocal line
        line += value.count("\n")

    while i < len(text):
        if text.startswith("--", i):
            match = re.match(r"--\[(=*)\[", text[i:])
            if match:
                close = "]" + match.group(1) + "]"
                end = text.find(close, i + match.end())
                if end < 0:
                    anomalies.append(f"unterminated long comment at line {line}")
                    end = len(text)
                token = text[i:end + len(close)] if end < len(text) else text[i:]
                skeleton_parts.append(token)
                advance(token)
                i = min(len(text), end + len(close))
            else:
                end = text.find("\n", i)
                if end < 0:
                    end = len(text)
                token = text[i:end]
                skeleton_parts.append(token)
                advance(token)
                i = end
            continue
        if text[i] in "\"'":
            quote = text[i]
            start = i
            start_line = line
            i += 1
            value: list[str] = []
            terminated = False
            while i < len(text):
                if text[i] == "\\":
                    if i + 1 < len(text):
                        value.append(text[i:i + 2])
                        i += 2
                    else:
                        value.append(text[i])
                        i += 1
                    continue
                if text[i] == quote:
                    i += 1
                    terminated = True
                    break
                if text[i] in "\r\n":
                    anomalies.append(f"newline in short string at line {start_line}")
                value.append(text[i])
                i += 1
            if not terminated:
                anomalies.append(f"unterminated short string at line {start_line}")
            token = text[start:i]
            strings.append({"kind": "short", "content": "".join(value), "raw": token, "line": start_line})
            skeleton_parts.append('""')
            advance(token)
            continue
        match = re.match(r"\[(=*)\[", text[i:])
        if match:
            close = "]" + match.group(1) + "]"
            start = i
            start_line = line
            content_start = i + match.end()
            end = text.find(close, content_start)
            if end < 0:
                anomalies.append(f"unterminated long string at line {start_line}")
                end = len(text)
            token = text[start:end + len(close)] if end < len(text) else text[start:]
            strings.append({"kind": "long", "content": text[content_start:end], "raw": token, "line": start_line})
            skeleton_parts.append('""')
            advance(token)
            i = min(len(text), end + len(close))
            continue
        skeleton_parts.append(text[i])
        advance(text[i])
        i += 1
    return {
        "text": text,
        "encoding": encoding,
        "strings": strings,
        "skeleton": "".join(skeleton_parts),
        "anomalies": anomalies,
        "profile": encoding_profile(raw, text),
    }


def canonical_lua_skeleton(skeleton: str) -> str:
    # 2.0.30 deliberately wraps translated literals in this engine hook.  Mask
    # the hook before deciding whether any other Lua code/comment changed.
    return re.sub(r'game\.translate_string\(""\)', '""', skeleton)


def file_record(path: Path, root: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "path": relpos(path, root),
        "bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "mtime": iso_ns(stat.st_mtime_ns),
        "sha256": sha256_file(path),
    }


def relevant_files(root: Path, excluded: Path | None = None) -> dict[str, Path]:
    result: dict[str, Path] = {}
    for folder in (root / "configs", root / "scripts"):
        if not folder.exists():
            continue
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".xml", ".script"}:
                if excluded is not None and is_within(path, excluded):
                    continue
                result[relpos(path, root)] = path
    return dict(sorted(result.items()))


def identifier_counts(root: Path, excluded: Path | None = None) -> tuple[collections.Counter[str], dict[str, Any]]:
    counts: collections.Counter[str] = collections.Counter()
    files = bytes_scanned = 0
    decode_failures: list[str] = []
    for folder in (root / "configs", root / "scripts"):
        if not folder.exists():
            continue
        for path in folder.rglob("*"):
            if not path.is_file() or (excluded is not None and is_within(path, excluded)):
                continue
            if path.suffix.lower() not in {".xml", ".script", ".ltx", ".json", ".txt", ".csv"}:
                continue
            raw = path.read_bytes()
            text, _encoding, notes = decode_bytes(raw)
            files += 1
            bytes_scanned += len(raw)
            if "lossy decode" in notes:
                decode_failures.append(relpos(path, root))
            counts.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
    return counts, {"files": files, "bytes": bytes_scanned, "lossy_decode_files": decode_failures}


def tree_snapshot(files: dict[str, Path], root: Path) -> dict[str, Any]:
    rows = [file_record(path, root) for path in files.values()]
    digest = hashlib.sha256()
    for row in rows:
        digest.update(row["path"].encode("utf-8"))
        digest.update(b"\0")
        digest.update(row["sha256"].encode("ascii"))
        digest.update(b"\0")
    return {
        "file_count": len(rows),
        "bytes": sum(row["bytes"] for row in rows),
        "mtime_min": min((row["mtime"] for row in rows), default=None),
        "mtime_max": max((row["mtime"] for row in rows), default=None),
        "tree_sha256": digest.hexdigest(),
        "files": rows,
    }


def manifest_snapshot(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "exists": False}
    return {"exists": True, **file_record(path, path.parent)}


class Audit:
    def __init__(self, game: Path, out_name: str, old_rework: Path, old_full: Path, sample_limit: int):
        self.game = game.resolve()
        self.out = (self.game / out_name).resolve()
        if not is_within(self.out, self.game):
            raise ValueError("output must be inside gamedata")
        self.old_rework = old_rework.resolve()
        self.old_full = old_full.resolve()
        self.sample_limit = sample_limit
        self.findings: list[dict[str, Any]] = []
        self.xml_rows: list[dict[str, Any]] = []
        self.script_rows: list[dict[str, Any]] = []
        self.text_pairs: list[dict[str, Any]] = []
        self.script_pairs: list[dict[str, Any]] = []
        self.entry_index: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        self.scans: dict[str, dict[str, Any]] = {}
        self.prov: dict[str, Any] = {}
        self.done: dict[str, Any] = {}
        self.old: dict[str, Any] = {}
        self.generated_entries: dict[str, str] = {}
        generated_path = self.out / "configs" / "text" / "sgtat_auto_texts.xml"
        if generated_path.exists():
            self.generated_entries = {ent["id"]: ent["text"]
                                      for ent in scan_xml(generated_path.read_bytes())["entries"]
                                      if ent["id"] is not None}

    def resolve_generated_text(self, text: str) -> str:
        match = re.fullmatch(r"sgtat_gen_text_[A-Za-z0-9_]+", text.strip())
        if match:
            return self.generated_entries.get(text.strip(), text)
        return re.sub(r"sgtat_gen_text_[A-Za-z0-9_]+",
                      lambda m: self.generated_entries.get(m.group(0), m.group(0)), text)

    def finding(self, severity: str, kind: str, attribution: str, file: str,
                ident: str, detail: str, source: str = "", output: str = "",
                extra: dict[str, Any] | None = None) -> None:
        row = {
            "severity": severity,
            "kind": kind,
            "attribution": attribution,
            "file": file,
            "id": ident,
            "detail": detail,
            "source": excerpt(source),
            "output": excerpt(output),
        }
        if extra:
            row.update(extra)
        self.findings.append(row)

    def content_checks(self, rel: str, ident: str, source: str, output: str,
                       origin: str, path: str = "", script_scope: bool = False,
                       check_untranslated: bool = True) -> None:
        changed = source != output
        source_ph, output_ph = placeholders(source), placeholders(output)
        if source_ph != output_ph:
            self.finding("BLOCK", "placeholder_mismatch", "true-translation-defect", rel, ident,
                         f"source={dict(source_ph)} output={dict(output_ph)}", source, output)
        if source.count("\\n") != output.count("\\n"):
            self.finding("BLOCK", "literal_newline_mismatch", "true-translation-defect", rel, ident,
                         f"source={source.count(chr(92) + 'n')} output={output.count(chr(92) + 'n')}", source, output)
        source_brackets = BRACKET_LABEL_RE.findall(PLACEHOLDER_RE.sub(" ", source))
        output_brackets = re.findall(r"\[[^\]\n]{1,40}\]", PLACEHOLDER_RE.sub(" ", output))
        if changed and source_brackets and len(source_brackets) != len(output_brackets):
            self.finding("WARN", "bracket_label_changed", "true-translation-defect", rel, ident,
                         f"source_labels={source_brackets} output_labels={output_brackets}; human-readable label style, not a code placeholder",
                         source, output)
        if source.strip() and not output.strip():
            self.finding("BLOCK", "empty_output", "true-translation-defect", rel, ident,
                         "non-empty source has empty output", source, output)
            return
        source_prose = prose_source(source)
        output_zh = bool(CJK.search(output))
        if check_untranslated and source_prose and not CJK.search(source) and not output_zh and not placeholder_only(output):
            if norm_space(source) == norm_space(output):
                if script_scope:
                    self.finding("WARN", "script_untranslated_candidate", "true-translation-defect", rel, ident,
                                 "unchanged prose literal in a partially translated script; may be intentional debug/log text",
                                 source, output, {"provenance_origin": origin})
                elif clear_untranslated_prose(source):
                    self.finding("BLOCK", "untranslated", "true-translation-defect", rel, ident,
                                 "substantive source prose is passed through without Chinese", source, output,
                                 {"provenance_origin": origin, "node_path": path})
                else:
                    self.finding("WARN", "untranslated_label_candidate", "true-translation-defect", rel, ident,
                                 "short unchanged label/name may be untranslated or intentionally protected", source, output,
                                 {"provenance_origin": origin, "node_path": path})
            else:
                self.finding("WARN", "non_zh_changed_output", "true-translation-defect", rel, ident,
                             "changed substantive source still has no Chinese", source, output)
        if changed and NOTE_RE.search(output) and not NOTE_RE.search(source):
            self.finding("BLOCK", "translation_note_leak", "output-introduced", rel, ident,
                         "translation instruction/note appears only in output", source, output)
        if not changed and NOTE_RE.search(source):
            self.finding("WARN", "source_note_inherited", "source-inherited", rel, ident,
                         "source itself contains a translation-note pattern", source, output)
        source_nums, source_models = numeric_tokens(source)
        output_nums, output_models = numeric_tokens(output)
        missing_nums = missing_numbers(source_nums, output_nums)
        missing_model_tokens = missing_models(source_models, output_models)
        if missing_nums:
            self.finding("WARN", "numeric_token_missing", "true-translation-defect", rel, ident,
                         f"missing={dict(missing_nums)}", source, output)
        if missing_model_tokens:
            self.finding("WARN", "model_token_missing", "true-translation-defect", rel, ident,
                         f"missing={dict(missing_model_tokens)}", source, output)
        source_words = len(re.findall(r"[A-Za-zА-Яа-яЁё]{2,}", PLACEHOLDER_RE.sub(" ", source)))
        if changed and len(source) >= 180 and source_words >= 30 and len(output) < len(source) * 0.20:
            self.finding("WARN", "possible_truncation", "true-translation-defect", rel, ident,
                         f"source_chars={len(source)} output_chars={len(output)} ratio={len(output)/len(source):.3f}",
                         source, output)
        repeated = [segment for segment in re.split(r"(?<=[。！？.!?])\s*|\n+", output)
                    if len(norm_space(segment)) >= 24]
        repeated_counts = collections.Counter(norm_space(segment) for segment in repeated)
        repeated = [segment for segment, count in repeated_counts.items() if count > 1]
        if changed and repeated:
            self.finding("WARN", "intra_entry_repetition", "true-translation-defect", rel, ident,
                         f"repeated_long_segments={len(repeated)}", source, output,
                         {"repeated_samples": repeated[:3]})
        cyr_words = re.findall(r"[А-Яа-яЁё][А-Яа-яЁё'-]*", output)
        cyr_prose = cyrillic_prose_words(output)
        if changed and cyr_prose:
            self.finding("WARN", "cyrillic_sentence_residue", "true-translation-defect", rel, ident,
                         f"cyrillic_prose_tokens={cyr_prose[:12]} total_cyrillic_tokens={len(cyr_words)}", source, output)
        if changed and output_zh:
            source_probe = PLACEHOLDER_RE.sub(" ", source)
            output_probe = PLACEHOLDER_RE.sub(" ", output)
            source_words = {word.casefold() for word in LATIN_WORD.findall(source_probe)}
            introduced = [word for word in LATIN_WORD.findall(output_probe)
                          if len(word) >= 4 and word.casefold() not in source_words
                          and not MODEL_RE.fullmatch(word)]
            if len(introduced) >= 3:
                self.finding("WARN", "latin_fragment_introduced", "true-translation-defect", rel, ident,
                             f"new_latin_words={introduced[:12]}", source, output)

    def audit_xml_pair(self, rel: str, sp: Path | None, op: Path | None) -> None:
        if op is None or sp is None:
            return
        sraw, oraw = sp.read_bytes(), op.read_bytes()
        source, output = scan_xml(sraw), scan_xml(oraw)
        self.scans["source:" + rel] = source
        self.scans["output:" + rel] = output
        sstrict, serr = strict_xml(sraw)
        ostrict, oerr = strict_xml(oraw)
        identical = sraw == oraw
        row = {
            "file": rel,
            "source": file_record(sp, self.game),
            "output": file_record(op, self.out),
            "byte_identical": identical,
            "source_encoding": source["encoding"],
            "output_encoding": output["encoding"],
            "source_profile": source["profile"],
            "output_profile": output["profile"],
            "source_strict_xml": sstrict,
            "output_strict_xml": ostrict,
            "source_strict_error": serr,
            "output_strict_error": oerr,
            "source_scanner_anomalies": source["anomalies"],
            "output_scanner_anomalies": output["anomalies"],
            "source_entries": len(source["entries"]),
            "output_entries": len(output["entries"]),
        }
        if not sstrict and not ostrict:
            row["strict_status"] = "both_non_well_formed"
            self.finding("WARN", "source_and_output_non_well_formed", "source-inherited", rel, "",
                         f"source={serr}; output={oerr}; tolerant scanner retained events")
        elif not sstrict and ostrict:
            row["strict_status"] = "output_repaired"
        elif sstrict and not ostrict:
            row["strict_status"] = "output_regression"
            self.finding("BLOCK", "output_xml_regression", "output-introduced", rel, "", oerr)
        else:
            row["strict_status"] = "both_well_formed"
        if not source["events"] or not output["events"]:
            self.finding("BLOCK", "xml_scanner_no_events", "output-introduced", rel, "",
                         f"source_events={len(source['events'])} output_events={len(output['events'])}")
            self.xml_rows.append(row)
            return
        sskeleton, oskeleton = structural_events(source), structural_events(output)
        selements = [event for event in sskeleton if event[0] in {"start", "end"}]
        oelements = [event for event in oskeleton if event[0] in {"start", "end"}]
        row["metadata_events_equal"] = sskeleton == oskeleton
        row["element_structure_equal"] = selements == oelements
        row["source_event_count"] = len(source["events"])
        row["output_event_count"] = len(output["events"])
        if selements != oelements:
            ops = [op for op in difflib.SequenceMatcher(a=selements, b=oelements, autojunk=False).get_opcodes()
                   if op[0] != "equal"]
            row["structure_diff_ops"] = len(ops)
            self.finding("BLOCK", "xml_structure_or_order_changed", "output-introduced", rel, "",
                         f"element/attribute event diff operations={len(ops)}", extra={"diff_ops": ops[:10]})
        else:
            row["structure_diff_ops"] = 0
        sattrs = [event for event in selements if event[0] == "start"]
        oattrs = [event for event in oelements if event[0] == "start"]
        if sattrs != oattrs:
            self.finding("BLOCK", "xml_attributes_or_order_changed", "output-introduced", rel, "",
                         f"source_start_events={len(sattrs)} output_start_events={len(oattrs)}",
                         extra={"source_sample": sattrs[:3], "output_sample": oattrs[:3]})
        scomments = [event[2] for event in sskeleton if event[0] == "comment"]
        ocomments = [event[2] for event in oskeleton if event[0] == "comment"]
        row["source_comments"] = len(scomments)
        row["output_comments"] = len(ocomments)
        row["comments_equal"] = scomments == ocomments
        if scomments != ocomments:
            self.finding("WARN", "xml_comments_changed", "output-introduced", rel, "",
                         f"source_comments={len(scomments)} output_comments={len(ocomments)}; element structure is checked separately",
                         extra={"source_sample": scomments[:3], "output_sample": ocomments[:3]})
        spi = [event[2] for event in sskeleton if event[0] == "pi"]
        opi = [event[2] for event in oskeleton if event[0] == "pi"]
        row["processing_instructions_equal"] = spi == opi
        if spi != opi:
            self.finding("BLOCK", "xml_processing_instruction_changed", "output-introduced", rel, "",
                         "non-declaration processing instructions differ",
                         extra={"source": spi[:5], "output": opi[:5]})
        if newline_style(source["profile"]) != newline_style(output["profile"]):
            self.finding("WARN", "newline_profile_changed", "output-introduced", rel, "",
                         f"source_style={newline_style(source['profile'])} output_style={newline_style(output['profile'])}; "
                         f"source={source['profile']} output={output['profile']}")
        if source["profile"]["bom"] != output["profile"]["bom"]:
            self.finding("WARN", "bom_changed", "output-introduced", rel, "",
                         f"source_bom={source['profile']['bom']} output_bom={output['profile']['bom']}")
        source_moji, output_moji = mojibake_score(source["text"]), mojibake_score(output["text"])
        row["source_mojibake_score"] = source_moji
        row["output_mojibake_score"] = output_moji
        if output_moji >= 3 and source_moji < 3:
            self.finding("BLOCK", "mojibake_introduced", "output-introduced", rel, "",
                         f"output_mojibake_score={output_moji}")
        elif source_moji >= 3:
            self.finding("WARN", "mojibake_inherited", "source-inherited", rel, "",
                         f"source_mojibake_score={source_moji} output_mojibake_score={output_moji}")
        if source["encoding"] != output["encoding"]:
            row["encoding_changed"] = True
        else:
            row["encoding_changed"] = False
        # String-table entries are reconciled independently of event alignment.
        sentries = source["entries"]
        oentries = output["entries"]
        sbyid: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        obyid: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for ent in sentries:
            if ent["id"] is not None:
                sbyid[ent["id"]].append(ent)
        for ent in oentries:
            if ent["id"] is not None:
                obyid[ent["id"]].append(ent)
        sdupes = {key: len(vals) for key, vals in sbyid.items() if len(vals) > 1}
        odupes = {key: len(vals) for key, vals in obyid.items() if len(vals) > 1}
        row["source_duplicate_ids"] = sdupes
        row["output_duplicate_ids"] = odupes
        if odupes and odupes != sdupes:
            self.finding("BLOCK", "output_duplicate_ids_introduced", "output-introduced", rel, "",
                         f"source={sdupes} output={odupes}")
        elif sdupes:
            self.finding("WARN", "source_duplicate_ids_inherited", "source-inherited", rel, "",
                         f"duplicates={sdupes}")
        changed_entries = 0
        for ident in sorted(set(sbyid) | set(obyid)):
            svals, ovals = sbyid.get(ident, []), obyid.get(ident, [])
            if len(svals) != len(ovals):
                self.finding("BLOCK", "string_entry_count_changed", "output-introduced", rel, ident,
                             f"source_occurrences={len(svals)} output_occurrences={len(ovals)}")
                continue
            for index, (sent, oent) in enumerate(zip(svals, ovals)):
                stext, otext = sent["text"], oent["text"]
                occurrence_id = ident if len(svals) == 1 else f"{ident}#{index}"
                key = rel + "::" + ident
                self.entry_index[key].append({"file": rel, "id": ident, "occurrence": index,
                                               "source": stext, "output": otext,
                                               "source_path": sent["path"], "output_path": oent["path"]})
                if stext != otext:
                    changed_entries += 1
                if rel.startswith("configs/text/"):
                    provenance = self.prov.get("entries", {}).get(key, {})
                    pair = {"file": rel, "id": ident, "occurrence": index, "source": stext,
                            "output": otext, "changed": stext != otext,
                            "provenance_origin": provenance.get("origin", "unrecorded"),
                            "source_path": sent["path"], "output_path": oent["path"]}
                    self.text_pairs.append(pair)
                    self.content_checks(rel, occurrence_id, stext, otext,
                                        pair["provenance_origin"], sent["path"])
        row["changed_string_entries"] = changed_entries
        # Generic XML/gameplay text nodes outside string tables include engine
        # config syntax (#include, [spawn], generated references), not prose to
        # translate.  Count their changes but do not apply translation heuristics.
        if not rel.startswith("configs/text/"):
            stexts = [(idx, event) for idx, event in enumerate(source["events"])
                      if event[0] in {"text", "cdata"} and event[2].strip()]
            otexts = [(idx, event) for idx, event in enumerate(output["events"])
                      if event[0] in {"text", "cdata"} and event[2].strip()]
            generic_changed = [(se, oe) for (si, se), (oi, oe) in zip(stexts, otexts)
                               if se[0] == oe[0] and se[1] == oe[1] and se[2] != oe[2]]
            row["generic_text_nodes_changed"] = len(generic_changed)
            row["generic_text_change_samples"] = [
                {"path": se[1], "source": excerpt(se[2]), "output": excerpt(oe[2])}
                for se, oe in generic_changed[:self.sample_limit]
            ]
        else:
            row["generic_text_nodes_changed"] = 0
            row["generic_text_change_samples"] = []
        self.xml_rows.append(row)

    def audit_script_pair(self, rel: str, sp: Path, op: Path) -> None:
        sraw, oraw = sp.read_bytes(), op.read_bytes()
        source, output = lua_scan(sraw), lua_scan(oraw)
        sstrict_strings, ostrict_strings = source["strings"], output["strings"]
        skeleton_equal = source["skeleton"] == output["skeleton"]
        canonical_skeleton_equal = canonical_lua_skeleton(source["skeleton"]) == canonical_lua_skeleton(output["skeleton"])
        row = {
            "file": rel,
            "source": file_record(sp, self.game),
            "output": file_record(op, self.out),
            "byte_identical": sraw == oraw,
            "source_encoding": source["encoding"],
            "output_encoding": output["encoding"],
            "source_profile": source["profile"],
            "output_profile": output["profile"],
            "source_string_count": len(sstrict_strings),
            "output_string_count": len(ostrict_strings),
            "changed_strings": 0,
            "skeleton_equal": skeleton_equal,
            "canonical_skeleton_equal": canonical_skeleton_equal,
            "expected_translate_wrapper": not skeleton_equal and canonical_skeleton_equal,
            "source_scanner_anomalies": source["anomalies"],
            "output_scanner_anomalies": output["anomalies"],
        }
        if newline_style(source["profile"]) != newline_style(output["profile"]):
            self.finding("WARN", "newline_profile_changed", "output-introduced", rel, "",
                         f"source_style={newline_style(source['profile'])} output_style={newline_style(output['profile'])}; "
                         f"source={source['profile']} output={output['profile']}")
        if source["profile"]["bom"] != output["profile"]["bom"]:
            self.finding("WARN", "bom_changed", "output-introduced", rel, "",
                         f"source_bom={source['profile']['bom']} output_bom={output['profile']['bom']}")
        source_moji, output_moji = mojibake_score(source["text"]), mojibake_score(output["text"])
        row["source_mojibake_score"] = source_moji
        row["output_mojibake_score"] = output_moji
        if output_moji >= 3 and source_moji < 3:
            self.finding("BLOCK", "mojibake_introduced", "output-introduced", rel, "",
                         f"output_mojibake_score={output_moji}")
        elif source_moji >= 3:
            self.finding("WARN", "mojibake_inherited", "source-inherited", rel, "",
                         f"source_mojibake_score={source_moji} output_mojibake_score={output_moji}")
        if not canonical_skeleton_equal:
            diff = list(difflib.unified_diff(canonical_lua_skeleton(source["skeleton"]).splitlines(),
                                             canonical_lua_skeleton(output["skeleton"]).splitlines(),
                                             fromfile="source", tofile="output", n=2))
            self.finding("BLOCK", "lua_code_skeleton_changed", "output-introduced", rel, "",
                         "non-string Lua code/comments differ after masking the expected game.translate_string hook",
                         extra={"diff_sample": diff[:30]})
        if len(sstrict_strings) != len(ostrict_strings):
            self.finding("BLOCK", "lua_string_count_changed", "output-introduced", rel, "",
                         f"source={len(sstrict_strings)} output={len(ostrict_strings)}")
        else:
            file_has_translation = any(CJK.search(value["content"]) for value in ostrict_strings)
            for index, (sent, oent) in enumerate(zip(sstrict_strings, ostrict_strings)):
                stext, otext = sent["content"], oent["content"]
                ident = f"literal[{index}]@line{sent['line']}"
                changed = stext != otext
                if changed:
                    row["changed_strings"] += 1
                pair = {"file": rel, "id": ident, "index": index, "source": stext, "output": otext,
                        "resolved_output": self.resolve_generated_text(otext),
                        "changed": changed, "line": sent["line"]}
                self.script_pairs.append(pair)
                self.content_checks(rel, ident, stext, pair["resolved_output"], "script-unrecorded", script_scope=True,
                                    check_untranslated=file_has_translation)
        self.script_rows.append(row)

    def collision_stats(self) -> dict[str, Any]:
        candidates = [pair for pair in self.text_pairs + self.script_pairs
                      if len(norm_space(pair["output"])) >= 30]
        groups: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for pair in candidates:
            groups[norm_space(pair["output"])].append(pair)
        expected_source_duplicates = 0
        expected_templates = 0
        expected_parallel_translations = 0
        suspicious = 0
        samples: list[dict[str, Any]] = []
        for output, pairs in groups.items():
            if len(pairs) < 2:
                continue
            sources = {norm_space(pair["source"]) for pair in pairs}
            if len(sources) == 1:
                expected_source_duplicates += 1
                continue
            if len({pair["id"] for pair in pairs}) == 1 and \
               {pair["file"].split("/")[2] for pair in pairs if pair["file"].startswith("configs/text/")} == {"eng", "rus"}:
                expected_parallel_translations += 1
                continue
            skeletons = {placeholder_skeleton(pair["source"]) for pair in pairs}
            source_list = sorted(sources)
            similarity = max((difflib.SequenceMatcher(None, source_list[0], other, autojunk=False).ratio()
                              for other in source_list[1:]), default=1.0)
            if len(skeletons) == 1 or similarity >= 0.92:
                expected_templates += 1
                continue
            suspicious += 1
            row = {"output": excerpt(output), "occurrences": len(pairs),
                   "entries": [{"file": p["file"], "id": p["id"], "source": excerpt(p["source"], 160)}
                               for p in pairs[:20]]}
            samples.append(row)
            self.finding("WARN", "cross_entry_output_collision", "true-translation-defect", pairs[0]["file"],
                         pairs[0]["id"], f"same long output used by {len(pairs)} entries with dissimilar sources",
                         output, output, {"collision": row})
        source_groups: dict[str, set[str]] = collections.defaultdict(set)
        for pair in self.text_pairs:
            value = norm_space(pair["source"])
            if len(value) >= 30:
                source_groups[value].add(pair["file"] + "::" + pair["id"])
        return {
            "candidate_outputs": len(candidates),
            "duplicate_output_groups": sum(1 for pairs in groups.values() if len(pairs) > 1),
            "expected_template_groups": expected_templates,
            "expected_parallel_translation_groups": expected_parallel_translations,
            "expected_source_duplicate_groups": expected_source_duplicates,
            "suspicious_collision_groups": suspicious,
            "repeated_source_groups_across_entries": sum(1 for keys in source_groups.values() if len(keys) > 1),
            "samples": samples[:self.sample_limit],
        }

    def provenance_audit(self, src_files: dict[str, Path], out_files: dict[str, Path]) -> dict[str, Any]:
        ppath = self.out / ".ai_translate_provenance.json"
        dpath = self.out / ".ai_translate_done.json"
        self.prov = json_load(ppath) if ppath.exists() else {"entries": {}}
        self.done = json_load(dpath) if dpath.exists() else {}
        entries = self.prov.get("entries", {})
        pipeline = self.prov.get("pipeline", "")
        resolved = 0
        source_hash_ok = output_hash_ok = both_hash_ok = pipeline_ok = 0
        missing_keys: list[str] = []
        orphan_keys: list[str] = []
        mismatch_samples: list[dict[str, Any]] = []
        mismatch_attributions: collections.Counter[str] = collections.Counter()
        manifest_mtime_ns = ppath.stat().st_mtime_ns if ppath.exists() else 0
        for key, record in entries.items():
            values = self.entry_index.get(key, [])
            if len(values) != 1:
                missing_keys.append(key)
                self.finding("BLOCK", "provenance_key_unresolved", "stale-report", key.split("::", 1)[0],
                             key.split("::", 1)[1], f"current matching entry count={len(values)}")
                continue
            resolved += 1
            value = values[0]
            smatch = sha1_text(value["source"]) == record.get("source_sha1")
            omatch = sha1_text(value["output"]) == record.get("output_sha1")
            pmatch = record.get("pipeline") == pipeline
            source_hash_ok += int(smatch)
            output_hash_ok += int(omatch)
            both_hash_ok += int(smatch and omatch)
            pipeline_ok += int(pmatch)
            if not (smatch and omatch and pmatch):
                if len(mismatch_samples) < self.sample_limit:
                    mismatch_samples.append({"key": key, "source_hash_match": smatch,
                                             "output_hash_match": omatch, "pipeline_match": pmatch,
                                             "record": record, "current": value})
                sp = self.game / value["file"]
                op = self.out / value["file"]
                post_manifest = max(sp.stat().st_mtime_ns if sp.exists() else 0,
                                    op.stat().st_mtime_ns if op.exists() else 0) > manifest_mtime_ns
                attribution = "output-introduced" if post_manifest else "stale-report"
                mismatch_attributions[attribution] += 1
                severity = "BLOCK" if post_manifest or not pmatch else "WARN"
                self.finding(severity, "provenance_entry_hash_mismatch", attribution, value["file"],
                             value["id"], f"source_hash_match={smatch} output_hash_match={omatch} pipeline_match={pmatch}; "
                                         f"post_manifest_file_change={post_manifest}",
                             value["source"], value["output"])
        current_keys = set(self.entry_index)
        orphan_keys = sorted(current_keys - set(entries))
        changed_pairs = [pair for pair in self.text_pairs if pair["changed"]]
        missing_prov = [pair for pair in changed_pairs if pair["file"] + "::" + pair["id"] not in entries]
        missing_by_file = collections.Counter(pair["file"] for pair in missing_prov)
        for rel, count in sorted(missing_by_file.items()):
            self.finding("WARN", "changed_text_without_entry_provenance", "output-introduced", rel, "",
                         f"{count} changed string entries have no record in current provenance manifest",
                         extra={"changed_entries_without_provenance": count})
        done_hash_ok = done_source_mtime_ok = done_mtime_comparable = 0
        done_missing: list[str] = []
        done_mismatches: list[dict[str, Any]] = []
        generated: list[str] = []
        for rel, record in self.done.items():
            sp, op = src_files.get(rel), out_files.get(rel)
            if op is None:
                done_missing.append(rel)
                continue
            if sp is None:
                if record.get("generated") and rel.startswith("configs/text/sgtat_"):
                    generated.append(rel)
                    if sha256_file(op) == record.get("out_hash"):
                        done_hash_ok += 1
                    continue
                done_mismatches.append({"file": rel, "reason": "source missing and not declared generated"})
                continue
            in_match = sha256_file(sp) == record.get("in_hash")
            out_match = sha256_file(op) == record.get("out_hash")
            mtime_match = sp.stat().st_mtime_ns == record.get("in_mtime_ns")
            done_hash_ok += int(in_match and out_match)
            done_mtime_comparable += 1
            done_source_mtime_ok += int(mtime_match)
            if not (in_match and out_match and mtime_match):
                done_mismatches.append({"file": rel, "source_hash_match": in_match,
                                        "output_hash_match": out_match, "source_mtime_match": mtime_match})
                self.finding("BLOCK", "done_manifest_hash_mismatch", "output-introduced", rel, "",
                             f"source_hash_match={in_match} output_hash_match={out_match} source_mtime_match={mtime_match}")
        not_done = sorted(set(out_files) - set(self.done))
        not_done_changed = [rel for rel in not_done if rel in src_files and src_files[rel].read_bytes() != out_files[rel].read_bytes()]
        not_done_identical = [rel for rel in not_done if rel in src_files and src_files[rel].read_bytes() == out_files[rel].read_bytes()]
        source_keys = {pair["file"] + "::" + pair["id"] for pair in self.text_pairs}
        result = {
            "manifest": manifest_snapshot(ppath),
            "format": self.prov.get("_format"),
            "pipeline": pipeline,
            "previous_pipeline": self.prov.get("previous_pipeline", ""),
            "entries": len(entries),
            "entry_files": len({key.split("::", 1)[0] for key in entries}),
            "models": dict(collections.Counter(record.get("model") for record in entries.values())),
            "origins": dict(collections.Counter(record.get("origin") for record in entries.values())),
            "reasons": dict(collections.Counter(record.get("reason") for record in entries.values())),
            "resolved_unique_current_entries": resolved,
            "missing_or_ambiguous_keys": missing_keys,
            "orphan_current_entry_keys_count": len(orphan_keys),
            "orphan_current_entry_key_samples": orphan_keys[:self.sample_limit],
            "source_hash_match": source_hash_ok,
            "output_hash_match": output_hash_ok,
            "both_hash_match": both_hash_ok,
            "pipeline_match": pipeline_ok,
            "mismatch_attributions": dict(mismatch_attributions),
            "mismatch_samples": mismatch_samples,
            "changed_text_entries": len(changed_pairs),
            "changed_text_entries_with_provenance": len(changed_pairs) - len(missing_prov),
            "changed_text_entries_without_provenance": len(missing_prov),
            "changed_text_without_provenance_by_file": dict(sorted(missing_by_file.items())),
            "source_to_output": {
                "source_unique_text_entries": len(source_keys),
                "matched_output_entries": len(source_keys & current_keys),
                "missing_output_entries": len(source_keys - current_keys),
                "extra_output_entries": len(current_keys - source_keys),
            },
            "output_to_source": {
                "output_unique_text_entries": len(current_keys),
                "matched_source_entries": len(current_keys & source_keys),
                "missing_source_entries": len(current_keys - source_keys),
                "extra_source_entries": len(source_keys - current_keys),
            },
            "done_manifest": manifest_snapshot(dpath),
            "done_records": len(self.done),
            "done_pipelines": dict(collections.Counter(record.get("pipeline") for record in self.done.values())),
            "done_source_output_hash_match": done_hash_ok,
            "done_source_mtime_match": done_source_mtime_ok,
            "done_source_mtime_comparable": done_mtime_comparable,
            "done_missing_outputs": done_missing,
            "done_mismatches": done_mismatches,
            "declared_generated_outputs": generated,
            "output_files_without_done_record": len(not_done),
            "output_xml_without_done_record": sum(rel.endswith(".xml") for rel in not_done),
            "output_script_without_done_record": sum(rel.endswith(".script") for rel in not_done),
            "changed_output_files_without_done_record": len(not_done_changed),
            "changed_xml_without_done_record": sum(rel.endswith(".xml") for rel in not_done_changed),
            "byte_identical_output_files_without_done_record": len(not_done_identical),
            "byte_identical_xml_without_done_record": sum(rel.endswith(".xml") for rel in not_done_identical),
            "changed_output_without_done_samples": not_done_changed[:self.sample_limit],
        }
        return result

    def auxiliary_audit(self, src_files: dict[str, Path], out_files: dict[str, Path]) -> dict[str, Any]:
        """Resolve generated text references and independently parse the CSV register."""
        generated_rel = "configs/text/sgtat_auto_texts.xml"
        generated_path = out_files.get(generated_rel)
        generated_entries: dict[str, str] = {}
        generated_info: dict[str, Any] = {"file": generated_rel, "exists": generated_path is not None}
        if generated_path is not None:
            generated_scan = scan_xml(generated_path.read_bytes())
            generated_ok, generated_error = strict_xml(generated_path.read_bytes())
            generated_info.update({"record": file_record(generated_path, self.out),
                                   "strict_xml": generated_ok, "strict_error": generated_error,
                                   "encoding": generated_scan["encoding"],
                                   "entries": len(generated_scan["entries"]),
                                   "duplicate_ids": len(generated_scan["entries"]) - len({e["id"] for e in generated_scan["entries"]})})
            for ent in generated_scan["entries"]:
                if ent["id"] is not None:
                    generated_entries[ent["id"]] = ent["text"]
            if not generated_ok:
                self.finding("BLOCK", "generated_xml_invalid", "output-introduced", generated_rel, "", generated_error)
        ref_pattern = re.compile(r"sgtat_gen_text_[A-Za-z0-9_]+")
        references: collections.Counter[str] = collections.Counter()
        for key, scan in self.scans.items():
            if not key.startswith("output:"):
                continue
            for event in scan["events"]:
                if event[0] in {"text", "cdata"}:
                    references.update(ref_pattern.findall(event[2]))
        for pair in self.script_pairs:
            references.update(ref_pattern.findall(pair["output"]))
        missing_refs = {ref: count for ref, count in references.items() if ref not in generated_entries}
        non_zh_refs = {ref: count for ref, count in references.items()
                       if ref in generated_entries and not CJK.search(generated_entries[ref])
                       and not placeholder_only(generated_entries[ref])}
        if missing_refs:
            self.finding("BLOCK", "generated_reference_missing", "output-introduced", generated_rel, "",
                         f"missing_references={len(missing_refs)} occurrences={sum(missing_refs.values())}",
                         extra={"references": missing_refs})
        if non_zh_refs:
            self.finding("WARN", "generated_reference_non_zh", "true-translation-defect", generated_rel, "",
                         f"non_zh_references={len(non_zh_refs)}", extra={"references": non_zh_refs})
        source_by_ref: dict[str, set[str]] = collections.defaultdict(set)
        source_ref_occurrences: collections.Counter[str] = collections.Counter()
        for key, scan in self.scans.items():
            if not key.startswith("output:"):
                continue
            rel = key[len("output:"):]
            source_scan = self.scans.get("source:" + rel)
            if source_scan is None:
                continue
            source_values = [event[2].strip() for event in source_scan["events"]
                             if event[0] in {"text", "cdata"} and ref_pattern.fullmatch(event[2].strip())]
            # Pair ordinal text nodes only when element structure is unchanged.
            row = next((item for item in self.xml_rows if item["file"] == rel), None)
            if row and row.get("element_structure_equal"):
                output_values = [event[2].strip() for event in scan["events"]
                                 if event[0] in {"text", "cdata"} and ref_pattern.fullmatch(event[2].strip())]
                for ref in output_values:
                    source_ref_occurrences[ref] += 1
                # Direct source->ref provenance is recovered by node path.
                source_text_by_path = {event[1]: event[2] for event in source_scan["events"]
                                       if event[0] in {"text", "cdata"}}
                for event in scan["events"]:
                    if event[0] in {"text", "cdata"} and ref_pattern.fullmatch(event[2].strip()):
                        original = norm_space(source_text_by_path.get(event[1], ""))
                        if original and not ref_pattern.fullmatch(original):
                            source_by_ref[event[2].strip()].add(original)
        collisions = [{"reference": ref, "distinct_sources": len(sources),
                       "occurrences": source_ref_occurrences[ref],
                       "output": excerpt(generated_entries.get(ref, "")),
                       "source_samples": list(sources)[:self.sample_limit]}
                      for ref, sources in source_by_ref.items() if len(sources) > 1]
        if collisions:
            self.finding("WARN", "generated_reference_source_collision", "true-translation-defect", generated_rel, "",
                         f"references_map_multiple_distinct_sources={len(collisions)}; may be intentional generic fallbacks",
                         extra={"collision_count": len(collisions), "samples": collisions[:self.sample_limit]})
        generated_info.update({
            "reference_occurrences": sum(references.values()),
            "unique_references": len(references),
            "missing_references": missing_refs,
            "non_zh_references": non_zh_refs,
            "source_collision_groups": len(collisions),
            "source_collision_occurrences": sum(row["occurrences"] for row in collisions),
            "source_collision_samples": collisions[:self.sample_limit],
        })
        csv_path = self.out / "待确认_未解析引用.csv"
        csv_info: dict[str, Any] = {"path": str(csv_path), "exists": csv_path.exists()}
        if csv_path.exists():
            csv_info["record"] = file_record(csv_path, self.out)
            with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                rows = list(reader)
                csv_info["columns"] = reader.fieldnames
            source_tokens, source_scan_info = identifier_counts(self.game, self.out)
            output_tokens, output_scan_info = identifier_counts(self.out)
            ids = [row.get("id", "") for row in rows if row.get("id")]
            unique_ids = set(ids)
            source_present = {ident for ident in unique_ids if source_tokens[ident] > 0}
            output_present = {ident for ident in unique_ids if output_tokens[ident] > 0}
            count_mismatches = []
            for row in rows:
                ident = row.get("id", "")
                try:
                    reported = int(row.get("count") or 0)
                except ValueError:
                    continue
                if reported != source_tokens[ident] or reported != output_tokens[ident]:
                    count_mismatches.append({"id": ident, "reported": reported,
                                             "source": source_tokens[ident], "output": output_tokens[ident]})
            csv_info.update({
                "rows": len(rows),
                "reported_occurrences": sum(int(row.get("count") or 0) for row in rows if str(row.get("count") or "").isdigit()),
                "unique_ids": len(unique_ids),
                "source_lexical_scan": source_scan_info,
                "output_lexical_scan": output_scan_info,
                "ids_present_in_source": len(source_present),
                "ids_present_in_output": len(output_present),
                "register_count_matches_both": len(rows) - len(count_mismatches),
                "count_mismatches": len(count_mismatches),
                "count_mismatch_samples": count_mismatches[:self.sample_limit],
                "source_only_ids": sorted(source_present - output_present),
                "output_only_ids": sorted(output_present - source_present),
                "absent_from_both_ids": sorted(unique_ids - source_present - output_present),
                "samples": rows[:self.sample_limit],
            })
            if rows:
                self.finding("WARN", "unresolved_reference_register", "output-introduced", csv_path.name, "",
                             f"register_rows={len(rows)} reported_occurrences={csv_info['reported_occurrences']} "
                             f"count_matches_both={csv_info['register_count_matches_both']} "
                             f"source_only_ids={len(csv_info['source_only_ids'])} absent_from_both={len(csv_info['absent_from_both_ids'])}; "
                             "lexical identifier presence does not prove a missing translation",
                             extra={"samples": csv_info["samples"]})
        return {"generated": generated_info, "unresolved_csv": csv_info}

    def old_report_audit(self) -> dict[str, Any]:
        rework = json_load(self.old_rework) if self.old_rework.exists() else {"rework_block": []}
        full = json_load(self.old_full) if self.old_full.exists() else {}
        blocks = rework.get("rework_block", [])
        results: list[dict[str, Any]] = []
        # The 2.0.28 quality gate accidentally wrote the classifier category
        # (send/prop/...) into the rework id field.  Recover the real id only
        # by matching the old full-audit evidence row, never by guessing.
        full_untranslated: dict[tuple[str, str], collections.deque[str]] = collections.defaultdict(collections.deque)
        for evidence in full.get("untranslated", []):
            if len(evidence) >= 4:
                full_untranslated[(evidence[0], evidence[3])].append(evidence[1])
        invalid_old_ids = 0
        for old in blocks:
            rel, kind = old.get("file", ""), old.get("kind", "")
            current: dict[str, Any] = {"old": old, "file": rel, "kind": kind}
            if rel.endswith(".xml"):
                ident = old.get("id", "")
                if kind == "untranslated":
                    queue = full_untranslated.get((rel, old.get("src", "")), collections.deque())
                    if queue:
                        ident = queue.popleft()
                    if ident != old.get("id", ""):
                        invalid_old_ids += 1
                current["resolved_id"] = ident
                current["old_id_was_classifier_category"] = ident != old.get("id", "")
                values = self.entry_index.get(rel + "::" + ident, [])
                if len(values) != 1:
                    current.update(status="unresolved_current_key", attribution="stale-report")
                else:
                    value = values[0]
                    source, output = value["source"], value["output"]
                    old_source = old.get("src", "")
                    old_output = old.get("out", "")
                    source_same = not old_source or source.startswith(old_source) or old_source.startswith(source)
                    output_same = not old_output or output.startswith(old_output) or old_output.startswith(output)
                    current.update(source=excerpt(source), output=excerpt(output),
                                   old_source_snapshot_match=source_same, old_output_snapshot_match=output_same)
                    if kind == "untranslated":
                        if norm_space(source) == norm_space(output):
                            current.update(status="persistent_current_defect", attribution="true-translation-defect")
                        elif not source_same:
                            current.update(status="source_superseded_and_output_changed", attribution="stale-report")
                        else:
                            current.update(status="fixed_in_current_output", attribution="stale-report")
                    elif kind == "cyr_sentence":
                        prose_words = cyrillic_prose_words(output)
                        if prose_words:
                            current.update(status="persistent_current_defect", attribution="true-translation-defect",
                                           current_cyrillic_prose_tokens=prose_words[:12])
                        else:
                            current.update(status="fixed_or_only_proper_names_remain", attribution="stale-report")
                    else:
                        current.update(status="fixed_or_not_reproduced", attribution="stale-report")
            elif rel.endswith(".script") and kind == "ph":
                pairs = [pair for pair in self.script_pairs if pair["file"] == rel]
                matches = []
                for pair in pairs:
                    sph, oph = placeholders(pair["source"]), placeholders(self.resolve_generated_text(pair["output"]))
                    if list(sorted(sph.elements())) == list(sorted(old.get("src_ph", []))) and \
                       list(sorted(oph.elements())) == list(sorted(old.get("out_ph", []))) and \
                       (not old.get("id") or old["id"] in pair["output"]):
                        matches.append(pair)
                current_mismatches = [pair for pair in pairs
                                      if placeholders(pair["source"]) != placeholders(self.resolve_generated_text(pair["output"]))]
                if matches and current_mismatches:
                    current.update(status="persistent_current_defect", attribution="true-translation-defect",
                                   current_samples=matches[:self.sample_limit])
                else:
                    current.update(status="fixed_or_not_reproduced", attribution="stale-report",
                                   current_placeholder_mismatches=len(current_mismatches))
            else:
                current.update(status="unsupported_old_record", attribution="stale-report")
            results.append(current)
        by_kind: dict[str, collections.Counter[str]] = {}
        for kind in sorted({row["kind"] for row in results}):
            by_kind[kind] = dict(collections.Counter(row["status"] for row in results if row["kind"] == kind))
        samples: dict[str, list[dict[str, Any]]] = {}
        for kind in sorted({row["kind"] for row in results}):
            seen = set()
            picked = []
            for row in results:
                if row["kind"] == kind and row["status"] not in seen:
                    picked.append(row)
                    seen.add(row["status"])
            samples[kind] = picked
        old_xml_block_files = len({row.get("file", "") for row in blocks if row.get("file", "").endswith(".xml")})
        current_block_xml = len({row["file"] for row in self.findings
                                 if row["severity"] == "BLOCK" and row["file"].endswith(".xml")})
        return {
            "rework_manifest": manifest_snapshot(self.old_rework),
            "full_audit_manifest": manifest_snapshot(self.old_full),
            "rework_meta": rework.get("_meta", {}),
            "full_audit_meta": full.get("_meta", {}),
            "claimed_blocks": rework.get("_meta", {}).get("blocks", len(blocks)),
            "actual_block_records": len(blocks),
            "block_kinds": dict(collections.Counter(row.get("kind") for row in blocks)),
            "untranslated_records_with_invalid_old_id": invalid_old_ids,
            "old_id_defect": "2.0.28 rework JSON stored classifier categories in untranslated id fields; real IDs were recovered from matching old full-audit evidence rows.",
            "attribution_counts": dict(collections.Counter(row["attribution"] for row in results)),
            "status_counts": dict(collections.Counter(row["status"] for row in results)),
            "status_by_kind": by_kind,
            "per_item_results": results,
            "per_kind_attribution_samples": samples,
            "claimed_20_xml": {
                "claim": "20 XML not accepted",
                "itemized_20_records_found_in_old_json": 0,
                "old_json_xml_files_with_block_records": old_xml_block_files,
                "old_json_parse_fail_records": len(full.get("parse_fail", [])),
                "old_json_missing_id_records": len(full.get("miss_id", [])),
                "old_json_orphan_output_records": len(full.get("orphan_out", [])),
                "current_output_xml_files": len(self.xml_rows),
                "current_xml_files_with_block_findings": current_block_xml,
                "conclusion": "The supplied old JSON does not substantiate an itemized count of 20; use the current independent XML results instead.",
            },
        }

    def run(self) -> dict[str, Any]:
        started_wall = time.time()
        started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        src_files = relevant_files(self.game, self.out)
        out_files = relevant_files(self.out)
        before_source = tree_snapshot(src_files, self.game)
        before_output = tree_snapshot(out_files, self.out)
        # Manifests must be loaded before entry checks so origins are available.
        self.prov = json_load(self.out / ".ai_translate_provenance.json")
        self.done = json_load(self.out / ".ai_translate_done.json")
        for rel in sorted(set(src_files) | set(out_files)):
            sp, op = src_files.get(rel), out_files.get(rel)
            if sp is not None and op is not None:
                if rel.endswith(".xml"):
                    self.audit_xml_pair(rel, sp, op)
                elif rel.endswith(".script"):
                    self.audit_script_pair(rel, sp, op)
            elif op is not None:
                if op.name.startswith("sgtat_") and self.done.get(rel, {}).get("generated"):
                    continue
                self.finding("BLOCK", "orphan_output_file", "output-introduced", rel, "",
                             "output has no source counterpart")
        # Source-only files are scope observations, not automatic defects: an
        # overlay may intentionally rely on the game's reference-layer files.
        source_only = sorted(set(src_files) - set(out_files))
        provenance = self.provenance_audit(src_files, out_files)
        auxiliary = self.auxiliary_audit(src_files, out_files)
        collisions = self.collision_stats()
        old = self.old_report_audit()
        after_source = tree_snapshot(src_files, self.game)
        after_output = tree_snapshot(out_files, self.out)
        stable = (before_source["tree_sha256"] == after_source["tree_sha256"] and
                  before_output["tree_sha256"] == after_output["tree_sha256"])
        if not stable:
            self.finding("BLOCK", "input_changed_during_audit", "output-introduced", "", "",
                         "source or output tree hash changed while auditing")
        severity_counts = collections.Counter(row["severity"] for row in self.findings)
        kind_counts = collections.Counter(row["severity"] + ":" + row["kind"] for row in self.findings)
        attribution_counts = collections.Counter(row["attribution"] for row in self.findings)
        by_kind_samples: dict[str, list[dict[str, Any]]] = {}
        for key in sorted(kind_counts):
            by_kind_samples[key] = [row for row in self.findings if row["severity"] + ":" + row["kind"] == key][:self.sample_limit]
        block_files = {row["file"] for row in self.findings if row["severity"] == "BLOCK" and row["file"]}
        warn_files = {row["file"] for row in self.findings if row["severity"] == "WARN" and row["file"]}
        changed_text = [pair for pair in self.text_pairs if pair["changed"]]
        unchanged_text = [pair for pair in self.text_pairs if not pair["changed"]]
        output_newer_than_source = sum(row["output"]["mtime_ns"] > row["source"]["mtime_ns"]
                                        for row in self.xml_rows + self.script_rows)
        status = "FAIL" if severity_counts["BLOCK"] else ("PASS_WITH_WARN" if severity_counts["WARN"] else "PASS")
        payload: dict[str, Any] = {
            "_meta": {
                "schema": "iwp-deep-audit/1",
                "script": str(Path(__file__).resolve()),
                "script_version": SCRIPT_VERSION,
                "script_sha256": sha256_file(Path(__file__).resolve()),
                "audit_date_label": "2026-11-28",
                "started_at": started_at,
                "finished_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "elapsed_seconds": round(time.time() - started_wall, 3),
                "python": platform.python_version(),
                "executable": sys.executable,
                "platform": platform.platform(),
                "third_party_dependencies": [],
                "independence": "No imports or calls to production plugin, existing QA/audit functions, or termbases.",
                "gamedata": str(self.game),
                "output_root": str(self.out),
                "source_scope": "Deep XML/script audit plus lexical identifier reconciliation across configs/scripts XML, Lua, LTX, JSON, TXT and CSV; provenance/done/generated/unresolved manifests",
                "finding_unit": "One check instance; the same entry may have multiple kinds. Unique affected files are reported separately.",
                "sample_limit": self.sample_limit,
            },
            "verdict": {
                "status": status,
                "current_snapshot_pass": severity_counts["BLOCK"] == 0,
                "block_instances": severity_counts["BLOCK"],
                "warn_instances": severity_counts["WARN"],
                "block_files": len(block_files),
                "warn_files": len(warn_files),
                "by_kind": dict(sorted(kind_counts.items())),
                "by_attribution": dict(sorted(attribution_counts.items())),
                "input_stable_during_audit": stable,
            },
            "snapshot": {
                "source_before": {k: v for k, v in before_source.items() if k != "files"},
                "source_after": {k: v for k, v in after_source.items() if k != "files"},
                "output_before": {k: v for k, v in before_output.items() if k != "files"},
                "output_after": {k: v for k, v in after_output.items() if k != "files"},
                "source_files": before_source["files"],
                "output_files": before_output["files"],
                "source_file_count": len(src_files),
                "output_file_count": len(out_files),
                "paired_file_count": len(set(src_files) & set(out_files)),
                "source_only_count": len(source_only),
                "output_only_count": len(set(out_files) - set(src_files)),
                "source_only_samples": source_only[:self.sample_limit],
                "output_only_samples": sorted(set(out_files) - set(src_files))[:self.sample_limit],
                "output_newer_than_source_paired_files": output_newer_than_source,
                "current_pipeline": provenance["pipeline"],
                "old_report_pipeline_evidence": old["full_audit_meta"].get("plugin"),
                "old_report_is_stale_snapshot": bool(provenance["pipeline"].startswith("2.0.30") and
                                                       old["full_audit_meta"].get("plugin") == "2.0.28"),
            },
            "methods": {
                "xml_primary": "Tolerant byte-decoded event scanner retaining start/end order, ordered attributes, comments, PI, CDATA and text boundaries; commented-out XML is never treated as active entries.",
                "xml_strictness": "stdlib xml.parsers.expat independently checks strict well-formedness; scanner anomalies are retained even for non-well-formed XRay files.",
                "byte_checks": ["SHA256", "file size", "mtime_ns", "BOM", "declared encoding", "CRLF/LF/CR", "trailing newline", "whole-file equality", "deterministic tree hash"],
                "provenance": "Bidirectional source/output entry-key reconciliation plus exact UTF-8 SHA1 of raw entry text and whole-file SHA256/mtime_ns checks.",
                "scripts": "Stateful Lua lexer for short/long strings and comments; ordered literal pairing; masked non-string code skeleton diff.",
                "translation_checks": ["placeholder multiset (including $$ACTION_USE$$; human-readable bracket labels are separate WARN)", "literal newline count", "empty output", "clear untranslated prose versus short-label WARN", "translation-note leak", "numeric/model tokens with Chinese-numeral/year/plural/thousands equivalence", "conservative severe-truncation screen", "intra-entry repetition", "Cyrillic/Latin residue", "duplicate-template/cross-entry/generated-reference collision statistics"],
                "limitations": [
                    "No model-based semantic/factual adequacy judgment; WARN collision/truncation/residue findings require human review.",
                    "Lua is lexed, not executed; dynamic string construction and engine runtime behavior are outside scope.",
                    "The tolerant scanner is not a complete XML 1.0 implementation; strict Expat failures and scanner anomalies remain explicit residual risks.",
                    "Current provenance covers only recorded entries; inherited/older changed files without entry provenance are WARN, not silently treated as verified 2.0.30 output.",
                    "Generated sgtat references are resolved before placeholder comparison; the CSV register is lexically reconciled across XML/script/LTX identifiers and may intentionally contain engine sentinels.",
                    "mtime is supporting evidence only; SHA256 and source-to-output content reconciliation determine findings.",
                    "Source-only files may be intentional reference-layer files and are not automatically missing translations.",
                    "The old '20 XML' claim has no itemized 20-record evidence in the supplied old JSON.",
                ],
            },
            "xml": {
                "paired_files": len(self.xml_rows),
                "byte_identical_files": sum(row["byte_identical"] for row in self.xml_rows),
                "changed_files": sum(not row["byte_identical"] for row in self.xml_rows),
                "strict_both_well_formed": sum(row["source_strict_xml"] and row["output_strict_xml"] for row in self.xml_rows),
                "strict_both_non_well_formed": sum(not row["source_strict_xml"] and not row["output_strict_xml"] for row in self.xml_rows),
                "strict_output_regressions": sum(row["source_strict_xml"] and not row["output_strict_xml"] for row in self.xml_rows),
                "strict_output_repairs": sum(not row["source_strict_xml"] and row["output_strict_xml"] for row in self.xml_rows),
                "element_structure_equal_files": sum(row["element_structure_equal"] for row in self.xml_rows),
                "metadata_events_equal_files": sum(row["metadata_events_equal"] for row in self.xml_rows),
                "attribute_order_equal_files": sum(not any(row["kind"] == "xml_attributes_or_order_changed" and row["file"] == item["file"] for row in self.findings) for item in self.xml_rows),
                "comments_equal_files": sum(row["comments_equal"] for row in self.xml_rows),
                "processing_instructions_equal_files": sum(row["processing_instructions_equal"] for row in self.xml_rows),
                "encoding_changed_files": sum(row["encoding_changed"] for row in self.xml_rows),
                "source_comments": sum(row["source_comments"] for row in self.xml_rows),
                "output_comments": sum(row["output_comments"] for row in self.xml_rows),
                "source_files_with_mojibake_pattern": sum(row["source_mojibake_score"] >= 3 for row in self.xml_rows),
                "output_files_with_mojibake_pattern": sum(row["output_mojibake_score"] >= 3 for row in self.xml_rows),
                "generic_text_nodes_changed": sum(row["generic_text_nodes_changed"] for row in self.xml_rows),
                "files": self.xml_rows,
            },
            "scripts": {
                "paired_files": len(self.script_rows),
                "byte_identical_files": sum(row["byte_identical"] for row in self.script_rows),
                "changed_files": sum(not row["byte_identical"] for row in self.script_rows),
                "skeleton_equal_files": sum(row["skeleton_equal"] for row in self.script_rows),
                "canonical_skeleton_equal_files": sum(row["canonical_skeleton_equal"] for row in self.script_rows),
                "expected_translate_wrapper_files": sum(row["expected_translate_wrapper"] for row in self.script_rows),
                "source_literals": sum(row["source_string_count"] for row in self.script_rows),
                "output_literals": sum(row["output_string_count"] for row in self.script_rows),
                "changed_literals": sum(row["changed_strings"] for row in self.script_rows),
                "files": self.script_rows,
            },
            "text_reconciliation": {
                "source_entries": len(self.text_pairs),
                "changed_entries": len(changed_text),
                "unchanged_entries": len(unchanged_text),
                "changed_entries_with_chinese": sum(bool(CJK.search(pair["output"])) for pair in changed_text),
                "changed_entries_without_chinese": sum(not CJK.search(pair["output"]) for pair in changed_text),
                "untranslated_block_entries": sum(row["severity"] == "BLOCK" and row["kind"] == "untranslated" for row in self.findings),
                "untranslated_label_warn_entries": sum(row["kind"] == "untranslated_label_candidate" for row in self.findings),
                "script_untranslated_warn_entries": sum(row["kind"] == "script_untranslated_candidate" for row in self.findings),
                "placeholder_mismatch_instances": sum(row["kind"] == "placeholder_mismatch" for row in self.findings),
                "bracket_label_warn_instances": sum(row["kind"] == "bracket_label_changed" for row in self.findings),
                "numeric_missing_instances": sum(row["kind"] == "numeric_token_missing" for row in self.findings),
                "model_missing_instances": sum(row["kind"] == "model_token_missing" for row in self.findings),
                "source_inherited_note_instances": sum(row["kind"] == "source_note_inherited" for row in self.findings),
                "entry_samples": changed_text[:self.sample_limit],
            },
            "provenance": provenance,
            "auxiliary": auxiliary,
            "collisions": collisions,
            "old_report": old,
            "findings": self.findings,
            "finding_samples_by_kind": by_kind_samples,
        }
        return payload


def md_escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(payload: dict[str, Any]) -> str:
    meta, verdict, snap = payload["_meta"], payload["verdict"], payload["snapshot"]
    xml, scripts = payload["xml"], payload["scripts"]
    prov, old, text = payload["provenance"], payload["old_report"], payload["text_reconciliation"]
    auxiliary = payload["auxiliary"]
    lines = [
        "# IWP 第二次独立深度审计（2026-11-28）",
        "",
        f"- 结论：**{verdict['status']}**；BLOCK **{verdict['block_instances']}**，WARN **{verdict['warn_instances']}**。",
        f"- 输入稳定：**{verdict['input_stable_during_audit']}**；审计时间：{meta['started_at']} → {meta['finished_at']}。",
        f"- 当前管线：`{snap['current_pipeline']}`；旧报告证据：`{snap['old_report_pipeline_evidence']}`。",
        f"- 脚本：`{meta['script']}`；SHA256：`{meta['script_sha256']}`。",
        "",
        "## 1. 当前快照与旧报告有效性",
        "",
        "| 指标 | 精确计数 / 值 |",
        "|---|---:|",
        f"| 源 XML/script | {snap['source_file_count']} |",
        f"| 产物 XML/script | {snap['output_file_count']} |",
        f"| 双向配对文件 | {snap['paired_file_count']} |",
        f"| 源独有（不自动判缺陷） | {snap['source_only_count']} |",
        f"| 产物独有 | {snap['output_only_count']} |",
        f"| 源树 SHA256 | `{snap['source_before']['tree_sha256']}` |",
        f"| 产物树 SHA256 | `{snap['output_before']['tree_sha256']}` |",
        f"| 源 mtime 范围 | {snap['source_before']['mtime_min']} → {snap['source_before']['mtime_max']} |",
        f"| 产物 mtime 范围 | {snap['output_before']['mtime_min']} → {snap['output_before']['mtime_max']} |",
        f"| 旧 325 工单实际记录 | {old['actual_block_records']} |",
        f"| 旧报告属于旧快照 | {snap['old_report_is_stale_snapshot']} |",
        f"| 旧未译工单 id 字段实际为分类标签 | {old['untranslated_records_with_invalid_old_id']} / {old['block_kinds'].get('untranslated', 0)} |",
        "",
        "旧工单按当前源/产物逐项重放后的归因：",
        "",
        "| 旧类别 | 当前状态计数 |",
        "|---|---|",
    ]
    for kind, counts in old["status_by_kind"].items():
        lines.append(f"| {md_escape(kind)} | {md_escape(json.dumps(counts, ensure_ascii=False))} |")
    lines += [
        "",
        f"归因总计：`{json.dumps(old['attribution_counts'], ensure_ascii=False)}`。"
        "`stale-report` 表示旧快照结论已被当前内容取代，并不表示当前产物自动通过。",
        "",
        "### 旧报告逐项归因样例",
        "",
    ]
    for kind, rows in old["per_kind_attribution_samples"].items():
        lines.append(f"#### {kind}")
        lines.append("")
        lines.append("| 文件 / ID | 归因 | 状态 | 当前证据 |")
        lines.append("|---|---|---|---|")
        for row in rows:
            evidence = row.get("output") or f"current_placeholder_mismatches={row.get('current_placeholder_mismatches', '-')}"
            shown_id = row.get("resolved_id", row["old"].get("id", ""))
            id_note = f"（旧 id={row['old'].get('id', '')}，已恢复）" if row.get("old_id_was_classifier_category") else ""
            lines.append(f"| {md_escape(row['file'])} / {md_escape(shown_id)}{md_escape(id_note)} | {md_escape(row['attribution'])} | {md_escape(row['status'])} | {md_escape(excerpt(evidence, 180))} |")
        lines.append("")
    claim = old["claimed_20_xml"]
    lines += [
        "### “20 张 XML 未验收”核验",
        "",
        f"- 旧 JSON 中逐项 20 条证据：**{claim['itemized_20_records_found_in_old_json']}**。",
        f"- 旧 JSON 中含 BLOCK 的 XML 文件：**{claim['old_json_xml_files_with_block_records']}**；parse_fail：{claim['old_json_parse_fail_records']}；miss_id：{claim['old_json_missing_id_records']}。",
        f"- 当前实际审计 XML：**{claim['current_output_xml_files']}**；当前含 BLOCK 的 XML：**{claim['current_xml_files_with_block_findings']}**。",
        f"- 当前无 done 记录的 XML：**{prov['output_xml_without_done_record']}**；其中字节透传 XML：**{prov['byte_identical_xml_without_done_record']}**（完整分类见 JSON）。",
        f"- 结论：{claim['conclusion']}",
        "",
        "## 2. XML 事件 / 字节级结果",
        "",
        "| 指标 | 计数 |",
        "|---|---:|",
        f"| 配对 XML | {xml['paired_files']} |",
        f"| 字节相同 | {xml['byte_identical_files']} |",
        f"| 字节不同 | {xml['changed_files']} |",
        f"| 两侧严格 XML 均合法 | {xml['strict_both_well_formed']} |",
        f"| 两侧严格 XML 均不合法（源继承风险） | {xml['strict_both_non_well_formed']} |",
        f"| 输出严格 XML 回退 | {xml['strict_output_regressions']} |",
        f"| 输出修复严格 XML | {xml['strict_output_repairs']} |",
        f"| 元素/属性顺序事件一致 | {xml['element_structure_equal_files']} |",
        f"| 属性顺序一致 | {xml['attribute_order_equal_files']} |",
        f"| 含注释/PI 的元数据事件一致 | {xml['metadata_events_equal_files']} |",
        f"| 注释序列一致 | {xml['comments_equal_files']} |",
        f"| PI 序列一致 | {xml['processing_instructions_equal_files']} |",
        f"| 编码改变（含预期 cp1251→UTF-8） | {xml['encoding_changed_files']} |",
        f"| 源注释总数 | {xml['source_comments']} |",
        f"| 产物注释总数 | {xml['output_comments']} |",
        f"| 源含乱码特征文件 | {xml['source_files_with_mojibake_pattern']} |",
        f"| 产物含乱码特征文件 | {xml['output_files_with_mojibake_pattern']} |",
        f"| gameplay 通用文本节点改变（含生成引用，不按译文判） | {xml['generic_text_nodes_changed']} |",
        "",
        "## 3. 条目双向对账与 provenance",
        "",
        "| 指标 | 计数 |",
        "|---|---:|",
        f"| 文本源条目 | {text['source_entries']} |",
        f"| 改变条目 | {text['changed_entries']} |",
        f"| 未改变条目 | {text['unchanged_entries']} |",
        f"| 改变且含中文 | {text['changed_entries_with_chinese']} |",
        f"| 改变但无中文 | {text['changed_entries_without_chinese']} |",
        f"| provenance 条目 | {prov['entries']} |",
        f"| provenance 文件 | {prov['entry_files']} |",
        f"| 唯一键解析成功 | {prov['resolved_unique_current_entries']} |",
        f"| 源 SHA1 匹配 | {prov['source_hash_match']} |",
        f"| 产物 SHA1 匹配 | {prov['output_hash_match']} |",
        f"| 两侧 SHA1 均匹配 | {prov['both_hash_match']} |",
        f"| provenance 哈希不符归因 | {json.dumps(prov['mismatch_attributions'], ensure_ascii=False)} |",
        f"| 改变文本有条目 provenance | {prov['changed_text_entries_with_provenance']} |",
        f"| 改变文本无条目 provenance | {prov['changed_text_entries_without_provenance']} |",
        f"| done 文件两侧 SHA256 匹配 | {prov['done_source_output_hash_match']} / {prov['done_records']} |",
        f"| done 源 mtime_ns 匹配 | {prov['done_source_mtime_match']} / {prov['done_source_mtime_comparable']}（生成文件无可比源） |",
        f"| 无 done 的改变文件 | {prov['changed_output_files_without_done_record']} |",
        f"| 无 done 的字节透传文件 | {prov['byte_identical_output_files_without_done_record']} |",
        "",
        "provenance 来源：`" + json.dumps(prov["origins"], ensure_ascii=False) + "`。"
        "缺少条目 provenance 的继承译文按 WARN 风险保留，不冒充本次 2.0.30 已验证输出。",
        "",
        "## 4. 生成引用与未解析 CSV",
        "",
        f"- 生成 XML 条目：**{auxiliary['generated'].get('entries', 0)}**；严格 XML：{auxiliary['generated'].get('strict_xml')}。",
        f"- 生成引用出现次数：**{auxiliary['generated']['reference_occurrences']}**；唯一引用：{auxiliary['generated']['unique_references']}；缺失：{len(auxiliary['generated']['missing_references'])}。",
        f"- 同一生成引用对应多个不同源文本的组：**{auxiliary['generated']['source_collision_groups']}**（可能是通用兜底，列 WARN 复核）。",
        f"- 未解析 CSV 行：**{auxiliary['unresolved_csv'].get('rows', 0)}**；报告出现次数：{auxiliary['unresolved_csv'].get('reported_occurrences', 0)}；唯一 ID：{auxiliary['unresolved_csv'].get('unique_ids', 0)}。",
        f"- CSV ID 仅源侧有：{len(auxiliary['unresolved_csv'].get('source_only_ids', []))}；两侧均无：{len(auxiliary['unresolved_csv'].get('absent_from_both_ids', []))}；计数与两侧扫描均一致：{auxiliary['unresolved_csv'].get('register_count_matches_both', 0)}。",
        "",
        "## 5. 脚本、占位符、数字型号与污染",
        "",
        "| 指标 | 计数 |",
        "|---|---:|",
        f"| 配对 script | {scripts['paired_files']} |",
        f"| 字节相同 script | {scripts['byte_identical_files']} |",
        f"| 改变 script | {scripts['changed_files']} |",
        f"| 去字符串代码骨架一致 | {scripts['canonical_skeleton_equal_files']} |",
        f"| 仅含预期 game.translate_string 包装差异 | {scripts['expected_translate_wrapper_files']} |",
        f"| 源字面量 | {scripts['source_literals']} |",
        f"| 产物字面量 | {scripts['output_literals']} |",
        f"| 改变字面量 | {scripts['changed_literals']} |",
        f"| 明确未译 BLOCK 条目 | {text['untranslated_block_entries']} |",
        f"| 短标签未译候选 WARN | {text['untranslated_label_warn_entries']} |",
        f"| 脚本未译候选 WARN | {text['script_untranslated_warn_entries']} |",
        f"| 占位符不一致实例 | {text['placeholder_mismatch_instances']} |",
        f"| 方括号人文标签译法变化 WARN | {text['bracket_label_warn_instances']} |",
        f"| 数字 token 缺失实例 | {text['numeric_missing_instances']} |",
        f"| 型号 token 缺失实例 | {text['model_missing_instances']} |",
        f"| 预期重复模板组 | {payload['collisions']['expected_template_groups']} |",
        f"| 预期英俄平行同译组 | {payload['collisions']['expected_parallel_translation_groups']} |",
        f"| 预期同源重复组 | {payload['collisions']['expected_source_duplicate_groups']} |",
        f"| 可疑跨条目同译组 | {payload['collisions']['suspicious_collision_groups']} |",
        "",
        "## 6. 新 BLOCK / WARN 分级与归因",
        "",
        "| 严重度 | 归因 | 实例数 |",
        "|---|---|---:|",
    ]
    combo = collections.Counter((row["severity"], row["attribution"]) for row in payload["findings"])
    for (severity, attribution), count in sorted(combo.items()):
        lines.append(f"| {severity} | {attribution} | {count} |")
    lines += ["", "| 检查类别 | 实例数 |", "|---|---:|"]
    for kind, count in verdict["by_kind"].items():
        lines.append(f"| {md_escape(kind)} | {count} |")
    lines += ["", "### 当前发现样本", ""]
    for kind, rows in payload["finding_samples_by_kind"].items():
        lines.append(f"#### {kind}（{verdict['by_kind'][kind]}）")
        lines.append("")
        lines.append("| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |")
        lines.append("|---|---|---|---|---|")
        for row in rows:
            lines.append(f"| {md_escape(row['file'])} / {md_escape(row['id'])} | {md_escape(row['attribution'])} | {md_escape(row['detail'])} | {md_escape(row['source'])} | {md_escape(row['output'])} |")
        lines.append("")
    lines += [
        "## 7. 方法、复现与剩余风险",
        "",
        "```bash",
        f'python "{meta["script"]}" --gamedata "{meta["gamedata"]}" --output-name "{Path(meta["output_root"]).name}"',
        "```",
        "",
        "worker Python（纯 stdlib，无 lxml）：",
        "",
        "```bash",
        f'"{REPO / "tmp" / "audit_ind_venv" / "Scripts" / "python.exe"}" "{meta["script"]}" --gamedata "{meta["gamedata"]}"',
        "```",
        "",
        f"本次 Python：`{meta['python']}`；可执行文件：`{meta['executable']}`。",
        "",
    ]
    for limitation in payload["methods"]["limitations"]:
        lines.append(f"- {limitation}")
    lines += [
        "- 报告中的 WARN 是待复核风险，不等同于已证实语义错误；BLOCK 是结构、完整性、占位符或明确未译等可复现硬失败。",
        "- 完整文件清单、每条发现的未截断证据字段、旧 325 条逐项状态均在同一 JSON 中。",
        "",
    ]
    return "\n".join(lines)


def run_self_test() -> None:
    with tempfile.TemporaryDirectory(prefix="iwp-deep-selftest-") as temp:
        root = Path(temp)
        source = root / "source.xml"
        output = root / "output.xml"
        source.write_bytes(("<?xml version='1.0' encoding='windows-1251'?>\r\n<root a='1' b='2'>"
                            "<!-- keep <string id='fake'><text>Do not audit</text></string> -->"
                            "<?work yes?><string id='x'><text>Take %s to sector 10.</text></string></root>")
                           .encode("cp1251"))
        output.write_bytes(("<?xml version='1.0' encoding='utf-8'?>\r\n<root a='1' b='2'>"
                            "<!-- keep <string id='fake'><text>Do not audit</text></string> -->"
                            "<?work yes?><string id='x'><text>携带%s前往10区。</text></string></root>")
                           .encode("utf-8"))
        scan = scan_xml(source.read_bytes())
        assert [ent["id"] for ent in scan["entries"]] == ["x"], scan["entries"]
        starts = [event for event in scan["events"] if event[0] == "start"]
        root_event = next(event for event in starts if event[2] == "root")
        assert [key for key, _ in root_event[3]] == ["a", "b"]
        assert placeholders("Take %s to $target") == placeholders("携带%s前往$target")
        assert placeholders("%c[default]%s") != placeholders("%c[ui_red]%s")
        assert placeholders("$$ACTION_USE$$") == placeholders("$$ACTION_USE$$")
        assert placeholders("[Say nothing]") == {}
        assert numeric_tokens("AK-74 and 9x39")[1]["AK-74"] == 1
        assert missing_numbers(collections.Counter(["100"]), collections.Counter(["100"])) == {}
        assert missing_numbers(collections.Counter(["2"]), collections.Counter(["二"])) == {}
        assert missing_numbers(collections.Counter(["2,800"]), collections.Counter(["2800"])) == {}
        assert missing_models(collections.Counter(["Mi-24s"]), collections.Counter(["Mi-24"])) == {}
        probe = Audit.__new__(Audit)
        probe.findings = []
        probe.generated_entries = {"sgtat_gen_text_test": "%s %s"}
        probe.content_checks("scripts/test.script", "x", "%s %s", probe.resolve_generated_text("sgtat_gen_text_test"),
                             "test", script_scope=True)
        assert not any(row["kind"] == "placeholder_mismatch" for row in probe.findings), probe.findings
        assert cyrillic_prose_words("СКС ГРАУ 56-А-231") == []
        assert lua_scan(b'local x = "Take %s" -- keep\nreturn x')["skeleton"] == \
               lua_scan('local x = "携带%s" -- keep\nreturn x'.encode())["skeleton"]
        assert canonical_lua_skeleton('strformat(game.translate_string(""),a)') == 'strformat("",a)'
        assert sha1_text("x") == hashlib.sha1(b"x").hexdigest()
    print("SELF-TEST PASS: XML comments/PI/attribute order, entries, placeholders, models, Lua skeleton, SHA1")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gamedata", type=Path, default=DEFAULT_GAME)
    parser.add_argument("--output-name", default=DEFAULT_OUTPUT_NAME)
    parser.add_argument("--report-dir", type=Path, default=REPO / "audit-reports")
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("--markdown", type=Path, default=None)
    parser.add_argument("--old-rework", type=Path, default=DEFAULT_OLD_REWORK)
    parser.add_argument("--old-full", type=Path, default=DEFAULT_OLD_FULL)
    parser.add_argument("--sample-limit", type=int, default=5)
    parser.add_argument("--fail-on-block", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    if args.self_test:
        run_self_test()
        return 0
    game = args.gamedata.resolve()
    report_dir = args.report_dir.resolve()
    json_path = (args.json or report_dir / "IWP_DEEP_AUDIT_20261128.json").resolve()
    md_path = (args.markdown or report_dir / "IWP_DEEP_AUDIT_20261128.md").resolve()
    if is_within(json_path, game) or is_within(md_path, game):
        raise ValueError("report paths must be outside audited gamedata (inputs are read-only)")
    if args.sample_limit < 1:
        raise ValueError("--sample-limit must be positive")
    audit = Audit(game, args.output_name, args.old_rework, args.old_full, args.sample_limit)
    payload = audit.run()
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    md_path.write_text(render_markdown(payload), encoding="utf-8", newline="\n")
    verdict = payload["verdict"]
    print(f"STATUS {verdict['status']} | BLOCK={verdict['block_instances']} WARN={verdict['warn_instances']}")
    print(f"XML={payload['xml']['paired_files']} scripts={payload['scripts']['paired_files']} "
          f"text_entries={payload['text_reconciliation']['source_entries']} "
          f"provenance={payload['provenance']['entries']}")
    print(f"JSON {json_path}")
    print(f"MD   {md_path}")
    return 1 if args.fail_on_block and verdict["block_instances"] else 0


if __name__ == "__main__":
    sys.exit(main())
