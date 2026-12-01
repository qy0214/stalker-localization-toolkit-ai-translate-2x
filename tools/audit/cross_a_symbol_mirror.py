# -*- coding: utf-8 -*-
"""审计①：符号级镜像等价——AST 解析 vendored 副本与 core 源的签名/常量深比对。

哈希镜像只证明字节一致；本审计证明语义结构一致（签名/默认值/类成员），
能在哈希碰撞或生成器错误时兜底。"""
import ast, json, sys
from pathlib import Path

ROOT = Path.cwd()
issues = []


def symbols_of(path):
    """提取模块的顶层符号签名摘要：函数签名/类成员/常量字面量。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            try:
                sig = ast.unparse(node.args)
            except Exception:
                sig = "?"
            out[node.name] = ("func", sig)
        elif isinstance(node, ast.ClassDef):
            members = []
            for b in node.body:
                if isinstance(b, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    try:
                        members.append(b.name + "(" + ast.unparse(b.args) + ")")
                    except Exception:
                        members.append(b.name)
                elif isinstance(b, ast.Assign):
                    for t in b.targets:
                        if isinstance(t, ast.Name):
                            members.append(t.id + "=")
            out[node.name] = ("class", sorted(members))
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    try:
                        out[t.id] = ("const", ast.unparse(node.value)[:120])
                    except Exception:
                        out[t.id] = ("const", "?")
    return out


# 共享 core 源 → 各产品 vendored 目录映射（与 check.py 镜像清单同源，但独立构建）
pairs = []
for prod_core in [
    "products/plugin_2x/ai_translate_core/stalker_translate_core",
    "products/plugin_1_9x/ai_translate_core/stalker_translate_core",
    "products/mcp_hermes/stalker_translate_core",
    "products/mcp_online/stalker_translate_core",
]:
    if Path(prod_core).is_dir():
        pairs.append(("core/stalker_translate_core", prod_core))
pairs.append(("core/stalker_voice_core", "products/zh_voice/ai_translate_core/stalker_voice_core"))

checked = 0
for src_dir, dst_dir in pairs:
    src = ROOT / src_dir
    dst = ROOT / dst_dir
    if not src.is_dir() or not dst.is_dir():
        continue
    for py in sorted(src.glob("*.py")):
        d = dst / py.name
        if not d.is_file():
            continue
        checked += 1
        try:
            a = symbols_of(py)
            b = symbols_of(d)
        except SyntaxError as exc:
            issues.append("语法错误: %s: %s" % (py, exc))
            continue
        for name, info in a.items():
            if name.startswith("_") and not name.startswith("__"):
                pass
            if name not in b:
                issues.append("镜像缺符号: %s :: %s" % (d.relative_to(ROOT), name))
            elif b[name][0] == info[0] and b[name][1] != info[1]:
                issues.append("签名漂移: %s :: %s\n    源: %s\n    副: %s"
                              % (d.relative_to(ROOT), name, str(info[1])[:90],
                                 str(b[name][1])[:90]))
print(json.dumps({"checked_files": checked, "mirrors": len(pairs),
                  "issues": issues[:40], "issue_count": len(issues)},
                 ensure_ascii=False, indent=1))
sys.exit(1 if issues else 0)
