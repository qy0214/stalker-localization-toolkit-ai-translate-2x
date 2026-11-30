# -*- coding: utf-8 -*-
"""X-Ray 存档解包：保留 vendor 通道，新增 xrkit_cli 安全回退。

vendor 来源为随包 ``stalker_fs.py``（STALKER-Localization-Toolkit，GPL-3.0）。
xrkit_cli 按“显式参数 > 环境变量 > 包内 > 宿主 > PATH”发现，调用形态为
``xrkit_cli --unpack-package <archive> <out> --only <voice-manifest>``。
所有归档条目先做逻辑路径校验；CLI 在独立 staging 中运行，readback 通过后才
发布到来源目录。除 out_dir 与调用方显式给出的 manifest 外不写其他路径。
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

from . import audio, detect
from .discovery import safe_logical_path

_ENGINE = None
_ENGINE_LOCK = threading.Lock()
_ENGINE_ERROR = None

XRKIT_ENV_VARS = (
    "XRKIT_CLI", "XRKIT_CLI_PATH",
    "STALKER_VOICE_XRKIT_CLI", "STALKER_VOICE_XRKIT_PATH",
)
_XRKIT_NAMES = ("xrkit_cli.exe", "xrkit_cli")


class XRKitError(RuntimeError):
    """带稳定错误码的解包/清单错误，供 UI 与 pipeline 判定 blocked。"""

    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class XRKitCli:
    path: str
    origin: str


def resolve_engine_dir():
    """vendor Python 引擎目录：环境变量 > 随包 vendor。"""
    env = os.environ.get("STALKER_VOICE_TOOLKIT_DIR")
    if env:
        cand = os.path.join(env, "file_system")
        if os.path.isfile(os.path.join(cand, "stalker_fs.py")):
            return cand
    here = os.path.dirname(os.path.abspath(__file__))
    vend = os.path.join(here, "vendor")
    if os.path.isfile(os.path.join(vend, "stalker_fs.py")):
        return vend
    raise RuntimeError(
        "找不到 stalker_fs 引擎：设 STALKER_VOICE_TOOLKIT_DIR，"
        "或确认 vendor/ 副本完整")


def _engine():
    """惰性 import vendor 引擎（线程安全；失败信息缓存）。"""
    global _ENGINE, _ENGINE_ERROR
    if _ENGINE is not None:
        return _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is not None:
            return _ENGINE
        try:
            eng_dir = resolve_engine_dir()
            if eng_dir not in sys.path:
                sys.path.insert(0, eng_dir)
            _ENGINE = __import__("stalker_fs")
        except Exception as exc:
            _ENGINE_ERROR = "%s: %s" % (type(exc).__name__, exc)
            raise RuntimeError("解包引擎加载失败：%s" % _ENGINE_ERROR)
    return _ENGINE


def _executable_candidates(value):
    if not value:
        return []
    path = os.path.abspath(os.path.expanduser(value))
    if os.path.isdir(path):
        return [os.path.join(path, name) for name in _XRKIT_NAMES]
    return [path]


def _packaged_xrkit_candidates():
    here = Path(__file__).resolve().parent
    roots = []
    if getattr(sys, "_MEIPASS", ""):
        roots.append(Path(sys._MEIPASS))
    roots.extend((here, here.parent, here.parent.parent))
    candidates = []
    for root in roots:
        for relative in ("xrkit/xrkit_cli.exe", "xrkit/xrkit_cli",
                         "xrkit_cli.exe", "xrkit_cli",
                         "bin/xrkit_cli.exe", "bin/xrkit_cli"):
            candidates.append(str(root / relative))
    return candidates


def _host_xrkit_candidates():
    roots = []
    for key in ("STALKER_HOST_DIR", "STALKER_VOICE_HOST_DIR"):
        if os.environ.get(key):
            roots.append(os.environ[key])
    if sys.argv and sys.argv[0]:
        roots.append(os.path.dirname(os.path.abspath(sys.argv[0])))
    if getattr(sys, "frozen", False) and sys.executable:
        roots.append(os.path.dirname(os.path.abspath(sys.executable)))
    candidates = []
    for root in roots:
        for relative in ("xrkit/xrkit_cli.exe", "xrkit/xrkit_cli",
                         "xrkit_cli.exe", "xrkit_cli",
                         "bin/xrkit_cli.exe", "bin/xrkit_cli"):
            candidates.append(os.path.join(root, relative))
    return candidates


def find_xrkit_cli(explicit=None, environ=None):
    """发现 xrkit_cli；返回 XRKitCli 或 None，不执行任何外部程序。"""
    environ = os.environ if environ is None else environ
    groups = []
    if explicit:
        groups.append(("explicit", _executable_candidates(explicit)))
    env_paths = []
    for key in XRKIT_ENV_VARS:
        env_paths.extend(_executable_candidates(environ.get(key)))
    groups.append(("environment", env_paths))
    groups.append(("package", _packaged_xrkit_candidates()))
    groups.append(("host", _host_xrkit_candidates()))
    for origin, candidates in groups:
        for candidate in candidates:
            if os.path.isfile(candidate):
                return XRKitCli(os.path.abspath(candidate), origin)
    found = shutil.which("xrkit_cli") or shutil.which("xrkit_cli.exe")
    if found:
        return XRKitCli(os.path.abspath(found), "path")
    return None


def xrkit_cli_status():
    """机器可读的 CLI 可用性；缺失时 code=xrkit_missing、blocked=True。"""
    cli = find_xrkit_cli()
    if cli is None:
        return {"ok": False, "blocked": True, "code": "xrkit_missing",
                "engine": "xrkit_cli",
                "message": "找不到 xrkit_cli；请放入包内/宿主目录、PATH，"
                           "或设置 XRKIT_CLI"}
    return {"ok": True, "blocked": False, "engine": "xrkit_cli",
            "path": cli.path, "origin": cli.origin}


def engine_status():
    """返回优先可用的解包通道，并保留另一通道诊断。"""
    try:
        eng = _engine()
        vendor = {"ok": True, "engine": "vendor", "blocked": False,
                  "dir": os.path.dirname(os.path.abspath(eng.__file__)),
                  "formats": sorted(getattr(eng, "FORMATS", {}).keys())}
        vendor["fallback"] = xrkit_cli_status()
        return vendor
    except Exception as exc:
        cli = xrkit_cli_status()
        if cli.get("ok"):
            return {**cli, "vendor_error": str(exc)}
        return {**cli, "vendor_error": str(exc), "formats": []}


def _norm_prefix(prefix):
    if prefix in (None, "", "."):
        return ""
    value = safe_logical_path(prefix)
    if value is None:
        raise XRKitError("unsafe_prefix", "解包前缀不安全: %r" % prefix)
    return value.casefold()


def _source_name(archive_path, source_name):
    value = source_name or detect.archive_source_name(archive_path)
    normalized = safe_logical_path(value)
    if normalized is None or "/" in normalized:
        raise XRKitError("unsafe_source_name", "来源名不安全: %r" % value)
    return normalized


def _safe_destination(root, relative):
    logical = safe_logical_path(relative)
    if logical is None or os.path.islink(root):
        return None
    root = os.path.realpath(os.path.abspath(root))
    destination = os.path.realpath(os.path.join(root, *logical.split("/")))
    try:
        if os.path.normcase(os.path.commonpath([root, destination])) != \
                os.path.normcase(root):
            return None
    except (ValueError, OSError):
        return None
    return destination


def _write_file(destination, data):
    parent = os.path.dirname(destination)
    os.makedirs(parent, exist_ok=True)
    with open(destination, "wb") as handle:
        handle.write(data)
    return True


def _add_error(stats, message):
    if len(stats["errors"]) < 20:
        stats["errors"].append(message)
    else:
        stats["truncated_errors"] = True


def _selected(path, prefix, voice_only, manifest_paths):
    logical = safe_logical_path(path)
    if logical is None:
        return None
    low = logical.casefold()
    if prefix and not low.startswith(prefix + "/"):
        return None
    if voice_only and (not low.endswith(audio.AUDIO_EXTENSIONS)
                       or not audio.is_speech_path(logical)):
        return None
    if manifest_paths is not None and low not in manifest_paths:
        return None
    return logical


def read_voice_manifest(path):
    """读取每行一个归档相对路径的语音清单，拒绝路径穿越。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            lines = handle.read().splitlines()
    except OSError as exc:
        raise XRKitError("manifest_missing", "语音清单不可读: %s" % exc) from exc
    result, seen = [], set()
    for line in lines:
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        logical = safe_logical_path(value)
        if logical is None:
            raise XRKitError("unsafe_manifest_path",
                             "语音清单包含不安全路径: %r" % value)
        key = logical.casefold()
        if key not in seen:
            seen.add(key)
            result.append(logical)
    return result


