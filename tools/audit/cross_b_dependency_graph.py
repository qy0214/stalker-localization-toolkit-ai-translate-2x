# -*- coding: utf-8 -*-
"""审计②：依赖闭环图——全库 import 静态图：幽灵模块/循环依赖/跨层泄漏。"""
import ast, json, sys
from pathlib import Path

ROOT = Path.cwd()
TOP = {"core", "plugins", "products", "tools", "tests"}

# 收集全库可导入模块名（相对 TOP 目录的 .py）
available = set()
file_imports = {}
py_files = [p for t in TOP if (ROOT / t).is_dir()
            for p in (ROOT / t).rglob("*.py")]
for p in py_files:
    rel = p.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    # 可导入名（跳过 products 深层的 vendored 重复：只登记每模块一次首见路径）
    for depth in range(len(parts)):
        name = ".".join(parts[depth:])
        if name.endswith(".__init__"):
            name = name[: -len(".__init__")]
        available.add(name)
    # 解析 import
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except SyntaxError as exc:
        file_imports[str(p.relative_to(ROOT))] = {
            "error": "语法错误: %s" % exc}
        continue
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imports.add(a.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    file_imports[str(p.relative_to(ROOT))] = sorted(imports)

ghosts = []
for f, imports in file_imports.items():
    if isinstance(imports, dict) and "error" in imports:
        ghosts.append(imports["error"] + " <- " + f)
        continue
    for imp in imports:
        head = imp.split(".")[0]
        # 内部导入（stalker_* / tests / tools）才检查存在性
        if head in ("stalker_voice_core", "stalker_translate_core", "tests", "tools"):
            if imp not in available and imp.split(".")[0] not in ("tests",):
                # stalker_* 模块必须存在
                if imp not in available:
                    ghosts.append("幽灵导入: %s <- %s" % (imp, f))

# 循环依赖（仅 core 两包内部，模块级：A imports B 且 B imports A）
cycles = []
for pkg in ("core/stalker_voice_core", "core/stalker_translate_core"):
    mods = {}
    for p in (ROOT / pkg).glob("*.py"):
        name = p.stem
        if name == "__init__":
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        deps = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for part in node.module.split("."):
                    if node.module.startswith(pkg.replace("/", ".").split(".")[-1]):
                        mods_part = node.module.split(".")[-1]
                        if mods_part != name:
                            deps.add(mods_part)
                        break
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.startswith(pkg.replace("/", ".").split(".")[-1] + "."):
                        m = a.name.split(".")[-1]
                        if m != name:
                            deps.add(m)
        mods[name] = deps
    for a, deps in mods.items():
        for b in deps:
            if b in mods and a in mods[b]:
                pair = tuple(sorted((a, b)))
                if pair not in [tuple(sorted(c)) for c in cycles]:
                    cycles.append([a, b])

# 跨层泄漏：core 不得 import plugins/products/tools
leaks = []
for f, imports in file_imports.items():
    if not f.startswith("core/"):
        continue
    for imp in imports:
        if imp.startswith(("plugins.", "products.", "tools.")):
            leaks.append("core 泄漏: %s <- %s" % (imp, f))

result = {
    "py_files": len(py_files),
    "ghost_imports": ghosts[:20],
    "cycles_core": cycles[:20],
    "core_layer_leaks": leaks[:20],
}
print(json.dumps(result, ensure_ascii=False, indent=1))
sys.exit(1 if (ghosts or cycles or leaks) else 0)
