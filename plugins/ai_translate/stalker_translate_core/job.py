# -*- coding: utf-8 -*-
"""共享任务生命周期：账本、跳过判定、终检与输出目录锁。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import xml.etree.ElementTree as ET

from .assets import sha256_file
from .pipeline import (
    InfrastructureError,
    _MASK_RESIDUE_RE,
    _RUNTIME_TOKEN_RE,
    _has_translatable_text,
    _id_player_visible,
    cross_entry_contamination,
    find_glue_residue,
    fmt_size,
    has_cjk,
    is_player_facing_label,
    looks_like_code_or_debug,
    looks_like_context_bleed,
    looks_like_context_echo,
    looks_like_identifier_text,
    looks_like_prompt_echo,
    looks_like_proper_text,
    looks_like_technical_text,
    latin_residue_review,
    missing_big_numbers,
    missing_model_tokens,
    partial_source_review,
    runtime_tokens_match,
    semantic_role_issues,
)
from .xray import read_encoding_chain, read_text_any


class StaleOutputError(OSError):
    """The output changed after translation and must not be replaced."""


class StaleSourceError(OSError):
    """The source changed after translation and must not be applied."""


class _VersionedGlossary(dict):
    """Dict-compatible glossary that invalidates fingerprints on mutation."""

    def __init__(self, values=(), owner=None, **kwargs):
        super().__init__(values, **kwargs)
        self._owner = owner
        if owner is not None:
            owner._glossary_revision = getattr(owner, "_glossary_revision", 0) + 1

    def _changed(self):
        if self._owner is not None:
            self._owner._glossary_revision = getattr(
                self._owner, "_glossary_revision", 0) + 1
        if self._owner is not None:
            self._owner._pipeline_hash_cache = None

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self._changed()

    def __delitem__(self, key):
        super().__delitem__(key)
        self._changed()

    def clear(self):
        super().clear()
        self._changed()

    def pop(self, key, *default):
        value = super().pop(key, *default)
        self._changed()
        return value

    def popitem(self):
        value = super().popitem()
        self._changed()
        return value

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = default
        return self[key]

    def update(self, *args, **kwargs):
        super().update(*args, **kwargs)
        self._changed()

    def __ior__(self, other):
        super().__ior__(other)
        self._changed()
        return self


class JobPipeline:
    _BACKUP_KEEP = 5

    @staticmethod
    def _rel_key(rel):
        return str(rel).replace("\\", "/")

    @staticmethod
    def _text_sha1(value):
        return hashlib.sha1(str(value).encode("utf-8"),
                            usedforsecurity=False).hexdigest()

    def _load_provenance(self, done_dir):
        """Load the previous ownership baseline before any output is touched."""
        self.provenance = {}
        self._provenance_files = {}
        self._user_edited_files = set()
        path = os.path.join(done_dir, ".ai_translate_provenance.json")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        entries = data.get("entries")
        if isinstance(entries, dict):
            self.provenance = {
                self._rel_key(key): dict(value)
                for key, value in entries.items()
                if isinstance(value, dict)
            }
        files = data.get("files")
        if isinstance(files, dict):
            self._provenance_files = {
                self._rel_key(key): dict(value)
                for key, value in files.items()
                if isinstance(value, dict)
            }
        edited = data.get("user_edited_files")
        if isinstance(edited, list):
            self._user_edited_files = {self._rel_key(rel) for rel in edited}

    def _core_fingerprint(self):
        """Hash the shipped core sources, not an editable release label."""
        cached = getattr(self, "_core_fingerprint_cache", None)
        if cached is not None:
            return cached
        root = os.path.dirname(os.path.abspath(__file__))
        digest = hashlib.sha256()
        for name in sorted(os.listdir(root)):
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            try:
                with open(path, "rb") as handle:
                    payload = handle.read()
            except OSError:
                continue
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(payload)
            digest.update(b"\0")
        self._core_fingerprint_cache = digest.hexdigest()
        return self._core_fingerprint_cache

    def _prompt_snapshot(self):
        payload = {
            "mode": getattr(self.srv, "prompt_mode", ""),
            "extra": getattr(self.srv, "prompt_extra", ""),
            "system": getattr(self.srv, "system_prompt", ""),
            "text": getattr(self.srv, "prompt_text", ""),
        }
        blob = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), default=str)
        return hashlib.sha1(blob.encode("utf-8"),
                            usedforsecurity=False).hexdigest()

    def _qa_policy_snapshot(self):
        policy = getattr(self, "qa_policy", None)
        if not isinstance(policy, dict):
            policy = {"rules": "deterministic-core-v1"}
        blob = json.dumps(policy, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), default=str)
        return hashlib.sha1(blob.encode("utf-8"),
                            usedforsecurity=False).hexdigest()

    def _glossary_fingerprint(self, force=False):
        if not isinstance(getattr(self, "glossary", None), _VersionedGlossary):
            self.glossary = _VersionedGlossary(dict(self.glossary or {}), self)
        revision = int(getattr(self, "_glossary_revision", 0) or 0)
        key = (revision, len(self.glossary or {}))
        cached = getattr(self, "_glossary_fingerprint_cache", None)
        if not force and cached and cached[0] == key:
            return cached[1]
        blob = json.dumps(dict(self.glossary or {}), ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha1(blob.encode("utf-8"),
                              usedforsecurity=False).hexdigest()
        self._glossary_fingerprint_cache = (key, digest)
        return digest

    def _termbase_fingerprint(self):
        try:
            key = self.termbase._snapshot_key()
        except AttributeError:
            return self.termbase.fingerprint()
        builtin_key = []
        for path in getattr(self.termbase, "builtin_paths", ()):
            try:
                stat = os.stat(path)
                builtin_key.append((path, stat.st_mtime_ns, stat.st_size))
            except OSError:
                builtin_key.append((path, None, None))
        key = (key, tuple(builtin_key),
               json.dumps(getattr(self.termbase, "technical_exact", {}),
                          ensure_ascii=False, sort_keys=True, default=str))
        cached = getattr(self, "_termbase_fingerprint_cache", None)
        if cached and cached[0] == key:
            return cached[1]
        digest = hashlib.sha256()
        digest.update(self.termbase.fingerprint().encode("ascii"))
        for path in getattr(self.termbase, "builtin_paths", ()):
            try:
                with open(path, "rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
            except OSError:
                continue
            digest.update(b"\0")
        value = digest.hexdigest()
        self._termbase_fingerprint_cache = (key, value)
        return value

    def _pipeline_components(self, force=False):
        return {
            "version": getattr(self, "_configured_pipeline_version", ""),
            "core": self._core_fingerprint(),
            "model": str(getattr(self.srv, "model_id", "")),
            "prompt": self._prompt_snapshot(),
            "sampling": getattr(self.srv, "sampling", {}) or {},
            "source_lang": self.src_lang,
            "target_lang": self.tgt,
            "glossary": self._glossary_fingerprint(force=force),
            "termbase": self._termbase_fingerprint(),
            "qa_policy": self._qa_policy_snapshot(),
        }

    def _entry_fingerprint(self, src, lang, components=None):
        payload = dict(components or self._pipeline_components(force=True))
        payload["source_sha1"] = self._text_sha1(src)
        payload["source_lang"] = lang or ""
        blob = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), default=str)
        return hashlib.sha1(blob.encode("utf-8"),
                            usedforsecurity=False).hexdigest()

    def _term_snapshot(self, src):
        values = {}
        for _start, _end, key in self._glossary_spans(str(src)):
            values[str(key)] = str(self.glossary.get(key, ""))
        exact = self._termbase_exact_translation(str(src).strip())
        if exact is not None:
            values["\0exact"] = str(exact)
        return values

    @staticmethod
    def _deterministic_origin(origin):
        return str(origin or "") in {
            "deterministic", "glossary_exact", "termbase_exact",
            "pattern_exact", "proper_partial", "model_code_exact",
            "generated",
        }

    def _capture_file_source_snapshot(self, full):
        try:
            return {"sha256": sha256_file(full)}
        except OSError:
            return {"sha256": ""}

    @staticmethod
    def _file_format_signature(path):
        try:
            with open(path, "rb") as handle:
                raw = handle.read()
        except OSError:
            return None
        return [
            raw.startswith(b"\xef\xbb\xbf"),
            b"\r\n" in raw,
            re.search(rb"(?<!\r)\n", raw) is not None,
            re.search(rb"\r(?!\n)", raw) is not None,
        ]

    @staticmethod
    def _read_xml_signature(path):
        try:
            with open(path, "rb") as handle:
                raw = handle.read()
            encoding = read_encoding_chain(path)[0]
            text = raw.decode(encoding)
            text = re.sub(r"&(?!#\d+;|#x[0-9A-Fa-f]+;|[A-Za-z_][\w.-]*;)",
                          "&amp;", text)
            root = ET.fromstring(text, parser=ET.XMLParser(
                target=ET.TreeBuilder(insert_comments=True)))
        except Exception:
            return None
        language_tags = {
            "text", "rus", "eng", "ukr", "ger", "deu", "fra", "fre",
            "spa", "pol", "bel", "kaz", "jpn", "chi", "zho", "kor",
            "ita", "por",
        }

        def sign(element, language_content=False):
            is_language = (not language_content
                           and str(element.tag).lower() in language_tags)
            value = "" if is_language else (element.text or "")
            tail = " ".join((element.tail or "").split())
            if element.tag is ET.Comment:
                return ("comment", element.text or "", tail)
            children = tuple(sign(child, language_content or is_language)
                             for child in element)
            return (element.tag, tuple(sorted(element.attrib.items())),
                    value, children, tail)

        return sign(root)

    def _table_values(self, path):
        try:
            entities = self._parse(self.p.parse_xray_text_xml, path,
                                   read_encoding_chain(path))
        except Exception:
            return None
        values = {}
        for entity in entities or []:
            if not entity.id:
                continue
            lang, value = self._pick_source(entity)
            values[entity.id] = (lang or "text", value or "")
        return values

    def _mark_user_edited(self, key, entry, output_hash):
        entry["user_edited"] = True
        entry["output_sha1"] = output_hash
        with self._stat_lock:
            self.provenance[key] = entry

    def _capture_table_state(self, full, out_path, rel):
        """Snapshot source ownership and detect manual output edits.

        Legacy translated values without provenance are conservatively treated
        as user-owned: there is no safe way to prove that a model wrote them.
        """
        rel = self._rel_key(rel)
        source_values = self._table_values(full)
        state = {
            "rel": rel,
            "source_sha256": self._capture_file_source_snapshot(full)["sha256"],
            "sources": source_values or {},
            "output_values": {},
            "output_hashes": {},
            "output_sha256": "",
            "protected": set(),
            "file_protected": False,
            "output_exists": os.path.isfile(out_path),
        }
        if rel in getattr(self, "_user_edited_files", set()):
            state["file_protected"] = True
        if source_values is None:
            state["file_protected"] = True
            return state
        if not state["output_exists"]:
            return state
        state["output_sha256"] = self._capture_file_source_snapshot(
            out_path)["sha256"]
        output_values = self._table_values(out_path)
        if output_values is None:
            state["file_protected"] = True
            self._user_edited_files.add(rel)
            return state
        state["output_values"] = {key: value for key, (_lang, value)
                                  in output_values.items()}
        state["output_hashes"] = {
            key: self._text_sha1(value)
            for key, value in state["output_values"].items()
        }
        source_ids = set(source_values)
        output_ids = set(output_values)
        if output_ids - source_ids:
            # Extra hand-added IDs would be dropped by a source-template write.
            state["file_protected"] = True
            self._user_edited_files.add(rel)
        ledger = self._ledger.get(rel, {})
        previous_file = self._provenance_files.get(rel, {})
        source_unchanged = (
            (ledger.get("in_hash") and ledger.get("in_hash") ==
             state["source_sha256"])
            or (previous_file.get("source_sha256") and
                previous_file.get("source_sha256") == state["source_sha256"])
        )
        source_signature = self._read_xml_signature(full)
        output_signature = self._read_xml_signature(out_path)
        if source_unchanged:
            expected_format = previous_file.get("format")
            if not isinstance(expected_format, list):
                expected_format = self._file_format_signature(full)
            output_format = self._file_format_signature(out_path)
            if expected_format is not None and output_format is not None \
                    and expected_format != output_format:
                state["file_protected"] = True
                self._user_edited_files.add(rel)
        if (source_unchanged and source_signature is not None
                and output_signature is not None
                and source_signature != output_signature):
            state["file_protected"] = True
            self._user_edited_files.add(rel)
        for eid, (lang, src) in source_values.items():
            if eid not in output_values:
                continue
            out = output_values[eid][1]
            output_hash = state["output_hashes"][eid]
            key = "%s::%s" % (rel, eid)
            previous = self.provenance.get(key)
            if previous and previous.get("user_edited"):
                if previous.get("source_sha1") != self._text_sha1(src):
                    # A hand edit tied to an older source must not be transplanted
                    # onto changed text while unrelated entries are updated.
                    state["file_protected"] = True
                state["protected"].add(eid)
                continue
            if previous and previous.get("output_sha1") != output_hash:
                self._mark_user_edited(key, dict(previous), output_hash)
                state["protected"].add(eid)
                continue
        baseline_output = (ledger.get("out_hash")
                           or previous_file.get("output_sha256"))
        if (source_unchanged and baseline_output
                and baseline_output != state["output_sha256"]
                and not state["protected"]
                and source_signature == output_signature):
            # Same entry values but different bytes: formatting/structure edit.
            state["file_protected"] = True
            self._user_edited_files.add(rel)
        return state

    def _revalidate_candidate(self, src, out, lang="", rel=""):
        """Mandatory deterministic QA after any reviewer and before commit."""
        errors = []
        if not isinstance(out, str) or not out.strip():
            return ["empty_output"]
        if out == src:
            errors.append("unchanged_output")
        if not runtime_tokens_match(src, out):
            errors.append("runtime_tokens")
        missed_numbers = missing_big_numbers(src, out)
        if missed_numbers:
            errors.append("numbers:" + ",".join(missed_numbers[:3]))
        missed_models = missing_model_tokens(src, out)
        if missed_models:
            errors.append("models:" + ",".join(missed_models[:3]))
        if semantic_role_issues(src, out, lang):
            errors.append("semantic_role")
        if looks_like_prompt_echo(out, src):
            errors.append("prompt_echo")
        if looks_like_context_bleed(src, out):
            errors.append("context_bleed")
        if src.count("\n") != out.count("\n"):
            errors.append("newlines")
        term_counts = {}
        for _start, _end, key in self._glossary_spans(src):
            term_counts[key] = term_counts.get(key, 0) + 1
        for key, source_count in term_counts.items():
            expected = str(self.glossary.get(key, "")).strip(
                "\"'«»“”‘’")
            if expected and out.lower().count(expected.lower()) < source_count:
                errors.append("glossary:" + key)
                break
        policy = getattr(self, "qa_policy", None)
        if isinstance(policy, dict):
            if policy.get("require_cjk") and not has_cjk(src) \
                    and not has_cjk(out):
                errors.append("target_language")
            if policy.get("reject_glue") and find_glue_residue(out):
                errors.append("glue")
            ratio_limit = policy.get("max_length_ratio")
            try:
                ratio_limit = float(ratio_limit) if ratio_limit is not None else 0
            except (TypeError, ValueError):
                ratio_limit = 0
            if ratio_limit > 0 and len(src) \
                    and len(out) / max(1, len(src)) > ratio_limit:
                errors.append("length_ratio")
            for forbidden in policy.get("forbidden", ()) or ():
                if str(forbidden).casefold() in out.casefold():
                    errors.append("forbidden:" + str(forbidden))
                    break
        return errors

    def _high_risk_reasons(self, src, out, rel, lang=""):
        reasons = []
        if _RUNTIME_TOKEN_RE.search(src):
            reasons.append("runtime_tokens")
        if missing_big_numbers(src, out):
            reasons.append("numbers")
        if missing_model_tokens(src, out):
            reasons.append("models")
        if semantic_role_issues(src, out, lang):
            reasons.append("semantic_role")
        if any(key in (getattr(self, "gloss_hard", None) or ())
               for _start, _end, key in self._glossary_spans(src)):
            reasons.append("hard_glossary")
        if len(src) >= 600 or src.count("\n") >= 3:
            reasons.append("long_or_multiline")
        return reasons

    def _review_candidate(self, rel, eid, src, out, meta):
        hook = getattr(self, "review_hook", None)
        if not callable(hook):
            return out, None
        risks = self._high_risk_reasons(
            src, out, rel, meta.get("source_lang", meta.get("lang", "")))
        if not risks:
            return out, None
        request = {
            "file": rel, "id": eid, "source": src, "output": out,
            "source_lang": meta.get("lang", ""),
            "target_lang": self.tgt, "origin": meta.get("origin", "model"),
            "risks": risks, "source_sha1": self._text_sha1(src),
            "fingerprint": meta.get("fingerprint", ""),
        }
        try:
            reviewed = hook(request)
        except Exception as exc:
            return None, "review_hook:%s:%s" % (type(exc).__name__, exc)
        if reviewed is None:
            return out, None
        if isinstance(reviewed, str):
            return reviewed, None
        if isinstance(reviewed, dict):
            if reviewed.get("approved") is False:
                return None, "review_rejected"
            value = reviewed.get("output", reviewed.get("text"))
            if isinstance(value, str):
                return value, None
        return None, "review_hook_invalid_result"

    def _entry_invalidation_reason(self, rel, eid, src, lang, existing,
                                   state):
        if eid in state.get("protected", ()):
            return "user_edited"
        if existing is None:
            return "missing_output"
        if existing == src:
            action, _value, _reason = self._filter_decision(
                self._rel_key(rel), eid, src, lang)
            if action in ("keep", "skip"):
                return ""
            return "untranslated"
        key = "%s::%s" % (self._rel_key(rel), eid)
        previous = self.provenance.get(key)
        if not previous:
            return "missing_provenance"
        if previous.get("source_sha1") != self._text_sha1(src):
            return "source_changed"
        if previous.get("target_lang") not in (None, self.tgt):
            return "target_language"
        if previous.get("model") != str(getattr(self.srv, "model_id", "")):
            return "model_changed"
        if previous.get("prompt_sha1") != self._prompt_snapshot():
            if not self._deterministic_origin(previous.get("origin")):
                return "prompt_changed"
        if previous.get("core") != self._core_fingerprint():
            return "core_changed"
        if previous.get("pipeline") != getattr(
                self, "_configured_pipeline_version", ""):
            return "pipeline_changed"
        old_terms = previous.get("term_values")
        if not isinstance(old_terms, dict):
            old_terms = {}
        new_terms = self._term_snapshot(src)
        if old_terms != new_terms:
            return "glossary_changed"
        if previous.get("qa_policy") != self._qa_policy_snapshot():
            errors = self._revalidate_candidate(src, existing, lang, rel)
            if errors:
                return "qa_policy"
        if self._deterministic_origin(previous.get("origin")):
            action, value, _reason = self._filter_decision(
                self._rel_key(rel), eid, src, lang)
            if action == "exact" and value != existing:
                return "deterministic_changed"
        return ""

    def _file_output_protected(self, rel, out_path):
        if not os.path.isfile(out_path):
            return False
        rel = self._rel_key(rel)
        baseline = (self._ledger.get(rel, {}).get("out_hash")
                    or self._provenance_files.get(rel, {}).get("output_sha256"))
        if not baseline:
            return False
        try:
            expected_size = self._ledger.get(rel, {}).get("out_size")
            if expected_size and os.path.getsize(out_path) < int(expected_size) * 0.9:
                return False
            protected = sha256_file(out_path) != baseline
            if protected:
                self._user_edited_files.add(rel)
            return protected
        except OSError:
            return True

    def _backup_root(self):
        done = getattr(self, "done_dir", None) or getattr(self, "out_dir", "")
        return os.path.join(done, ".ai_translate_backups")

    def _backup_dir(self, rel):
        rel = self._rel_key(rel)
        root = os.path.abspath(self._backup_root())
        path = os.path.abspath(os.path.join(root, rel))
        try:
            if os.path.commonpath([root, path]) != root:
                raise ValueError("backup path escapes output directory")
        except ValueError:
            raise ValueError("backup path escapes output directory")
        return path

    def _create_backup(self, out_path, rel, source_sha256=""):
        keep = int(getattr(self, "backup_keep", self._BACKUP_KEEP) or 0)
        if keep <= 0 or not os.path.isfile(out_path):
            return ""
        directory = self._backup_dir(rel)
        os.makedirs(directory, exist_ok=True)
        stamp = "%020d_%d" % (time.time_ns(), os.getpid())
        backup_path = os.path.join(directory, stamp + ".bak")
        shutil.copy2(out_path, backup_path)
        index_path = os.path.join(directory, "index.json")
        try:
            with open(index_path, "r", encoding="utf-8") as handle:
                rows = json.load(handle)
            if not isinstance(rows, list):
                rows = []
        except (OSError, ValueError):
            rows = []
        rows.append({
            "path": os.path.basename(backup_path),
            "created_ns": time.time_ns(),
            "source_sha256": source_sha256,
            "output_sha256": sha256_file(backup_path),
        })
        rows.sort(key=lambda row: int(row.get("created_ns") or 0))
        removed = rows[:-keep]
        rows = rows[-keep:]
        for row in removed:
            try:
                os.remove(os.path.join(directory, row["path"]))
            except OSError:
                pass
        fd, tmp = tempfile.mkstemp(prefix=".index_", suffix=".tmp",
                                   dir=directory)
        os.close(fd)
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(rows, handle, ensure_ascii=False, sort_keys=True)
            os.replace(tmp, index_path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return backup_path

    def _restore_backup(self, out_path, backup_path=None, rel=None):
        if rel is None:
            done = os.path.abspath(getattr(self, "done_dir", None)
                                   or getattr(self, "out_dir", ""))
            rel = os.path.relpath(out_path, done)
        directory = self._backup_dir(rel)
        if backup_path is None:
            index_path = os.path.join(directory, "index.json")
            try:
                with open(index_path, "r", encoding="utf-8") as handle:
                    rows = json.load(handle)
                backup_path = os.path.join(directory, rows[-1]["path"])
            except (OSError, ValueError, KeyError, IndexError, TypeError):
                return False
        backup_path = os.path.abspath(backup_path)
        try:
            if os.path.commonpath([directory, backup_path]) != directory:
                return False
        except ValueError:
            return False
        if not os.path.isfile(backup_path):
            return False

        def write_copy(path):
            shutil.copy2(backup_path, path)

        self._write_atomic(out_path, write_copy)
        self._revoke_done(self._rel_key(rel))
        return True

    def _rollback_apply(self, out_path, rel, result):
        if not result or not result.get("changed"):
            return
        if result.get("backup_path"):
            self._restore_backup(out_path, result["backup_path"], rel)
        else:
            try:
                os.remove(out_path)
            except OSError:
                pass
        self._revoke_done(self._rel_key(rel))

    def _finalize_table_apply(self, full, out_path, rel, result, state,
                              origins=None):
        if not result or not result.get("ok"):
            return
        origins = origins or {}
        for eid, candidate in result.get("applied", {}).items():
            source = state.get("sources", {}).get(eid)
            if not source:
                continue
            lang, src = source
            self._record_provenance(
                rel, eid, src, candidate["output"],
                origins.get(eid, candidate.get("origin", "model")),
                lang=lang, fingerprint=candidate.get("fingerprint"))
        self._provenance_files[self._rel_key(rel)] = {
            "source_sha256": state.get("source_sha256", ""),
            "output_sha256": self._capture_file_source_snapshot(
                out_path)["sha256"],
            "format": self._file_format_signature(out_path),
        }

    def _apply_translation(self, out_path, rel, builder, *, source_path=None,
                           source_snapshot=None, changes=None,
                           table_state=None, candidates=None, origins=None,
                           allow_empty=False):
        """Single guarded commit for translated output.

        ``builder(tmp, approved)`` only creates bytes. Source ownership, manual
        edits, independent review, deterministic QA, actual-change backup and
        rotation are all decided here before the atomic replacement.
        """
        rel = self._rel_key(rel)
        result = {
            "ok": False, "changed": False, "applied": {}, "rejected": {},
            "backup_path": "", "error": "",
        }
        if source_path is not None:
            if source_snapshot is None:
                source_snapshot = self._capture_file_source_snapshot(source_path)
            current_source = self._capture_file_source_snapshot(source_path)
            if (not source_snapshot.get("sha256")
                    or source_snapshot.get("sha256") != current_source.get("sha256")):
                result["error"] = "stale_source"
                return result
        if candidates is None:
            candidates = {}
            if changes is not None:
                if table_state is None:
                    table_state = self._capture_table_state(
                        source_path, out_path, rel)
                for eid, value in changes.items():
                    lang, new_text = value
                    source = table_state.get("sources", {}).get(eid)
                    src = source[1] if source else ""
                    candidates[eid] = {
                        "source": src, "output": new_text, "value": new_text,
                        "lang": source[0] if source else lang,
                        "origin": (origins or {}).get(eid, "deterministic"),
                    }
        classifier = getattr(self, "_classify_file", None)
        if table_state is None and source_path is not None \
                and str(source_path).lower().endswith(".xml") \
                and classifier is not None \
                and classifier(source_path, rel) == "text":
            table_state = self._capture_table_state(source_path, out_path, rel)
        if table_state is not None:
            if table_state.get("file_protected"):
                result["error"] = "user_edited_file"
                return result
            # Re-read after translation/review setup to close the common stale
            # output window; the commit checks the byte hash once more.
            current_state = self._capture_table_state(source_path, out_path, rel)
            if current_state.get("file_protected"):
                result["error"] = "user_edited_file"
                return result
            # Builders retain this snapshot object; refresh it in place so a
            # hand edit made during translation is carried forward, not the
            # older baseline value captured before the model request.
            table_state.clear()
            table_state.update(current_state)
            for eid, candidate in candidates.items():
                if eid in current_state.get("protected", ()):
                    result["rejected"][eid] = "user_edited"
                    continue
                source = current_state.get("sources", {}).get(eid)
                if not source or self._text_sha1(candidate["source"]) != \
                        self._text_sha1(source[1]):
                    result["error"] = "stale_source"
                    return result
        elif self._file_output_protected(rel, out_path):
            result["error"] = "user_edited_file"
            return result
        approved = {}
        fingerprint_components = self._pipeline_components(force=True)
        for eid, candidate in candidates.items():
            if eid in result["rejected"]:
                continue
            src = candidate["source"]
            out = candidate["output"]
            meta = dict(candidate)
            meta["fingerprint"] = self._entry_fingerprint(
                src, candidate.get("lang", ""), fingerprint_components)
            if candidate.get("origin") == "generated":
                reviewed, review_error = out, None
            else:
                reviewed, review_error = self._review_candidate(
                    rel, eid, src, out, meta)
                if review_error:
                    result["rejected"][eid] = review_error
                    continue
                errors = self._revalidate_candidate(
                    src, reviewed, candidate.get("lang", ""), rel)
                if errors:
                    result["rejected"][eid] = "revalidation:" + ";".join(errors)
                    continue
            accepted = dict(candidate)
            accepted["output"] = reviewed
            accepted["original_value"] = candidate.get("value", reviewed)
            if candidate.get("extract_key") is None:
                accepted["value"] = reviewed
            accepted["fingerprint"] = meta["fingerprint"]
            approved[eid] = accepted
        if table_state is not None:
            latest_state = self._capture_table_state(source_path, out_path, rel)
            if latest_state.get("file_protected"):
                result["error"] = "user_edited_file"
                result["applied"] = {}
                return result
            table_state.clear()
            table_state.update(latest_state)
            for eid in list(approved):
                if eid in latest_state.get("protected", ()):
                    approved.pop(eid, None)
                    result["rejected"][eid] = "user_edited"
                else:
                    source = latest_state.get("sources", {}).get(eid)
                    if not source or self._text_sha1(source[1]) != \
                            self._text_sha1(approved[eid]["source"]):
                        result["error"] = "stale_source"
                        result["applied"] = {}
                        return result
        result["applied"] = approved
        if source_path is not None:
            current_source = self._capture_file_source_snapshot(source_path)
            if current_source.get("sha256") != source_snapshot.get("sha256"):
                result["error"] = "stale_source"
                result["applied"] = {}
                return result
        if not approved and not (allow_empty and not candidates):
            hard_rejected = [reason for reason in result["rejected"].values()
                             if reason != "user_edited"]
            result["ok"] = not hard_rejected
            if hard_rejected:
                result["error"] = "rejected"
            return result
        expected_output = self._capture_file_source_snapshot(out_path)["sha256"]
        context = {
            "rel": rel,
            "expected_output_sha256": expected_output,
            "source_sha256": (source_snapshot or {}).get("sha256", ""),
            "source_path": source_path,
            "backup_keep": int(getattr(self, "backup_keep", self._BACKUP_KEEP)),
            "result": result,
        }
        previous_context = getattr(self._atomic_apply_context, "value", None)
        self._atomic_apply_context.value = context
        try:
            changed = self._write_atomic(
                out_path, lambda tmp: builder(tmp, approved))
        except StaleSourceError:
            result["error"] = "stale_source"
            result["applied"] = {}
            return result
        except StaleOutputError:
            result["error"] = "stale_output"
            result["applied"] = {}
            return result
        finally:
            self._atomic_apply_context.value = previous_context
        result["ok"] = True
        result["changed"] = bool(changed)
        if table_state is None or allow_empty:
            self._provenance_files[rel] = {
                "source_sha256": (source_snapshot or {}).get("sha256", ""),
                "output_sha256": self._capture_file_source_snapshot(
                    out_path)["sha256"],
            }
        with self._stat_lock:
            self._apply_results[os.path.abspath(out_path)] = result
        return result

    def _take_apply_result(self, out_path):
        with self._stat_lock:
            return self._apply_results.pop(os.path.abspath(out_path), None)

    def _is_stale_empty_output(self, out_path):
        """早期缺陷会给不含文本条目的文件生成空 XML 占位，
        这类“译文”必须能被重跑覆盖；有真实条目的输出一律保留。"""
        try:
            ents = self.p.parse_xray_text_xml(
                out_path, read_encoding_chain(out_path))
        except Exception:
            return False
        return len(ents) == 0


    def _load_ledger(self):
        try:
            with open(self._ledger_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}


    def _save_ledger(self):
        if not self._ledger_path:
            return
        with self._ledger_lock:
            try:
                def write_json(path):
                    with open(path, "w", encoding="utf-8") as handle:
                        json.dump(self._ledger, handle, ensure_ascii=False,
                                  sort_keys=True)
                self._write_atomic(self._ledger_path, write_json)
                self._ledger_saved = time.time()
                self._ledger_save_failed = False
            except OSError:
                self._ledger_save_failed = True


    def _record_done(self, rel, full, out_path):
        try:
            ist = os.stat(full)
            ost = os.stat(out_path)
            in_hash = sha256_file(full)
            out_hash = sha256_file(out_path)
        except OSError:
            return
        with self._ledger_lock:
            self._ledger[rel.replace("\\", "/")] = {
                "in_size": ist.st_size,
                "in_mtime_ns": ist.st_mtime_ns,
                "in_hash": in_hash,
                "out_size": ost.st_size,
                "out_hash": out_hash,
                "pipeline": self._pipeline_version(),
            }
            # 每文件全量重写是 O(n²)（几千文件时写放大明显）；5 秒节流，
            # 崩溃最多让最近几秒的文件下次重译（不会漏、不会错）。
            if time.time() - self._ledger_saved > 5:
                self._save_ledger()


    def _revoke_dangling_generated_refs(self, done_dir):
        defined = set()
        referenced = {}
        unparsable = set()
        generated_id_re = re.compile(r"sgtat_gen_text_\d+_\d+")
        for root, dirs, files in os.walk(done_dir):
            dirs[:] = [directory for directory in dirs if directory != "__temp__"]
            for filename in files:
                if not filename.lower().endswith((".xml", ".ltx", ".script")):
                    continue
                path = os.path.join(root, filename)
                rel = os.path.relpath(path, done_dir)
                if filename.lower().endswith(".xml"):
                    before = len(self._parse_failures)
                    try:
                        entities = self._parse(
                            self.p.parse_xray_text_xml, path,
                            read_encoding_chain(path))
                        defined.update(entity.id for entity in (entities or [])
                                       if entity.id)
                    except Exception as exc:
                        # 定义表本身解析失败时不能反推“引用悬空”，否则会
                        # 撤销合法账本并触发无谓重译。
                        unparsable.add(rel)
                        self.detail("  生成 ID 定义表解析失败，跳过撤销判定："
                                    "%s（%s）" % (rel, exc))
                    if len(self._parse_failures) > before:
                        unparsable.add(rel)
                try:
                    raw = read_text_any(path)
                except Exception:
                    continue
                for generated_id in set(generated_id_re.findall(raw or "")):
                    referenced.setdefault(generated_id, []).append(rel)
        dangling = {
            gid for gid, rels in referenced.items()
            if gid not in defined and not any(rel in unparsable for rel in rels)
        }
        revoked = []
        if not dangling:
            return revoked
        with self._ledger_lock:
            for rel, info in list(self._ledger.items()):
                if not isinstance(info, dict) or info.get("generated"):
                    continue
                path = os.path.join(done_dir, rel.replace("/", os.sep))
                try:
                    raw = read_text_any(path)
                except Exception:
                    continue
                if any(generated_id in raw for generated_id in dangling):
                    self._ledger.pop(rel, None)
                    revoked.append(rel)
        if revoked:
            self.log("发现悬空生成 ID，相关正文账本已撤销并重译：%s"
                     % ", ".join(revoked[:10]), "warn")
        return revoked

    def _output_covers_input(self, full, out_path):
        """输出 XML 是否包含输入的全部 string id（用于旧输出版本迁移）。"""
        try:
            in_ents = self._parse(self.p.parse_xray_text_xml, full,
                                  read_encoding_chain(full))
            out_ents = self.p.parse_xray_text_xml(
                out_path, read_encoding_chain(out_path))
        except Exception:
            return False
        if not in_ents:
            # 输入里没有条目：交给 _run_text_file 走"清理空占位输出"的既有路径
            return False
        return {e.id for e in in_ents} <= {e.id for e in out_ents}


    def _discard_unchanged_output(self, rel, out_path):
        try:
            if os.path.exists(out_path):
                os.remove(out_path)
        except OSError as exc:
            self._inc_failed()
            self.detail("  零变化输出删除失败：%s（%s）" % (rel, exc))
        self._revoke_done(rel)

    def _revoke_done(self, rel):
        with self._ledger_lock:
            self._ledger.pop(rel.replace("\\", "/"), None)

    def _record_generated(self, rel, out_path):
        try:
            stat = os.stat(out_path)
        except OSError:
            return
        normalized = rel.replace("\\", "/")
        with self._ledger_lock:
            self._ledger[normalized] = {
                "in_size": 0,
                "in_mtime_ns": 0,
                "in_hash": "",
                "out_size": stat.st_size,
                "out_hash": sha256_file(out_path),
                "pipeline": self._pipeline_version(),
                "generated": True,
            }
        self._invalid_generated_tables.discard(normalized)


    def _text_value_pairs(self, src_e, out_e):
        try:
            lang, src_val = self._pick_source(src_e)
            out_texts = getattr(out_e, "texts", None) or {}
            out_val = out_texts.get(lang)
            if out_val is None:
                _out_lang, out_val = self.p.getRecommendLangText(out_e, self.tgt)
        except Exception:
            return []
        if src_val is not None and out_val is not None:
            return [(lang or "text", src_val, out_val)]
        return []


    def _text_output_has_changes(self, full, out_path):
        try:
            in_ents = self._parse(self.p.parse_xray_text_xml, full,
                                  read_encoding_chain(full))
            out_ents = self._parse(self.p.parse_xray_text_xml, out_path,
                                   read_encoding_chain(out_path))
        except Exception:
            return False
        out_map = {e.id: e for e in (out_ents or [])}
        for ent in (in_ents or []):
            other = out_map.get(ent.id)
            if other is None:
                continue
            if any(src_val != out_val
                   for _lang, src_val, out_val in self._text_value_pairs(
                       ent, other)):
                return True
        return False


    def _should_skip(self, rel, full, out_path, kind):
        """该文件是否可以跳过（= 输入未变且输出完整）。"""
        if not os.path.isfile(out_path):
            return False
        if kind == "text":
            try:
                if sha256_file(full) == sha256_file(out_path):
                    return False
            except OSError:
                return False
        try:
            ist = os.stat(full)
            ost = os.stat(out_path)
        except OSError:
            return False
        ent = self._ledger.get(rel.replace("\\", "/"))
        if kind != "text" and self._file_output_protected(rel, out_path):
            return True
        if kind == "text":
            prefix = rel.replace("\\", "/") + "::"
            has_entries = any(key.startswith(prefix)
                              for key in self.provenance)
            if has_entries:
                state = self._capture_table_state(full, out_path, rel)
                if state.get("file_protected"):
                    return True
                if set(state.get("sources", {})) - set(
                        state.get("output_values", {})):
                    return False
                for eid, (lang, src) in state.get("sources", {}).items():
                    existing = state.get("output_values", {}).get(eid)
                    reason = self._entry_invalidation_reason(
                        rel, eid, src, lang, existing, state)
                    if reason != "user_edited" and reason:
                        return False
                return True
        if (ent
                and ent.get("pipeline") == self._pipeline_version()
                and ent.get("in_size") == ist.st_size
                and ent.get("in_mtime_ns") == ist.st_mtime_ns
                and ent.get("out_size") == ost.st_size):
            try:
                return (ent.get("in_hash") == sha256_file(full)
                        and ent.get("out_hash") == sha256_file(out_path))
            except OSError:
                return False
        if self._ledger_present:
            # 有账本 = 严格模式：没记录过的输出一律重做（可能是中断残留，
            # 也可能是早期产物；重做一次后即入账）。
            return False
        # 首次升级：早期输出没有账本。文本按"输出是否覆盖输入 id"
        # 判断（能识别缺新条目/半截 XML），其余格式退回 mtime 判断。
        if kind == "text":
            ok = (self._output_covers_input(full, out_path)
                  and self._text_output_has_changes(full, out_path))
        else:
            ok = ost.st_mtime >= ist.st_mtime and ost.st_size > 0
        if ok:
            self._record_done(rel, full, out_path)   # 补账，下次走严格模式
        return ok


    def _final_audit(self, done_dir):
        """整 MOD 交付前的强制终检；保留输出，但撤销问题文件账本。"""
        with self._ledger_lock:
            ledger_items = list(self._ledger.items())
        missing, empty = [], []
        for rel, info in ledger_items:
            out = os.path.join(done_dir, rel.replace("/", os.sep))
            try:
                size = os.path.getsize(out)
            except OSError:
                missing.append(rel)
                continue
            if size == 0 and int(info.get("out_size") or 0) > 0:
                empty.append(rel)
        bad_parse, lost_ids, residue, n_tables = [], [], [], 0
        untranslated = []          # ★ 2.0.7 条目级漏译（输出=俄文源文）
        ctx_bleed = []             # ★ 2.0.8 上下文串入（前一句/后一句标签）
        amp_lost = []              # ★ 2.0.22 & 保真哨兵（源含 & 译文双空格）
        token_bad = []
        semantic_bad = []
        term_bad = []
        name_bad = []
        partial_review = []
        unchanged_outputs = []
        dangling_ids = []
        cross_bleed = []
        latin_review = []
        number_bad = []
        model_bad = []
        glue_bad = []
        _CYR_AUDIT = re.compile(r"[а-яёА-ЯЁ]{2,}")
        _LATIN_AUDIT = re.compile(r"[A-Za-z]{2,}")
        _GEN_ID_RE = re.compile(r"sgtat_gen_text_\d+_\d+")
        for rel in sorted(self._audit_tables):
            rel = rel.replace("\\", "/")
            n_tables += 1
            out = os.path.join(done_dir, rel.replace("/", os.sep))
            full = os.path.join(self.in_dir, rel.replace("/", os.sep))
            try:
                out_ents = self._parse(self.p.parse_xray_text_xml, out,
                                       read_encoding_chain(out), strict=True)
            except Exception as e:
                bad_parse.append("%s（%s）" % (rel, str(e)[:60]))
                continue
            if os.path.isfile(full):
                try:
                    in_ents = self._parse(self.p.parse_xray_text_xml, full,
                                          read_encoding_chain(full),
                                          strict=True)
                    in_ids = {e.id for e in (in_ents or [])}
                    out_ids = {e.id for e in (out_ents or [])}
                    miss = in_ids - out_ids
                    if miss:
                        lost_ids.append("%s（缺 %d 条：%s…）"
                                        % (rel, len(miss),
                                           ", ".join(sorted(miss)[:3])))
                    # ④ 条目级漏译：同一 id 输出文本仍是输入俄文原样。
                    # 排除已登记专名（词库命中）——那是有意保留，不是漏译。
                    in_map = {e.id: e for e in (in_ents or [])}
                    out_map = {e.id: e for e in (out_ents or [])}
                    source_order = [entity.id for entity in (in_ents or [])]
                    contaminated_ids = set()
                    latin_ids = []
                    for position, entity in enumerate(out_ents or []):
                        source_entity = in_map.get(entity.id)
                        if source_entity is None:
                            continue
                        pairs = self._text_value_pairs(source_entity, entity)
                        if not pairs:
                            continue
                        output_value = pairs[0][2]
                        neighbors = []
                        neighbor_sources = {}
                        for neighbor_index in range(max(0, position - 2),
                                                    min(len(source_order), position + 3)):
                            if neighbor_index == position:
                                continue
                            neighbor = out_map.get(source_order[neighbor_index])
                            if neighbor is None:
                                continue
                            neighbor_pairs = self._text_value_pairs(
                                in_map[source_order[neighbor_index]], neighbor)
                            if neighbor_pairs:
                                neighbors.append((source_order[neighbor_index],
                                                  neighbor_pairs[0][2]))
                                neighbor_sources[source_order[neighbor_index]] = \
                                    neighbor_pairs[0][1]
                        if cross_entry_contamination(
                                output_value, neighbors, source_text=pairs[0][1],
                                neighbor_sources=neighbor_sources):
                            contaminated_ids.add(entity.id)
                        if has_cjk(output_value) and latin_residue_review(output_value):
                            latin_ids.append(entity.id)
                    hits = []
                    token_ids = []
                    semantic_ids = []
                    term_ids = []
                    name_ids = []
                    review_ids = []
                    file_changed = compared = False
                    for e in (out_ents or []):
                        src_e = in_map.get(e.id)
                        if src_e is None:
                            continue
                        for lang_key, in_val, out_val in self._text_value_pairs(
                                src_e, e):
                            if not in_val or not out_val:
                                continue
                            compared = True
                            if in_val != out_val:
                                file_changed = True
                                if not runtime_tokens_match(in_val, out_val):
                                    token_ids.append(e.id)
                                if missing_big_numbers(in_val, out_val):
                                    number_bad.append("%s（缺 %s）" % (
                                        rel, "、".join(missing_big_numbers(
                                            in_val, out_val)[:3])))
                                if missing_model_tokens(in_val, out_val):
                                    model_bad.append("%s（缺 %s）" % (
                                        rel, "、".join(missing_model_tokens(
                                            in_val, out_val)[:3])))
                                if find_glue_residue(out_val):
                                    glue_bad.append("%s（%s）" % (
                                        rel, "、".join(find_glue_residue(out_val))))
                                if semantic_role_issues(
                                        in_val, out_val, lang_key):
                                    semantic_ids.append(e.id)
                                if partial_source_review(in_val, out_val):
                                    review_ids.append(e.id)
                                term_counts = {}
                                for _start, _end, key in self._glossary_spans(
                                        in_val):
                                    term_counts[key] = term_counts.get(key, 0) + 1
                                for key, source_count in term_counts.items():
                                    expected = str(
                                        self.gloss._map.get(key)
                                        or self.glossary.get(key) or "").strip(
                                            "\"'«»“”‘’")
                                    if (expected and out_val.lower().count(
                                            expected.lower()) < source_count):
                                        term_ids.append(e.id)
                                        break
                                if self.gloss is not None:
                                    name_counts = {}
                                    for _start, _end, key in self.gloss.find(in_val):
                                        if key in self.gloss_names:
                                            name_counts[key] = name_counts.get(key, 0) + 1
                                    for key, source_count in name_counts.items():
                                        expected = str(
                                            self.gloss._map.get(key)
                                            or self.glossary.get(key) or "").strip(
                                                "\"'«»“”‘’")
                                        if (has_cjk(expected) and out_val.lower().count(
                                                expected.lower()) < source_count):
                                            name_ids.append(e.id)
                                            break
                                continue
                            if not (_CYR_AUDIT.search(in_val)
                                    or _LATIN_AUDIT.search(in_val)):
                                continue
                            if not _has_translatable_text(in_val):
                                continue
                            if self._termbase_lookup(in_val) is not None:
                                continue
                            if (looks_like_code_or_debug(rel, in_val)
                                    or looks_like_technical_text(in_val)
                                    or (looks_like_identifier_text(in_val)
                                        and not is_player_facing_label(
                                            rel, in_val)
                                        and not _id_player_visible(e.id))):
                                continue
                            if (self.protect_proper
                                    and looks_like_proper_text(rel, in_val)):
                                continue
                            hits.append(e.id)
                            break
                    if token_ids:
                        token_bad.append("%s（%d 条：%s…）" % (
                            rel, len(token_ids), ", ".join(token_ids[:3])))
                    if semantic_ids:
                        semantic_bad.append("%s（%d 条：%s…）" % (
                            rel, len(semantic_ids),
                            ", ".join(semantic_ids[:3])))
                    if term_ids:
                        term_bad.append("%s（%d 条：%s…）" % (
                            rel, len(term_ids), ", ".join(term_ids[:3])))
                    if name_ids:
                        name_bad.append("%s（%d 条：%s…）" % (
                            rel, len(name_ids), ", ".join(name_ids[:3])))
                    if review_ids:
                        partial_review.append("%s（%d 条：%s…）" % (
                            rel, len(review_ids), ", ".join(review_ids[:3])))
                    if compared and not file_changed:
                        unchanged_outputs.append(rel)
                    if hits:
                        untranslated.append("%s（%d 条：%s…）"
                                            % (rel, len(hits),
                                               ", ".join(hits[:3])))
                    # ⑤ 上下文串入：输出文本仍带「前一句/后一句」标签。
                    # 这是译文被相邻条目污染的直接证据，必须点名补译。
                    bleed_ids = []
                    for e in (out_ents or []):
                        for out_val in (e.texts or {}).values():
                            if looks_like_context_echo(out_val):
                                bleed_ids.append(e.id)
                                break
                    if bleed_ids:
                        ctx_bleed.append("%s（%d 条：%s…）"
                                         % (rel, len(bleed_ids),
                                            ", ".join(bleed_ids[:3])))
                    if contaminated_ids:
                        cross_bleed.append("%s（%d 条：%s…）" % (
                            rel, len(contaminated_ids),
                            ", ".join(sorted(contaminated_ids)[:3])))
                    if latin_ids:
                        latin_review.append("%s（%d 条：%s…）" % (
                            rel, len(latin_ids), ", ".join(latin_ids[:3])))
                    # ⑥ & 保真哨兵：源含 & 的已翻条目，译文出现源没有的
                    # 双空格 = 吞 & 特征签名（Heckler & Koch → Heckler  Koch）。
                    # 只点名，不自动改写（译成「黑克勒-科赫」专名属正常）。
                    amp_ids = []
                    for e in (out_ents or []):
                        src_e = in_map.get(e.id)
                        if src_e is None:
                            continue
                        for _lang_key, in_val, out_val in self._text_value_pairs(
                                src_e, e):
                            if not in_val or not out_val or in_val == out_val:
                                continue
                            if "&" not in in_val:
                                continue
                            if "  " in out_val and "  " not in in_val:
                                amp_ids.append(e.id)
                                break
                    if amp_ids:
                        amp_lost.append("%s（%d 条：%s…）"
                                        % (rel, len(amp_ids),
                                           ", ".join(amp_ids[:3])))
                except Exception as e:
                    bad_parse.append("%s（输入表无法复核：%s）" % (rel, str(e)[:60]))
            try:
                raw = read_text_any(out)
            except Exception:
                raw = ""
            if _MASK_RESIDUE_RE.search(raw or ""):
                residue.append(rel)
        defined_ids = set()
        referenced_ids = {}
        for root, dirs, files in os.walk(done_dir):
            dirs[:] = [d for d in dirs if d != "__temp__"]
            for fn in files:
                low = fn.lower()
                if not low.endswith((".xml", ".ltx", ".script")):
                    continue
                path = os.path.join(root, fn)
                rel = os.path.relpath(path, done_dir)
                if low.endswith(".xml"):
                    try:
                        ents = self._parse(
                            self.p.parse_xray_text_xml, path,
                            read_encoding_chain(path))
                        defined_ids.update(e.id for e in (ents or []) if e.id)
                    except Exception:
                        pass
                try:
                    raw = read_text_any(path)
                except Exception:
                    continue
                for gid in set(_GEN_ID_RE.findall(raw or "")):
                    referenced_ids.setdefault(gid, []).append(rel)
        for gid in sorted(set(referenced_ids) - defined_ids):
            dangling_ids.append("%s（%s）" % (
                gid, ", ".join(referenced_ids[gid][:3])))
        details = {
            "missing_files": missing,
            "empty_files": empty,
            "unparseable_tables": bad_parse,
            "missing_ids": lost_ids,
            "mask_residue": residue,
            "untranslated_entries": untranslated,
            "context_bleed": ctx_bleed,
            "cross_entry_contamination": cross_bleed,
            "latin_residue_review": latin_review,
            "runtime_token_damage": token_bad,
            "number_fidelity": number_bad,
            "model_fidelity": model_bad,
            "glue_residue": glue_bad,
            "semantic_role_conflicts": semantic_bad,
            "glossary_conflicts": term_bad,
            "name_consistency": name_bad,
            "partial_translation_review": partial_review,
            "unchanged_outputs": unchanged_outputs,
            "dangling_generated_ids": dangling_ids,
            "amp_warnings": amp_lost,
        }
        hard_keys = [k for k, v in details.items()
                     if k not in ("amp_warnings", "partial_translation_review",
                                  "latin_residue_review")]
        counts = {k: len(v) for k, v in details.items()}
        counts.update({"ledger_files": len(ledger_items),
                       "text_tables": n_tables,
                       "amp_warnings": len(amp_lost)})
        hard_problems = sum(counts[k] for k in hard_keys)
        warnings = len(amp_lost) + len(partial_review) + len(latin_review)
        retry_files = set()
        for key in hard_keys:
            for item in details[key]:
                retry_files.add(item.split("（", 1)[0])
        for gid in set(referenced_ids) - defined_ids:
            retry_files.update(referenced_ids[gid])
        if retry_files:
            with self._ledger_lock:
                for rel in retry_files:
                    self._ledger.pop(rel.replace("\\", "/"), None)
            self._save_ledger()
        result = {
            "ok": hard_problems == 0,
            "hard_problems": hard_problems,
            "warnings": warnings,
            "counts": counts,
            "details": details,
            "filter_summary": dict(self._filter_counts),
            "filter_trace_sample": self.filter_trace[:200],
        }
        self.audit_result = result
        if hard_problems or warnings:
            self.log("终检：账本 %d 个文件 / 改写文本表 %d 张，"
                     "硬性问题 %d 处，警告 %d 处"
                     % (len(ledger_items), n_tables, hard_problems, warnings),
                     "warn")
            for key, label in (
                    ("missing_files", "账本有记录但输出缺失"),
                    ("empty_files", "输出为空文件"),
                    ("unparseable_tables", "文本表解析失败"),
                    ("missing_ids", "输出疑似漏条目"),
                    ("mask_residue", "疑似未还原掩码（$$R…）"),
                    ("runtime_token_damage", "颜色码/占位符损坏"),
                    ("number_fidelity", "关键数字缺失或改写"),
                    ("model_fidelity", "武器/物品型号缺失或改写"),
                    ("glue_residue", "中英/中俄粘连残词"),
                    ("semantic_role_conflicts", "任务/对话语义方向冲突"),
                    ("glossary_conflicts", "硬术语译名缺失或不一致"),
                    ("name_consistency", "人物名译名缺失或不一致"),
                    ("partial_translation_review", "疑似部分源文未翻译（需人工复核）"),
                    ("unchanged_outputs", "整张输出无实际译文变化"),
                    ("dangling_generated_ids", "生成字符串 ID 缺少定义"),
                    ("untranslated_entries", "条目未翻译（保留原文）"),
                    ("context_bleed", "上下文串入（前一句/后一句）"),
                    ("cross_entry_contamination", "相邻条目译文混入"),
                    ("latin_residue_review", "中文译文残留英文碎片（需人工复核）"),
                    ("amp_warnings", "疑似吞 &（& 塌成双空格）")):
                for item in details[key][:20]:
                    self.log("  终检｜%s：%s" % (label, item), "warn")
            if hard_problems > 40:
                self.log("  终检｜其余问题只点名前 40 处，完整计数见返回结果",
                         "warn")
        else:
            self.log("终检通过：账本 %d 个文件、改写文本表 %d 张，"
                     "无悬空 ID/零变化输出/占位符损坏/漏译/语义方向冲突"
                     % (len(ledger_items), n_tables), "ok")
        return result


    def run(self):
        done_dir = self._resolve_done_dir(self.out_dir)
        in_abs = os.path.normcase(os.path.realpath(self.in_dir))
        out_abs = os.path.normcase(os.path.realpath(done_dir))
        try:
            out_contains_input = os.path.commonpath([in_abs, out_abs]) == out_abs
        except ValueError:
            out_contains_input = False
        if out_contains_input:
            self.log("输出目录不能与输入目录相同或是它的上级目录；已拒绝启动",
                     "err")
            return False
        self.out_dir = done_dir
        self.done_dir = done_dir
        self._excluded_paths = {os.path.normcase(os.path.abspath(done_dir))}
        try:
            for entry in os.scandir(self.in_dir):
                if not entry.is_dir(follow_symlinks=False):
                    continue
                name = entry.name.lower()
                if (name.startswith("translated_")
                        or os.path.isfile(os.path.join(entry.path, ".ai_translate_done.json"))):
                    self._excluded_paths.add(os.path.normcase(os.path.abspath(entry.path)))
        except OSError:
            pass
        os.makedirs(done_dir, exist_ok=True)
        lock_key = hashlib.sha256(
            os.path.normcase(os.path.realpath(done_dir)).encode("utf-8")
        ).hexdigest()[:20]
        lock_path = os.path.join(tempfile.gettempdir(),
                                 "ait_translate_%s.lock" % lock_key)
        # Windows 上两个进程同时首次 open 同一个锁文件会直接抛
        # PermissionError；短退避重试让“重复启动”走统一的友好拒绝路径。
        lock_stream = None
        for attempt in range(6):
            try:
                lock_stream = open(lock_path, "a+b")
                break
            except OSError:
                if attempt == 5:
                    self.log("输出目录锁文件被占用，已拒绝重复启动", "err")
                    return False
                time.sleep(0.05 * (attempt + 1))
        try:
            lock_stream.seek(0, os.SEEK_END)
            if lock_stream.tell() == 0:
                lock_stream.write(b"0")
                lock_stream.flush()
            lock_stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock_stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock_stream.close()
            self.log("输出目录已有翻译任务在运行，已拒绝重复启动", "err")
            return False
        try:
            return self._run_locked(done_dir)
        finally:
            try:
                lock_stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lock_stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock_stream.fileno(), fcntl.LOCK_UN)
            finally:
                lock_stream.close()


    def _run_locked(self, done_dir):
        self._ledger_path = os.path.join(done_dir, ".ai_translate_done.json")
        self._ledger_present = os.path.isfile(self._ledger_path)
        self._ledger = self._load_ledger()
        self._load_provenance(done_dir)
        self._invalid_generated_tables = set()
        for rel, info in list(self._ledger.items()):
            if not isinstance(info, dict) or not info.get("generated"):
                continue
            path = os.path.join(done_dir, rel.replace("/", os.sep))
            try:
                valid = (os.path.getsize(path) == info.get("out_size")
                         and sha256_file(path) == info.get("out_hash"))
            except OSError:
                valid = False
            if not valid:
                self._invalid_generated_tables.add(rel.replace("\\", "/"))
                self.log("生成字符串表缺失或已损坏，相关文件将重新翻译：%s" % rel,
                         "warn")
        if self._invalid_generated_tables:
            with self._ledger_lock:
                self._ledger = {
                    rel: info for rel, info in self._ledger.items()
                    if isinstance(info, dict) and info.get("generated")
                    and rel.replace("\\", "/") not in
                    self._invalid_generated_tables}
        self._revoke_dangling_generated_refs(done_dir)

        if self.auto_session_terms and not self.preview_reference:
            try:
                self._build_session_glossary()
                self.req_count += self.session_requests
            except InfrastructureError as e:
                # 引擎/连接故障不是「词表降级」能覆盖的：必须中止整批，
                # 否则 BaseException 会穿透 run() 让工作线程静默死亡。
                self._infra_abort.set()
                self.log("基础设施故障（会话词表阶段），中止待重跑：%s" % e, "err")
                return False
            except Exception as e:
                self.log("会话词表生成失败，继续使用通用术语库：%s：%s"
                         % (type(e).__name__, e), "warn")

        if self.auto_freq_names and not self.preview_reference:
            try:
                self._build_freq_names()
            except InfrastructureError as e:
                self._infra_abort.set()
                self.log("基础设施故障（高频专名阶段），中止待重跑：%s" % e, "err")
                return False
            except Exception as e:
                self.log("高频专名定译失败，跳过：%s：%s"
                         % (type(e).__name__, e), "warn")

        reuse = {}
        if (self.reuse_dir and os.path.isdir(self.reuse_dir)
                and not self.reference_mode):
            reuse = self._read_existing(self.reuse_dir)
            self.log("已载入复用译文 %d 条" % len(reuse))

        ok = False
        audit_result = None
        try:
            if self.reference_mode and self.mode in ("auto", "text"):
                ok = self._run_reference_layer(done_dir, reuse)
                if (not ok and self.mode == "auto"
                        and not self._table_entries
                        and not self._cancelled()):
                    # ★ 2.0.23：引用层收编为固定模式后，没有 configs/text
                    # 文本表的 MOD（纯脚本/ltx）自动回退整目录模式，不再
                    # 警告后终止。引用索引为空，only_referenced 若开着会把
                    # 所有条目过滤掉，回退时强制关闭。
                    if self.only_referenced:
                        self.log("无引用索引，「只译被引用条目」在回退模式下不生效",
                                 "warn")
                    self.only_referenced = False
                    self.log("回退：按整目录直接翻译模式继续", "warn")
                    ok = self._run_auto(done_dir, reuse)
            elif self.mode == "auto":
                ok = self._run_auto(done_dir, reuse)
            elif self.mode == "text":
                temp_dir = os.path.join(done_dir, "__temp__")
                os.makedirs(temp_dir, exist_ok=True)
                reuse.update(self._read_existing(temp_dir))
                targets = self._collect_text_targets()
                total = len(targets)
                self.log("待翻译文本 XML %d 个（递归子目录，已排除输出目录）"
                         % total)
                if total == 0:
                    self.log("未发现任何 .xml 文件。请把目录选到 configs"
                             "（文本 XML 在其 text\\ 与 ui\\ 子目录内）", "warn")
                skipped_empty = 0
                trans_files = 0
                failed = 0
                for idx, (rel, full) in enumerate(targets, 1):
                    if self._cancelled():
                        self.log("已取消")
                        ok = False
                        break
                    out_path = os.path.join(done_dir, rel)
                    if self._should_skip(rel, full, out_path, "text"):
                        continue
                    self._log_progress(idx, total, os.path.basename(full))
                    self.progress({"file": rel, "file_idx": idx, "files": total,
                                   "ids": trans_files, "total_ids": 0,
                                   "tabs": trans_files,
                                   "pending": self.pending_files,
                                   "reqs": self.req_count, "unit": "个文件"})
                    try:
                        n_texts = self._run_text_file(
                            os.path.basename(full), full, out_path,
                            os.path.join(temp_dir, rel), reuse, idx, total)
                    except Exception as e:
                        failed += 1
                        self.log("文件处理失败，已跳过：%s（%s: %s）"
                                 % (rel, type(e).__name__, e), "err")
                        continue
                    if n_texts == -2:
                        failed += 1
                        continue
                    if n_texts > 0:
                        trans_files += 1
                        self._record_done(rel, full, out_path)
                    if n_texts == 0:
                        skipped_empty += 1
                else:
                    ok = True
                if skipped_empty:
                    self.log("跳过 %d 个不含 <string> 文本条目的 XML"
                             % skipped_empty)
                if failed:
                    self.log("有 %d 个文件处理失败（已跳过，其余照常完成），"
                             "详见日志" % failed, "warn")
                ok = not failed and not self.failed_strings and not self._cancelled()
            else:
                ok = self._run_recursive(done_dir, reuse)
            ok = bool(ok) and not self.failed_strings and not self._cancelled()
            ok = ok and not getattr(self, "_ledger_save_failed", False)
        except InfrastructureError as e:
            # ★ 2.0.30 修复：基础设施故障（引擎断线/未运行）不得穿透
            # run() 让 GUI 崩溃，也不能静默继续。整批作废、返回 False，
            # 已落盘的前序文件保留供续跑。
            self._infra_abort.set()
            ok = False
            self.detail("基础设施故障，任务中止待重跑（%s）" % e, "err")
            self.log("引擎/连接故障，已中止；已完成的文本表保留，请修复后重跑",
                     "err")
        finally:
            # 结束时强制落盘（节流写可能还没写过）。但**空账本不写**：
            # 用户一开跑就取消时若落一个空账本，下次会进入严格模式，
            # 把早期遗留的输出全部重译一遍（安全但白白耗时）。
            if not (self.reference_mode and self.preview_reference):
                if self._ledger or self._ledger_present:
                    self._save_ledger()
                self._save_provenance(done_dir)
                removed = self._prune_empty_dirs(done_dir)
                if removed:
                    self.log("已清理 %d 个空目录" % removed)

        # ★ 2.0.2 终检：整 MOD 交付前的最后一道闸。逐条校验（占位符 mask/
        #   校验/回填、失败保留原文）在翻译时就做了，这里验收"整面墙"——
        #   只报告不删改；取消/部分完成时也跑（报告的就是已落盘的部分）。
        if not (self.reference_mode and self.preview_reference):
            try:
                audit_result = self._final_audit(done_dir)
                ok = (bool(ok) and bool(audit_result.get("ok"))
                      and not getattr(self, "_ledger_save_failed", False))
            except Exception as e:
                ok = False
                self.log("终检未完成，本次不能标记为全部完成：%s: %s"
                         % (type(e).__name__, e), "err")

        # ★ 2.0.3 提示词体检：规则违规遥测汇总，为提示词迭代提供数据。
        try:
            self._audit_report()
        except Exception:
            pass

        if ok:
            self.log("全部完成：请求 %d 段，%s 字符%s" %
                     (self.req_count, fmt_size(self.trans_chars),
                      ("，超长文本自动分句 %d 次" % self.long_chunks)
                      if self.long_chunks else ""))
            if self._parse_failures:
                self.log("注意：有 %d 个源文件无法解析并被跳过，详见详细日志"
                         % len(self._parse_failures), "warn")
        else:
            self.log("未全部完成：已生成的内容保留，失败/待复核条目下次运行会重译",
                     "warn")
        if self.tm_stats.get("scope") != "off" or self.tm_stats.get("hits"):
            self.log("TM-lite：%s，精确复用 %d 条，节省 %s 字符"
                     % ("跨表" if self.tm_stats.get("scope") == "global"
                        else "表内", self.tm_stats.get("hits", 0),
                        fmt_size(self.tm_stats.get("saved_chars", 0))),
                     "dim")
        if self.empty_files:
            self.log("有 %d 个文件未提取到可译文本（前 20 个见详细日志）"
                     % self.empty_files)
        if self.failed_strings:
            self.log("有 %d 条文本翻译失败（已保留原文，详见详细日志）"
                     % self.failed_strings, "warn")
        if self.redundant:
            self.log("以下 ID 在多个文件重复，请人工核对：%s"
                     % ", ".join(self.redundant[:50]))
        self.log("译文目录：%s" % done_dir, "ok")
        return ok