def write_voice_manifest(paths, manifest_path):
    """把条目/字符串清单写成 xrkit_cli --only 可用的 UTF-8 文本。"""
    selected, seen = [], set()
    for item in paths:
        value = item.get("path", "") if isinstance(item, dict) else item
        logical = safe_logical_path(value)
        if logical is None:
            raise XRKitError("unsafe_manifest_path",
                             "语音清单包含不安全路径: %r" % value)
        if not logical.casefold().endswith(audio.AUDIO_EXTENSIONS):
            continue
        if not audio.is_speech_path(logical):
            continue
        key = logical.casefold()
        if key not in seen:
            seen.add(key)
            selected.append(logical)
    target = os.path.abspath(manifest_path)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".voice-manifest-", suffix=".tmp",
                                     dir=os.path.dirname(target))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            for path in selected:
                handle.write(path + "\n")
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return target


def _list_vendor_entries(archive_path):
    eng = _engine()
    try:
        if eng.sqfs_check(archive_path) == "sqfs":
            items = eng.sqfs_list(archive_path)
            if items is None:
                raise RuntimeError(getattr(eng, "sqfs_last_error", None)
                                   or "SquashFS 清单读取失败")
            return eng, items, "SquashFS"
    except Exception:
        pass
    raw = eng.load_db(archive_path)
    fmt = eng.auto_detect(raw)
    entries = eng.unpack_db(raw, fmt) if fmt else []
    return eng, entries, fmt or "unknown"


