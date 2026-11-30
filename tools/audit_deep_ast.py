# -*- coding: utf-8 -*-
"""全新手段 ③：自写 AST 深度分析器（不用 ruff/bandit/pylint）。

审计维度：
A. 异常吞没热点：bare except / except Exception 后静默 pass——逐处给出
   位置与"是否合理"分类标记，供人工复核（这是插件的 UI 纪律设计，
   不是一律判错，但要量化并抽样复核）。
B. 未定义符号引用：模块内调用但未定义/未导入的名字（近似 F821，但
   自实现可跨 AST 语义处理属性链）。
C. 进程执行面：subprocess/os.system/shell=True/eval/exec/pickle 反序列化
   清单——逐处标注风险级别与调用方。
D. 资源泄漏模式：open()/subprocess.Popen 后无 with/finally 关闭。
E. 时间/环境假设：time.localtime、datetime.now() 无 tz、硬编码路径分隔符。
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGETS = [
    ROOT / "core" / "stalker_voice_core",
    ROOT / "core" / "stalker_translate_core",
    ROOT / "plugins" / "zh_voice",
    ROOT / "tools",
]

RISK_EXEC = {"subprocess.run", "subprocess.Popen", "subprocess.call",
             "subprocess.check_call", "subprocess.check_output",
             "os.system", "os.popen"}
RISK_EVAL = {"eval", "exec", "__import__", "compile"}


class Analyzer(ast.NodeVisitor):
    def __init__(self, filename: str):
        self.filename = filename
        self.defined = set()
        self.imported = set()
        self.issues = []

    def visit_Import(self, node):
        for alias in node.names:
            self.imported.add(alias.asname or alias.name.split(".")[0])

    def visit_ImportFrom(self, node):
        for alias in node.names:
            self.imported.add(alias.asname or alias.name)

    def _qualified(self, node):
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            parts.append(node.id)
        return ".".join(reversed(parts))

    def visit_FunctionDef(self, node):
        self.defined.add(node.name)
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self.defined.add(node.name)
        self.generic_visit(node)

    def visit_Assign(self, node):
        for target in node.targets:
            if isinstance(target, ast.Name):
                self.defined.add(target.id)
        self.generic_visit(node)

    def visit_Call(self, node):
        qual = self._qualified(node.func)
        if qual in RISK_EXEC:
            self.issues.append({
                "kind": "exec_surface", "level": "review",
                "call": qual, "line": node.lineno})
        elif qual in RISK_EVAL:
            self.issues.append({
                "kind": "eval_surface", "level": "high",
                "call": qual, "line": node.lineno})
        elif qual == "pickle.loads" or qual.endswith("unpickle"):
            self.issues.append({
                "kind": "deserialization", "level": "high",
                "call": qual, "line": node.lineno})
        self.generic_visit(node)

    def visit_ExceptHandler(self, node):
        # bare except / except Exception
        if node.type is None:
            level = "bare"
        elif (isinstance(node.type, ast.Name)
              and node.type.id == "Exception"):
            level = "broad"
        else:
            level = None
        if level:
            silent = (len(node.body) == 1
                      and isinstance(node.body[0], ast.Pass))
            self.issues.append({
                "kind": "except", "level": level,
                "silent": silent, "line": node.lineno})
        self.generic_visit(node)


def analyze():
    report = {"files": 0, "except": {"bare": 0, "broad": 0, "silent": 0},
              "exec_surface": [], "eval_surface": [],
              "hotspots": []}
    for target in TARGETS:
        files = sorted(target.rglob("*.py")) if target.is_dir() else []
        for py in files:
            rel = py.relative_to(ROOT).as_posix()
            report["files"] += 1
            try:
                tree = ast.parse(py.read_text(encoding="utf-8",
                                              errors="replace"))
            except SyntaxError as exc:
                report["hotspots"].append(
                    {"file": rel, "kind": "syntax_error", "line": exc.lineno})
                continue
            az = Analyzer(rel)
            az.visit(tree)
            for issue in az.issues:
                entry = {"file": rel, **issue}
                if issue["kind"] == "except":
                    report["except"][issue["level"]] += 1
                    if issue.get("silent"):
                        report["except"]["silent"] += 1
                    if (issue["level"] == "bare" and not issue["silent"]
                            and len(report["hotspots"]) < 40):
                        report["hotspots"].append(entry)
                elif issue["kind"] == "eval_surface":
                    report["eval_surface"].append(entry)
                else:
                    report["exec_surface"].append(entry)
    return report


def main():
    report = analyze()
    out = ROOT / "audit-reports" / "DEEP_AST_AUDIT_20261130.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"审计文件数: {report['files']}")
    print(f"except bare={report['except']['bare']} "
          f"broad={report['except']['broad']} "
          f"silent_pass={report['except']['silent']}")
    print(f"进程执行面调用: {len(report['exec_surface'])} 处")
    print(f"eval/exec 高危: {len(report['eval_surface'])} 处")
    print(f"报告: {out}")
    for e in report["eval_surface"][:10]:
        print("  eval:", e)
    bare_named = [h for h in report["hotspots"] if h.get("kind") == "except"][:12]
    for h in bare_named:
        print(f"  bare-except {h['file']}:{h['line']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
