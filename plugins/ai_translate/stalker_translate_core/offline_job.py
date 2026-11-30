# -*- coding: utf-8 -*-
"""可独立实例化的离线翻译作业：组合单串、文本表、项目与生命周期管线。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter

from . import glossary as _core_glossary
from . import matching as _core_matching
from . import pipeline as _core_pipeline
from . import text as _core_text
from . import xray as _core_xray
from .glossary import (
    GLOSSARY_HINT_STOPWORDS,
    _FREQ_MID_RE,
    _FREQ_NAME_LIMIT,
    _FREQ_NAME_MIN_MID,
    _FREQ_NAME_MIN_TOTAL,
    _FREQ_SCAN_FILE_CAP,
    _FREQ_WORD_RE,
    _SESSION_LIMITS,
    _SESSION_TERM_NOTE,
    session_category,
    session_term_shape,
)
from .job import JobPipeline, StaleOutputError, StaleSourceError, _VersionedGlossary
from .matching import GlossaryIndex
from .pipeline import (
    _RUNTIME_TOKEN_RE,
    _has_translatable_text,
    _id_player_visible,
    _is_model_code_form,
    detect_text_lang,
    has_cjk,
    is_player_facing_label,
    looks_like_code_or_debug,
    looks_like_generated_noise,
    looks_like_hard_protected_file,
    looks_like_identifier_text,
    looks_like_prompt_echo,
    looks_like_proper_text,
    looks_like_technical_text,
    safe_chunk_chars,
)
from .project import ProjectPipeline
from .runtime import capture_stdout
from .single_text import SingleTextPipeline
from .table import TablePipeline
from .xray import looks_like_mojibake, read_encoding_chain

_ATOMIC_REPLACE_LOCK = threading.Lock()
_XML_LANGUAGE_TAGS = {
    "text", "rus", "eng", "ukr", "ger", "deu", "fra", "fre", "spa",
    "pol", "bel", "kaz", "jpn", "chi", "zho", "kor", "ita", "por",
}
_XML_DECL_ENCODING = re.compile(
    rb"<\?xml[^>]*?\bencoding\s*=\s*[\"']([\w.\-]+)", re.I)


class OfflineTranslationJob(SingleTextPipeline, TablePipeline, ProjectPipeline, JobPipeline):
    @property
    def _ctx_hint(self):
        return getattr(self._tls, "ctx", "")

    @_ctx_hint.setter
    def _ctx_hint(self, value):
        self._tls.ctx = value or ""

    @property
    def _style_hint(self):
        return getattr(self._tls, "style", "dialogue")

    @_style_hint.setter
    def _style_hint(self, value):
        self._tls.style = value or "dialogue"

    def __init__(self, parser, server, in_dir, mode, src_lang, tgt_lang,
                 reuse_dir=None, glossary=None, output_anyway=False,
                 force_glossary=True, ctx_size=8192, out_dir=None,
                 log=None, detail=None, progress=None, cancel_event=None,
                 reference_mode=False, copy_reference=True,
                 only_referenced=False, protect_proper=True,
                 preview_reference=False, hard_glossary_keys=None,
                 translate_literals=False, auto_session_terms=False,
                 session_cache_dir=None, tm_lite=True, parallel=1,
                 pending_files=0, freq_names=True, *, termbase=None,
                 data_root="", pipeline_version="", parallel_cap=16,
                 is_writable=None, on_translation=None,
                 tm_min_entries=40, tm_min_ratio=0.08,
                 review_hook=None, qa_policy=None, backup_keep=5):
        self.p = parser
        self.srv = server
        if termbase is None:
            raise ValueError("termbase is required")
        self.termbase = termbase
        self._configured_data_root = data_root
        self._configured_pipeline_version = pipeline_version
        self._writable_fn = is_writable or (lambda _path: True)
        self.tm_min_entries = int(tm_min_entries)
        self.tm_min_ratio = float(tm_min_ratio)
        self.in_dir = in_dir
        self.mode = mode
        self.src_lang = src_lang
        self.tgt = tgt_lang
        self.reuse_dir = reuse_dir
        self._glossary_revision = 0
        self.glossary = _VersionedGlossary(dict(glossary or {}), self)
        self._pipeline_hash_cache = None
        term_layers = self.termbase.load_layers()
        self.gloss_names = set(term_layers["names"])
        # 百科/任务/界面/新闻只做软提示：精确命中才注入，不强制替换。
        self.gloss_soft = set(term_layers.get("reference") or ())
        self.gloss_variants = dict(term_layers["variants"])
        self.gloss_case_sensitive = set(term_layers["case_sensitive"])
        self.gloss_quote_required = set(
            term_layers.get("quote_required") or ())
        # 技术精确表只做整条命中；不进入硬词/提示层。
        for _k, _v in self.termbase.technical().items():
            self.glossary.setdefault(_k, _v)
        self.output_anyway = output_anyway
        self.force_glossary = force_glossary
        self._tls = threading.local()
        self._tls.translation_origin = ""
        self._tls.rule_results = []
        self.dialogue_temp = float(getattr(server, "dialogue_temperature", 0.1))
        self.formal_temp = float(getattr(server, "formal_temperature", 0.1))
        self.label_temp = float(getattr(server, "label_temperature", 0.0))
        self.batch_stats = {"batches": 0, "lines": 0, "failed": 0}
        self.ctx_size = int(ctx_size)
        # ★ 2.0.2：路数上限从写死的 4 放宽到 parallel_cap（与 LlamaServer 同步）。
        self.parallel = max(1, min(parallel_cap, int(parallel)))
        # 多路并发时所有 worker 共享计数/缓存/账本，写操作统一加锁。
        self._stat_lock = threading.Lock()
        self._ledger_lock = threading.RLock()
        # ★ 基础设施故障（引擎未运行/连接失败）必须中止整批，
        # 不得伪装成条目级失败落盘为「保留原文」。任一 worker 触发后，
        # 其它 worker 在检查点看到它就会停下，project.py 据此作废整批。
        self._infra_abort = threading.Event()
        # 闸门重试耗尽后带病落盘的条目（kept_first/kept_source），
        # 必须在终检里点名，不得混入「全部完成」。
        self._needs_review = []
        self._atomic_apply_context = threading.local()
        self._apply_results = {}
        self._provenance_files = {}
        self._user_edited_files = set()
        self.safe_chars = safe_chunk_chars(self.ctx_size)
        self.long_chunks = 0
        # ID 引用层模式：文本正文在 configs/text 的条目里，XML/脚本只放 ID。
        # 这里只更新条目正文、原样复制引用层，不改写任何 <text>ID</text>。
        self.reference_mode = bool(reference_mode)
        self.copy_reference = bool(copy_reference)
        self.only_referenced = bool(only_referenced)
        self.protect_proper = bool(protect_proper)
        self.preview_reference = bool(preview_reference)
        self._table_entries = {}     # 绝对路径 -> {id: entity}
        self._id_files = {}          # id -> [绝对路径, ...]
        # ★ 2.0.2 终检：本次**成功改写过**的文本表（rel 集合）。真正的改写
        #   收口只有 _write_table_changes / _write_table_as_utf8 两个出口，
        #   在那里登记，终检只验这几张（原样复制的不用验 XML 结构）。
        self._audit_tables = set()
        self.filter_trace = []
        self._filter_counts = Counter()
        self._filter_reason = {}
        self.provenance = {}
        self._ref_counts = {}        # id -> 引用次数
        self._ref_files = set()      # 含可解析引用的 XML/脚本
        self._unresolved = {}        # id -> 次数（索引里找不到）
        self._localization = {"language": "", "files": []}
        self._lang_hint = ""
        self.log = log or (lambda *args, **kwargs: None)
        self.detail = detail or (lambda *args, **kwargs: None)
        self.progress = progress or (lambda *args, **kwargs: None)
        self.on_translation = on_translation
        self.review_hook = review_hook
        self.qa_policy = dict(qa_policy or {})
        self.backup_keep = max(0, int(backup_keep))
        self.cancel = cancel_event
        # 自动识别出的「整个 MOD 待翻译文件总数」，用于界面计数显示
        self.pending_files = int(pending_files or 0)
        self.req_count = 0
        self.trans_chars = 0
        # ★ 2.0.3 规则违规遥测：kind -> {hits, retried_ok, fixed,
        #   kept_first, kept_source}。收尾输出「提示词体检」报告，
        #   为提示词迭代提供数据（哪条规则被违反最多）。
        self._audit_stats = {}
        self.redundant = []
        self.failed_strings = 0
        self._parse_failures = []
        self.empty_files = 0
        self._past = set()
        self._reuse_source_hashes = {}
        self._temp_clock = 0
        self.out_dir = out_dir or os.path.join(in_dir, "translated_hy_mt2")
        self._excluded_paths = set()
        self.gloss = self._new_gloss_index()
        # None = 兼容旧 API/测试：所有术语都可用；set = 只在这些硬词上
        # 强制/提示（UI 传入 termbase 的 canon 层 + 用户自定义层）。
        self.gloss_hard = (set(hard_glossary_keys)
                           if hard_glossary_keys is not None else None)
        self.translate_literals = bool(translate_literals)
        self.auto_session_terms = bool(auto_session_terms)
        self.auto_freq_names = bool(freq_names)
        self.freq_names = {}
        self.freq_stats = {"candidates": 0, "cached": 0,
                           "translated": 0, "failed": 0}
        self.session_cache_dir = session_cache_dir or os.path.join(
            self._configured_data_root, "session_terms")
        self.session_keys = set()
        # 会话词条只做提示，不参与“整条精确替换”；否则模型生成的坏译名
        # 会绕过 protect_proper 直接写进术语表。
        self.session_only_keys = set()
        self.session_stats = {}
        self.session_requests = 0
        # TM-lite：高重复批次内精确复用；缓存只在本次任务内存里。
        self.tm_lite = bool(tm_lite)
        self.tm_stats = {"scope": "off", "total": 0, "unique": 0,
                         "ratio": 0.0, "hits": 0, "saved_chars": 0}
        self._tm_cache = {}
        self._tm_global_enabled = False
        self._tm_local_enabled = False
        # 完成账本：记录"每个输入文件的指纹 + 输出大小"，取代"输出文件存在就算
        # 译完"。旧做法在两种真实场景下会静默漏译：①游戏更新给 XML 加了新条目，
        # ②ltx/cfg 上次中断留下半截输出 —— 两者都会被"存在即跳过"永久保留。
        self._ledger_path = None
        self._ledger = {}
        self._invalid_generated_tables = set()
        self._ledger_present = False
        self._ledger_saved = 0.0

    def _log_progress(self, idx, total, rel):
        """每 50 个文件记一条 GUI 进度；逐文件明细不再进界面日志。

        实测日志：6122 个文件时逐文件 log 产生近 5000 行、局部 3000 行/秒，
        而界面每条日志整块重绘 400 行 —— 主线程被占满，窗口像卡死。
        明细保留在运行日志里（detail），界面只留可读的进度。
        """
        if idx == 1 or idx == total or idx % 50 == 0:
            self.log("进度 %d/%d（%.0f%%）：%s"
                     % (idx, total, 100.0 * idx / max(total, 1), rel))

    def _inc_failed(self, n=1):
        """线程安全的失败条目计数（9 路并发下裸 += 会丢失更新）。"""
        with self._stat_lock:
            self.failed_strings += n

    def _cancelled(self):
        # ★ 2.0.30 修复：基础设施故障（另一路引擎断线）与用户取消
        # 等价——所有既有取消检查点（条目循环、文件边界、写盘前）自动
        # 生效，在途 worker 不会在引擎已死后继续翻译/写盘。
        if self._infra_abort.is_set():
            return True
        return self.cancel is not None and self.cancel.is_set()

    def _parse(self, fn, *args, strict=False):
        """调用 vendor 解析器，并把它的 print 诊断转进详细日志。

        解析器会逐文件打印"用了哪个编码解码"—— 那正是编码猜错时唯一的
        线索，而 GUI 子系统下 stdout 为 None，不接过来就等于没有。

        同时记录单文件解析耗时：vendor 的 cfgxml 正则曾在一类 <texture>
        文件上灾难性回溯，一卡就是几十秒且持有 GIL（整个窗口无响应）。
        修好后仍保留这条"慢文件"证据，下次换别的语料再遇到就能直接定位。
        """
        t0 = time.time()
        with capture_stdout() as cap:
            result = fn(*args)
        elapsed = time.time() - t0
        for line in cap.lines():
            self.detail("  " + line)
            # vendor 解析器把 XML 解析失败吞掉后只 print 诊断并返回空表。
            # 源表按既有产品语义“跳过坏文件”，但必须留下可见告警；
            # 终检阶段（strict=True）则升级为异常计入 bad_parse。
            if "is not a parsable xml" in line:
                name = os.path.basename(str(args[0])) if args else "?"
                if strict:
                    raise ValueError("XML 无法解析：%s" % name)
                failures = getattr(self, "_parse_failures", None)
                if failures is None:
                    failures = []
                    self._parse_failures = failures
                failures.append(name)
        if elapsed >= 2.0:
            name = os.path.basename(str(args[0])) if args else "?"
            self.detail("  解析耗时 %.1f 秒：%s" % (elapsed, name))
            if elapsed >= 10.0:
                self.log("解析耗时异常（%.0f 秒）：%s；如再次出现请反馈该文件"
                         % (elapsed, name), "warn")
        return result

    def _translate_text(self, text, lang, glossary_hits=None, extra_sys=None,
                        context=None, style="dialogue", temperature=None):
        return self.srv.translate(
            text, lang, self.tgt, glossary_hits=glossary_hits,
            extra_sys=extra_sys, context=context, style=style,
            temperature=temperature)

    def _provider_is_running(self):
        checker = getattr(self.srv, "is_running", None)
        return bool(checker()) if checker else True

    def _translate_batch_text(self, lines, lang, glossary_hits=None,
                              temperature=None):
        return self.srv.translate_batch(
            lines, lang, self.tgt, glossary_hits=glossary_hits,
            temperature=temperature)

    def _termbase_lookup(self, text):
        return self.termbase.lookup(text)

    def _termbase_exact_translation(self, text):
        return self.termbase.exact_translation(text)

    def _partial_glossary_translation(self, text, rel=None):
        return self.termbase.partial_translation(text, rel)

    def _record_filter_decision(self, rel, eid, decision, reason):
        with self._stat_lock:
            self._filter_counts[reason] += 1
            self._filter_reason[(rel, eid)] = reason
            if len(self.filter_trace) < 20000:
                self.filter_trace.append({"file": rel, "id": eid,
                                          "decision": decision, "reason": reason})

    def _filter_decision(self, rel, eid, src, lang):
        """table/project 共用的有序筛选链；返回 (action, value, reason)。"""
        protected = looks_like_hard_protected_file(rel)
        if self.tgt == lang or self._looks_like_target(src):
            return "keep", src, "target_language"
        if protected and self.protect_proper:
            return "skip", src, "protected_file"
        exact = src.strip()
        if (exact in self.glossary
                and (exact not in self.session_only_keys
                     or is_player_facing_label(rel, src))):
            lead = src[:len(src) - len(src.lstrip())]
            trail = src[len(src.rstrip()):]
            return "exact", lead + self.glossary[exact] + trail, "glossary_exact"
        if not _has_translatable_text(src):
            return "skip", src, "no_translatable_text"
        runtime_payload = _RUNTIME_TOKEN_RE.sub("", src).strip()
        runtime_text = bool(_RUNTIME_TOKEN_RE.search(src)
                            and _has_translatable_text(runtime_payload)
                            and not looks_like_technical_text(runtime_payload))
        if looks_like_code_or_debug(rel, src) and not runtime_text:
            model_exact = (self._termbase_exact_translation(src)
                           if exact not in self.glossary and not protected
                           and _is_model_code_form(rel, src) else None)
            if model_exact is not None and model_exact != src:
                return "exact", model_exact, "model_code_exact"
            return "skip", src, "code_or_debug"
        if not protected:
            term_exact = (self._termbase_exact_translation(src)
                          if exact not in self.glossary else None)
            if term_exact is not None and term_exact != src:
                return "exact", term_exact, "termbase_exact"
            pattern = (_core_text.pattern_translate(
                src, self._termbase_exact_translation)
                if exact not in self.glossary else None)
            if pattern is not None and pattern != src:
                return "exact", pattern, "pattern_exact"
        if (looks_like_generated_noise(rel, src)
                or looks_like_technical_text(src)
                or (looks_like_identifier_text(src)
                    and not runtime_text
                    and not is_player_facing_label(rel, src)
                    and not _id_player_visible(eid))):
            return "skip", src, "noise_technical_identifier"
        if self.only_referenced and eid not in self._ref_counts:
            return "skip", src, "unreferenced"
        if self.protect_proper and looks_like_proper_text(rel, src):
            partial = (self._partial_glossary_translation(src, rel)
                       if exact not in self.glossary else None)
            if partial is not None and partial != src:
                return "exact", partial, "proper_partial"
            return "skip", src, "proper_protected"
        return "translate", src, "model_translation"

    def _record_provenance(self, rel, eid, src, out, origin="model", lang="",
                           fingerprint=None):
        if not eid or src is None or out is None or src == out:
            return
        source_hash = hashlib.sha1(str(src).encode("utf-8"), usedforsecurity=False).hexdigest()
        output_hash = hashlib.sha1(str(out).encode("utf-8"), usedforsecurity=False).hexdigest()
        terms = [key for _start, _end, key in self._glossary_spans(str(src))]
        if origin == "model":
            origin = getattr(self._tls, "translation_origin", "") or "model"
        reason = self._filter_reason.get((rel, eid), "")
        if origin == "tm_lite":
            reason = "tm_lite_exact"
        glossary_hash = self._glossary_fingerprint(force=True)
        entry = {
            "source_sha1": source_hash, "output_sha1": output_hash,
            "origin": origin,
            "reason": reason,
            "terms": terms[:32],
            "term_values": self._term_snapshot(str(src)),
            "rules": list(getattr(self._tls, "rule_results", ()))[:32],
            "model": getattr(self.srv, "model_id", ""),
            "pipeline": self._configured_pipeline_version,
            "pipeline_fingerprint": self._pipeline_version(),
            "fingerprint": fingerprint or self._entry_fingerprint(str(src), lang),
            "source_lang": lang,
            "target_lang": self.tgt,
            "prompt_sha1": self._prompt_snapshot(),
            "core": self._core_fingerprint(),
            "qa_policy": self._qa_policy_snapshot(),
            "glossary_sha1": glossary_hash,
        }
        with self._stat_lock:
            self.provenance["%s::%s" % (rel.replace("\\", "/"), eid)] = entry

    def _save_provenance(self, done_dir):
        if not self.provenance and not self._provenance_files \
                and not self._user_edited_files:
            return
        path = os.path.join(done_dir, ".ai_translate_provenance.json")
        previous = {}
        previous_files = {}
        previous_pipeline = ""
        try:
            with open(path, "r", encoding="utf-8") as handle:
                old = json.load(handle)
            if isinstance(old, dict) and isinstance(old.get("entries"), dict):
                previous = old["entries"]
                previous_files = old.get("files", {}) if isinstance(
                    old.get("files"), dict) else {}
                previous_pipeline = old.get("pipeline", "")
        except (OSError, ValueError):
            pass
        for key, value in previous.items():
            if isinstance(value, dict):
                self.provenance.setdefault(key.replace("\\", "/"), value)
        for key, value in previous_files.items():
            if isinstance(value, dict):
                self._provenance_files.setdefault(key.replace("\\", "/"), value)
        current_keys = set(self.provenance)
        previous_keys = set(previous)
        common = current_keys & previous_keys
        changes = {
            "added": len(current_keys - previous_keys),
            "removed": len(previous_keys - current_keys),
            "changed": sum(self.provenance[key] != previous[key] for key in common),
        }
        samples = {
            "added": sorted(current_keys - previous_keys)[:50],
            "removed": sorted(previous_keys - current_keys)[:50],
            "changed": sorted(key for key in common
                              if self.provenance[key] != previous[key])[:50],
        }
        payload = {"_format": "ai-translate-provenance/1",
                   "pipeline": self._pipeline_version(),
                   "previous_pipeline": previous_pipeline,
                   "changes": changes, "change_samples": samples,
                   "entries": self.provenance,
                   "files": self._provenance_files,
                   "user_edited_files": sorted(self._user_edited_files)}
        try:
            self._write_atomic(path, lambda tmp: self._write_json_file(tmp, payload))
        except OSError:
            self.log("条目来源记录写入失败（不影响译文，但无法审计）", "warn")

    @staticmethod
    def _write_json_file(path, payload):
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def _xml_roundtrip_text(text):
        return re.sub(r"&(?!#\d+;|#x[0-9A-Fa-f]+;|[A-Za-z_][\w.-]*;)",
                      "&amp;", text)

    @staticmethod
    def _xml_roundtrip_signature(element, language_content=False):
        attrs = tuple(sorted(element.attrib.items()))
        is_language = (not language_content
                       and str(element.tag).lower() in _XML_LANGUAGE_TAGS)
        text = "" if is_language else (element.text or "")
        tail = " ".join((element.tail or "").split())
        if element.tag is ET.Comment:
            return ("comment", element.text or "", tail)
        children = tuple(OfflineTranslationJob._xml_roundtrip_signature(
            child, language_content or is_language) for child in element)
        return (element.tag, attrs, text, children, tail)

    @staticmethod
    def _newline_signature(raw):
        return (b"\r\n" in raw,
                re.search(rb"(?<!\r)\n", raw) is not None,
                re.search(rb"\r(?!\n)", raw) is not None)

    def _verify_table_roundtrip(self, full, out_path, rel):
        with open(full, "rb") as handle:
            source_raw = handle.read()
        with open(out_path, "rb") as handle:
            output_raw = handle.read()
        source_text = source_raw.decode(read_encoding_chain(full)[0])
        output_text = output_raw.decode(read_encoding_chain(out_path)[0])

        # ★ 源继承非法 XML：源表本身就不合法（裸 &、控制字符等）时，
        # 严格解析源必然失败。这属于上游数据问题，不是本次输出回归。
        # 此时改用 tolerant 事件签名比较：只拦「产物相对源新增」的非法
        # token，绝不把源有的缺陷误判为本次翻译写坏。
        source_parse_error = None
        try:
            source_xml = ET.fromstring(self._xml_roundtrip_text(source_text),
                                       parser=ET.XMLParser(
                                           target=ET.TreeBuilder(insert_comments=True)))
        except Exception as exc:
            source_parse_error = str(exc)
            source_xml = None
        try:
            output_xml = ET.fromstring(self._xml_roundtrip_text(output_text),
                                       parser=ET.XMLParser(
                                           target=ET.TreeBuilder(insert_comments=True)))
        except Exception as exc:
            # 源合法但产物解析失败 → 真回归，BLOCK
            if source_parse_error is None:
                return ["%s（round-trip 解析失败：%s）"
                        % (rel, str(exc)[:60])]
            # 源与产物都不合法 → 源继承，仍需检查是否新增非法 token
            output_xml = None
        if source_xml is not None and output_xml is not None:
            if (self._xml_roundtrip_signature(source_xml)
                    != self._xml_roundtrip_signature(output_xml)):
                return ["%s（XML 属性、注释或结构变化）" % rel]
        elif source_parse_error is not None and output_xml is None:
            # 两侧都不可严格解析：比较「清理非法字符后」的裸 & 计数，
            # 产物新增非法 token 才算回归。
            raw_amp = len(re.findall(r"&(?!#\d+;|#x[0-9A-Fa-f]+;|[A-Za-z_][\w.-]*;)",
                                     source_text))
            out_amp = len(re.findall(r"&(?!#\d+;|#x[0-9A-Fa-f]+;|[A-Za-z_][\w.-]*;)",
                                     output_text))
            if out_amp > raw_amp:
                return ["%s（源继承非法 XML 但产物新增 %d 处裸 &）"
                        % (rel, out_amp - raw_amp)]
            # 其余情况：源继承，放行（记录为 WARN 由上层决定）
        try:
            source = self._parse(self.p.parse_xray_text_xml, full,
                                 read_encoding_chain(full), strict=True)
            output = self._parse(self.p.parse_xray_text_xml, out_path,
                                 read_encoding_chain(out_path), strict=True)
        except Exception as exc:
            return ["%s（round-trip 条目解析失败：%s）" % (rel, str(exc)[:60])]
        source_ids = [ent.id for ent in source or []]
        output_ids = [ent.id for ent in output or []]
        issues = []
        if len(source_ids) != len(set(source_ids)):
            issues.append("%s（源表存在重复 ID）" % rel)
        if len(output_ids) != len(set(output_ids)):
            issues.append("%s（重复 ID）" % rel)
        missing = set(source_ids) - set(output_ids)
        extra = set(output_ids) - set(source_ids)
        if missing:
            issues.append("%s（round-trip 缺 %d 个 ID）" % (rel, len(missing)))
        if extra:
            issues.append("%s（round-trip 多 %d 个 ID）" % (rel, len(extra)))
        elif source_ids != output_ids:
            issues.append("%s（ID 顺序变化）" % rel)
        # 结构签名比较已在上面做（含源继承非法 XML 的降级分支）；
        # 这里仅当两侧都成功解析时兜底，避免 source_xml=None 再比一次。
        if (source_xml is not None and output_xml is not None
                and self._xml_roundtrip_signature(source_xml)
                != self._xml_roundtrip_signature(output_xml)):
            issues.append("%s（XML 属性、注释或结构变化）" % rel)
        if source_raw.startswith(b"\xef\xbb\xbf") != output_raw.startswith(b"\xef\xbb\xbf"):
            issues.append("%s（BOM 未保持）" % rel)
        source_newlines = self._newline_signature(source_raw)
        output_newlines = self._newline_signature(output_raw)
        if any(source_newlines) and source_newlines != output_newlines:
            issues.append("%s（换行风格未保持）" % rel)
        if read_encoding_chain(out_path)[0] not in _core_xray._ENC_UTF8:
            issues.append("%s（输出不是 UTF-8）" % rel)
        declaration = _XML_DECL_ENCODING.search(output_raw[:2048])
        if not declaration or declaration.group(1).lower() not in (b"utf-8", b"utf8"):
            issues.append("%s（XML 编码声明不是 utf-8）" % rel)
        return issues

    def _data_root(self):
        return self._configured_data_root

    def _is_writable(self, path):
        return self._writable_fn(path)

    def _pipeline_version(self):
        key = (
            self._configured_pipeline_version, self._glossary_revision,
            str(getattr(self.srv, "model_id", "")), self._prompt_snapshot(),
            json.dumps(getattr(self.srv, "sampling", {}) or {},
                       ensure_ascii=False, sort_keys=True, default=str),
            self.src_lang, self.tgt, self._qa_policy_snapshot(),
        )
        if self._pipeline_hash_cache is None \
                or getattr(self, "_pipeline_hash_cache_key", None) != key:
            payload = self._pipeline_components()
            blob = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                              separators=(",", ":"), default=str)
            digest = hashlib.sha1(blob.encode("utf-8"), usedforsecurity=False).hexdigest()
            self._pipeline_hash_cache = self._configured_pipeline_version + ":" + digest
            self._pipeline_hash_cache_key = key
        return self._pipeline_hash_cache

    def _cut_text(self, text):
        return self.p.cutTextWithSeparator(text)

    def _warn_mojibake(self, rel, samples):
        """单字节解码结果疑似乱码时告警（不自动改判，交人工决定）。"""
        for text in samples:
            if looks_like_mojibake(text):
                self.log("⚠ %s 疑为编码误判（乱码特征）：请用「编码转换」页"
                         "统一转成 UTF-8 后再翻译，否则译文不可用" % rel, "warn")
                return

    def _read_existing(self, path):
        """递归读取目录内全部文本 XML 的已有译文（复用/断点）。"""
        reuse = {}
        for root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fn in files:
                if not fn.lower().endswith(".xml"):
                    continue
                full = os.path.join(root, fn)
                try:
                    ents = self.p.parse_xray_text_xml(
                        full, read_encoding_chain(full))
                except Exception as e:
                    self.detail("  复用文件跳过：%s（%s: %s）"
                                % (fn, type(e).__name__, e))
                    continue
                for ent in ents:
                    rec = self.p.getRecommendLangText(ent, self.tgt)[1]
                    if rec:
                        reuse[ent.id] = rec
                        _lang, src = self._pick_source(ent)
                        self._reuse_source_hashes[ent.id] = hashlib.sha1(
                            str(src).encode("utf-8"),
                            usedforsecurity=False).hexdigest()
        return reuse

    def _looks_like_target(self, text):
        """目标语言为中文时，汉字占**正文**比例高即认为已经是中文。

        不能把 `$level`、`%s`、`$$T1$$` 里的拉丁字母算进分母：实测
        `$level $kill_seen_z，如同一个潜行者...` 的汉字占比会被压到 0.3
        以下，已汉化条目被再次送翻，模型把变量名也译成 `$地点`。
        先剔除占位符、XML 标签，再按剩下的字母计算。
        """
        if self.tgt != "chs":
            return False
        clean = _RUNTIME_TOKEN_RE.sub("", text or "")
        clean = re.sub(r"<[^>]+>", "", clean)
        letters = [c for c in clean if c.isalpha()]
        if not letters:
            return False
        han = sum(1 for c in letters if "\u4e00" <= c <= "\u9fff")
        # 0.1 而不是 0.3：`测试Taurus Raging Bull左轮手枪` 这类“中文 + 品牌”
        # 已经是译文，0.3 会把品牌名那点拉丁字母算成“不是中文”，又翻一遍。
        return han / len(letters) > 0.1

    def _new_gloss_index(self):
        if not self.glossary:
            return None
        return GlossaryIndex(
            self.glossary, case_sensitive=self.gloss_case_sensitive,
            variants=self.gloss_variants)

    def _span_context_ok(self, text, start, end, key):
        return _core_matching.span_context_ok(
            text, start, end, key, self.gloss_quote_required)

    @staticmethod
    def _inside_quotes(text, start, end):
        return _core_matching.inside_quotes(text, start, end)

    def _glossary_hits(self, text):
        return _core_matching.glossary_hits(
            text, self.gloss, self.gloss_hard, self.gloss_names,
            self.gloss_soft, self.session_keys, self.gloss_quote_required)

    def _glossary_spans(self, text):
        return _core_matching.glossary_spans(
            text, self.gloss, self.gloss_hard, self.gloss_quote_required)

    @staticmethod
    def _tm_norm(text):
        return _core_text.tm_norm(text)

    def _tm_key(self, text, lang):
        return _core_text.tm_key(text, lang, self._tm_norm)

    def _tm_measure(self, values):
        return _core_text.tm_measure(values, self._tm_norm)

    def _tm_should_enable(self, stats):
        return _core_text.tm_should_enable(
            stats, self.tm_lite, self.tm_min_entries, self.tm_min_ratio)

    def _tm_enable_global(self, values):
        """任务级门控：重复率高才跨表复用；否则完全走原路径。"""
        if not self.tm_lite:
            return False
        stats = self._tm_measure(values)
        self.tm_stats.update(stats)
        if self._tm_should_enable(stats):
            self._tm_global_enabled = True
            self.tm_stats["scope"] = "global"
            self.log("TM-lite：本批重复率 %.1f%%（%d/%d），启用跨表精确复用"
                     % (stats["ratio"] * 100, stats["unique"],
                        stats["total"]), "dim")
            return True
        self.log("TM-lite：未启用（重复率 %.1f%%，门槛 %.0f%%；"
                 "不改变翻译路径）"
                 % (stats["ratio"] * 100, self.tm_min_ratio * 100), "dim")
        return False

    def _tm_enable_table(self, values, rel):
        """表级门控：任务级没启用时，只在高重复表内复用。"""
        self._tm_local_enabled = False
        if not self.tm_lite or self._tm_global_enabled:
            return
        stats = self._tm_measure(values)
        if not self._tm_should_enable(stats):
            return
        self._tm_local_enabled = True
        self._tm_cache = {}
        self.tm_stats.update(stats)
        self.tm_stats["scope"] = "table"
        self.log("TM-lite：%s 重复率 %.1f%%（%d/%d），表内精确复用"
                 % (rel, stats["ratio"] * 100, stats["unique"],
                    stats["total"]), "dim")

    def _tm_lookup(self, text, lang):
        if not (self._tm_global_enabled or self._tm_local_enabled):
            return None
        return self._tm_cache.get(self._tm_key(text, lang))

    def _tm_store(self, text, lang, out):
        if not (self._tm_global_enabled or self._tm_local_enabled):
            return
        src = self._tm_norm(text)
        if len(src) < 4 or not out or out == text:
            return
        if self.tgt == "chs" and not has_cjk(out):
            return
        self._tm_cache.setdefault(self._tm_key(text, lang), out)

    def _temp_for_style(self):
        return _core_pipeline.temp_for_style(
            self._style_hint, self.dialogue_temp,
            formal_temp=self.formal_temp, label_temp=self.label_temp)

    def _rule_hit(self, kind, outcome):
        """规则违规遥测：kind=规则名，outcome=retried_ok/fixed/
        kept_first/kept_source。线程安全（复用 _stat_lock）。

        ★ 2.0.30 修复：kept_first/kept_source 表示闸门重试耗尽后
        「带病落盘」（保留首译/保留原文）。以前只进体检统计，终检完全
        不点名。现在记录进 needs_review 并在任务收尾显式告警，供人工复核。

        注意：不计入 failed_strings——「保留首译」在很多正常场景（术语
        收敛、合理短应答）是正确行为，计为失败会误伤任务成功判定。
        真正的硬失败仍由各闸门自己 failed_strings += 1 处理。
        """
        with self._stat_lock:
            s = self._audit_stats.setdefault(kind, {})
            s["hits"] = s.get("hits", 0) + 1
            s[outcome] = s.get(outcome, 0) + 1
            if outcome in ("kept_first", "kept_source"):
                self._needs_review.append(
                    {"rule": kind, "outcome": outcome})
            results = getattr(self._tls, "rule_results", None)
            if results is not None and len(results) < 32:
                results.append({"rule": kind, "outcome": outcome})

    def _audit_report(self):
        """任务收尾的「提示词体检」：按触发次数排序点名最高频违规规则。
        零违规只落明细日志（GUI 日志风暴防线，T29），有违规才上界面。"""
        if not self._audit_stats:
            self.detail("提示词体检：全部规则零违规，内置提示词与规则约束有效")
            return
        ranked = sorted(self._audit_stats.items(),
                        key=lambda kv: -kv[1].get("hits", 0))
        labels = (("retried_ok", "重试成功"), ("fixed", "自动修复"),
                  ("kept_first", "保留首译"), ("kept_source", "保留原文"))
        parts = []
        for kind, s in ranked:
            bits = ["%d 次" % s.get("hits", 0)]
            bits += ["%s %d" % (lab, s[oc]) for oc, lab in labels
                     if s.get(oc)]
            parts.append("%s（%s）" % (kind, " / ".join(bits)))
        self.log("提示词体检：" + "；".join(parts))
        self.log("最需要关注的规则：%s（触发最多，优先迭代）" % ranked[0][0],
                 "warn")
        if self._needs_review:
            counts = Counter(x["rule"] for x in self._needs_review)
            top = ", ".join("%s×%d" % (k, n)
                            for k, n in counts.most_common(8))
            self.log("带病落盘（闸门重试耗尽，保留首译/原文）共 %d 条：%s；"
                     "这些条目不得视为完成，需人工复核或换模型重译"
                     % (len(self._needs_review), top), "err")

    @staticmethod
    def _inline_term_value(text, start, end, value):
        return _core_matching.inline_term_value(text, start, end, value)

    def _repair_residual_source_terms(self, src, out):
        return _core_matching.repair_residual_source_terms(
            src, out, self.gloss, self.glossary, self.gloss_hard,
            self.gloss_quote_required, self.detail)

    def _repair_residual_latin_names(self, src, out):
        return _core_matching.repair_residual_latin_names(
            src, out, self.gloss, self.glossary, self.gloss_names, self.detail)

    def _repair_known_semantic_terms(self, src, out, lang=""):
        return _core_pipeline.repair_known_semantic_terms(src, out, lang)

    def _enforce_preferred_terms(self, src, out):
        return _core_matching.enforce_preferred_terms(
            src, out, self.gloss, self.glossary, self.gloss_hard,
            self.gloss_quote_required, self.termbase.load_layers().get("details"),
            self.detail)

    def _session_tables(self):
        """当前 MOD 的文本表（兼容 configs/text 与 config/text 两种布局）。"""
        for root, _dirs, files in self._pruned_walk():
            for fn in files:
                if not fn.lower().endswith(".xml"):
                    continue
                rel = os.path.relpath(os.path.join(root, fn), self.in_dir)
                low = rel.lower().replace(os.sep, "/")
                if not (low.startswith("configs/text/")
                        or low.startswith("config/text/")):
                    continue
                if "sgtat_auto_texts" in low or "/___" in low:
                    continue
                yield rel, os.path.join(root, fn)

    def _session_candidates(self):
        """抽取名字型候选；返回 {lower: (source, category, lang, rel, id)}。"""
        core = {k.lower() for k in self.glossary}
        stop = set(GLOSSARY_HINT_STOPWORDS) | {
            "нет", "да", "все", "всё", "это", "так", "там", "тут", "очень",
            "можно", "нужно", "надо", "есть", "был", "была", "были",
        }
        cand = {}
        self._session_core_hits = set()
        for rel, full in self._session_tables():
            if self._cancelled():
                return cand
            try:
                ents = self._parse(self.p.parse_xray_text_xml, full,
                                   read_encoding_chain(full))
            except Exception:
                continue
            for ent in ents:
                cat = session_category(rel, ent.id)
                if not cat:
                    continue
                lang, src = self._pick_source(ent)
                if not src or has_cjk(src):
                    continue
                bare = session_term_shape(src, cat)
                if not bare:
                    continue
                low = bare.lower()
                if low in core:
                    # 核心词已在通用库；只把它登记为“本次 MOD 见过”，
                    # 让对话里也能作为软提示，不重新翻译、不硬替换。
                    self._session_core_hits.add(bare)
                    continue
                if (low in stop
                        or looks_like_code_or_debug(rel, bare)
                        or looks_like_identifier_text(bare)):
                    continue
                if low not in cand:
                    cand[low] = (bare, cat,
                                 detect_text_lang(bare) or lang or "rus",
                                 rel, ent.id)
        order = {"人物与军衔": 0, "阵营与组织": 1, "地点与区域": 2,
                 "变异生物": 3, "物品·武器·装备·神器": 4,
                 "成就·称号·属性标签": 5}
        rows = sorted(cand.values(),
                      key=lambda x: (order.get(x[1], 9), len(x[0]), x[0]))
        kept = {}
        used = {k: 0 for k in _SESSION_LIMITS}
        for src, cat, lang, rel, eid in rows:
            if used.get(cat, 0) >= _SESSION_LIMITS.get(cat, 0):
                continue
            used[cat] += 1
            kept[src.lower()] = (src, cat, lang, rel, eid)
        return kept

    @staticmethod
    def _clean_term_line(line):
        return _core_glossary.clean_term_line(line)

    def _translate_session_batch(self, terms, lang):
        """批量翻译名词；行数不符时返回空，交回单条重试。"""
        self.session_requests += 1
        try:
            out = self._translate_text(
                "\n".join(terms), lang,
                extra_sys=_SESSION_TERM_NOTE)
        except Exception:
            return {}
        lines = [self._clean_term_line(x) for x in (out or "").splitlines()
                 if x.strip()]
        if len(lines) != len(terms):
            return {}
        result = {}
        for src, dst in zip(terms, lines):
            if (dst and dst != src and has_cjk(dst)
                    and not looks_like_prompt_echo(dst) and len(dst) <= 60):
                result[src] = dst
        return result

    def _build_session_glossary(self):
        """扫描当前 MOD，补齐名字型术语；缓存只在本机，不随包。"""
        if not self.srv or not self._provider_is_running():
            return
        cand = self._session_candidates()
        if not cand:
            self.session_keys = set(getattr(self, "_session_core_hits", set()))
            self.session_stats = {"candidates": 0, "cached": 0,
                                  "translated": 0, "failed": 0}
            return
        raw = "\n".join("%s|%s|%s" % (v[3], v[4], v[0])
                        for v in sorted(cand.values()))
        fp = hashlib.sha1((raw + "\n" + self._pipeline_version()).encode(
            "utf-8", "replace"), usedforsecurity=False).hexdigest()
        cache_path = os.path.join(self.session_cache_dir, fp + ".json")
        cached = {}
        try:
            data = json.load(open(cache_path, encoding="utf-8"))
            if isinstance(data.get("terms"), dict):
                cached = {str(k): str(v) for k, v in data["terms"].items()}
        except Exception:
            cached = {}
        cache_low = {k.lower(): v for k, v in cached.items()}
        translated = {}
        missing = [(v[0], v[2]) for low, v in cand.items()
                   if low not in cache_low]
        by_lang = {}
        for src, lang in missing:
            by_lang.setdefault(lang, []).append(src)
        for lang, items in by_lang.items():
            for i in range(0, len(items), 20):
                batch = items[i:i + 20]
                got = self._translate_session_batch(batch, lang)
                translated.update(got)
                for src in batch:
                    if src in got:
                        continue
                    self.session_requests += 1
                    try:
                        out = self._translate_text(
                            src, lang,
                            extra_sys=_SESSION_TERM_NOTE)
                    except Exception:
                        continue
                    dst = self._clean_term_line(out)
                    if (dst and dst != src and has_cjk(dst)
                            and not looks_like_prompt_echo(dst)
                            and len(dst) <= 60):
                        translated[src] = dst
        merged = dict(cached)
        merged.update(translated)
        self.session_keys = set(merged) | set(
            getattr(self, "_session_core_hits", set()))
        self.session_only_keys = set(merged)
        for src, dst in merged.items():
            self.glossary[src] = dst
        if self.gloss_hard is not None:
            self.gloss_hard |= set(merged)
        self._glossary_revision += 1
        self._pipeline_hash_cache = None
        self.gloss = self._new_gloss_index()
        try:
            os.makedirs(self.session_cache_dir, exist_ok=True)
            tmp = cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"_format": "ai-translate-session-terms/1",
                           "fingerprint": fp, "terms": merged},
                          f, ensure_ascii=False, indent=1, sort_keys=True)
            os.replace(tmp, cache_path)
        except OSError:
            pass
        self.session_stats = {
            "candidates": len(cand),
            "cached": len(cache_low),
            "translated": len(translated),
            "failed": max(0, len(missing) - len(translated)),
        }
        self.log("会话词表：候选 %d 条，缓存 %d，新译 %d，失败 %d（本机缓存，不随包）"
                 % (self.session_stats["candidates"],
                    self.session_stats["cached"],
                    self.session_stats["translated"],
                    self.session_stats["failed"]), "dim")

    def _build_freq_names(self):
        """★ 2.0.3 高频专名定译：全文扫描正文高频词，复用会话词表的
        批量定译与本机缓存管线，结果并入**软提示层**（术语提示只在语义
        相符时采用），收敛自造译名的跨文件漂移。"""
        if not self.srv or not self._provider_is_running():
            return
        total, mid, lang_of = {}, {}, {}
        scanned = 0
        for rel, full in self._collect_text_targets():
            if self._cancelled():
                return
            if scanned >= _FREQ_SCAN_FILE_CAP:
                break
            scanned += 1
            try:
                ents = self._parse(self.p.parse_xray_text_xml, full,
                                   read_encoding_chain(full))
            except Exception:
                continue
            for ent in ents:
                lang, src = self._pick_source(ent)
                if not src or has_cjk(src):
                    continue
                for w in _FREQ_WORD_RE.findall(src):
                    lang_of.setdefault(w, lang)
                    total[w] = total.get(w, 0) + 1
                for w in _FREQ_MID_RE.findall(src):
                    mid[w] = mid.get(w, 0) + 1
        stop = GLOSSARY_HINT_STOPWORDS
        cand = []
        for w, n in total.items():
            if n < _FREQ_NAME_MIN_TOTAL or mid.get(w, 0) < _FREQ_NAME_MIN_MID:
                continue
            if len(w) <= 3 or w.lower() in stop or w in self.glossary:
                continue
            cand.append((n, w))
        cand.sort(reverse=True)
        cand = [w for _n, w in cand[:_FREQ_NAME_LIMIT]]
        self.freq_stats = {"candidates": len(cand), "cached": 0,
                           "translated": 0, "failed": 0}
        if not cand:
            self.freq_names = {}
            return
        raw = "\n".join("%s|%s" % (lang_of.get(w, self.src_lang), w)
                        for w in cand)
        fp = hashlib.sha1(
            ("freq/1/" + raw).encode("utf-8", "replace"),
            usedforsecurity=False).hexdigest()
        cache_path = os.path.join(self.session_cache_dir,
                                  "freq_" + fp + ".json")
        cached = {}
        try:
            data = json.load(open(cache_path, encoding="utf-8"))
            if isinstance(data.get("terms"), dict):
                cached = {str(k): str(v) for k, v in data["terms"].items()}
        except Exception:
            cached = {}
        cache_low = {k.lower(): v for k, v in cached.items()}
        self.freq_stats["cached"] = len(cache_low)
        translated = {}
        missing = [(w, lang_of.get(w, self.src_lang)) for w in cand
                   if w.lower() not in cache_low]
        by_lang = {}
        for w, lang in missing:
            by_lang.setdefault(lang, []).append(w)
        for lang, items in by_lang.items():
            for i in range(0, len(items), 20):
                batch = items[i:i + 20]
                got = self._translate_session_batch(batch, lang)
                translated.update(got)
                for w in batch:
                    if w in got:
                        continue
                    self.session_requests += 1
                    try:
                        out = self._translate_text(
                            w, lang,
                            extra_sys=_SESSION_TERM_NOTE)
                    except Exception:
                        continue
                    dst = self._clean_term_line(out)
                    if (dst and dst != w and has_cjk(dst)
                            and not looks_like_prompt_echo(dst)
                            and len(dst) <= 60):
                        translated[w] = dst
        merged = dict(cached)
        merged.update(translated)
        self.freq_stats["translated"] = len(translated)
        self.freq_stats["failed"] = max(0, len(missing) - len(translated))
        self.freq_names = merged
        self.glossary.update(merged)
        self.gloss_soft |= set(merged)
        self._glossary_revision += 1
        self._pipeline_hash_cache = None
        self.gloss = self._new_gloss_index()
        try:
            os.makedirs(self.session_cache_dir, exist_ok=True)
            tmp = cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"_format": "ai-translate-freq-names/1",
                           "fingerprint": fp, "terms": merged},
                          f, ensure_ascii=False, indent=1, sort_keys=True)
            os.replace(tmp, cache_path)
        except OSError:
            pass
        self.log("高频专名定译：候选 %d，缓存 %d，新译 %d（软提示层）"
                 % (self.freq_stats["candidates"],
                    self.freq_stats["cached"],
                    self.freq_stats["translated"]), "dim")

    def _write_atomic(self, out_path, writer):
        """先写同目录唯一临时文件再替换，避免并发作业互相覆盖。"""
        parent = os.path.dirname(out_path) or "."
        os.makedirs(parent, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".ait_", suffix=".tmp", dir=parent)
        os.close(fd)
        try:
            writer(tmp)
            # Windows 并发替换同一目标时可能互相拒绝访问；临时文件仍并行写。
            with _ATOMIC_REPLACE_LOCK:
                context = getattr(self._atomic_apply_context, "value", None)
                if context is not None:
                    source_path = context.get("source_path")
                    source_hash = context.get("source_sha256", "")
                    if source_path and source_hash \
                            and self._capture_file_source_snapshot(source_path)["sha256"] != source_hash:
                        raise StaleSourceError("source changed before apply")
                    expected = context.get("expected_output_sha256", "")
                    current = self._capture_file_source_snapshot(out_path)["sha256"]
                    if current != expected:
                        raise StaleOutputError("output changed before apply")
                    if current and current == self._capture_file_source_snapshot(tmp)["sha256"]:
                        return False
                    backup = self._create_backup(
                        out_path, context.get("rel", ""),
                        context.get("source_sha256", ""))
                    context["result"]["backup_path"] = backup
                os.replace(tmp, out_path)
                return True
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    @staticmethod
    def _looks_like_ref_value(value):
        return _core_xray.looks_like_ref_value(value)

    @staticmethod
    def _entry_style(rel, src):
        return _core_pipeline.entry_style(rel, src)

    def _scene_context(self, metas, idx):
        return _core_pipeline.scene_context(metas, idx)

    def _parse_numbered_batch(self, out, n):
        return _core_pipeline.parse_numbered_batch(out, n)

    @staticmethod
    def _patch_table_text(text, eid, lang, new_text):
        return _core_xray.patch_table_text(text, eid, lang, new_text)

    @staticmethod


    @staticmethod
    def _merge_generated_extract(target, source):
        return _core_xray.merge_generated_extract(target, source)
