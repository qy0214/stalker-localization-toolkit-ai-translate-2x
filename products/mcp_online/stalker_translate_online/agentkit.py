# -*- coding: utf-8 -*-
"""对话 AI 薄工具：plan / extract / merge / preview / review / polish / validate。

sid（源文哈希前 8 位）用于跨轮寻址，64 位请求键只留在内部批次账本。
preview 只读；review 只持久化审批；polish 只应用已批准且仍新鲜的确定性清理。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from stalker_translate_core.pipeline import (
    clean_injected_bullets,
    clean_translation_output,
    find_glue_residue,
    missing_big_numbers,
    missing_model_tokens,
    normalize_cn_punctuation,
    runtime_tokens_match,
)

from .security import SecurityError, allowed_path, output_path
from .service import quality_issues
from .xray import scan_text_file, write_text_file

NL_MARK = "\\n"  # TSV 内的换行占位，merge 端还原
DIALOG_MODE_LIMIT_UNIQUE = 3000
DIALOG_MODE_HARD_UNIQUE = 20000
RECEIPT_STATES = ("applied", "rejected", "pending", "skipped", "stale",
                  "user_protected")
_SID_RE = re.compile(r"^[0-9a-f]{8}$")


def sid_for(sources: list[str]) -> str:
    joined = "|||".join(str(s) for s in sources)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:8]


def _stable_id(*parts: Any, length: int = 16) -> str:
    blob = json.dumps([str(p) for p in parts], ensure_ascii=False,
                      separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:length]


def esc(text: str) -> str:
    return str(text).replace("\r\n", "\n").replace("\n", NL_MARK).replace("\t", " ")


def unesc(text: str) -> str:
    return text.replace(NL_MARK, "\n")


def _counts(receipts: list[dict[str, Any]], field: str = "state") -> dict[str, int]:
    counts = {state: 0 for state in RECEIPT_STATES}
    for receipt in receipts:
        state = receipt.get(field)
        if state in counts:
            counts[state] += 1
    return counts


def _review_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = {state: 0 for state in (*RECEIPT_STATES, "approved")}
    for item in items:
        status = item.get("status")
        if status in counts:
            counts[status] += 1
    return counts


def _receipt(item_id: str, state: str, reason: str = "", **extra: Any) -> dict:
    if state not in RECEIPT_STATES:
        raise ValueError("非法回执状态：%s" % state)
    return {"id": item_id, "state": state, "reason": reason, **extra}


def _deterministic_cleanup(source: str, current: str) -> tuple[str, list[str]]:
    """只做核心已有的确定性修复，不调用模型、不改写措辞。"""
    text = current
    rules: list[str] = []
    text, changed = clean_injected_bullets(source, text)
    if changed:
        rules.append("remove_injected_bullets")
    cleaned = clean_translation_output(text)
    if cleaned != text:
        text = cleaned
        rules.append("dedupe_function_words")
    cleaned, changed = normalize_cn_punctuation(text)
    if changed:
        text = cleaned
        rules.append("normalize_cn_punctuation")
    return text, rules


def _hard_gate_issues(source: str, proposed: str,
                      target_lang: str) -> list[dict[str, str]]:
    issues = [{"code": issue.code, "message": issue.message}
              for issue in quality_issues(source, proposed, target_lang)]
    if not runtime_tokens_match(source, proposed):
        issues.append({"code": "runtime_token_mismatch",
                       "message": "运行占位符序列不一致"})
    numbers = missing_big_numbers(source, proposed)
    if numbers:
        issues.append({"code": "number_fidelity",
                       "message": "缺失关键数字：%s" % ", ".join(numbers[:3])})
    models = missing_model_tokens(source, proposed)
    if models:
        issues.append({"code": "model_fidelity",
                       "message": "缺失型号令牌：%s" % ", ".join(models[:3])})
    glue = find_glue_residue(proposed)
    if glue:
        issues.append({"code": "glue_residue",
                       "message": "疑似粘连：%s" % ", ".join(glue)})
    return issues


class AgentKit:
    def __init__(self, jobs, cfg):
        self.jobs = jobs
        self.cfg = cfg
        self._state_lock = threading.RLock()

    # ── 内部：收集、持久化与安全读取 ────────────────────────────────
    def _collect_unique(self, input_dir: str, output_dir: str | None,
                        source_lang: str, target_lang: str) -> dict[str, Any]:
        result = self.jobs.collect_pending(input_dir, output_dir,
                                           source_lang, target_lang)
        uniques: dict[str, dict[str, Any]] = {}
        for item in result["items"]:
            srcs = [str(s) for s in (item.get("sources") or [])]
            joined = "|||".join(srcs)
            rec = uniques.get(joined)
            if rec is None:
                hints: dict[str, str] = {}
                for k, v in (item.get("hint") or []):
                    hints[str(k)] = str(v)
                uniques[joined] = {
                    "sid": sid_for(srcs), "kind": item.get("kind", "single"),
                    "sources": srcs, "keys": [item["key"]],
                    "hint": hints,
                }
            else:
                rec["keys"].append(item["key"])
        rows = sorted(uniques.values(),
                      key=lambda r: (-len(r["keys"]),
                                     0 if r["kind"] == "single" else 1,
                                     -max(len(s) for s in r["sources"])))
        result["uniques"] = rows
        return result

    def kit_dir(self) -> Path:
        return Path(self.cfg.cache_path) / "kit"

    def _state_path(self) -> Path:
        return self.kit_dir() / "batch_state.json"

    def _load_state(self) -> dict[str, Any]:
        path = self._state_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"version": 1, "batches": {}, "reviews": {}}
        except (OSError, ValueError) as exc:
            raise ValueError("批次状态文件损坏：%s" % path) from exc
        if not isinstance(data, dict):
            raise ValueError("批次状态文件顶层必须是对象")
        data.setdefault("version", 1)
        data.setdefault("batches", {})
        data.setdefault("reviews", {})
        return data

    def _save_state(self, state: dict[str, Any]) -> None:
        path = self._state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with self._state_lock:
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2,
                                      sort_keys=True), encoding="utf-8")
            tmp.replace(path)

    def _update_state(self, update) -> dict[str, Any]:
        with self._state_lock:
            state = self._load_state()
            result = update(state)
            self._save_state(state)
            return result

    def _batch_key(self, input_dir: str, output_dir: str | None,
                   source_lang: str, target_lang: str) -> tuple[str, Path]:
        root = allowed_path(input_dir, self.cfg, require_dir=True)
        out = output_path(output_dir or root / "translated_online_mcp", root,
                          self.cfg)
        key = _stable_id(root, out, source_lang, target_lang)
        return key, out

    def _read_text(self, value: str) -> str:
        if value == "-":
            import sys
            limit = max(1, int(self.cfg.max_file_bytes))
            raw = sys.stdin.read(limit + 1)
            if len(raw.encode("utf-8")) > limit:
                raise ValueError("输入超过大小限制")
            return raw
        path = allowed_path(value, self.cfg)
        if not path.is_file():
            raise ValueError("文件不存在：%s" % value)
        if path.name.lower() in {
                ".env", "config.json", "credentials.json", "id_rsa",
                "id_ed25519"} or path.suffix.lower() in {".pem", ".key"}:
            raise SecurityError("拒绝读取敏感文件：%s" % path.name)
        if path.stat().st_size > self.cfg.max_file_bytes:
            raise ValueError("文件超过大小限制")
        return path.read_text(encoding="utf-8-sig")

    @staticmethod
    def _source_fingerprint(rec: dict[str, Any]) -> str:
        return _stable_id(rec.get("kind"), rec.get("sources") or [])

    # ── plan：全链收集第一遍 + 报价 ──────────────────────────────────
    def plan(self, input_dir: str, output_dir: str | None = None,
             source_lang: str = "auto", target_lang: str = "chs") -> dict:
        base = self._collect_unique(input_dir, output_dir, source_lang,
                                    target_lang)
        uniques = base["uniques"]
        pending_chars = sum(len(s) for r in uniques for s in r["sources"])
        total_keys = sum(len(r["keys"]) for r in uniques)
        n = max(1, len(uniques))
        mode = "dialog"
        if len(uniques) > DIALOG_MODE_HARD_UNIQUE:
            mode = "engine_required"
        elif len(uniques) > DIALOG_MODE_LIMIT_UNIQUE:
            mode = "engine_recommended"
        return {
            "output_dir": base["output_dir"],
            "unique_sentences": len(uniques),
            "pending_keys": total_keys,
            "pending_chars": pending_chars,
            "avg_keys_per_sentence": round(total_keys / n, 2),
            "dialog_batches_at_200": (len(uniques) + 199) // 200,
            "mode": mode,
            "note": ("对话技能适用" if mode == "dialog" else
                     "超界：主体请走引擎轨（mcp_online translate_project "
                     "配 API/本地引擎），本技能只做尾巴精修"),
            "state": base["state"],
        }

    # ── extract：紧凑 TSV + 跨轮批次快照 ─────────────────────────────
    def extract(self, input_dir: str, chunk: int = 200, part: int = 1,
                output_dir: str | None = None, source_lang: str = "auto",
                target_lang: str = "chs") -> dict:
        base = self._collect_unique(input_dir, output_dir, source_lang,
                                    target_lang)
        uniques = base["uniques"]
        chunk = max(1, min(int(chunk), 1000))
        part = max(1, int(part))
        sel = uniques[(part - 1) * chunk: part * chunk]
        kit = self.kit_dir()
        kit.mkdir(parents=True, exist_ok=True)
        batch_file = kit / ("batch_%03d.tsv" % part)
        lines = ["# sid<TAB>源文(\\n为换行占位)<TAB>术语提示  |  作答写"
                 " sid<TAB>译文 的 tsv 交 merge"]
        for rec in sel:
            hint = "|".join("%s→%s" % (k, v)
                            for k, v in list(rec["hint"].items())[:8])
            if rec["kind"] == "batch":
                for idx, src in enumerate(rec["sources"], 1):
                    lines.append("%s#%d\t%s\t%s" % (rec["sid"], idx,
                                                    esc(src), hint if idx == 1
                                                    else ""))
            else:
                lines.append("%s\t%s\t%s" % (rec["sid"], esc(rec["sources"][0]),
                                             hint))
        batch_file.write_text("\n".join(lines) + "\n", encoding="utf-8",
                              newline="\n")
        batch_key, _out = self._batch_key(input_dir, output_dir, source_lang,
                                          target_lang)
        snapshot = {
            "part": part, "chunk": chunk, "batch_file": str(batch_file),
            "updated_at": time.time(),
            "items": {rec["sid"]: {
                "sid": rec["sid"], "kind": rec["kind"],
                "sources": rec["sources"], "keys": rec["keys"],
                "source_fingerprint": self._source_fingerprint(rec),
                "status": "pending",
            } for rec in sel},
        }

        def update(state):
            state["batches"][batch_key] = snapshot
        self._update_state(update)
        total_batches = (len(uniques) + chunk - 1) // chunk if uniques else 0
        return {
            "batch_file": str(batch_file),
            "part": part, "of": total_batches,
            "rows": len(sel), "unique_remaining_total": len(uniques),
            "state": base["state"],
        }

    # ── merge：逐项回执 + 全键展开 + 填充遍 ─────────────────────────
    def merge(self, input_dir: str, answers_file: str,
              output_dir: str | None = None, source_lang: str = "auto",
              target_lang: str = "chs") -> dict:
        return self.merge_answers(input_dir, answers_file, output_dir,
                                  source_lang, target_lang)

    def merge_answers(self, input_dir: str, answers_file: str,
                      output_dir: str | None = None, source_lang: str = "auto",
                      target_lang: str = "chs") -> dict:
        answers_raw = self._read_text(answers_file)
        base = self._collect_unique(input_dir, output_dir, source_lang,
                                    target_lang)
        by_sid = {rec["sid"]: rec for rec in base["uniques"]}
        batch_key, out = self._batch_key(input_dir, output_dir, source_lang,
                                         target_lang)
        state = self._load_state()
        extracted = state.get("batches", {}).get(batch_key, {}).get("items", {})
        parsed = self._parse_answers(answers_raw)
        store = self.jobs.service.get_store()
        protection = self.jobs.output_items(input_dir, str(out))["items"]
        protected_sources = {item.get("source") for item in protection
                             if item.get("status") == "user_protected"}
        current_sources = {item.get("source") for item in protection
                           if item.get("source")}
        receipts: dict[str, dict[str, Any]] = {}
        accepted: set[str] = set()

        # 上一批已提取但本轮消失的句子：已回答=skipped，否则=stale。
        for sid, old in extracted.items():
            if sid in by_sid:
                continue
            answered = (bool(store.answer_for(old.get("kind", "single"),
                                              old.get("sources") or []))
                        or any(store.answer(key) is not None
                               for key in old.get("keys") or []))
            sources_current = all(src in current_sources
                                  for src in old.get("sources") or [])
            if any(src in protected_sources for src in old.get("sources") or []):
                receipts[sid] = _receipt(sid, "user_protected",
                                         "protected_output")
            elif not sources_current:
                receipts[sid] = _receipt(sid, "stale", "source_changed_or_removed")
            else:
                receipts[sid] = _receipt(
                    sid, "skipped" if answered else "stale",
                    "already_answered" if answered else "not_in_current_batch")

        for sid, rec in by_sid.items():
            old = extracted.get(sid)
            if any(src in protected_sources for src in rec["sources"]):
                receipts[sid] = _receipt(sid, "user_protected",
                                         "protected_output", sid=sid)
                continue
            if old and old.get("source_fingerprint") != self._source_fingerprint(rec):
                receipts[sid] = _receipt(sid, "stale", "source_changed", sid=sid)
                continue
            answer = parsed.get(sid)
            if answer is None:
                receipts[sid] = _receipt(sid, "pending", "not_answered", sid=sid)
                continue
            if answer["errors"]:
                receipts[sid] = _receipt(sid, "rejected",
                                         answer["errors"][0], sid=sid)
                continue
            parts = answer["parts"]
            if rec["kind"] == "batch":
                # 与旧协议一致：缺少的组行回填源文，最终仍由 core 硬门禁决定。
                ordered = [str(parts.get(i, ""))
                           for i in range(1, len(rec["sources"]) + 1)]
            else:
                if not answer["texts"]:
                    receipts[sid] = _receipt(sid, "rejected",
                                             "missing_translation", sid=sid)
                    continue
                # 与旧协议一致：同一 sid 重复交回时采用最后一行。
                ordered = [answer["texts"][-1]]
            payload = self._payload_for(rec, ordered)
            if not payload.strip() or payload.strip() == str(rec["sources"][0]).strip():
                receipts[sid] = _receipt(sid, "rejected", "empty_or_echo", sid=sid)
                continue
            if self._apply_sid(rec, ordered):
                accepted.add(sid)
                receipts[sid] = _receipt(sid, "applied", "answer_accepted", sid=sid)
            else:
                receipts[sid] = _receipt(sid, "rejected", "empty_or_echo", sid=sid)

        for sid in parsed:
            if sid in receipts or sid in by_sid:
                continue
            old = extracted.get(sid)
            if old:
                receipts[sid] = _receipt(sid, "stale", "not_in_current_batch")
            else:
                item_id = sid if _SID_RE.match(sid) else _stable_id("answer", sid)
                receipts[item_id] = _receipt(item_id, "skipped", "unknown_sid")

        if accepted:
            self._fill(input_dir, output_dir, source_lang, target_lang)
        summary = self._collect_unique(input_dir, output_dir, source_lang,
                                       target_lang)
        remaining_sids = {rec["sid"] for rec in summary["uniques"]}
        for sid in accepted:
            if sid in remaining_sids:
                receipts[sid] = _receipt(sid, "rejected", "hard_gate_rejected",
                                         sid=sid)
        receipt_list = [receipts[key] for key in sorted(receipts)]
        counts = _counts(receipt_list)
        applied_sids = {r["id"] for r in receipt_list if r["state"] == "applied"}
        batch = state.setdefault("batches", {}).setdefault(batch_key, {
            "items": extracted, "part": 1, "chunk": 0,
        })
        batch["items"] = extracted
        batch["merge"] = {"updated_at": time.time(),
                          "receipts": {r["id"]: r for r in receipt_list},
                          "counts": counts}
        self._save_state(state)
        return {
            "sentences_applied": counts["applied"],
            "keys_answered": len(applied_sids),
            "unique_remaining": len(summary["uniques"]),
            "output_dir": summary["output_dir"], "state": summary["state"],
            "receipts": receipt_list, "counts": counts,
            "note": "未作答/被闸门拒收的句子仍在下一批 extract 中",
        }

    @staticmethod
    def _parse_answers(raw: str) -> dict[str, dict[str, Any]]:
        parsed: dict[str, dict[str, Any]] = {}
        for line_no, line in enumerate(raw.splitlines(), 1):
            line = line.rstrip("\r")
            if not line.strip() or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 2:
                parts = line.split(None, 1)
            if len(parts) < 2:
                sid = _stable_id("malformed", line_no, line)
                parsed[sid] = {"parts": {}, "texts": [],
                               "errors": ["malformed_row_%d" % line_no]}
                continue
            sid_raw, text = parts[0].strip(), unesc(parts[1].strip())
            answer = parsed.setdefault(sid_raw, {"parts": {}, "texts": [],
                                                 "errors": []})
            if "#" in sid_raw:
                sid, _, idx_s = sid_raw.partition("#")
                try:
                    idx = int(idx_s)
                    if idx < 1:
                        raise ValueError
                except ValueError:
                    answer["errors"].append("invalid_batch_index")
                    continue
                answer["parts"][idx] = text
            else:
                answer["texts"].append(text)
                answer["parts"][1] = text
        return parsed

    @staticmethod
    def _payload_for(rec: dict[str, Any], parts: list[str]) -> str:
        sources = [str(s) for s in rec["sources"]]
        if rec["kind"] == "batch":
            lines = [(parts[i] if i < len(parts) else "")
                     for i in range(len(sources))]
            return "\n".join("[%d] %s" % (i + 1, (lines[i] or sources[i]))
                             for i in range(len(sources)))
        return str(parts[0]) if parts else ""

    def _apply_sid(self, rec: dict[str, Any], parts: list[str]) -> int:
        store = self.jobs.service.get_store()
        sources = [str(s) for s in rec["sources"]]
        payload = self._payload_for(rec, parts)
        if rec["kind"] != "batch":
            sources = sources[:1]
        if not payload.strip() or payload.strip() == str(sources[0]).strip():
            return 0
        for key in rec["keys"]:
            store.set_answer(key, payload, sources)
        return 1

    def _fill(self, input_dir, output_dir, source_lang, target_lang) -> dict:
        return self._collect_unique(input_dir, output_dir, source_lang,
                                    target_lang)

    # ── preview / review / polish：批准后才落盘的确定性精修 ───────────
    def _review_snapshot(self, input_dir: str, output_dir: str | None,
                         source_lang: str, target_lang: str
                         ) -> tuple[str, Path, dict[str, Any], dict[str, dict]]:
        batch_key, out = self._batch_key(input_dir, output_dir, source_lang,
                                         target_lang)
        state = self._load_state()
        previous = state.get("reviews", {}).get(batch_key, {}).get("items", {})
        base = self.jobs.output_items(input_dir, str(out))
        records: dict[str, dict[str, Any]] = {}
        for raw in base["items"]:
            source_id = str(raw.get("source_id") or "")
            item_id = _stable_id("polish", raw.get("file"), source_id,
                                 raw.get("source"))
            source = str(raw.get("source") or "")
            current = str(raw.get("current") or "")
            proposed, rules = _deterministic_cleanup(source, current)
            proposal_hash = _stable_id(source, current, proposed, rules)
            old = previous.get(item_id)
            status = "pending"
            reason = str(raw.get("reason") or "")
            if raw.get("status") == "user_protected":
                status, reason = "user_protected", reason or "protected_output"
            elif raw.get("status") == "stale":
                status, reason = "stale", reason or "output_changed"
            elif not rules or proposed == current or current.strip() == source.strip():
                status, reason = "skipped", "no_cleanup_needed"
            else:
                gate_issues = _hard_gate_issues(source, proposed, target_lang)
                if gate_issues:
                    status, reason = "rejected", "hard_gate_rejected"
                elif old and old.get("applied_proposal_sha256") == proposal_hash:
                    status, reason = "skipped", "already_applied"
                elif old and (
                        old.get("proposal_sha256") != proposal_hash
                        or old.get("file_sha256") != raw.get("file_sha256")
                        or old.get("source_sha256") != raw.get("source_sha256")):
                    status, reason = "stale", "proposal_or_baseline_changed"
                elif old and old.get("decision") in ("approved", "rejected"):
                    status = "approved" if old["decision"] == "approved" else "rejected"
            records[item_id] = {
                "id": item_id, "sid": sid_for([source]),
                "file": raw.get("file", ""), "source_id": source_id,
                "source": source, "current": current, "proposed": proposed,
                "rules": rules, "status": status, "reason": reason,
                "decision": (old.get("decision", "pending") if old else "pending"),
                "proposal_sha256": proposal_hash,
                "file_sha256": raw.get("file_sha256", ""),
                "source_sha256": raw.get("source_sha256", ""),
                "gate_issues": (_hard_gate_issues(source, proposed, target_lang)
                                if rules and proposed != current else []),
            }
            if old and old.get("applied_proposal_sha256"):
                records[item_id]["applied_proposal_sha256"] = old["applied_proposal_sha256"]
        return batch_key, out, base, records

    @staticmethod
    def _public_review(record: dict[str, Any]) -> dict[str, Any]:
        keys = ("id", "sid", "file", "source_id", "source", "current",
                "proposed", "rules", "status", "decision", "reason",
                "proposal_sha256", "gate_issues")
        return {key: record.get(key) for key in keys}

    def preview(self, input_dir: str, output_dir: str | None = None,
                source_lang: str = "auto", target_lang: str = "chs",
                limit: int | None = None) -> dict:
        """只读展示逐条清理提案；不写项目、缓存或审批状态。"""
        batch_key, out, _base, records = self._review_snapshot(
            input_dir, output_dir, source_lang, target_lang)
        ordered = sorted(records.values(), key=lambda r: (r["file"], r["source_id"]))
        if limit is not None:
            ordered = ordered[:max(0, int(limit))]
        public = [self._public_review(record) for record in ordered]
        return {"input_dir": str(allowed_path(input_dir, self.cfg,
                                              require_dir=True)),
                "output_dir": str(out), "read_only": True,
                "items": public, "counts": _review_counts(public),
                "proposals": sum(1 for r in public if r["rules"]),
                "state_file": str(self._state_path())}

    @staticmethod
    def _normalize_decisions(decisions: Any) -> list[dict[str, str]]:
        if decisions is None:
            return []
        if isinstance(decisions, (str, Path)):
            decisions = [decisions]
        result: list[dict[str, str]] = []
        for decision in decisions:
            if isinstance(decision, dict):
                result.append({"id": str(decision.get("id") or decision.get("sid") or ""),
                               "decision": str(decision.get("decision") or "")})
            else:
                result.append({"id": str(decision), "decision": "approve"})
        return result

    def _decision_rows(self, decisions: Any, decisions_file: str | None,
                       approve: list[str], reject: list[str]) -> list[dict[str, str]]:
        rows = self._normalize_decisions(decisions)
        rows.extend({"id": item_id, "decision": "approve"} for item_id in approve)
        rows.extend({"id": item_id, "decision": "reject"} for item_id in reject)
        if decisions_file:
            raw = self._read_text(decisions_file)
            try:
                data = json.loads(raw)
            except ValueError:
                data = [{"id": line.split("\t", 1)[0],
                         "decision": line.split("\t", 1)[1].strip()}
                        for line in raw.splitlines()
                        if line.strip() and not line.startswith("#") and "\t" in line]
            if isinstance(data, dict) and "id" in data:
                rows.extend(self._normalize_decisions([data]))
            elif isinstance(data, dict):
                rows.extend({"id": str(key), "decision": str(value)}
                            for key, value in data.items())
            elif isinstance(data, list):
                rows.extend(self._normalize_decisions(data))
            else:
                raise ValueError("决策文件必须是 JSON 对象/数组或 TSV")
        normalized: list[dict[str, str]] = []
        for row in rows:
            item_id, decision = row["id"].strip(), row["decision"].strip().lower()
            if not item_id or decision not in ("approve", "approved", "reject",
                                               "rejected"):
                raise ValueError("决策必须是 approve/reject，且必须带 id 或 sid")
            normalized.append({"id": item_id,
                               "decision": "approved" if decision.startswith("approve")
                               else "rejected"})
        return normalized

    def review(self, input_dir: str, decisions: Any = None,
               output_dir: str | None = None, source_lang: str = "auto",
               target_lang: str = "chs", decisions_file: str | None = None,
               approve: list[str] | None = None,
               reject: list[str] | None = None) -> dict:
        """记录审批/拒绝；绝不调用模型或改写输出文件。"""
        rows = self._decision_rows(decisions, decisions_file, approve or [],
                                   reject or [])
        batch_key, out, _base, current = self._review_snapshot(
            input_dir, output_dir, source_lang, target_lang)

        def update(state):
            reviews = state.setdefault("reviews", {})
            stored = reviews.setdefault(batch_key, {"items": {}})["items"]
            # 已消失的审批项保留为 stale，供后续 polish 明确报告。
            for item_id, old in stored.items():
                if item_id not in current and old.get("decision") == "approved":
                    stored[item_id] = {**old, "status": "stale",
                                       "reason": "reviewed_item_missing"}
            for item_id, record in current.items():
                old = stored.get(item_id)
                if old and record["status"] == "skipped" \
                        and old.get("applied_proposal_sha256"):
                    stored[item_id] = record
                elif record["status"] != "stale" or not old:
                    stored[item_id] = record
                else:
                    stored[item_id] = old
            by_id = {item_id: [item_id] for item_id in stored}
            by_sid: dict[str, list[str]] = {}
            for item_id, record in stored.items():
                by_sid.setdefault(str(record.get("sid") or ""), []).append(item_id)
            recorded = 0
            for row in rows:
                matches = by_id.get(row["id"])
                if not matches:
                    matches = by_sid.get(row["id"], [])
                if len(matches) != 1:
                    raise ValueError("审批 ID 不存在或有歧义：%s" % row["id"])
                record = dict(current.get(matches[0]) or stored[matches[0]])
                stored[matches[0]] = record
                record["decision"] = row["decision"]
                if record["status"] not in ("user_protected", "skipped"):
                    record["status"] = ("approved" if row["decision"] == "approved"
                                        else "rejected")
                    record["reason"] = ("review_approved" if row["decision"] == "approved"
                                        else "review_rejected")
                recorded += 1
            reviews[batch_key] = {"items": stored, "updated_at": time.time()}
            return stored, recorded

        stored, recorded = self._update_state(update)
        public = [self._public_review(record) for record in stored.values()]
        public.sort(key=lambda r: (r["file"], r["source_id"]))
        return {"output_dir": str(out), "items": public,
                "counts": _review_counts(public), "recorded": recorded,
                "state_file": str(self._state_path())}

    @staticmethod
    def _atomic_bytes(path: Path, payload: bytes) -> None:
        tmp = path.with_name(path.name + ".polish.tmp")
        tmp.write_bytes(payload)
        tmp.replace(path)

    def polish(self, input_dir: str, output_dir: str | None = None,
               source_lang: str = "auto", target_lang: str = "chs") -> dict:
        """仅应用仍新鲜且已批准的确定性清理，随后重跑项目硬门禁。"""
        batch_key, out, _base, current = self._review_snapshot(
            input_dir, output_dir, source_lang, target_lang)
        state = self._load_state()
        stored = state.get("reviews", {}).get(batch_key, {}).get("items", {})
        receipts: dict[str, dict[str, Any]] = {}
        eligible: list[dict[str, Any]] = []
        for item_id, record in stored.items():
            fresh = current.get(item_id)
            if not fresh:
                if record.get("decision") == "approved":
                    receipts[item_id] = _receipt(item_id, "stale",
                                                 "reviewed_item_missing")
                continue
            if fresh["status"] == "user_protected":
                receipts[item_id] = _receipt(item_id, "user_protected",
                                             fresh["reason"])
            elif fresh["status"] == "stale":
                receipts[item_id] = _receipt(item_id, "stale", fresh["reason"])
            elif fresh["status"] == "skipped":
                receipts[item_id] = _receipt(item_id, "skipped", fresh["reason"])
            elif fresh["status"] == "rejected":
                receipts[item_id] = _receipt(item_id, "rejected", fresh["reason"])
            elif fresh.get("decision") == "rejected":
                receipts[item_id] = _receipt(item_id, "rejected", "review_rejected")
            elif fresh.get("decision") != "approved":
                receipts[item_id] = _receipt(item_id, "pending", "not_approved")
            else:
                eligible.append(fresh)
        for item_id, record in current.items():
            if item_id not in stored and item_id not in receipts:
                receipts[item_id] = _receipt(item_id, record["status"]
                                             if record["status"] in RECEIPT_STATES
                                             else "pending", record["reason"])

        by_file: dict[str, list[dict[str, Any]]] = {}
        for record in eligible:
            by_file.setdefault(record["file"], []).append(record)
        ledger_updates: dict[str, str] = {}
        for rel, records in sorted(by_file.items()):
            path = out / rel
            try:
                if sha256_file(path) != records[0]["file_sha256"]:
                    raise OSError("baseline changed")
            except OSError:
                for record in records:
                    receipts[record["id"]] = _receipt(record["id"], "stale",
                                                      "file_changed_before_write")
                continue
            original = path.read_bytes()
            scanned = scan_text_file(path)
            if scanned is None:
                for record in records:
                    receipts[record["id"]] = _receipt(record["id"], "rejected",
                                                      "parse_failed")
                continue
            by_source_id = {entry.source_id: entry for entry in scanned.entries}
            replacements: dict[int, str] = {}
            failed: list[dict[str, Any]] = []
            for record in records:
                entry = by_source_id.get(record["source_id"])
                if entry is None or entry.source != record["current"]:
                    failed.append(record)
                    continue
                replacements[entry.start] = record["proposed"]
            if failed:
                for record in failed:
                    receipts[record["id"]] = _receipt(record["id"], "stale",
                                                      "item_changed_before_write")
                records = [record for record in records if record not in failed]
            if not records:
                continue
            try:
                write_text_file(scanned, replacements)
            except OSError:
                for record in records:
                    receipts[record["id"]] = _receipt(record["id"], "rejected",
                                                      "write_failed")
                continue
            verified = scan_text_file(path)
            verified_map = ({entry.source_id: entry for entry in verified.entries}
                            if verified else {})
            bad = [record for record in records
                   if not verified_map.get(record["source_id"])
                   or verified_map[record["source_id"]].source != record["proposed"]
                   or _hard_gate_issues(record["source"], record["proposed"],
                                        target_lang)]
            if bad:
                self._atomic_bytes(path, original)
                bad_ids = {record["id"] for record in bad}
                for record in records:
                    receipts[record["id"]] = _receipt(
                        record["id"], "rejected" if record["id"] in bad_ids
                        else "stale", "post_write_gate_failed")
                continue
            new_hash = sha256_file(path)
            ledger_updates[rel] = records[0]["file_sha256"]
            for record in records:
                receipts[record["id"]] = _receipt(record["id"], "applied",
                                                  "deterministic_cleanup")
                record["status"] = "skipped"
                record["reason"] = "already_applied"
                record["current"] = record["proposed"]
                record["file_sha256"] = new_hash
                record["applied_proposal_sha256"] = record["proposal_sha256"]
                stored[record["id"]] = record

        refreshed = self.jobs.refresh_output_ledger(input_dir, str(out),
                                                    ledger_updates)
        state.setdefault("reviews", {})[batch_key] = {
            "items": stored, "updated_at": time.time()}
        self._save_state(state)
        receipt_list = [receipts[key] for key in sorted(receipts)]
        counts = _counts(receipt_list)
        validation = self.jobs.validate(input_dir, str(out))
        return {"output_dir": str(out), "receipts": receipt_list,
                "counts": counts, "polished": counts["applied"],
                "ledger_refreshed": refreshed,
                "hard_gates_ok": bool(validation.get("ok")),
                "validation": validation,
                "state_file": str(self._state_path())}


# 本地原子哈希读取；与 core assets.sha256_file 语义一致。
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
