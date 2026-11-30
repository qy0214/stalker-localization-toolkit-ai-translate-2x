# -*- coding: utf-8 -*-
"""0.3.0 知识技能薄工具测试：plan/extract/merge + BatchStore 折叠。"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "products/mcp_online"))
sys.path.insert(0, str(ROOT / "core"))

from stalker_translate_core import GlossaryIndex, TokenUsage  # noqa: E402
from stalker_translate_online.agentkit import AgentKit, sid_for  # noqa: E402
from stalker_translate_online.config import Config  # noqa: E402
from stalker_translate_online.jobs import JobManager  # noqa: E402
from stalker_translate_online.service import TranslationService  # noqa: E402


class RaisingProvider:
    """任何 chat 调用都视为违规：三命令全程零 HTTP。"""
    name = "fake"
    model = "fake-model"

    def __init__(self):
        self.calls = 0

    def chat(self, messages, max_tokens=None, temperature=None):
        self.calls += 1
        raise AssertionError("对话技能流程不应发起 HTTP 请求")

    def health(self):
        return {"ok": True, "models": []}


class AgentKitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ait_kit_")
        self.root = Path(self.tmp.name)
        self.mod = self.root / "mod"
        (self.mod / "text").mkdir(parents=True)
        (self.mod / "text" / "st_zz.xml").write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n<string_table>\n'
            '<string id="zz1"><eng>Zorbland quux beacon %d.</eng></string>\n'
            '<string id="zz2"><eng>Flarp device calibrated.</eng></string>\n'
            '</string_table>\n', encoding="utf-8")
        self.provider = RaisingProvider()
        self.cfg = Config(model="fake", allowed_roots=[str(self.root)],
                          cache_dir=str(self.root / "cache"),
                          audit_dir=str(self.root / "audit"), rpm=0, tpm=0)
        self.service = TranslationService(
            self.cfg, self.provider, GlossaryIndex.from_mapping({}), "assets-zz")
        self.jobs = JobManager(self.cfg, self.service)
        self.kit = AgentKit(self.jobs, self.cfg)

    def tearDown(self):
        self.service.close()
        self.tmp.cleanup()

    @staticmethod
    def _sha(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _seed_tracked_output(self, first: str, second: str) -> Path:
        """模拟账本已登记、但仍有确定性清理空间的机器产物。"""
        out = self.mod / "translated_online_mcp"
        (out / "text").mkdir(parents=True, exist_ok=True)
        dest = out / "text" / "st_zz.xml"
        dest.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n<string_table>\n'
            '<string id="zz1"><eng>%s</eng></string>\n'
            '<string id="zz2"><eng>%s</eng></string>\n'
            '</string_table>\n' % (first, second), encoding="utf-8")
        src = self.mod / "text" / "st_zz.xml"
        (out / ".ai_translate_done.json").write_text(json.dumps({
            "text/st_zz.xml": {"in_hash": self._sha(src),
                               "out_hash": self._sha(dest)}
        }), encoding="utf-8")
        return dest

    def test_plan_quotes_without_http(self):
        report = self.kit.plan(str(self.mod))
        self.assertEqual(self.provider.calls, 0)
        self.assertGreaterEqual(report["unique_sentences"], 1)
        self.assertIn(report["mode"], ("dialog", "engine_recommended",
                                       "engine_required"))
        self.assertNotRegex(json.dumps(report, ensure_ascii=False),
                            r"[0-9a-f]{64}", "报价里不出现 64 位请求键")

    def test_extract_tsv_compact_without_hex_keys(self):
        ex = self.kit.extract(str(self.mod), chunk=200, part=1)
        batch = Path(ex["batch_file"])
        self.assertTrue(batch.is_file())
        self.assertEqual(self.provider.calls, 0)
        body = batch.read_text(encoding="utf-8")
        self.assertFalse(re.search(r"[0-9a-f]{64}", body),
                         "批次文件禁止泄露 64 位请求键")
        rows = [l for l in body.splitlines() if l and not l.startswith("#")]
        self.assertEqual(len(rows), ex["rows"])
        for row in rows:
            sid = row.split("\t")[0].split("#")[0]
            self.assertRegex(sid, r"^[0-9a-f]{8}$")

    def test_merge_rejects_outside_oversized_and_sensitive_files(self):
        outside = self.root.parent / (self.root.name + "_outside.tsv")
        outside.write_text("abc\t译文\n", encoding="utf-8")
        try:
            with self.assertRaises(PermissionError):
                self.kit.merge(str(self.mod), str(outside))
        finally:
            outside.unlink(missing_ok=True)
        oversized = self.root / "large.tsv"
        oversized.write_bytes(b"x" * (self.cfg.max_file_bytes + 1))
        with self.assertRaises(ValueError):
            self.kit.merge(str(self.mod), str(oversized))
        sensitive = self.root / "config.json"
        sensitive.write_text("{}", encoding="utf-8")
        with self.assertRaises(PermissionError):
            self.kit.merge(str(self.mod), str(sensitive))

    def test_merge_lands_and_next_extract_shrinks(self):
        ex = self.kit.extract(str(self.mod), chunk=200, part=1)
        rows = [l.split("\t") for l in Path(ex["batch_file"]).read_text(
            encoding="utf-8").splitlines() if l and not l.startswith("#")]
        answers = []
        for sid, src in [(r[0], r[1]) for r in rows]:
            plain = src.replace("\\n", "\n")
            if "$$" in plain or "%d" in plain:  # 含掩码令牌：需逐字保留
                tok = re.search(r"\$\$[^$]+\$\$|\{\d+\}|%[ds]", plain)
                answers.append("%s\t保留令牌 %s 的中文译文。" % (
                    sid, tok.group(0) if tok else ""))
            else:
                answers.append("%s\t佐布尔兰装置已校准。" % sid)
        ans_file = self.root / "answers.tsv"
        ans_file.write_text("\n".join(answers) + "\n", encoding="utf-8")
        merged = self.kit.merge(str(self.mod), str(ans_file))
        self.assertEqual(self.provider.calls, 0, "merge 及填充遍必须零 HTTP")
        self.assertGreaterEqual(merged["sentences_applied"], 1, merged)
        self.assertEqual(set(merged["counts"]), {
            "applied", "rejected", "pending", "skipped", "stale",
            "user_protected"})
        self.assertTrue(all(receipt["state"] in merged["counts"]
                            and re.match(r"^[0-9a-f]{8,16}$", receipt["id"])
                            for receipt in merged["receipts"]))
        self.assertEqual(sum(merged["counts"].values()), len(merged["receipts"]))
        out_files = list(Path(merged["output_dir"]).rglob("*.xml"))
        self.assertTrue(out_files)
        body = "\n".join(f.read_text(encoding="utf-8") for f in out_files)
        self.assertIn("佐布尔兰装置已校准。", body)
        again = self.kit.extract(str(self.mod), chunk=200, part=1)
        self.assertLess(again["unique_remaining_total"],
                        merged["unique_remaining"] + again["rows"] + 1)
        repeated = self.kit.merge_answers(str(self.mod), str(ans_file))
        applied_ids = {r["id"] for r in merged["receipts"]
                       if r["state"] == "applied"}
        repeated_states = {r["id"]: r["state"] for r in repeated["receipts"]}
        self.assertTrue(applied_ids)
        self.assertTrue(all(repeated_states.get(sid) == "skipped"
                            for sid in applied_ids))

    def test_echo_answer_stays_pending(self):
        ex = self.kit.extract(str(self.mod), chunk=200, part=1)
        rows = [l.split("\t") for l in Path(ex["batch_file"]).read_text(
            encoding="utf-8").splitlines() if l and not l.startswith("#")]
        echo_sid, echo_src = rows[0][0], rows[0][1]
        ans = self.root / "echo.tsv"
        ans.write_text("%s\t%s\n" % (echo_sid, echo_src), encoding="utf-8")
        merged = self.kit.merge(str(self.mod), str(ans))
        self.assertEqual(merged["sentences_applied"], 0,
                         "整句回显不得入库")
        again = self.kit.extract(str(self.mod), chunk=200, part=1)
        sids = [l.split("\t")[0].split("#")[0]
                for l in Path(again["batch_file"]).read_text(
                    encoding="utf-8").splitlines()
                if l and not l.startswith("#")]
        self.assertIn(echo_sid, sids, "被拒句必须下批复现")

    def test_merge_receipts_pending_unknown_and_stale(self):
        extracted = self.kit.extract(str(self.mod))
        rows = [line.split("\t") for line in Path(extracted["batch_file"]).read_text(
            encoding="utf-8").splitlines() if line and not line.startswith("#")]
        empty = self.root / "empty.tsv"
        empty.write_text("", encoding="utf-8")
        pending = self.kit.merge_answers(str(self.mod), str(empty))
        self.assertTrue(pending["receipts"])
        self.assertTrue(all(receipt["state"] == "pending"
                            for receipt in pending["receipts"]))
        answered_sid = rows[0][0].split("#")[0]
        answer_lines = []
        for row in rows:
            translation = ("保留令牌 %d 的中文译文。" if "%d" in row[1]
                           else "佐布尔兰装置已校准。")
            answer_lines.append("%s\t%s" % (row[0], translation))
        answers = self.root / "partial.tsv"
        answers.write_text("\n".join(answer_lines) + "\ndeadbeef\t未知条目。\n",
                           encoding="utf-8")
        merged = self.kit.merge_answers(str(self.mod), str(answers))
        states = {receipt["id"]: receipt["state"] for receipt in merged["receipts"]}
        self.assertEqual(states[answered_sid], "applied", merged)
        self.assertEqual(states["deadbeef"], "skipped")
        # 源文变化后，上一批稳定 sid 必须成为 stale，而不是覆盖新批次。
        source = self.mod / "text" / "st_zz.xml"
        source.write_text(source.read_text(encoding="utf-8").replace(
            "Flarp device calibrated.", "Different device calibrated."),
            encoding="utf-8")
        merged = self.kit.merge_answers(str(self.mod), str(answers))
        receipt = next(r for r in merged["receipts"] if r["id"] == answered_sid)
        self.assertEqual(receipt["state"], "stale")

    def test_extract_persists_stable_batch_state(self):
        extracted = self.kit.extract(str(self.mod))
        state_path = Path(self.cfg.cache_path) / "kit" / "batch_state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        batch = next(iter(state["batches"].values()))
        self.assertEqual(len(batch["items"]), extracted["rows"])
        for sid, item in batch["items"].items():
            self.assertEqual(sid, item["sid"])
            self.assertEqual(item["status"], "pending")
            self.assertRegex(item["source_fingerprint"], r"^[0-9a-f]{16}$")
        # 新实例跨进程模拟：状态无需依赖内存镜像。
        reopened = AgentKit(self.jobs, self.cfg)
        self.assertEqual(reopened._load_state(), state)

    def test_preview_is_read_only_and_shows_per_item_changes(self):
        dest = self._seed_tracked_output("保留 %d 的 中文 译文!",
                                         "佐布尔兰装置已校准.")
        before = dest.read_bytes()
        preview = self.kit.preview(str(self.mod))
        self.assertTrue(preview["read_only"])
        self.assertEqual(dest.read_bytes(), before)
        self.assertFalse(Path(self.cfg.cache_path).joinpath(
            "kit", "batch_state.json").exists())
        self.assertEqual(preview["proposals"], 2)
        first = next(item for item in preview["items"]
                     if item["source_id"] == "zz1")
        self.assertEqual(first["current"], "保留 %d 的 中文 译文!")
        self.assertEqual(first["proposed"], "保留 %d 的中文译文！")
        self.assertIn("normalize_cn_punctuation", first["rules"])
        self.assertEqual(first["status"], "pending")
        self.assertEqual(self.provider.calls, 0)

    def test_review_persists_and_polish_only_applies_approved(self):
        dest = self._seed_tracked_output("保留 %d 的 中文 译文!",
                                         "佐布尔兰装置已校准.")
        before = dest.read_bytes()
        preview = self.kit.preview(str(self.mod))
        first = next(item for item in preview["items"]
                     if item["source_id"] == "zz1")
        second = next(item for item in preview["items"]
                      if item["source_id"] == "zz2")
        reviewed = self.kit.review(str(self.mod), approve=[first["id"]],
                                   reject=[second["id"]])
        self.assertEqual(reviewed["recorded"], 2)
        self.assertEqual(dest.read_bytes(), before, "review 不得应用变更")
        # 新实例验证审批来自磁盘状态，而不是当前进程对象。
        reopened = AgentKit(self.jobs, self.cfg)
        polished = reopened.polish(str(self.mod))
        by_id = {receipt["id"]: receipt for receipt in polished["receipts"]}
        self.assertEqual(by_id[first["id"]]["state"], "applied")
        self.assertEqual(by_id[second["id"]]["state"], "rejected")
        body = dest.read_text(encoding="utf-8")
        self.assertIn("保留 %d 的中文译文！", body)
        self.assertIn("佐布尔兰装置已校准.", body)
        self.assertTrue(polished["hard_gates_ok"], polished["validation"])
        self.assertEqual(self.provider.calls, 0)
        again = reopened.polish(str(self.mod))
        self.assertEqual(again["polished"], 0, "重复 polish 必须幂等")

    def test_polish_never_overwrites_user_protected_output(self):
        dest = self._seed_tracked_output("保留 %d 的 中文 译文!",
                                         "佐布尔兰装置已校准.")
        hand_edited = dest.read_text(encoding="utf-8").replace(
            "保留 %d 的 中文 译文!", "用户 手改 译文!")
        dest.write_text(hand_edited, encoding="utf-8")
        before = dest.read_bytes()
        preview = self.kit.preview(str(self.mod))
        self.assertTrue(preview["items"])
        self.assertTrue(all(item["status"] == "user_protected"
                            for item in preview["items"]))
        approved = [item["id"] for item in preview["items"]]
        self.kit.review(str(self.mod), approve=approved)
        polished = self.kit.polish(str(self.mod))
        self.assertEqual(polished["polished"], 0)
        self.assertTrue(all(receipt["state"] == "user_protected"
                            for receipt in polished["receipts"]))
        self.assertEqual(dest.read_bytes(), before)

    def test_polish_marks_changed_approval_stale(self):
        dest = self._seed_tracked_output("保留 %d 的 中文 译文!",
                                         "佐布尔兰装置已校准.")
        item = self.kit.preview(str(self.mod))["items"][0]
        self.kit.review(str(self.mod), approve=[item["id"]])
        changed = dest.read_text(encoding="utf-8").replace(
            "保留 %d 的 中文 译文!", "保留 %d 的 另一个 译文!")
        dest.write_text(changed, encoding="utf-8")
        # 同步账本模拟另一轮机器写入；审批基线仍必须失效。
        ledger_path = dest.parent.parent / ".ai_translate_done.json"
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        ledger["text/st_zz.xml"]["out_hash"] = self._sha(dest)
        ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
        before = dest.read_bytes()
        polished = self.kit.polish(str(self.mod))
        receipt = next(r for r in polished["receipts"] if r["id"] == item["id"])
        self.assertEqual(receipt["state"], "stale")
        self.assertEqual(dest.read_bytes(), before)

    def test_batch_group_line_sids(self):
        # sid#i 组句作答：merge 端按行序还原编号块
        store = self.service.get_store()
        srcs = ["Alpha line", "Beta line"]
        joined = "|||".join(srcs)
        sid = sid_for(srcs)
        store.record_pending("kk1", [{"role": "user", "content": "u"}],
                             "batch", srcs, {"recorded_at": 1})
        rows = "%s#1\t甲线\n%s#2\t乙线\n" % (sid, sid)
        # 直接经 store 单元层验证折叠与还原格式
        store.set_answer("kk1", "[1] 甲线\n[2] 乙线", srcs)
        self.assertEqual(store.answer("kk1"), "[1] 甲线\n[2] 乙线")
        # batch by_source 按行存：每行独立映射，供 answer_for 合成编号块
        self.assertEqual(store.by_source.get("Alpha line"), "甲线")
        self.assertEqual(store.answer_for("batch", ["Alpha line", "Beta line"]),
                         "[1] 甲线\n[2] 乙线")

    def test_same_source_keys_collapse_after_one_answer(self):
        from stalker_translate_online.engine import BatchStore
        store = BatchStore(Path(self.cfg.cache_path) / "t_collapse.jsonl")
        msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
        store.record_pending("kA", msgs, "single", ["Optical rangefinder"], {})
        store.record_pending("kB", msgs, "single", ["Optical rangefinder"], {})
        store.record_pending("kC", msgs, "batch", ["Alpha", "Beta"], {})
        store.set_answer("kA", "光学测距仪")
        self.assertEqual(store.answer_for("single", ["Optical rangefinder"]),
                         "光学测距仪")
        store.set_answer("kC", "[1] 甲\n[2] 乙")
        self.assertEqual(store.answer_for("batch", ["Alpha", "Beta"]),
                         "[1] 甲\n[2] 乙")
        self.assertIsNone(store.answer_for("single", ["Untouched text"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
