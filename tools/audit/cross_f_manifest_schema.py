# -*- coding: utf-8 -*-
"""审计⑥：Manifest schema 生产-消费交叉——字段写入 vs 读取漂移检测。

数据流族：dialogue manifest（text 写 → translate 读写 → tts 读 → pack 读）、
release_train（release 写 → tests/README 读）、component manifest
（build_voice_offline 写 → offline 读）、plugin manifest（build_voice_plugin 写）。"""
import ast, json, sys
from pathlib import Path

ROOT = Path.cwd()
issues = []
flows = [
    # (族名, 生产者文件, 消费者文件)
    ("dialogue", ["core/stalker_voice_core/text.py", "core/stalker_voice_core/translate.py"],
     ["core/stalker_voice_core/translate.py", "core/stalker_voice_core/tts.py",
      "core/stalker_voice_core/pack.py"]),
    ("component", ["tools/build_voice_offline.py"],
     ["core/stalker_voice_core/offline.py"]),
    ("plugin", ["tools/build_voice_plugin.py"],
     ["core/stalker_voice_core/offline.py", "tools/release.py"]),
]

def collect_literals(files):
    """收集字符串字面量键（启发式：作为 dict 字面量键或下标出现的字符串）。"""
    produced, consumed = set(), set()
    for f in files:
        p = ROOT / f
        if not p.is_file():
            issues.append("流程文件缺失: %s" % f)
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for k in node.keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        produced.add(k.value)
            elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) \
                    and isinstance(node.slice.value, str):
                consumed.add(node.slice.value)
            elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("get", "setdefault") \
                    and isinstance(node.func.value, ast.Name):
                if node.args and isinstance(node.args[0], ast.Constant) \
                        and isinstance(node.args[0].value, str):
                    consumed.add(node.args[0].value)
    return produced, consumed

CORE_KEYS = {"_format", "entries", "audio_root", "provider", "created", "updated",
             "text", "status", "error", "sid", "source_text", "source_lang",
             "confidence", "audio_sha1", "attempts"}

for family, producers, consumers in flows:
    prod_keys, cons_keys = set(), set()
    for f in producers:
        a, _ = collect_literals([f])
        prod_keys |= a
    for f in consumers:
        _, b = collect_literals([f])
        cons_keys |= b
    # 消费但无人生产（且不在核心白名单）= 漂移嫌疑
    drift = sorted(k for k in cons_keys - prod_keys
                   if k in CORE_KEYS or k.startswith("translation_")
                   or k in ("manifest_file", "total", "transcribed", "failed",
                            "pending", "resumed", "cancelled"))
    # 生产但无人消费 = 死字段（提示级，不算失败）
    dead = sorted(k for k in prod_keys - cons_keys if k in CORE_KEYS)[:12]
    if drift:
        issues.append("%s 族漂移（消费了但生产侧无此键）: %s" % (family, drift[:12]))
    print(json.dumps({"family": family, "producer_keys": len(prod_keys),
                      "consumer_keys": len(cons_keys),
                      "drift": drift[:12], "dead_fields_hint": dead[:8]},
                     ensure_ascii=False))

print(json.dumps({"issues": issues}, ensure_ascii=False, indent=1))
sys.exit(1 if issues else 0)
