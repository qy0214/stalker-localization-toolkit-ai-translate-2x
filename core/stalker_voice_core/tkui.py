# -*- coding: utf-8 -*-
"""语音工坊 tkinter 原生界面（离线包主 UI，零浏览器依赖）。

直接调用 core API（无 HTTP 栈）；后台线程执行 job，主线程 root.after 轮询更新 UI。
页签与 WebUI 六页向导一一对应：体检 / 依赖 / 模型 / 解包·台词 / 合成 / 组包。
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

POLL_MS = 500


# TTS 推荐配置（数据来源：NS7 实测显存 / 官方标称 / 已核验模型目录；
# 未核验的仓库 ID 不预填，由用户下载官方权重后自填路径）
_TTS_RECOMMENDATIONS = {
    "内置 0.6B · 4GB+ 显卡（推荐默认）": {
        "provider": "qwen3_tts", "model": "", "device": "", "dtype": "",
        "detail": (
            "Qwen3-TTS-12Hz-0.6B-Base（包内已内置，Apache-2.0）\n"
            "实测峰值显存约 2.4GB（NS7 全量 10,170 组在 RTX 3060 6GB 实证）\n"
            "推荐显卡：4GB 及以上（GTX 1660 / RTX 3050 / 3060 及更好）\n"
            "无 N 卡也可用：CPU 合成完整可用，速度约为 GPU 的 1/5~1/10"
        ),
    },
    "1.7B 权重 · 8GB+ 显卡（自行下载官方权重）": {
        "provider": "qwen3_tts", "model": "", "device": "", "dtype": "bfloat16",
        "detail": (
            "Qwen3-TTS 1.7B 系列（音质上限更高，官方标称约 5-6GB 显存）\n"
            "推荐显卡：8GB 及以上（RTX 3060 12GB / 4060 Ti 16GB / 4070 等）\n"
            "6GB 卡临界：长文本有 OOM 风险（工坊有 OOM 自动降级重试护栏，\n"
            "但建议 6GB 卡用户优先用内置 0.6B）\n"
            "获取：Qwen 官方发布渠道下载权重目录后，把目录路径填到"
            "「TTS 模型路径」\n（本包不内置未核验权重，下载后请核对官方校验值）"
        ),
    },
    "command 外接引擎 · 显存视引擎而定": {
        "provider": "command", "model": "", "device": "", "dtype": "",
        "detail": (
            "接任意本地 TTS 引擎（GPT-SoVITS / CosyVoice / fish-speech 等）\n"
            "显存由所选引擎决定（如 GPT-SoVITS FP16 峰值约 5GB，建议 8GB+ 卡）\n"
            "用法：选 provider=command，填「TTS 命令模板」——占位符以引擎文档为准，\n"
            "要求输出为 WAV 文件；参考音与文本会作为参数传入"
        ),
    },
    "CPU 合成 · 无 N 卡完整可用（速度慢）": {
        "provider": "qwen3_tts", "model": "", "device": "cpu", "dtype": "",
        "detail": (
            "内置 0.6B 跑 CPU：零显卡要求（核显/老机器可用）\n"
            "速度约为 GPU 的 1/5~1/10——万条级 MOD 建议挂机过夜\n"
            "质量与 GPU 合成完全一致（同一模型）"
        ),
    },
}
_TTS_RECO_DEFAULT = (
    "选一种配置自动填充下方选项。\n"
    "推荐默认：内置 0.6B（4GB+ 显卡，NS7 万条实证）；"
    "追求音质且 8GB+ 显卡可换 1.7B 官方权重；"
    "无 N 卡选 CPU 模式（完整可用，速度慢）。"
)


def probe_writable(game_root):
    """在真正会写入的 ZH_VOICE_WORK 目录探测权限，并用 finally 清理探针。"""
    work = Path(game_root) / "ZH_VOICE_WORK"
    probe = work / ".zh_voice_write_test"
    report = {"writable": False, "issues": [], "probe": str(probe)}
    try:
        work.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"t")
        report["writable"] = True
    except OSError as exc:
        report["issues"].append("工作目录不可写——请检查目录权限/同步盘锁定: %s" % exc)
    finally:
        try:
            if probe.exists():
                probe.unlink()
        except OSError:
            pass
    return report, str(probe)


def check_disk_free(game_root, free=None, error=None):
    """磁盘剩余检查：失败写入 issues 而非静默 pass 后显示 NoneGB。"""
    report = {"disk_free_gb": None, "warns": [], "issues": []}
    if error or free is None:
        report["issues"].append("无法读取游戏盘剩余空间: %s" % (error or "未知原因"))
        return report
    free = float(free)
    report["disk_free_gb"] = round(free / (1 << 30), 1)
    if free < 8 << 30:
        report["warns"].append("游戏盘剩余 %.1fGB——需要约 8GB 以上" % (free / (1 << 30)))
    return report


class VoiceWorkshopUI:
    """语音工坊主窗口（离线包入口）。"""

    def __init__(self, root_dir: str):
        self.root_dir = Path(root_dir).resolve()
        self.root = tk.Tk()
        self.root.title("中文语音工坊（离线包）")
        self.root.geometry("980x680")
        self.jobs = {}          # job_id -> {"thread":, "status":, "progress":, "result":, "error":}
        self.ui_queue = queue.Queue()
        self.env = None
        self.translated_manifest = None
        self._build()
        self.root.after(POLL_MS, self._poll)
        self.root.after(300, self.run_scan)

    # ---------- 基础设施 ----------
    def _log(self, text):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", "[%s] %s\n" % (time.strftime("%H:%M:%S"), text))
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_status(self, text):
        """线程安全：工作线程的进度回调经 ui_queue 转主线程渲染
        （tkinter 非线程安全——直接 set 会冻结整个 UI）。"""
        if threading.current_thread() is threading.main_thread():
            self.status_var.set(text)
        else:
            self.ui_queue.put(("status", text))

    # ---------- ① 体检 ----------
    def _build(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.tab_env = ttk.Frame(nb)
        self.tab_deps = ttk.Frame(nb)
        self.tab_model = ttk.Frame(nb)
        self.tab_prepare = ttk.Frame(nb)
        self.tab_tts = ttk.Frame(nb)
        self.tab_pack = ttk.Frame(nb)
        nb.add(self.tab_env, text="① 体检")
        nb.add(self.tab_deps, text="② 依赖")
        nb.add(self.tab_model, text="③ 模型")
        nb.add(self.tab_prepare, text="④ 解包/台词")
        nb.add(self.tab_tts, text="⑤ 合成")
        nb.add(self.tab_pack, text="⑥ 组包")
        status = ttk.Frame(self.root)
        status.pack(fill="x", padx=8)
        self.status_var = tk.StringVar(value="启动中…")
        ttk.Label(status, textvariable=self.status_var).pack(side="left")
        logf = ttk.LabelFrame(self.root, text="日志")
        logf.pack(fill="both", padx=8, pady=(0, 8))
        self.log_text = tk.Text(logf, height=7, state="disabled")
        self.log_text.pack(fill="both", expand=True)

        self._build_env(self.tab_env)
        self._build_deps(self.tab_deps)
        self._build_model(self.tab_model)
        self._build_prepare(self.tab_prepare)
        self._build_tts(self.tab_tts)
        self._build_pack(self.tab_pack)

    def _row(self, parent, label):
        frame = ttk.Frame(parent)
        frame.pack(fill="x", padx=8, pady=3)
        ttk.Label(frame, text=label, width=22).pack(side="left")
        return frame

    def _build_env(self, tab):
        ttk.Label(tab, text="离线包体检（自动执行，全部就绪即可进入 ④）",
                  font=("", 11, "bold")).pack(anchor="w", padx=8, pady=6)
        ttk.Button(tab, text="重新体检", command=self.run_scan).pack(anchor="w", padx=8)
        self.env_tree = ttk.Treeview(tab, columns=("item", "detail"),
                                     show="headings", height=8)
        self.env_tree.heading("item", text="组件")
        self.env_tree.heading("detail", text="状态 / 路径")
        self.env_tree.column("item", width=180)
        self.env_tree.column("detail", width=680)
        self.env_tree.pack(fill="both", expand=True, padx=8, pady=6)

    def run_scan(self):
        def work():
            from stalker_voice_core.setup import scan_environment
            from stalker_voice_core.translate import discover_llama_server
            report = scan_environment(str(self.root_dir / "runtime" / "python.exe"))
            report["llama_server"] = discover_llama_server(
                os.environ.get("STALKER_VOICE_TRANSLATE_VARIANT", "auto"))
            return report
        self._set_status("体检中…")
        def runner():
            try:
                report = work()
                self.ui_queue.put(("scan_done", report))
            except Exception as exc:
                self.ui_queue.put(("job_error", ("体检", str(exc), None)))
        threading.Thread(target=runner, daemon=True).start()

    def show_scan(self, report):
        tree = self.env_tree
        for item in tree.get_children():
            tree.delete(item)
        m = report.get("models") or {}
        gpu = report.get("gpu") or {}
        torch = report.get("torch") or {}
        rows = [
            ("runtime", "已内置"),
            ("GPU 硬件", (gpu.get("name") or "未检测到") + " %sMB" % gpu.get("memory_mb", "?")),
            ("torch", (torch.get("version") or "未检测") + ("（CUDA 可用）" if torch.get("cuda") else "（CPU 版·离线包默认）")),
            ("TTS 模型", (m.get("tts") or {}).get("path") or "未找到"),
            ("Whisper 模型", (m.get("asr") or {}).get("path") or "未找到"),
            ("翻译模型 GGUF", (m.get("translate") or {}).get("path") or "未找到"),
            ("翻译引擎 llama-server", report.get("llama_server") or "未发现（可在③页配置）"),
        ]
        all_ok = True
        for item, detail in rows:
            ok = "未" not in detail[:6] and detail not in ("未找到", "未检测", "未检测到")
            if item == "runtime":
                ok = True
            tree.insert("", "end", values=(item, ("✓ " if ok else "✗ ") + detail))
            all_ok = all_ok and ok
        self._set_status("体检完成——" + ("全部就绪，请进入 ④ 解包/台词。" if all_ok
                                        else "存在未就绪项，请对照路径检查解压完整性。"))

    # ---------- ② 依赖 ----------
    def _build_deps(self, tab):
        ttk.Label(tab, text="离线包已内置全部依赖（runtime + torch CPU 版 + 语音链全部库），"
                            "无需安装——本页功能供在线插件/高级用户使用。",
                  wraplength=860, justify="left").pack(anchor="w", padx=8, pady=10)
        ttk.Label(tab, text="内置 torch 版本见 ① 体检（CPU 版为离线包默认；"
                            "N 卡用户可用在线插件的③页换装 CUDA 版提升 ASR/合成速度）。").pack(
            anchor="w", padx=8)

    # ---------- ③ 模型 ----------
    def _build_model(self, tab):
        ttk.Label(tab, text="离线包已内置三模型（① 体检显示包内实物路径）：\n"
                            "  · TTS：Qwen3-TTS-12Hz-0.6B-Base\n"
                            "  · ASR：faster-whisper-small\n"
                            "  · 翻译：Hy-MT3-1.8B-Q8_0（llama-server 引擎已内置）\n"
                            "全部就绪可直接进入 ④；本页下载功能供在线插件/高级用户使用。",
                  wraplength=860, justify="left").pack(anchor="w", padx=8, pady=10)

    # ---------- ④ 解包/台词 ----------
    def _build_prepare(self, tab):
        f = self._row(tab, "游戏根目录")
        self.game_var = tk.StringVar()
        ttk.Entry(f, textvariable=self.game_var).pack(side="left", fill="x", expand=True)
        ttk.Button(f, text="选择目录", command=self.pick_game).pack(side="left", padx=4)
        f_lang = self._row(tab, "语音源语言（固定可显著减少幻听；自动检测易误判短句）")
        self.asr_lang_var = tk.StringVar(value="ru")
        ttk.Combobox(f_lang, textvariable=self.asr_lang_var, state="readonly",
                     values=["ru", "en", "uk", "auto"]).pack(
            side="left", fill="x", expand=True)
        btns = ttk.Frame(tab)
        btns.pack(fill="x", padx=8, pady=3)
        ttk.Button(btns, text="预检", command=self.prep_check).pack(side="left")
        ttk.Button(btns, text="扫描语音", command=lambda: self.job_scan()).pack(side="left")
        ttk.Button(btns, text="解包", command=lambda: self.job_extract()).pack(side="left")
        ttk.Button(btns, text="台词表（ASR）", command=lambda: self.job_text()).pack(side="left")
        ttk.Button(btns, text="翻译台词表", command=self.job_translate).pack(side="left")
        ttk.Label(tab, text="预检：游戏类型 / fsgame / 写权限 / 路径长度 / 磁盘剩余。"
                            "工坊全部写入收敛在游戏根 ZH_VOICE_WORK。").pack(anchor="w", padx=8)
        self.prep_text = tk.Text(tab, height=5, state="disabled")
        self.prep_text.pack(fill="x", padx=8, pady=4)
        self.job_progress = ttk.Progressbar(tab, maximum=100)
        self.job_progress.pack(fill="x", padx=8, pady=3)
        self.job_status = tk.StringVar(value="就绪")
        ttk.Label(tab, textvariable=self.job_status).pack(anchor="w", padx=8)

    def pick_game(self):
        d = filedialog.askdirectory(
            initialdir=self.game_var.get() or str(Path.home()),
            title="选择游戏根目录（含 fsgame.ltx 的那一层）")
        if d:
            self.game_var.set(d)
            self.prep_check()

    def game_root(self):
        return self.game_var.get().strip().strip('"')

    def _require_game_root(self):
        """作业入口统一校验：空值/不存在的游戏根必须明确拒绝。

        0.3.7 修复：此前 job_* 只在 prep_check 校验，TTS/组包直接拿空串
        拼 `Path("")/"ZH_VOICE_WORK"`，经 resolve() 后静默落到进程 CWD
        （即离线包解压目录），导致组包指向错误位置。
        """
        g = self.game_root()
        if not g or not Path(g).is_dir():
            messagebox.showinfo(
                "提示", "请先在 ④ 页选择有效的游戏根目录（含 fsgame.ltx 的那一层）")
            return None
        return str(Path(g).resolve())

    def prep_check(self):
        g = self._require_game_root()
        if not g:
            return

        def work():
            from stalker_voice_core.detect import detect_game, read_fsgame
            import shutil
            report = {"game": None, "fsgame": None, "writable": None,
                      "warns": [], "issues": [], "disk_free_gb": None}
            game = detect_game(g)
            report["game"] = dict(game) if isinstance(game, dict) else {"label": str(game)}
            fs = Path(g) / "fsgame.ltx"
            if fs.is_file():
                try:
                    read_fsgame(g)
                    report["fsgame"] = "已读取"
                except Exception as exc:
                    report["warns"].append("fsgame.ltx 读取失败: %s" % exc)
            else:
                report["warns"].append("未找到 fsgame.ltx——确认所选目录是游戏根（老版本 SoC/OLR 无 fsgame 属正常）")
            writable_report, _ = probe_writable(g)
            report["writable"] = writable_report["writable"]
            report["issues"].extend(writable_report["issues"])
            if len(g) > 180:
                report["warns"].append("路径较长（%d 字符）——建议放浅层目录" % len(g))
            try:
                free = shutil.disk_usage(g).free
                disk = check_disk_free(g, free=free)
            except OSError as exc:
                disk = check_disk_free(g, error=str(exc))
            report["disk_free_gb"] = disk["disk_free_gb"]
            report["warns"].extend(disk["warns"])
            report["issues"].extend(disk["issues"])
            return report

        self._set_status("预检中…")

        def done(report):
            lines = ["游戏类型: %s" % (report["game"].get("label") or "?"),
                     "fsgame: %s" % (report["fsgame"] or "—（老版本 SoC/OLR 无 fsgame 属正常）"),
                     "可写: %s" % report["writable"],
                     "游戏盘剩余: %sGB" % report["disk_free_gb"]]
            for w in report["warns"]:
                lines.append("提醒: " + w)
            for iss in report["issues"]:
                lines.append("问题: " + iss)
            self.prep_text.configure(state="normal")
            self.prep_text.delete("1.0", "end")
            self.prep_text.insert("1.0", "\n".join(lines))
            self.prep_text.configure(state="disabled")
            self._set_status("预检通过——可继续扫描/解包。" if not report["issues"]
                             else "预检发现问题——请先解决。")

        self._run_job("预检", work, after=done)

    def job_scan(self):
        g = self._require_game_root()
        if not g:
            return

        def work():
            from stalker_voice_core.detect import survey
            return survey(g)
        self._run_job("扫描语音", work)

    def job_extract(self):
        g = self._require_game_root()
        if not g:
            return

        def work():
            from stalker_voice_core import extract
            archives = extract.find_archives(g)
            out_dir = str(Path(g) / "ZH_VOICE_WORK" / "VOICE_SRC")
            work_root = str(Path(g) / "ZH_VOICE_WORK")
            results = []
            for i, (path, name) in enumerate(archives, 1):
                self._set_status("解包 %d/%d: %s" % (i, len(archives), name))
                results.append(extract.extract_archive(
                    path, out_dir, prefix="sounds", source_name=name,
                    progress=lambda d, t, note="": self._set_status(
                        "解包 %d/%d: %s · %s" % (i, len(archives), name, note))))
            extracted = sum(r.get("extracted", 0) for r in results)
            failed = sum(r.get("failed", 0) for r in results)
            return {"archives": len(archives), "extracted": extracted,
                    "failed": failed, "out_dir": out_dir}
        self._run_job("解包", work, after=self.refresh_after_extract)

    def job_text(self):
        g = self._require_game_root()
        if not g:
            return

        def work():
            from stalker_voice_core.setup import scan_environment
            audio_root = str(Path(g) / "ZH_VOICE_WORK" / "VOICE_SRC")
            manifest_file = str(Path(g) / "ZH_VOICE_WORK" / "dialogue_manifest.json")
            from stalker_voice_core.text import transcribe_manifest
            import os as _os
            _os.environ.setdefault("STALKER_VOICE_ASR_PROVIDER", "faster_whisper")
            _os.environ.setdefault(
                "STALKER_VOICE_ASR_MODEL",
                str(self.root_dir / "models" / "faster-whisper-small"))
            from stalker_voice_core.asr import build_provider, auto_asr_workers
            provider = build_provider()
            n = auto_asr_workers(getattr(provider, "device", ""))
            self._set_status("台词表（ASR）启动：%d 路并行（设备 %s，源语言 %s）"
                             % (n, getattr(provider, "device", "?"),
                                self.asr_lang_var.get()))
            lang = self.asr_lang_var.get().strip() or None
            if lang == "auto":
                lang = None
            return transcribe_manifest(
                audio_root, manifest_file, provider,
                language=lang,
                progress=lambda d, t, note="": self._set_status(
                    "台词表（ASR） %d/%d %s" % (d, t, note)),
                workers=n, provider_factory=build_provider)
        self._run_job("台词表（ASR）", work, after=self.refresh_after_extract)

    def job_translate(self):
        g = self._require_game_root()
        if not g:
            return

        def work():
            from stalker_voice_core.translate import translation_settings, translate_manifest
            settings = translation_settings({"gpu_layers": 99})
            manifest_file = str(Path(g) / "ZH_VOICE_WORK" / "dialogue_manifest.json")
            output_file = str(Path(g) / "ZH_VOICE_WORK" / "translated_manifest.json")
            return translate_manifest(
                manifest_file, output_file, settings=settings,
                progress=lambda d, t, note="": self._set_status(
                    "翻译 %d/%d %s" % (d, t, note)))
        self._run_job("翻译", work, after=self.mark_translated)

    def mark_translated(self, result):
        mf = (result or {}).get("manifest_file")
        if mf:
            # 0.3.7：记住 manifest 所属游戏根；换根后不再复用旧项目产物。
            self.translated_manifest_root = str(Path(mf).parent.resolve())
            self.translated_manifest = mf
            self._set_status("翻译完成——可进入 ⑤ 合成")

    def refresh_after_extract(self, result):
        self._extract_after(result)

    def _extract_after(self, result):
        result = result or {}
        if result.get("cancelled"):
            self._set_status("解包已取消（已完成 %s 个）" %
                             result.get("extracted", 0))
            return
        failed = result.get("failed", 0)
        if failed:
            self._set_status("解包完成但有 %s 个失败——请检查日志" % failed)
            return
        self._set_status("解包完成: %s 个语音文件 → 可点「台词表（ASR）」" %
                         result.get("extracted", "?"))


    # ---------- ⑤ 合成 ----------
    def _build_tts(self, tab):
        ttk.Label(tab, text="⑤ 原音色汉语合成").pack(anchor="w", padx=8, pady=6)
        self.auto_ref = tk.BooleanVar(value=True)
        ttk.Checkbutton(tab, text="自动从解包原声选取角色参考音（推荐）",
                        variable=self.auto_ref).pack(anchor="w", padx=8)
        f = self._row(tab, "角色参考音目录（自动时留空）")
        self.refs_var = tk.StringVar()
        ttk.Entry(f, textvariable=self.refs_var).pack(side="left", fill="x", expand=True)
        f2 = self._row(tab, "WAV 输出目录（留空自动）")
        self.wav_var = tk.StringVar()
        ttk.Entry(f2, textvariable=self.wav_var).pack(side="left", fill="x", expand=True)
        ttk.Label(tab, text="TTS 模型（可插拔）· 推荐配置").pack(anchor="w", padx=8, pady=(8, 0))
        self.tts_reco_var = tk.StringVar(value="")
        reco = ttk.Combobox(tab, textvariable=self.tts_reco_var, state="readonly",
                            values=list(_TTS_RECOMMENDATIONS.keys()))
        reco.pack(fill="x", padx=8)
        reco.bind("<<ComboboxSelected>>", self._apply_tts_reco)
        self.tts_reco_text = tk.Text(tab, height=6, wrap="word", relief="flat",
                                     background="#f6f6f6")
        self.tts_reco_text.pack(fill="x", padx=8, pady=3)
        self.tts_reco_text.insert("1.0", _TTS_RECO_DEFAULT)
        self.tts_reco_text.configure(state="disabled")
        self.tts_provider_var = tk.StringVar(value="qwen3_tts")
        prov = ttk.Combobox(tab, textvariable=self.tts_provider_var, state="readonly",
                            values=["qwen3_tts", "command"])
        prov.pack(fill="x", padx=8)
        self.tts_model_var = tk.StringVar()
        f3 = self._row(tab, "TTS 模型路径（留空=内置 0.6B；更大显存可指更大权重）")
        ttk.Entry(f3, textvariable=self.tts_model_var).pack(
            side="left", fill="x", expand=True)
        f4 = self._row(tab, "设备（留空自动，如 cuda:0）")
        self.tts_device_var = tk.StringVar()
        ttk.Entry(f4, textvariable=self.tts_device_var).pack(
            side="left", fill="x", expand=True)
        f5 = self._row(tab, "精度（留空自动，如 bfloat16）")
        self.tts_dtype_var = tk.StringVar()
        ttk.Entry(f5, textvariable=self.tts_dtype_var).pack(
            side="left", fill="x", expand=True)
        f6 = self._row(tab, "command 模式：TTS 命令模板（选 command 时必填，输出需为 WAV）")
        self.tts_command_var = tk.StringVar()
        ttk.Entry(f6, textvariable=self.tts_command_var).pack(
            side="left", fill="x", expand=True)
        self.tts_progress = ttk.Progressbar(tab, maximum=100)
        self.tts_progress.pack(fill="x", padx=8, pady=3)
        ttk.Button(tab, text="开始 TTS 合成", command=self.job_tts).pack(anchor="w", padx=8)

    def _apply_tts_reco(self, _event=None):
        reco = _TTS_RECOMMENDATIONS.get(self.tts_reco_var.get())
        if not reco:
            return
        self.tts_provider_var.set(reco["provider"])
        self.tts_model_var.set(reco["model"])
        self.tts_device_var.set(reco["device"])
        self.tts_dtype_var.set(reco["dtype"])
        self.tts_reco_text.configure(state="normal")
        self.tts_reco_text.delete("1.0", "end")
        self.tts_reco_text.insert("1.0", reco["detail"])
        self.tts_reco_text.configure(state="disabled")

    def job_tts(self):
        g = self._require_game_root()
        if not g:
            return

        def work():
            import os as _os
            from stalker_voice_core.tts import build_provider, synthesize_manifest
            kind = self.tts_provider_var.get().strip() or "qwen3_tts"
            _os.environ["STALKER_VOICE_TTS_PROVIDER"] = kind
            model = self.tts_model_var.get().strip()
            if model:
                _os.environ["STALKER_VOICE_TTS_MODEL"] = model
            device = self.tts_device_var.get().strip()
            if device:
                _os.environ["STALKER_VOICE_TTS_DEVICE"] = device
            else:
                _os.environ.pop("STALKER_VOICE_TTS_DEVICE", None)
            dtype = self.tts_dtype_var.get().strip()
            if dtype:
                _os.environ["STALKER_VOICE_TTS_DTYPE"] = dtype
            else:
                _os.environ.pop("STALKER_VOICE_TTS_DTYPE", None)
            if kind == "command":
                cmd = self.tts_command_var.get().strip()
                if not cmd:
                    raise ValueError("command 模式需填写 TTS 命令模板（输出需为 WAV）")
                _os.environ["STALKER_VOICE_TTS_COMMAND"] = cmd
            work_root = Path(g) / "ZH_VOICE_WORK"
            cached = self.translated_manifest
            if cached and getattr(self, "translated_manifest_root", None) != str(work_root):
                cached = None  # 换游戏根后旧项目译文不得串到当前项目
            manifest_file = cached or str(work_root / "translated_manifest.json")
            if not Path(manifest_file).is_file():
                manifest_file = str(work_root / "dialogue_manifest.json")
            payload_refs = self.refs_var.get().strip()
            auto_ref = self.auto_ref.get()
            wav_dir = self.wav_var.get().strip() or str(work_root / "wav")
            if not auto_ref and not payload_refs:
                raise ValueError("请填写角色参考音目录，或勾选自动参考音")
            audio_root = str(work_root / "VOICE_SRC")
            provider = build_provider()
            return synthesize_manifest(
                manifest_file, wav_dir, payload_refs, provider,
                language="Chinese",
                auto_reference=auto_ref,
                audio_root=audio_root or None,
                progress=lambda d, t, note="": self._set_status(
                    "合成 %d/%d %s" % (d, t, note)))
        self._run_job("TTS 合成", work, after=self._tts_after)

    def _tts_after(self, result):
        result = result or {}
        if result.get("cancelled"):
            self._set_status("合成已取消（已生成 %s 条）——请重新进入 ⑤ 续跑后再组包" %
                             result.get("generated", 0))
            return
        failed = result.get("failed", 0)
        if failed:
            self._set_status("合成完成但有 %s 条失败——失败行保留原声，建议回 ⑤ 续跑" %
                             failed)
            return
        self._set_status("合成完成——可进入 ⑥ 组包（wav 已在 ZH_VOICE_WORK/wav）")

    # ---------- ⑥ 组包 ----------
    def _build_pack(self, tab):
        ttk.Label(tab, text="⑥ JSGME 组包（输出 MODS/ZH_Voice_*，启用顺序须晚于原 MOD）").pack(
            anchor="w", padx=8, pady=6)
        f = self._row(tab, "语音包名（默认 ZH_Voice）")
        self.mod_var = tk.StringVar()
        ttk.Entry(f, textvariable=self.mod_var).pack(side="left", fill="x", expand=True)
        btns = ttk.Frame(tab)
        btns.pack(fill="x", padx=8, pady=3)
        ttk.Button(btns, text="组包到 MODS",
                   command=self.job_pack).pack(side="left")
        self.pack_progress = ttk.Progressbar(tab, maximum=100)
        self.pack_progress.pack(fill="x", padx=8, pady=3)
        ttk.Label(tab, text="完成后：游戏根 JSGME.exe → 选中 ZH_Voice_* → 启用"
                            "（须晚于原 MOD）→ 进游戏。完整说明见 docs/VOICE_MOD_GUIDE.md").pack(
            anchor="w", padx=8)

    def job_pack(self):
        g = self._require_game_root()
        if not g:
            return

        def work():
            from stalker_voice_core.pack import pack_voice_mod
            return pack_voice_mod(
                wav_dir=self.wav_var.get().strip() or str(
                    Path(g) / "ZH_VOICE_WORK" / "wav"),
                game_root=g,
                mod_name=self.mod_var.get().strip() or "ZH_Voice",
                orig_root=str(Path(g) / "ZH_VOICE_WORK" / "VOICE_SRC" / "sounds"),
                progress=lambda d, t, note="": self._set_status(
                    "组包 %d/%d %s" % (d, t, note)))
        self._run_job("组包", work, after=self._pack_after)

    def _pack_after(self, result):
        result = result or {}
        if result.get("cancelled"):
            self._set_status("组包已取消——MOD 未发布，请重新组包")
            return
        failed = result.get("failed", 0)
        if failed:
            self._set_status("组包有 %s 条失败——请检查日志后再发布" % failed)
            return
        self._set_status("组包完成——JSGME 启用即可（详见 docs/VOICE_MOD_GUIDE.md）")

    # ---------- job 执行统一入口 ----------
    def _run_job(self, label, work, after=None):
        def runner():
            try:
                result = work()
                self.ui_queue.put(("job_done", (label, result, after)))
            except Exception as exc:
                self.ui_queue.put(("job_error", (label, "%s: %s" % (
                    type(exc).__name__, exc), after)))
        self._set_status(label + " 执行中…")
        threading.Thread(target=runner, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "status":
                    self.status_var.set(payload)
                elif kind == "job_done":
                    label, result, after = payload
                    if (result or {}).get("cancelled"):
                        self._set_status(label + " 已取消")
                    elif (result or {}).get("failed"):
                        self._set_status(label + " 完成（有失败项）")
                    else:
                        self._set_status(label + " 完成")
                    if after:
                        after(result)
                elif kind == "job_error":
                    label, err, after = payload
                    self._set_status(label + " 失败: " + err[:200])
                    self._log("%s 失败: %s" % (label, err))
                elif kind == "scan_done":
                    self.show_scan(payload)
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self._poll)


def main(root_dir: str):
    app = VoiceWorkshopUI(root_dir)
    app.root.mainloop()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
