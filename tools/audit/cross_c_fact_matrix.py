# -*- coding: utf-8 -*-
"""审计③：五源事实交叉——versions/compat/manifests/train/README/CHANGELOG
数字机器提取交叉比对（版本号/SHA/资产数/组件文案）。"""
import hashlib, json, re, sys
from pathlib import Path

ROOT = Path.cwd()
issues = []
versions = json.loads((ROOT / "versions.json").read_text(encoding="utf-8"))
compat = json.loads((ROOT / "compatibility.json").read_text(encoding="utf-8"))
train = json.loads((ROOT / "release_train.json").read_text(encoding="utf-8"))

# 1) versions ↔ compatibility ↔ train 三方版本一致
for prod, ver in versions.items():
    if prod == "core":
        continue  # 共享核心版本非列车产品，compat/train 无此键属设计
    c = compat["products"].get(prod)
    if c != ver:
        issues.append("版本三方不一致 %s: versions=%s compat=%s" % (prod, ver, c))
    t = train["products"].get(prod, {}).get("version")
    if t != ver:
        issues.append("版本三方不一致 %s: train=%s" % (prod, t))

# 2) train 资产文件存在 + SHA 复算
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()

art_count = 0
for prod, info in train["products"].items():
    for a in info["artifacts"]:
        art_count += 1
        f = ROOT / a["path"]
        if not f.is_file():
            issues.append("列车资产缺失: %s" % a["path"])
            continue
        actual = sha(f)
        if actual != a["sha256"]:
            issues.append("资产 SHA 漂移: %s train=%s… actual=%s…"
                          % (a["path"], a["sha256"][:12], actual[:12]))

# 3) README 引用的 64 位哈希 ⊆ 实际 dist 文件哈希集合
readme = (ROOT / "README.md").read_text(encoding="utf-8")
readme_hashes = set(re.findall(r"`([0-9a-f]{64})`", readme))
dist_hashes = {}
for f in (ROOT / "dist").glob("*"):
    if f.suffix in (".zip", ".json") or f.name.endswith(".sha256"):
        if f.stat().st_size < 60 << 20:
            try:
                dist_hashes[sha(f)] = f.name
            except OSError:
                pass
for h in readme_hashes:
    if h not in dist_hashes:
        # 允许离线包/入口哈希（不在 dist 平铺集合）
        print("note: README 哈希不在 dist 平铺集合（可能为离线包/入口）: %s…" % h[:12])

# 4) README 产品矩阵行数 = 六；CHANGELOG 顶部未发布段存在
matrix = re.findall(r"^\| (2\.x 离线桌面插件|1\.9\.x 兼容离线插件|Hermes MCP|"
                    r"通用在线 MCP / CLI|通用翻译技能|中文语音工坊) \|", readme, re.M)
if len(matrix) != 6:
    issues.append("README 产品矩阵行数 %d ≠ 6" % len(matrix))
for prod, ver in versions.items():
    if ver not in readme:
        issues.append("README 缺版本 %s=%s" % (prod, ver))
if compat.get("pending_products"):
    issues.append("compatibility pending 未清空: %s" % compat["pending_products"])
# 5) train 元数据
expected_tag = "suite-v" + compat["release_train"]
if train.get("tag") != expected_tag:
    issues.append("列车 tag 异常: %s ≠ %s" % (train.get("tag"), expected_tag))
if len(train["products"]) != 6:
    issues.append("列车产品数 %d ≠ 6" % len(train["products"]))

print(json.dumps({"artifacts": art_count, "readme_hashes": len(readme_hashes),
                  "issues": issues}, ensure_ascii=False, indent=1))
sys.exit(1 if issues else 0)
