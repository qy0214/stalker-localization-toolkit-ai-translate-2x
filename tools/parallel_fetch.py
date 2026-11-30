# -*- coding: utf-8 -*-
"""多线程分段并行下载（阿里云镜像单连接限速 ~160KB/s 时用）。

8 线程 Range 并行，已下段跳过（可重跑续传），全部完成后按序合并。
"""
from __future__ import annotations

import concurrent.futures
import os
import sys
import urllib.request
from pathlib import Path

URL = ("https://mirrors.aliyun.com/pytorch-wheels/cu130/"
       "torch-2.11.0%2Bcu130-cp312-cp312-win_amd64.whl")
OUT = Path(__file__).resolve().parent.parent / "tmp" / "torch_cu130_cp312_win.whl"
SEGMENTS = Path(__file__).resolve().parent.parent / "tmp" / "cu130_parts"
THREADS = 8


def fetch_range(start: int, end: int, index: int) -> None:
    part = SEGMENTS / f"part_{index:02d}"
    expected = end - start + 1
    if part.exists() and part.stat().st_size == expected:
        return
    req = urllib.request.Request(URL, headers={"Range": f"bytes={start}-{end}"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(part, "wb") as fh:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
    if part.stat().st_size != expected:
        raise IOError(f"段 {index} 大小不符：{part.stat().st_size} != {expected}")


def main() -> int:
    req = urllib.request.Request(URL, method="HEAD")
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers["Content-Length"])
    print(f"总大小 {total/1e6:.0f} MB，{THREADS} 线程并行", flush=True)
    SEGMENTS.mkdir(parents=True, exist_ok=True)
    bounds = []
    step = total // THREADS
    for index in range(THREADS):
        start = index * step
        end = total - 1 if index == THREADS - 1 else start + step - 1
        bounds.append((start, end, index))
    with concurrent.futures.ThreadPoolExecutor(THREADS) as pool:
        futures = {pool.submit(fetch_range, *b): b for b in bounds}
        done = 0
        for future in concurrent.futures.as_completed(futures):
            future.result()
            done += 1
            fetched = sum(p.stat().st_size for p in SEGMENTS.glob("part_*"))
            print(f"段 {done}/{THREADS} 完成，累计 {fetched/1e6:.0f}/{total/1e6:.0f} MB",
                  flush=True)
    with open(OUT, "wb") as out:
        for start, end, index in bounds:
            with open(SEGMENTS / f"part_{index:02d}", "rb") as fh:
                shutil_copyfileobj(fh, out)
    if OUT.stat().st_size != total:
        raise IOError(f"合并大小不符：{OUT.stat().st_size} != {total}")
    print(f"完成：{OUT} ({OUT.stat().st_size/1e6:.0f} MB)")
    return 0


def shutil_copyfileobj(fh, out):
    import shutil
    shutil.copyfileobj(fh, out, 1 << 20)


if __name__ == "__main__":
    sys.exit(main())