def _manifest_paths(voice_manifest):
    if not voice_manifest:
        return None
    return {path.casefold() for path in read_voice_manifest(voice_manifest)}


def _readback(root, expected, allowed=None):
    """验证存在性、大小与允许集合；不读取/解码音频内容。"""
    report = {"ok": False, "checked": 0, "missing": [], "size_mismatches": [],
              "unexpected": [], "unsafe": [], "errors": []}
    actual = set()
    if os.path.isdir(root):
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames
                           if not os.path.islink(os.path.join(dirpath, name))]
            for filename in filenames:
                full = os.path.join(dirpath, filename)
                rel = os.path.relpath(full, root).replace("\\", "/")
                logical = safe_logical_path(rel)
                if logical is None or os.path.islink(full):
                    report["unsafe"].append(rel)
                    continue
                actual.add(logical.casefold())
    for path, size in expected.items():
        report["checked"] += 1
        destination = _safe_destination(root, path)
        if destination is None or not os.path.isfile(destination):
            report["missing"].append(path)
        elif size is not None and os.path.getsize(destination) != size:
            report["size_mismatches"].append(path)
    if allowed is not None:
        report["unexpected"] = sorted(actual - set(allowed))
        report["missing"] = sorted(set(allowed) - actual)
        report["checked"] = len(set(allowed))
    report["ok"] = not any(report[key] for key in
                           ("missing", "size_mismatches", "unexpected",
                            "unsafe", "errors"))
    return report


def _base_stats(archive_path, source, engine):
    return {"archive": os.path.abspath(archive_path), "source": source,
            "engine": engine, "total": 0, "matched": 0, "extracted": 0,
            "failed": 0, "skipped_dirs": 0, "bytes": 0, "errors": [],
            "truncated_errors": False, "cancelled": False, "format": None,
            "blocked": False, "code": "", "readback": None}


