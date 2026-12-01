# -*- coding: utf-8 -*-
"""审计⑤：六产品入口冒烟 v2——基于真实布局的零副作用启动验证。"""
import importlib.util, json, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path.cwd()
PY = sys.executable
results = {}


def import_file(name, path, extra_syspath=None):
    """按路径导入模块（临时 runner 文件，消除多层引号转义）。"""
    lines = ["import sys, importlib.util"]
    for pp in list(extra_syspath or []):
        lines.append("sys.path.insert(0, r'%s')" % pp)
    lines.append("sys.path.insert(0, r'%s')" % Path(path).parent)
    lines.append("spec = importlib.util.spec_from_file_location(%r, r'%s')"
                 % (name, path))
    lines.append("m = importlib.util.module_from_spec(spec)")
    lines.append("spec.loader.exec_module(m)")
    lines.append("print('smoke-ok')")
    runner = Path(tempfile.mkdtemp(prefix="zhv_smoke_")) / "runner.py"
    runner.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        return subprocess.run(
            [PY, "-u", str(runner)], capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=180, cwd=str(ROOT),
            env={k: v for k, v in __import__("os").environ.items()
                 if not k.startswith("PYTHON")})
    finally:
        shutil.rmtree(runner.parent, ignore_errors=True)


def check(name, run, expect="smoke-ok"):
    combined = (run.stdout or "") + (run.stderr or "")
    ok = run.returncode == 0 and (expect is None
                                  or expect.lower() in combined.lower())
    results[name] = {"ok": ok, "rc": run.returncode,
                     "err": "" if ok else combined[-220:]}


# 1) 2.x 插件核心（plugins/ai_translate 自带 vendored core）
check("2.x 插件核心", import_file(
    "plugin2x", ROOT / "plugins/ai_translate/plugin.py",
    [str(ROOT / "plugins/ai_translate")]))
# 2) 1.9x 插件入口
check("1.9x 插件入口", import_file(
    "plugin19x", ROOT / "products/plugin_1_9x/ai_translate.py",
    [str(ROOT / "products/plugin_1_9x")]))
# 3) Hermes MCP server
check("Hermes MCP server", import_file(
    "hermes", ROOT / "products/mcp_hermes/server.py"))
# 4) online MCP server + CLI
# online 入口脚本为模块级 SystemExit(main()) 设计（脚本执行正常）；
# 冒烟改为导入其 vendored 包的 server/cli 子模块（零副作用）
_online_pkg = str(ROOT / "products/mcp_online")
check("online MCP server 包", subprocess.run(
    [PY, "-c", "import sys; sys.path.insert(0, r'%s'); "
     "import stalker_translate_online.server; print('smoke-ok')" % _online_pkg],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
    timeout=180, cwd=str(ROOT),
    env={k: v for k, v in __import__("os").environ.items()
         if not k.startswith("PYTHON")}))
check("online MCP cli 包", subprocess.run(
    [PY, "-c", "import sys; sys.path.insert(0, r'%s'); "
     "import stalker_translate_online.cli; print('smoke-ok')" % _online_pkg],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
    timeout=180, cwd=str(ROOT),
    env={k: v for k, v in __import__("os").environ.items()
         if not k.startswith("PYTHON")}))
# 5) skill CLI --help
p = subprocess.run(
    [PY, str(ROOT / "skills/stalker-translate/scripts/stalker_translate.py"), "--help"],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
    timeout=120, cwd=str(ROOT),
    env={k: v for k, v in __import__("os").environ.items() if not k.startswith("PYTHON")})
check("skill CLI --help", p, "usage")
# 6) zh_voice：worker/webui/核心链路/清单
check("voice worker", import_file(
    "wk", ROOT / "core/stalker_voice_core/worker.py", [str(ROOT / "core")]))
check("voice webui+offline", import_file(
    "wb", ROOT / "core/stalker_voice_core/webui.py", [str(ROOT / "core")]))
tk = import_file("tk", ROOT / "core/stalker_voice_core/tkui.py", [str(ROOT / "core")])
results["voice tkui（沙箱无 tkinter 视为 skip）"] = {
    "ok": tk.returncode == 0 or "tkinter" in (tk.stderr or ""),
    "rc": tk.returncode, "err": (tk.stderr or "")[-120:]}
check("voice 全链模块", subprocess.run(
    [PY, "-c", "import sys; sys.path.insert(0, r'%s'); "
     "from stalker_voice_core import asr, text, tts, translate, extract, pack, "
     "detect, discovery, translation_models, project, pipeline; print('smoke-ok')"
     % (ROOT / "core")], capture_output=True, text=True, encoding="utf-8", errors="replace",
    timeout=180, cwd=str(ROOT),
    env={k: v for k, v in __import__("os").environ.items() if not k.startswith("PYTHON")}))
# 7) 共享 core 全模块（五产品同源）
check("共享 core 全模块", subprocess.run(
    [PY, "-c", "import sys; sys.path.insert(0, r'%s'); "
     "import stalker_translate_core.job, stalker_translate_core.offline_job, "
     "stalker_translate_core.pipeline, stalker_translate_core.runtime, "
     "stalker_translate_core.models, stalker_translate_core.glossary; print('smoke-ok')"
     % (ROOT / "core")], capture_output=True, text=True, encoding="utf-8", errors="replace",
    timeout=180, cwd=str(ROOT),
    env={k: v for k, v in __import__("os").environ.items() if not k.startswith("PYTHON")}))
# 8) 六产品清单加载
check("六产品清单加载", subprocess.run(
    [PY, "-c", "import json, glob; [json.load(open(f, encoding='utf-8')) "
     "for f in glob.glob(r'%s')]; print('smoke-ok')"
     % (ROOT / "products/*/manifest.json")],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
    timeout=60, cwd=str(ROOT),
    env={k: v for k, v in __import__("os").environ.items() if not k.startswith("PYTHON")}))

bad = {k: v["err"] for k, v in results.items() if not v["ok"]}
print(json.dumps({k: v["ok"] for k, v in results.items()}, ensure_ascii=False, indent=1))
if bad:
    print(json.dumps({"failures": bad}, ensure_ascii=False, indent=1))
sys.exit(1 if bad else 0)
