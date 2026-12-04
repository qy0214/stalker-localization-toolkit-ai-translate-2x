# -*- coding: utf-8 -*-
"""Voice MOD encoding, validation and archive delivery."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

PACK_FORMAT = "zh-voice-pack/1"
OGG_SAMPLE_RATE = 44100
WAV_SAMPLE_RATE = 22050


def normalize_sound_path(value, lowercase=False):
    text = str(value or "").strip().replace("\\", "/")
    parts = [part for part in text.split("/") if part]
    if parts and parts[0].lower() in ("sounds", "sound"):
        parts = parts[1:]
    normalized = "/".join(parts)
    if lowercase:
        normalized = normalized.lower()
    path = Path(normalized)
    if not normalized or path.is_absolute() or ".." in path.parts:
        raise ValueError("不安全的 sound_path：%r" % value)
    if path.suffix.lower() not in (".ogg", ".wav"):
        raise ValueError("sound_path 必须是 .ogg 或 .wav：%r" % value)
    return normalized


def _sha1_file(path):
    digest = hashlib.sha1(usedforsecurity=False)
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".zhv_pack_", suffix=".tmp",
                                     dir=str(path.parent))
    os.close(fd)
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def _diagnose_missing_index(wav_dir):
    """缺 _index.csv 时按 TTS 产物状态给出可执行的具体提示（0.3.7）。"""
    wav_dir = Path(wav_dir)
    manifest_path = wav_dir / "tts_manifest.json"
    quality_path = wav_dir / "tts_quality_report.json"

    def _read(path):
        try:
            with open(path, encoding="utf-8-sig") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    manifest = _read(manifest_path)
    quality = _read(quality_path)
    if not manifest and not quality:
        return ("找不到 _index.csv：该目录尚未运行 TTS，或 WAV 目录填错"
                "（应为 游戏根/ZH_VOICE_WORK/wav）。请先在 ⑤ 页完成 TTS 合成。")
    if manifest.get("cancelled") or quality.get("cancelled"):
        generated = manifest.get("generated", quality.get("generated", "?"))
        return ("找不到 _index.csv：TTS 已被取消（已生成 %s 条），"
                "请重新进入 ⑤ 页续跑完成后再组包。" % generated)
    failed = quality.get("failed", manifest.get("failed", 0))
    if failed:
        return ("找不到 _index.csv：TTS 有 %s 条失败，请回到 ⑤ 页处理失败项"
                "（失败行保留原声）后再组包。" % failed)
    return ("找不到 _index.csv：TTS 产物不完整（tts_manifest.json 存在但索引缺失），"
            "请重新进入 ⑤ 页完成 TTS 合成后再组包。")


def load_manifest(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or data.get("_format") != PACK_FORMAT:
        raise ValueError("语音包 manifest 格式不符")
    if not isinstance(data.get("entries"), list):
        raise ValueError("语音包 manifest entries 必须是数组")
    sounds = set()
    for entry in data["entries"]:
        if not isinstance(entry, dict):
            raise ValueError("语音包 manifest 含非法条目")
        sound = normalize_sound_path(entry.get("sound"))
        key = sound.casefold()
        if key in sounds:
            raise ValueError("语音包 manifest 含重复 sound_path")
        sounds.add(key)
    return data


def _load_index(path):
    rows = []
    seen = set()
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        for line, row in enumerate(csv.DictReader(handle), 2):
            wav = str(row.get("wav") or "").strip()
            if not wav:
                continue
            sound = normalize_sound_path(row.get("sound"))
            key = sound.casefold()
            if key in seen:
                raise ValueError("_index.csv 含重复输出路径：%s（第 %d 行）" % (sound, line))
            seen.add(key)
            rows.append({
                "wav": wav,
                "sound": sound,
                "character": str(row.get("char") or "").strip(),
                "line": line,
            })
    return rows


def _argv(tool):
    return list(tool) if isinstance(tool, (list, tuple)) else [tool]


def probe_duration(ffprobe, path):
    if not Path(path).is_file():
        return None
    try:
        import soundfile
        return float(soundfile.info(str(path)).duration)
    except Exception:
        pass
    if not ffprobe:
        return None
    proc = subprocess.run(
        [*_argv(ffprobe), "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace", check=False)
    if proc.returncode:
        return None
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return None


def decoded_audio_metrics(path):
    import numpy as np
    import soundfile

    frames = 0
    sum_squares = 0.0
    peak = 0.0
    with soundfile.SoundFile(str(path)) as audio:
        sample_rate = audio.samplerate
        while True:
            block = audio.read(65536, dtype="float32", always_2d=False)
            if len(block) == 0:
                break
            values = np.asarray(block, dtype=np.float32)
            sum_squares += float(np.sum(np.square(values), dtype=np.float64))
            peak = max(peak, float(np.max(np.abs(values))) if values.size else 0.0)
            frames += len(values)
    duration = frames / float(sample_rate) if sample_rate else 0.0
    rms = (sum_squares / frames) ** 0.5 if frames else 0.0
    return {"duration": duration, "rms": rms, "peak": peak}


def _remove_tree(path):
    path = Path(path)
    if path.exists():
        shutil.rmtree(path)


def _publish_staging(staging, final):
    backup = final.with_name("." + final.name + ".backup")
    _remove_tree(backup)
    moved_old = False
    try:
        if final.exists():
            os.replace(final, backup)
            moved_old = True
        os.replace(staging, final)
    except Exception:
        if moved_old and backup.exists() and not final.exists():
            os.replace(backup, final)
        raise
    finally:
        if final.exists() and backup.exists():
            _remove_tree(backup)


def _time_stretch(source, destination, original_duration):
    import librosa
    import numpy as np
    import soundfile

    waveform, sample_rate = soundfile.read(
        str(source), dtype="float32", always_2d=False)
    if waveform.ndim > 1:
        waveform = waveform.mean(axis=1)
    source_duration = len(waveform) / float(sample_rate)
    target_duration = original_duration * 1.15
    waveform = librosa.effects.time_stretch(
        waveform, rate=source_duration / target_duration)
    peak = float(np.max(np.abs(waveform))) if waveform.size else 0.0
    if peak > 1.0:
        waveform = waveform / peak
    soundfile.write(str(destination), waveform, sample_rate, subtype="PCM_16")


def _encode_audio(source, target, ffmpeg):
    if target.suffix.lower() == ".wav":
        import numpy as np
        import soundfile
        from math import gcd
        from scipy.signal import resample_poly

        waveform, sample_rate = soundfile.read(
            str(source), dtype="float32", always_2d=False)
        if waveform.ndim > 1:
            waveform = waveform.mean(axis=1)
        if sample_rate != WAV_SAMPLE_RATE:
            divisor = gcd(int(sample_rate), WAV_SAMPLE_RATE)
            waveform = resample_poly(
                waveform, WAV_SAMPLE_RATE // divisor,
                int(sample_rate) // divisor)
        peak = float(np.max(np.abs(waveform))) if waveform.size else 0.0
        if peak > 1.0:
            waveform = waveform / peak
        soundfile.write(str(target), waveform, WAV_SAMPLE_RATE, subtype="PCM_16")
        return
    command = [
        *_argv(ffmpeg), "-y", "-nostdin", "-i", str(source),
        "-ar", str(OGG_SAMPLE_RATE), "-ac", "1", "-c:a", "libvorbis",
        "-q:a", "6", str(target),
    ]
    proc = subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace", check=False)
    if proc.returncode:
        raise RuntimeError(
            f"ffmpeg exit {proc.returncode}: {proc.stderr.strip()[-300:]}")


def _prune_empty_dirs(root, directory):
    """从 directory 向上清理空目录，直到 root 为止（不删除 root 本身）。"""
    root = Path(root).resolve()
    current = Path(directory)
    while current.is_dir() and current.resolve() != root:
        try:
            next(current.iterdir())
            return
        except StopIteration:
            pass
        try:
            current.rmdir()
        except OSError:
            return
        current = current.parent


def pack_voice_mod(wav_dir, game_root, mod_name, *, ffmpeg=None, ffprobe=None,
                   orig_root=None, cancel=None, progress=None, staging=False,
                   allow_failed_publish=False):
    """组包语音 MOD。

    allow_failed_publish=True 时（增量预览专用）：存在失败条目也允许发布，
    失败条目只保留在 manifest（status=failed），不会写入音频树——
    最终正式包仍必须 failed=0 才发布，语义不变。
    """
    wav_dir = Path(wav_dir).expanduser().resolve()
    game_root = Path(game_root).expanduser().resolve()
    if not wav_dir.is_dir():
        raise ValueError("WAV 目录不存在：%s" % wav_dir)
    if not game_root.is_dir():
        raise ValueError("游戏根目录不存在：%s" % game_root)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", str(mod_name or "")):
        raise ValueError("MOD 名只能含字母、数字、点、下划线和连字符")
    index_path = wav_dir / "_index.csv"
    if not index_path.is_file():
        raise ValueError(_diagnose_missing_index(wav_dir))
    rows = _load_index(index_path)
    final_root = game_root / "MODS" / ("ZH_Voice_%s" % mod_name)
    stage_root = final_root.with_name("." + final_root.name + ".staging")
    if staging:
        _remove_tree(stage_root)
        if final_root.exists():
            shutil.copytree(final_root, stage_root)
        else:
            stage_root.mkdir(parents=True, exist_ok=True)
        mod_root = stage_root
    else:
        mod_root = final_root
    sounds_root = mod_root / "gamedata" / "sounds"
    manifest_path = mod_root / "voice_manifest.json"
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    if manifest_path.is_file():
        manifest = load_manifest(str(manifest_path))
    else:
        manifest = {
            "_format": PACK_FORMAT,
            "mod_name": mod_name,
            "game_root": str(game_root),
            "created": now,
            "updated": now,
            "sample_rate": "mixed",
            "channels": 1,
            "codec": "vorbis_or_pcm16",
            "quality": 6,
            "entries": [],
        }
    by_sound = {entry["sound"].casefold(): entry for entry in manifest["entries"]}
    resumed = 0
    cancelled = False
    failed = 0
    for index, row in enumerate(rows, 1):
        if cancel is not None and cancel.is_set():
            cancelled = True
            break
        source = (wav_dir / row["wav"]).resolve()
        try:
            source.relative_to(wav_dir)
        except ValueError as exc:
            raise ValueError("WAV 路径越界：%s" % row["wav"]) from exc
        target = (sounds_root / row["sound"]).resolve()
        try:
            target.relative_to(sounds_root.resolve())
        except ValueError as exc:
            raise ValueError("输出路径越界：%s" % row["sound"]) from exc
        key = row["sound"].casefold()
        entry = by_sound.get(key)
        if entry is None:
            entry = {
                "sound": row["sound"], "character": row["character"],
                "status": "pending", "wav_sha1": "", "error": "",
                "original_duration": None, "output_duration": None,
                "duration_ratio": None, "updated": now,
            }
            by_sound[key] = entry
            manifest["entries"].append(entry)
        try:
            wav_hash = _sha1_file(source)
        except OSError as exc:
            entry.update(status="failed", error=f"missing wav: {exc}", updated=now)
            failed += 1
            continue
        if (entry.get("status") == "generated" and target.is_file()
                and entry.get("wav_sha1") == wav_hash):
            duration = probe_duration(ffprobe, target)
            if duration and duration > 0:
                resumed += 1
                continue
        target.parent.mkdir(parents=True, exist_ok=True)
        # Remember whether a usable target already existed before this attempt.
        # A re-encode failure must not destroy the previous successful audio.
        target_existed_before = target.is_file()
        temporary = None
        adjusted = None
        try:
            original = probe_duration(ffprobe, Path(orig_root) / row["sound"]) \
                if orig_root else None
            source_duration = probe_duration(ffprobe, source)
            encoding_source = source
            if original and source_duration and source_duration > original * 1.4:
                fd, adjusted_name = tempfile.mkstemp(
                    prefix=".zhv_fit_", suffix=".wav", dir=str(target.parent))
                os.close(fd)
                adjusted = Path(adjusted_name)
                _time_stretch(source, adjusted, original)
                encoding_source = adjusted
            fd, temporary_name = tempfile.mkstemp(
                prefix=".zhv_", suffix=target.suffix, dir=str(target.parent))
            os.close(fd)
            temporary = Path(temporary_name)
            _encode_audio(encoding_source, temporary, ffmpeg)
            if not temporary.is_file() or temporary.stat().st_size < 1000:
                raise RuntimeError("编码输出为空")
            metrics = decoded_audio_metrics(temporary)
            if metrics["duration"] <= 0:
                raise RuntimeError("编码输出时长为零")
            if metrics["rms"] < 0.0005:
                raise RuntimeError("编码输出接近静音")
            if original and metrics["duration"] / original > 1.5:
                raise RuntimeError(
                    f"配音时长仍超限：{metrics['duration'] / original:.2f}x 原音")
            os.replace(temporary, target)
            temporary = None
        except Exception as exc:
            entry.update(status="failed", error=f"{type(exc).__name__}: {str(exc)[:300]}",
                         wav_sha1=wav_hash, updated=now)
            failed += 1
            # Only clean up a target created by this attempt. Keep any file
            # that was already present so a failed re-encode cannot destroy
            # previously generated, usable audio.
            if not target_existed_before and target.exists():
                target.unlink()
            continue
        finally:
            if temporary and temporary.exists():
                temporary.unlink()
            if adjusted and adjusted.exists():
                adjusted.unlink()
        entry.update(
            status="generated", error="", wav_sha1=wav_hash,
            original_duration=original, output_duration=metrics["duration"],
            duration_ratio=metrics["duration"] / original if original else None,
            output_rms=metrics["rms"], output_peak=metrics["peak"],
            sample_rate=WAV_SAMPLE_RATE if target.suffix.lower() == ".wav" else OGG_SAMPLE_RATE,
            codec="pcm_s16le" if target.suffix.lower() == ".wav" else "libvorbis",
            updated=now)
        if index % 25 == 0:
            _atomic_json(manifest_path, manifest)
        if progress is not None:
            progress(index, len(rows), row["sound"])
    # 镜像当前索引：上一版 manifest 中已不在本次 _index.csv 的条目必须移除，
    # 否则被删掉的旧台词会连同旧音频继续发布进 MOD。
    current_keys = {row["sound"].casefold() for row in rows}
    stale_entries = [entry for entry in manifest["entries"]
                     if str(entry.get("sound") or "").casefold() not in current_keys]
    if stale_entries:
        manifest["entries"] = [
            entry for entry in manifest["entries"]
            if str(entry.get("sound") or "").casefold() in current_keys]
        for entry in stale_entries:
            sound = str(entry.get("sound") or "")
            if not sound:
                continue
            stale_target = (sounds_root / sound).resolve()
            try:
                stale_target.relative_to(sounds_root.resolve())
            except ValueError:
                continue
            if stale_target.is_file():
                stale_target.unlink()
                _prune_empty_dirs(sounds_root, stale_target.parent)
    manifest["entries"] = sorted(manifest["entries"], key=lambda item: item["sound"])
    manifest["updated"] = now
    manifest["generated"] = sum(entry["status"] == "generated"
                                for entry in manifest["entries"])
    manifest["failed"] = failed
    manifest["resumed"] = resumed
    manifest["long_duration"] = sum(
        (entry.get("duration_ratio") or 0) > 1.5
        for entry in manifest["entries"])
    manifest["cancelled"] = cancelled
    _atomic_json(manifest_path, manifest)
    published = (not cancelled) and (allow_failed_publish or not failed)
    if staging and published:
        _publish_staging(stage_root, final_root)
        mod_root = final_root
        manifest_path = final_root / "voice_manifest.json"
    return {
        "mod_root": str(final_root if published else mod_root),
        "manifest_file": str(manifest_path),
        "staging_root": str(stage_root) if staging and not published else "",
        "total": len(manifest["entries"]),
        "generated": manifest["generated"],
        "failed": manifest["failed"],
        "resumed": resumed,
        "long_duration": manifest["long_duration"],
        "cancelled": cancelled,
        "published": published,
    }


def validate_voice_mod(mod_root, expected_paths=None, ffprobe=None):
    mod_root = Path(mod_root).expanduser().resolve()
    manifest = load_manifest(str(mod_root / "voice_manifest.json"))
    generated = {
        entry["sound"] for entry in manifest["entries"]
        if entry.get("status") == "generated"
    }
    generated_keys = {path.casefold() for path in generated}
    sounds_root = mod_root / "gamedata" / "sounds"
    disk_paths = {
        path.relative_to(sounds_root).as_posix()
        for path in sounds_root.rglob("*")
        if path.is_file() and path.suffix.lower() in (".ogg", ".wav")
    } if sounds_root.is_dir() else set()
    missing = []
    undecodable = []
    near_silent = []
    duration_outliers = []
    for entry in manifest["entries"]:
        if entry.get("status") != "generated":
            continue
        target = sounds_root / entry["sound"]
        if not target.is_file() or target.stat().st_size == 0:
            missing.append(entry["sound"])
            continue
        try:
            metrics = decoded_audio_metrics(target)
            if metrics["duration"] <= 0:
                raise ValueError("zero duration")
            if metrics["rms"] < 0.0005:
                near_silent.append(entry["sound"])
        except Exception:
            undecodable.append(entry["sound"])
        if (entry.get("duration_ratio") or 0) > 1.5:
            duration_outliers.append(entry["sound"])
    expected = {normalize_sound_path(path) for path in (expected_paths or set())}
    extra = {path for path in disk_paths if path.casefold() not in generated_keys}
    unpacked = {path for path in expected if path.casefold() not in generated_keys}
    report = {
        "mod_root": str(mod_root),
        "pack_entries": len(manifest["entries"]),
        "pack_generated": len(generated),
        "pack_failed": sum(entry.get("status") == "failed"
                           for entry in manifest["entries"]),
        "missing_outputs": len(missing),
        "undecodable_outputs": len(undecodable),
        "near_silent_outputs": len(near_silent),
        "duration_outliers": len(duration_outliers),
        "extra_outputs": len(extra),
        "unpacked_paths": len(unpacked),
        "missing_samples": missing[:50],
        "undecodable_samples": undecodable[:50],
        "near_silent_samples": near_silent[:50],
        "duration_outlier_samples": duration_outliers[:50],
        "extra_output_samples": sorted(extra)[:50],
        "unpacked_samples": sorted(unpacked)[:50],
    }
    report["critical"] = (
        report["missing_outputs"] + report["undecodable_outputs"]
        + report["near_silent_outputs"] + report["duration_outliers"]
        + report["extra_outputs"] + report["unpacked_paths"]
        + report["pack_failed"]
    )
    return report


def _atomic_zip_write(archive_path, entries):
    """把 (source, arcname) 序列写入 ZIP(stored) 并原子替换目标。

    固定 "<target>.part" 在多 worker/进程同时打包同一目标时会互相覆盖或
    unlink 对方的临时文件。这里在目标目录用 mkstemp 建唯一临时文件，写完
    完整 payload 再 os.replace 原子替换；Windows 目标被短暂锁住时退避重试。
    """
    archive_path = Path(archive_path).expanduser().resolve()
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix="." + archive_path.name + ".", suffix=".part",
        dir=str(archive_path.parent))
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED,
                             allowZip64=True) as archive:
            for source, arcname in entries:
                archive.write(source, arcname)
        for attempt in range(6):
            try:
                os.replace(temporary, archive_path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        if temporary.exists():
            temporary.unlink()


def archive_voice_mod(mod_root, archive_path):
    mod_root = Path(mod_root).expanduser().resolve()
    archive_path = Path(archive_path).expanduser().resolve()
    report = validate_voice_mod(mod_root)
    if report["critical"]:
        raise ValueError("MOD 验收未通过，拒绝归档：%d 个关键问题" % report["critical"])
    files = sorted(path for path in mod_root.rglob("*") if path.is_file())
    _atomic_zip_write(
        archive_path,
        ((path, Path(mod_root.name) / path.relative_to(mod_root)) for path in files))
    digest = _sha256_file(archive_path)
    archive_path.with_suffix(archive_path.suffix + ".sha256").write_text(
        f"{digest}  {archive_path.name}\n", encoding="ascii")
    return {
        "archive": str(archive_path), "files": len(files),
        "bytes": archive_path.stat().st_size, "sha256": digest,
        "validation": report,
    }


def count_index_rows(index_path):
    """统计 _index.csv 当前已 TTS 的组数（与 _load_index 同口径）。"""
    try:
        with open(index_path, "r", encoding="utf-8-sig", newline="") as handle:
            return sum(1 for row in csv.DictReader(handle)
                       if str(row.get("wav") or "").strip())
    except OSError:
        return 0


def last_preview_packed(game_root, mod_name):
    """读上次预览信息的 packed_groups，用于间隔判定；崩溃后不回退。

    ZH_VOICE_PREVIEW 目录被多个 MOD 项目共用：只认 mod_name 匹配的
    信息文件，避免其它 MOD 的快照把本项目的增量判定清零。
    """
    directory = Path(game_root) / "ZH_VOICE_PREVIEW"
    matching = []
    for path in directory.glob("PREVIEW_INFO_*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if str(data.get("mod_name")) == str(mod_name):
            matching.append((path.name, data))
    if not matching:
        return 0
    matching.sort()
    try:
        return int(matching[-1][1].get("packed_groups") or 0)
    except (TypeError, ValueError):
        return 0


def should_publish_preview(index_path, game_root, mod_name, interval):
    """增量预览节拍判定：自上次预览以来新增的已 TTS 组数是否达到间隔。"""
    try:
        interval = int(interval or 0)
    except (TypeError, ValueError):
        return False
    if interval < 1 or not Path(index_path).is_file():
        return False
    current = count_index_rows(index_path)
    return current - last_preview_packed(game_root, mod_name) >= interval


PREVIEW_SUFFIX = "_Preview"
SNAPSHOT_INTERVALS = (20, 50, 100, 200)


def _free_bytes(root):
    try:
        return shutil.disk_usage(str(root)).free
    except OSError:
        return 0


def pack_incremental(wav_dir, game_root, mod_name, *, ffmpeg=None, ffprobe=None,
                     orig_root=None, cancel=None, progress=None,
                     preview_mode="latest", snapshot_keep=3, make_zip=True,
                     min_free_bytes=0, preview_meta=None, staging=True):
    """增量预览发布（计划 #94：让用户在全量完成前拿到可跨电脑测试的包）。

    与 pack_voice_mod（正式包）的关键差异：
    - 发布预览 MOD `MODS/ZH_Voice_<mod_name>_Preview`；存在失败条目也发布
      （allow_failed_publish=True），失败/近静音/零时长条目不会写入音频树，
      只记录在 manifest 与 PREVIEW_INFO.json；
    - 只编码新增或 WAV 哈希变化的条目（复用 pack_voice_mod 的 resume 逻辑）；
    - 生成 PREVIEW_INFO.json（snapshot_index/coverage/is_final/哈希），
      明确标识"这是部分预览"，防止被误认为完整汉化；
    - preview_mode="versioned" 时额外保留 ZH_Voice_<mod>_Partial_NNNNNN
      版本快照（最多 snapshot_keep 个，超出删最旧）；
    - make_zip=True 时生成预览 ZIP（ZIP_STORED，OGG 已压缩不重复压缩）
      + SHA-256，写入 game_root/ZH_VOICE_PREVIEW/，便于复制到其他电脑；
    - 磁盘剩余低于 min_free_bytes 时：保留最新 Preview，跳过版本快照与
      ZIP（disk_low=True），绝不因此失败或停止调用方的 TTS。

    preview_meta 由调用方（pipeline coordinator）提供项目级上下文：
    project_id/total_groups/runtime_protocol/model 等；缺少 total_groups
    时 coverage 按 None 处理，不伪造 100%。
    """
    preview_meta = dict(preview_meta or {})
    mod_name = str(mod_name or "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", mod_name):
        raise ValueError("MOD 名只能含字母、数字、点、下划线和连字符")
    if preview_mode not in ("latest", "versioned"):
        raise ValueError("preview_mode 必须是 latest 或 versioned：%r" % preview_mode)
    preview_mod_name = mod_name + PREVIEW_SUFFIX
    result = pack_voice_mod(
        wav_dir, game_root, preview_mod_name, ffmpeg=ffmpeg, ffprobe=ffprobe,
        orig_root=orig_root, cancel=cancel, progress=progress, staging=True,
        allow_failed_publish=True)
    if result.get("cancelled"):
        result["preview"] = None
        return result
    preview_root = Path(result["mod_root"])
    manifest = load_manifest(str(preview_root / "voice_manifest.json"))
    generated = sum(entry.get("status") == "generated"
                    for entry in manifest["entries"])
    failed_entries = [entry for entry in manifest["entries"]
                      if entry.get("status") == "failed"]

    # 快照序号：从 ZH_VOICE_PREVIEW 目录里已有的信息续计，崩溃后不回退。
    preview_dir = game_root / "ZH_VOICE_PREVIEW"
    previous_index = 0
    info_files = sorted(preview_dir.glob("PREVIEW_INFO_*.json"))
    if info_files:
        try:
            previous = json.loads(info_files[-1].read_text(encoding="utf-8"))
            previous_index = int(previous.get("snapshot_index") or 0)
        except (OSError, ValueError, json.JSONDecodeError):
            previous_index = 0
    snapshot_index = previous_index + 1

    total_groups = preview_meta.get("total_groups")
    coverage = None
    if isinstance(total_groups, int) and total_groups > 0:
        coverage = round(generated / total_groups, 4)
    preview_info = {
        "_format": "zh-voice-preview/1",
        "project_id": preview_meta.get("project_id"),
        "mod_name": mod_name,
        "preview_mod": preview_mod_name,
        "snapshot_index": snapshot_index,
        "packed_groups": generated,
        "total_groups": total_groups,
        "coverage": coverage,
        "is_final": False,
        "failed_groups": len(failed_entries),
        "pending_groups": (
            max(0, int(total_groups) - generated - len(failed_entries))
            if isinstance(total_groups, int) and total_groups > 0 else None),
        "failed_samples": [entry["sound"] for entry in failed_entries[:50]],
        "source_manifest_sha256": _sha256_file(preview_root / "voice_manifest.json"),
        "tts_quality_report_sha256": preview_meta.get("tts_quality_report_sha256"),
        "runtime_protocol": preview_meta.get("runtime_protocol"),
        "model": preview_meta.get("model"),
        "tier": preview_meta.get("tier"),
        "quantization": preview_meta.get("quantization"),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }

    disk_low = bool(min_free_bytes) and _free_bytes(game_root) < min_free_bytes
    snapshot = None
    archive_info = None
    if not disk_low:
        _atomic_json(preview_root / "PREVIEW_INFO.json", preview_info)
        if preview_mode == "versioned":
            snapshot = _retain_versioned_snapshots(
                game_root, mod_name, snapshot_index, preview_root, snapshot_keep)
        if make_zip:
            archive_info = _preview_zip(
                preview_dir, preview_mod_name, snapshot_index, preview_root,
                preview_info)
    else:
        # 磁盘不足：只保留最新 Preview 本体，跳过快照/ZIP，不视为失败。
        preview_info["disk_low"] = True
        _atomic_json(preview_root / "PREVIEW_INFO.json", preview_info)
    _atomic_json(preview_dir / ("PREVIEW_INFO_%06d.json" % snapshot_index),
                 preview_info)
    result["preview"] = {
        "preview_mod": str(preview_root),
        "snapshot_index": snapshot_index,
        "packed_groups": generated,
        "failed_groups": len(failed_entries),
        "coverage": coverage,
        "is_final": False,
        "disk_low": disk_low,
        "snapshot": snapshot,
        "archive": archive_info,
        "info": preview_info,
    }
    return result


def _retain_versioned_snapshots(game_root, mod_name, snapshot_index,
                                preview_root, snapshot_keep):
    """复制当前预览为 ZH_Voice_<mod>_Partial_NNNNNN，并只保留最近 N 个。"""
    snapshots_root = game_root / "MODS"
    target = snapshots_root / ("ZH_Voice_%s_Partial_%06d" % (mod_name, snapshot_index))
    _remove_tree(target)
    shutil.copytree(preview_root, target)
    pattern = re.compile(r"^ZH_Voice_%s_Partial_(\d{6})$" % re.escape(mod_name))
    existing = []
    for child in snapshots_root.iterdir():
        match = pattern.match(child.name)
        if match and child.is_dir():
            existing.append((int(match.group(1)), child))
    for _, child in sorted(existing, reverse=True)[max(0, snapshot_keep):]:
        _remove_tree(child)
    return str(target)


def _preview_zip(preview_dir, preview_mod_name, snapshot_index, preview_root,
                 preview_info):
    """生成预览 ZIP（stored）+ SHA-256 + 快照信息，失败不阻断 TTS。

    ZIP 顶层目录与 MODS 内预览目录同名（preview_root.name，如
    ZH_Voice_NS7_Preview），保证解压到其它游戏根 MODS 后布局一致。
    """
    try:
        preview_dir.mkdir(parents=True, exist_ok=True)
        top_name = Path(preview_root).name
        archive_path = preview_dir / (
            "%s_%06d.zip" % (preview_mod_name, snapshot_index))
        files = sorted(path for path in preview_root.rglob("*") if path.is_file())
        _atomic_zip_write(
            archive_path,
            ((path, Path(top_name) / path.relative_to(preview_root)) for path in files))
        digest = _sha256_file(archive_path)
        archive_path.with_suffix(archive_path.suffix + ".sha256").write_text(
            f"{digest}  {archive_path.name}\n", encoding="ascii")
        return {"archive": str(archive_path), "files": len(files),
                "bytes": archive_path.stat().st_size, "sha256": digest}
    except OSError as exc:
        return {"error": "%s: %s" % (type(exc).__name__, exc)}


__all__ = [
    "OGG_SAMPLE_RATE", "PACK_FORMAT", "PREVIEW_SUFFIX", "WAV_SAMPLE_RATE",
    "archive_voice_mod", "decoded_audio_metrics", "load_manifest",
    "normalize_sound_path", "pack_incremental", "pack_voice_mod",
    "probe_duration", "validate_voice_mod",
]
