# -*- coding: utf-8 -*-
"""审计④：环境变量三方审计——代码读取点 / 代码定义点 / 文档声明 交叉比对。"""
import ast, json, re, sys
from pathlib import Path

ROOT = Path.cwd()
READ_PATTERNS = ("STALKER_VOICE_", "STALKER_TRANSLATE_")

reads = {}   # var -> [读取位置]
sets = {}    # var -> [定义位置]
for p in list((ROOT / "core").rglob("*.py")) + list((ROOT / "tools").glob("*.py")) + \
         list((ROOT / "plugins").rglob("*.py")):
    rel = str(p.relative_to(ROOT))
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except SyntaxError:
        continue
    for node in ast.walk(tree):
        def _is_environ(v):
            return (isinstance(v, ast.Attribute) and v.attr == "environ"
                    and isinstance(v.value, ast.Name) and v.value.id == "os") or \
                (isinstance(v, ast.Name) and v.id == "os.environ")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr in ("get", "getdefault", "setdefault") \
                and _is_environ(node.func.value):
            if node.args and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str) \
                    and node.args[0].value.startswith(READ_PATTERNS):
                reads.setdefault(node.args[0].value, []).append(rel)
        elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) \
                and node.value.attr == "environ" \
                and isinstance(node.slice, ast.Constant) \
                and isinstance(node.slice.value, str) \
                and node.slice.value.startswith(READ_PATTERNS):
            ctx = node.ctx.__class__.__name__
            if ctx in ("Store", "AugStore"):
                sets.setdefault(node.slice.value, []).append(rel)
            else:
                reads.setdefault(node.slice.value, []).append(rel)

# 文档声明（README + 指南）
docs = ""
for d in ("README.md", "docs/VOICE_MOD_GUIDE.md"):
    fp = ROOT / d
    if fp.is_file():
        docs += fp.read_text(encoding="utf-8")
declared = set(re.findall(r"(STALKER_(?:VOICE|TRANSLATE)_[A-Z0-9_]+)", docs))

report = {"read_never_set": {}, "set_never_read": [], "undocumented": [],
          "total_vars": len(set(reads) | set(sets))}
for var in sorted(set(reads) - set(sets)):
    # 从未被代码定义 = 必须用户/环境提供——检查文档是否声明
    if var not in declared:
        report["read_never_set"][var] = reads[var][:3]
for var in sorted(set(sets) - set(reads)):
    report["set_never_read"].append("%s (%s)" % (var, sets[var][:2]))
report["undocumented"] = sorted(var for var in report["read_never_set"]
                                if var not in declared)
print(json.dumps(report, ensure_ascii=False, indent=1))
# 判定：read_never_set 且未文档化 = 问题；set_never_read = 提示级
sys.exit(1 if report["read_never_set"] else 0)