def _extract_vendor(archive_path, out_dir, prefix, progress, cancel, source,
                    voice_only, manifest_paths, do_readback):
    eng = _engine()
    root_out = os.path.join(out_dir, source)
    stats = _base_stats(archive_path, source, "vendor")
    try:
        if eng.sqfs_check(archive_path) == "sqfs":
            return _extract_sqfs(eng, archive_path, root_out, prefix, stats,
                                 progress, cancel, voice_only, manifest_paths,
                                 do_readback)
    except Exception:
        pass
    raw = eng.load_db(archive_path)
    fmt = eng.auto_detect(raw)
    stats["format"] = fmt or "unknown"
    entries = eng.unpack_db(raw, fmt) if fmt else []
    stats["total"] = len(entries)
    if not entries:
        stats["blocked"] = True
        stats["code"] = "vendor_parse_failed"
        _add_error(stats, "条目表为空或无法解析（fmt=%r）" % fmt)
        return stats
    expected = {}
    done = 0
    for entry in entries:
        if cancel is not None and cancel.is_set():
            stats["cancelled"] = True
            break
        done += 1
        if progress is not None and done % 50 == 0:
            progress(done, stats["total"])
        raw_path = entry.get("path") or ""
        if entry.get("is_dir"):
            stats["skipped_dirs"] += 1
            continue
        logical = _selected(raw_path, prefix, voice_only, manifest_paths)
        if logical is None:
            if safe_logical_path(raw_path) is None:
                stats["failed"] += 1
                _add_error(stats, "路径不安全: %s" % raw_path)
            continue
        stats["matched"] += 1
        destination = _safe_destination(root_out, logical)
        data = eng.extract_file(raw, entry)
        if destination is None or data is None:
            stats["failed"] += 1
            _add_error(stats, "提取失败: %s" % raw_path)
            continue
        try:
            _write_file(destination, data)
        except OSError as exc:
            stats["failed"] += 1
            _add_error(stats, "落盘失败: %s (%s)" % (raw_path, exc))
            continue
        expected[logical.casefold()] = len(data)
        stats["extracted"] += 1
        stats["bytes"] += len(data)
    if progress is not None:
        progress(done, stats["total"])
    if do_readback:
        stats["readback"] = _readback(root_out, expected)
        if not stats["readback"]["ok"]:
            stats["failed"] += len(stats["readback"]["missing"])
    return stats


def _extract_sqfs(eng, archive_path, root_out, prefix, stats, progress, cancel,
                  voice_only, manifest_paths, do_readback):
    stats["format"] = "SquashFS"
    items = eng.sqfs_list(archive_path)
    if items is None:
        stats["blocked"] = True
        stats["code"] = "sqfs_list_failed"
        _add_error(stats, "sqfs_list 失败（缺外部工具或镜像损坏）：%s" %
                   (getattr(eng, "sqfs_last_error", None) or "未知原因"))
        return stats
    stats["total"] = len(items)
    selected, expected = [], {}
    for item in items:
        raw_path = item.get("path") or item.get("name") or ""
        if item.get("is_dir"):
            stats["skipped_dirs"] += 1
            continue
        logical = _selected(raw_path, prefix, voice_only, manifest_paths)
        if logical is None:
            if safe_logical_path(raw_path) is None:
                stats["failed"] += 1
                _add_error(stats, "路径不安全: %s" % raw_path)
            continue
        stats["matched"] += 1
        selected.append((logical, raw_path))
        expected[logical.casefold()] = item.get("size_real")
    done = 0
    for logical, raw_path in selected:
        if cancel is not None and cancel.is_set():
            stats["cancelled"] = True
            break
        done += 1
        if progress is not None and done % 50 == 0:
            progress(done, len(selected))
        destination = _safe_destination(root_out, logical)
        if destination is None:
            stats["failed"] += 1
            continue
        try:
            eng.sqfs_extract(archive_path, os.path.dirname(destination),
                             [{"path": raw_path}])
            if not os.path.isfile(destination):
                raise OSError(getattr(eng, "sqfs_extract_last_error", None)
                              or "条目未落盘")
            size = os.path.getsize(destination)
        except Exception as exc:
            stats["failed"] += 1
            _add_error(stats, "sqfs 提取失败: %s (%s)" % (raw_path, exc))
            continue
        expected[logical.casefold()] = size
        stats["extracted"] += 1
        stats["bytes"] += size
    if progress is not None:
        progress(done, len(selected))
    if do_readback:
        stats["readback"] = _readback(root_out, expected)
        if not stats["readback"]["ok"]:
            stats["failed"] += len(stats["readback"]["missing"])
    return stats


def _temporary_voice_manifest(out_dir, source, archive_path):
    _eng, entries, _fmt = _list_vendor_entries(archive_path)
    paths = [entry.get("path", "") for entry in entries
             if not entry.get("is_dir")]
    os.makedirs(out_dir, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=".%s-voice-" % source, suffix=".txt",
                                dir=out_dir)
    os.close(fd)
    try:
        write_voice_manifest(paths, path)
    except Exception:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    return path


