#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""树级差量重放：把本地提交同步到内容一致但哈希不同的远程 main。

背景：本地历史经 Git Data API 推送后，远程 commit sha 与本地不同（内容相同）。
push_via_github_api.py 的「本地父 == 远程 head」检查因此不再成立。本工具改为
验证「本地父 tree == 远程 head tree」，再以远程 head 为 parent 重放本地最新
提交的文件差量，保持远程历史线性且内容逐字节一致。

用法：
    python tools/sync_tree_replay.py            # 实际推送
    python tools/sync_tree_replay.py --dry-run  # 只核对并重放，不改远程 ref
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "qy0214/stalker-localization-toolkit-ai-translate-2x"
BRANCH = "main"
MAX_BLOB = 90 * 1024 * 1024


def gh(endpoint: str, payload: dict | None = None, method: str = "GET") -> dict:
    """调用 gh api；endpoint 不带前导斜杠以兼容 Git Bash 的路径改写。

    拉取大 blob（如 12MB 的 MCP zip，base64 后约 16MB）时 GitHub 侧可能
    间歇性断流（stream CANCEL / unexpected EOF）。这类失败是传输层问题，
    重试即可恢复，因此对瞬时错误做指数退避重试。
    """
    args = ["gh", "api", endpoint.lstrip("/")]
    if payload is not None:
        # 临时文件由 OS 清理，不在沙箱内批量删除
        with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as handle:
            handle.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            path = handle.name
        args += ["--input", path, "-X", method]
    last_error = ""
    for attempt in range(5):
        proc = subprocess.run(args, capture_output=True, text=True, cwd=ROOT)
        if proc.returncode == 0:
            try:
                return json.loads(proc.stdout)
            except json.JSONDecodeError as exc:
                last_error = "JSON 解析失败：%s" % exc
        else:
            last_error = proc.stderr[-500:]
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("gh api %s（已重试 5 次）：%s" % (endpoint, last_error))


def git(*args: str) -> str:
    proc = subprocess.run(["git", "-C", str(ROOT), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if proc.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), proc.stderr[-400:]))
    return proc.stdout.strip()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--base", help="本地基准提交（默认 HEAD^）")
    parser.add_argument("--message", help="覆盖远程提交信息（默认取 HEAD 提交信息）")
    args = parser.parse_args(argv)

    head = git("rev-parse", "HEAD")
    parent = args.base or git("rev-parse", "HEAD^")
    message = args.message or git("log", "-1", "--format=%B", head)

    remote_head = gh("repos/%s/commits/%s" % (REPO, BRANCH))["sha"]
    remote_tree = gh("repos/%s/git/commits/%s" % (REPO, remote_head))["tree"]["sha"]
    remote_entries = {
        item["path"]: item["sha"]
        for item in gh("repos/%s/git/trees/%s?recursive=1" % (REPO, remote_tree))["tree"]
        if item["type"] == "blob"
    }

    diff = git("-c", "core.quotepath=false", "diff", "--no-renames",
               "--name-status", parent, head).splitlines()

    def normalize(data: bytes) -> bytes:
        # 远程历史经 API 推送时保留工作区 CRLF，本地 git 对象为 LF；
        # 语义等价，比较时统一行尾。
        return data.replace(b"\r\n", b"\n")

    def local_parent_bytes(path: str) -> bytes | None:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "show", "%s:%s" % (parent, path)],
            capture_output=True)
        return proc.stdout if proc.returncode == 0 else None

    def remote_bytes(path: str) -> bytes | None:
        sha = remote_entries.get(path)
        if not sha:
            return None
        blob = gh("repos/%s/git/blobs/%s" % (REPO, sha))
        return base64.b64decode(blob["content"])

    def remote_file_meta(path: str, ref: str) -> tuple[str, int] | None:
        """用 contents API 取远程文件的 blob SHA 与字节数（不回传内容）。

        大文件（如 12MB 的 MCP zip）经 git blobs API 拉取时 base64 响应约
        16MB，GitHub 侧会间歇性断流（stream CANCEL / unexpected EOF）。
        contents API 只回传元数据，稳定且快速；本地父提交用 git cat-file
        取同一 blob 的 SHA 与大小，两者一致即证明内容逐字节相同。
        """
        info = gh("repos/%s/contents/%s?ref=%s" % (REPO, path, ref))
        if not isinstance(info, dict) or info.get("type") != "file":
            return None
        return str(info.get("sha") or ""), int(info.get("size") or 0)

    def local_blob_meta(path: str) -> tuple[str, int] | None:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "cat-file", "blob", "%s:%s" % (parent, path)],
            capture_output=True)
        if proc.returncode != 0:
            return None
        data = proc.stdout
        digest = hashlib.sha1()
        digest.update(b"blob %d\0" % len(data))
        digest.update(data)
        return digest.hexdigest(), len(data)

    # 基准核对：本次涉及的每个文件，远程版本必须与本地父提交语义一致。
    # 不要求整棵树 SHA 相同——API 推送的 CRLF 会让所有文本 blob SHA 漂移。
    # 大文件走 contents API 的 blob SHA + 字节数比对，避免回传十几 MB 内容。
    large_threshold = 1024 * 1024
    for line in diff:
        status, path = line.split("\t", 1)
        path = path.strip('"')
        local_meta = local_blob_meta(path)
        if local_meta is not None and local_meta[1] > large_threshold:
            remote_meta = remote_file_meta(path, remote_head)
            if remote_meta is None:
                print("基准冲突 %s：远程文件不存在，拒绝覆盖" % path)
                return 2
            if remote_meta != local_meta:
                print("基准冲突 %s：远程 blob SHA/大小与本地父提交不同，拒绝覆盖"
                      % path)
                return 2
            continue
        local_data = local_parent_bytes(path)
        remote_data = remote_bytes(path)
        if normalize(local_data or b"") != normalize(remote_data or b""):
            print("基准冲突 %s：远程与本地父内容不同，拒绝覆盖" % path)
            return 2
    print("基准一致：远程 %s 与本地父 %s 在本次 %d 个文件上语义相同"
          % (remote_head[:8], parent[:8], len(diff)))

    items = []
    for line in diff:
        status, path = line.split("\t", 1)
        path = path.strip('"')
        if status.startswith("D"):
            items.append({"path": path, "mode": "100644", "type": "blob",
                          "sha": None})
            print("  D %s" % path)
            continue
        data = (ROOT / path).read_bytes()
        if len(data) > MAX_BLOB:
            print("  ⚠️ 跳过超大文件 %s（%.0fMB），应保持 gitignore" %
                  (path, len(data) / 1e6))
            continue
        blob = gh("repos/%s/git/blobs" % REPO, {
            "content": base64.b64encode(data).decode("ascii"),
            "encoding": "base64"}, method="POST")
        items.append({"path": path, "mode": "100644", "type": "blob",
                      "sha": blob["sha"]})
        print("  %s %s (%d bytes)" % (status, path, len(data)))

    print("重放 %d 项文件变更" % len(items))
    if args.dry_run:
        print("--dry-run：不修改远程 ref")
        return 0
    tree = gh("repos/%s/git/trees" % REPO,
              {"base_tree": remote_tree, "tree": items}, method="POST")
    commit = gh("repos/%s/git/commits" % REPO, {
        "message": message, "tree": tree["sha"], "parents": [remote_head]},
        method="POST")
    ref = gh("repos/%s/git/refs/heads/%s" % (REPO, BRANCH),
             {"sha": commit["sha"], "force": False}, method="PATCH")
    print("远程 %s 已更新至 %s" % (BRANCH, ref["object"]["sha"][:8]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
