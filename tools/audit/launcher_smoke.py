# -*- coding: utf-8 -*-
"""离线启动 BAT 可执行冒烟：真实交给 cmd.exe 解析，验证 --root 不被吞并。

静态检查（ASCII/CRLF/百分号写法）无法发现 `%~dp0` 尾反斜杠转义闭引号这类
cmd/CRT 层面的参数合并问题，因此这里实际运行 BAT，用一个探针脚本回显
Python 收到的 argv，再逐项断言。
"""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GEN = ROOT / "tools" / "build_voice_offline.py"


def launcher_template() -> str:
    tree = ast.parse(GEN.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "_LAUNCHER"
                for target in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("生成器缺少 _LAUNCHER 模板")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="zhv_bat_smoke_"))
    try:
        probe = tmp / "argprobe.py"
        probe.write_text(
            "import json, sys\n"
            "print('PROBE_ARGV=' + json.dumps(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        text = launcher_template()
        set_line = 'set "PYTHON=%VOICE_ROOT%\\runtime\\python.exe"'
        call_line = '"%PYTHON%" -m stalker_voice_core.offline'
        assert set_line in text, "模板缺少 PYTHON 赋值行"
        assert call_line in text, "模板缺少 Python 调用行"
        text = text.replace(set_line, 'set "PYTHON=%s"' % sys.executable, 1)
        text = text.replace(call_line, '"%PYTHON%" "' + str(probe) + '"', 1)

        bat = tmp / "launch.bat"
        bat.write_bytes(text.replace("\n", "\r\n").encode("ascii"))
        run = subprocess.run(
            [str(bat)], shell=True, capture_output=True, timeout=60, cwd=str(tmp))
        combined = (run.stdout or b"").decode("gbk", errors="replace") \
            + (run.stderr or b"").decode("gbk", errors="replace")
        marker = "PROBE_ARGV="
        line = next((item for item in combined.splitlines()
                     if item.startswith(marker)), None)
        if run.returncode or line is None:
            print("FAIL BAT 未跑通探针 rc=%s output=%r"
                  % (run.returncode, combined[-400:]))
            return 1
        argv = json.loads(line[len(marker):])
        expected_root = str(tmp)
        problems = []
        if len(argv) < 5 or argv[0] != "--root":
            problems.append("--root 不是首个参数：%r" % argv)
        else:
            if argv[1] != expected_root:
                problems.append("root 被污染：%r != %r" % (argv[1], expected_root))
            if argv[2] != "--backend" or argv[3] != "auto":
                problems.append("backend 被吞进 root：%r" % argv[2:4])
            if "--launch" not in argv[4:]:
                problems.append("--launch 缺失：%r" % argv[4:])
        if problems:
            for item in problems:
                print("FAIL", item)
            return 1
        print("OK 离线启动 BAT 实际执行通过：root=%s backend=auto --launch=present"
              % expected_root)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