def _extract_xrkit(archive_path, out_dir, prefix, progress, cancel, source,
                   voice_only, voice_manifest, cli_path, do_readback, timeout):
    cli = find_xrkit_cli(cli_path)
    if cli is None:
        raise XRKitError("xrkit_missing", xrkit_cli_status()["message"])
    generated_manifest = bool(voice_only and not voice_manifest)
    if generated_manifest:
        try:
            voice_manifest = _temporary_voice_manifest(out_dir, source, archive_path)
        except Exception as exc:
            raise XRKitError(
                "voice_manifest_missing",
                "xrkit_cli 只解语音清单时必须提供 voice_manifest；"
                "无法从 vendor 自动生成: %s" % exc) from exc
    try:
        original_manifest_paths = (read_voice_manifest(voice_manifest)
                                   if voice_manifest else None)
    except Exception:
        if generated_manifest and voice_manifest and os.path.exists(voice_manifest):
            try:
                os.unlink(voice_manifest)
            except OSError:
                pass
        raise
    manifest_paths = ({path.casefold() for path in original_manifest_paths}
                      if original_manifest_paths is not None else None)
    if voice_only:
        manifest_paths = {path for path in (manifest_paths or set())
                          if path.endswith(audio.AUDIO_EXTENSIONS)
                          and audio.is_speech_path(path)
                          and (not prefix or path.startswith(prefix + "/"))}
    stats = _base_stats(archive_path, source, "xrkit_cli")
    stats["format"] = detect.archive_format(archive_path)
    stats["cli"] = cli.path
    stats["cli_origin"] = cli.origin
    os.makedirs(out_dir, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=".xrkit-staging-", dir=out_dir)
    root_out = os.path.join(out_dir, source)
    try:
        command = [cli.path, "--unpack-package", os.path.abspath(archive_path),
                   staging]
        if voice_manifest:
            filtered = voice_manifest
            original_set = ({path.casefold() for path in original_manifest_paths}
                            if original_manifest_paths is not None else set())
            if voice_only and original_set != set(manifest_paths or ()):
                fd, filtered = tempfile.mkstemp(prefix=".xrkit-only-", suffix=".txt",
                                                dir=out_dir)
                os.close(fd)
                stats["temporary_manifest"] = filtered
                write_voice_manifest(sorted(manifest_paths or ()), filtered)
            command.extend(["--only", os.path.abspath(filtered)])
        if cancel is not None and cancel.is_set():
            stats["cancelled"] = True
            return stats
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW
                if sys.platform == "win32" else 0)
        except subprocess.TimeoutExpired:
            stats["blocked"] = True
            stats["code"] = "xrkit_timeout"
            _add_error(stats, "xrkit_cli 超时")
            return stats
        except OSError as exc:
            stats["blocked"] = True
            stats["code"] = "xrkit_execute_failed"
            _add_error(stats, "xrkit_cli 启动失败: %s" % exc)
            return stats
        if cancel is not None and cancel.is_set():
            stats["cancelled"] = True
            return stats
        if completed.returncode != 0:
            stats["failed"] = 1
            _add_error(stats, "xrkit_cli 退出 %s: %s" %
                       (completed.returncode,
                        (completed.stderr or completed.stdout or "").strip()))
            return stats
        files = []
        for dirpath, dirnames, filenames in os.walk(staging):
            dirnames[:] = [name for name in dirnames
                           if not os.path.islink(os.path.join(dirpath, name))]
            for filename in filenames:
                full = os.path.join(dirpath, filename)
                rel = os.path.relpath(full, staging).replace("\\", "/")
                logical = safe_logical_path(rel)
                if logical is None or os.path.islink(full):
                    stats["failed"] += 1
                    _add_error(stats, "CLI 输出路径不安全: %s" % rel)
                    continue
                files.append((logical, full))
        allowed = manifest_paths
        stats["matched"] = len(allowed) if allowed is not None else len(files)
        expected = {logical.casefold(): None for logical, _full in files}
        staging_readback = _readback(staging, expected, allowed)
        if not staging_readback["ok"]:
            stats["failed"] = max(stats["failed"], 1)
            stats["readback"] = staging_readback
            _add_error(stats, "xrkit staging readback 未通过")
            return stats
        published = 0
        for logical, full in files:
            destination = _safe_destination(root_out, logical)
            if destination is None:
                stats["failed"] += 1
                continue
            try:
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                os.replace(full, destination)
            except OSError as exc:
                stats["failed"] += 1
                _add_error(stats, "发布失败: %s (%s)" % (logical, exc))
                continue
            stats["bytes"] += os.path.getsize(destination)
            published += 1
        stats["extracted"] = published
        if do_readback:
            final_expected = {}
            for logical, _full in files:
                destination = _safe_destination(root_out, logical)
                if destination and os.path.isfile(destination):
                    final_expected[logical.casefold()] = os.path.getsize(destination)
            stats["readback"] = _readback(root_out, final_expected,
                                          set(allowed) if allowed is not None else None)
            if not stats["readback"]["ok"]:
                stats["failed"] += len(stats["readback"]["missing"])
        if progress is not None:
            progress(published, stats["matched"])
        return stats
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if generated_manifest and voice_manifest and os.path.exists(voice_manifest):
            try:
                os.unlink(voice_manifest)
            except OSError:
                pass
        filtered = stats.get("temporary_manifest")
        if filtered and os.path.exists(filtered):
            try:
                os.unlink(filtered)
            except OSError:
                pass


def extract_archive(archive_path, out_dir, prefix="sounds", progress=None,
                    cancel=None, source_name=None, *, engine="auto",
                    voice_only=False, voice_manifest=None, xrkit_cli=None,
                    readback=True, timeout=600):
    """解一个存档；保留 vendor 默认通道，失败时可回退 xrkit_cli。

    ``voice_only=True`` 仅提取 OGG/WAV 语音路径；传 ``voice_manifest`` 时还要求
    精确命中清单。``readback=True`` 验证输出存在性与大小。所有路径偏差计入
    ``failed``，不会把越界条目写到 out_dir 外。
    """
    engine = (engine or "auto").lower()
    if engine not in ("auto", "vendor", "xrkit_cli"):
        raise ValueError("未知解包通道: %s" % engine)
    archive_path = os.path.abspath(archive_path)
    if not os.path.isfile(archive_path):
        raise XRKitError("archive_missing", "存档不存在: %s" % archive_path)
    out_dir = os.path.abspath(out_dir)
    source = _source_name(archive_path, source_name)
    pref = _norm_prefix(prefix)
    manifest_paths = _manifest_paths(voice_manifest)
    if engine == "xrkit_cli":
        return _extract_xrkit(archive_path, out_dir, pref, progress, cancel,
                              source, voice_only, voice_manifest, xrkit_cli,
                              readback, timeout)
    try:
        result = _extract_vendor(archive_path, out_dir, pref, progress, cancel,
                                 source, voice_only, manifest_paths, readback)
    except Exception as vendor_exc:
        if engine == "vendor":
            raise
        result = None
        vendor_error = vendor_exc
    else:
        vendor_error = None
        if not result.get("blocked"):
            return result
    try:
        return _extract_xrkit(archive_path, out_dir, pref, progress, cancel,
                              source, voice_only, voice_manifest, xrkit_cli,
                              readback, timeout)
    except XRKitError as cli_exc:
        if result is not None:
            result["fallback_error"] = str(cli_exc)
            result["fallback_code"] = cli_exc.code
            return result
        raise XRKitError("extraction_unavailable",
                         "vendor 与 xrkit_cli 均不可用: %s; %s" %
                         (vendor_error, cli_exc),
                         {"vendor_error": str(vendor_error),
                          "xrkit_error": cli_exc.code}) from cli_exc


def extract_many(archives, out_dir, prefix="sounds", progress=None, cancel=None,
                 **kwargs):
    """批量解包：archives 为 [(path, source_name)]。"""
    results = []
    for path, name in archives:
        if cancel is not None and cancel.is_set():
            break
        results.append(extract_archive(path, out_dir, prefix=prefix,
                                       progress=progress, cancel=cancel,
                                       source_name=name, **kwargs))
    return results


def find_archives(game_root, recursive=True):
    """挑出可解包存档（绝对路径 + 完整后缀剥离后的来源名）。"""
    out = []
    for rel in detect.list_archives(game_root, recursive=recursive):
        full = os.path.join(game_root, rel)
        out.append((full, detect.archive_source_name(rel)))
    return out


__all__ = [
    "XRKitError", "XRKitCli", "find_xrkit_cli", "xrkit_cli_status",
    "engine_status", "extract_archive", "extract_many", "find_archives",
    "read_voice_manifest", "write_voice_manifest", "XRKIT_ENV_VARS",
]
