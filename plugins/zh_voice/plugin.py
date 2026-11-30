# -*- coding: utf-8 -*-
"""zh_voice —— 潜行者中文语音工坊 2.x 插件壳（骨架版 0.1.0）。

本文件只做三件事，严格对应骨架期目标：
  1. PLUGIN_INFO / PLUGIN_API=1 —— 与 ai_translate 同一宿主契约；
  2. register(api) → api.register_tool(...) 注册「中文语音」工具页；
  3. 页内管理 stalker_voice_core worker 子进程：启动/停止/心跳轮询/echo
     自检。TTS 管线**不在本文件、也不在本进程**——torch 等重运行时只在
     worker 子进程里（硬约束：插件宿主进程永不 import 重库）。

线程纪律（照抄 ai_translate 的经验）：
  * api.ui.* 只许在宿主 UI 线程调用；其余线程一律经 ui_call() 投递；
  * api.log 单参、线程安全，可从任意线程直接调。

HTTP 纪律：本地回环请求用裸 socket 直连 worker（127.0.0.1，无 TLS），
不 import urllib.request/ssl/http.client——遵守 2.x 源码级禁用面（P2）。

核心目录解析（单一源码纪律）：
  1. 环境变量 STALKER_VOICE_CORE_DIR；
  2. 插件目录内的同步副本（构建期 sync_core.py 产物）；
  3. 开发态：仓库根/core（本文件位于 plugins/zh_voice/ 时成立）。
"""

import importlib
import json
import os
import socket
import subprocess
import sys
import threading
import time

PLUGIN_INFO = {
    "id": "zh_voice",
    "name": "中文语音工坊（Qwen3-TTS 本地克隆）",
    "version": "0.3.0",
    "build": "m3-tts-multisource-pages-host-aligned",
    "repo": "https://github.com/qy0214/stalker-localization-toolkit-ai-translate-2x",
    "description": "以俄/英/乌原声为样本克隆音色生成中文语音；"
                   "支持 xrkit 解包、ASR 台词 manifest、共享运行时翻译与质量闸门、Qwen3-TTS 合成与 JSGME 组包；"
                   "环境、依赖和模型均提供多源测速下载。",
}

# 宿主插件 API 版本（2.x `kPyHostApiVersion = 1`）
PLUGIN_API = 1

APP_NAME = "zh_voice"
_UI = None
_HOST = None
_API = None

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_HANDSHAKE_TIMEOUT = 10.0   # 等 worker 握手行的上限（秒）
_POLL_INTERVAL = 1.0        # 心跳轮询周期（秒）
_MISS_LIMIT = 3             # 连续取不到 /health 的判定阈值
_PING_TIMEOUT = 6.0         # echo 自检整体上限（秒）


# --------------------------------------------------------------------------
# 核心目录与 Python 解释器解析
# --------------------------------------------------------------------------
def resolve_core_dir():
    env = os.environ.get("STALKER_VOICE_CORE_DIR")
    if env and os.path.isdir(env):
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    synced = os.path.join(here, "stalker_voice_core")
    if os.path.isdir(synced):
        return here
    dev = os.path.abspath(os.path.join(here, "..", "..", "core"))
    if os.path.isdir(os.path.join(dev, "stalker_voice_core")):
        return dev
    raise RuntimeError(
        "找不到 stalker_voice_core：设 STALKER_VOICE_CORE_DIR，"
        "或确认同步副本/仓库结构完整")


def resolve_python():
    """找真实 python.exe。

    ★ 真机教训（B-RC.1 实测）：xrkit 是嵌入式 Python，插件进程里
    `sys.executable` 指向 **xrkit_app.exe 本身** —— 直接拿它当子进程
    会再拉起一个平台实例，stdout 里永远没有握手行（表现为「点了启动
    worker 又开一次平台 + 握手失败」）。解析顺序：
      1. 环境变量 STALKER_VOICE_PYTHON（必须指向真实文件）；
      2. sys.executable 本身就是 python*.exe（开发态/普通解释器）；
      3. 宿主 exe 旁边的捆绑解释器：python/python314/python.exe 等；
      4. PATH 上的 python / python3。
    都找不到则抛错——宁可显式失败，绝不把宿主 exe 当解释器拉起。
    """
    env = os.environ.get("STALKER_VOICE_PYTHON")
    if env and os.path.isfile(env):
        return env
    exe = sys.executable or ""
    base = os.path.basename(exe).lower()
    if base.startswith("python") and base.endswith(".exe"):
        return exe  # 普通解释器：dev 态直用
    host_dir = os.path.dirname(os.path.abspath(exe)) if exe else ""
    candidates = []
    if host_dir:
        candidates += [
            os.path.join(host_dir, "python", "python.exe"),
            os.path.join(host_dir, "python314", "python.exe"),
            os.path.join(host_dir, "python.exe"),
        ]
        import glob
        candidates += sorted(
            glob.glob(os.path.join(host_dir, "python*", "python.exe")))
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    import shutil
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found and os.path.basename(found).lower().startswith("python"):
            return found
    raise RuntimeError(
        "找不到可用的 Python 3.11+ x64；请安装 Python 3.12 x64，"
        "设置 STALKER_VOICE_PYTHON，或改用 Windows x64 完全离线独立包")


# --------------------------------------------------------------------------
# 本地回环 HTTP（裸 socket；遵守源码级禁用面 P2）
# --------------------------------------------------------------------------
def local_http(method, host, port, path, payload=None, timeout=3.0):
    """优先走 B250 宿主小请求门面；老宿主才回退裸 socket。"""
    body = ""
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False)
    url = "http://%s:%d%s" % (host, port, path)
    facade = getattr(_HOST, "http_get" if method == "GET" else "http_post", None)
    if facade is not None:
        try:
            if method == "GET":
                result = facade(url, int(timeout), 1 << 20)
            else:
                result = facade(url, body, "application/json; charset=utf-8",
                                int(timeout), 1 << 20)
        except Exception:
            result = None
        if isinstance(result, dict) and result.get("ok"):
            data = None
            try:
                data = json.loads(str(result.get("body") or ""))
            except (ValueError, TypeError):
                pass
            return int(result.get("status") or 200), data
        if isinstance(result, dict) and result.get("status"):
            return int(result.get("status")), {
                "ok": False, "error": str(result.get("error") or "host HTTP failed")}
    raw_body = body.encode("utf-8")
    req = ("%s %s HTTP/1.1\r\nHost: %s:%d\r\n"
           "Content-Type: application/json; charset=utf-8\r\n"
           "Content-Length: %d\r\nConnection: close\r\n\r\n"
           % (method, path, host, port, len(raw_body))).encode("ascii")
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        sock.sendall(req + raw_body)
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        try:
            sock.close()
        except OSError:
            pass
    raw = b"".join(chunks)
    head, _, rest = raw.partition(b"\r\n\r\n")
    status = 0
    if head:
        first = head.split(b"\r\n", 1)[0]
        parts = first.split(b" ")
        if len(parts) >= 2:
            try:
                status = int(parts[1])
            except ValueError:
                status = 0
    data = None
    if rest:
        try:
            data = json.loads(rest.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            data = None
    return status, data


# --------------------------------------------------------------------------
# 页面
# --------------------------------------------------------------------------
class ZhVoiceTab(object):
    def __init__(self, api, parent):
        self.api = api
        self.ui = api.ui
        self.host = getattr(api, "host", None)

        self.proc = None          # subprocess.Popen
        self.handshake = None     # parse_handshake 结果
        self.endpoint = None      # (host, port)
        self.misses = 0
        self.stop_flag = threading.Event()
        self.poller = None
        self._queue = []          # ui_call 回退队列（老宿主无 post 时用）
        self._queue_lock = threading.Lock()
        self._use_host_post = False
        self.translated_manifest_file = ""

        p = parent
        self.lb_title = self.ui.label(
            p, "中文语音工坊 · 按 ①→⑥ 操作（重运行时独立 worker）")
        steps = (
            ("env", "① 环境"),
            ("deps", "② 依赖"),
            ("model", "③ 模型"),
            ("prepare", "④ 解包/台词"),
            ("tts", "⑤ 合成"),
            ("pack", "⑥ 组包"),
        )
        self.step_defs = steps
        pages = None
        try:
            tabs = self.ui.tabs(p)
            if tabs:
                pages = [self.ui.tabs_add_page(tabs, label)
                         for _key, label in steps]
                self.tabs = tabs
                if not pages or not all(pages):
                    pages = None
                else:
                    try:
                        self.ui.tabs_set_current(tabs, 0)
                    except Exception:
                        pass
        except Exception as exc:
            pages = None
            self.api.log("语音页签创建失败，回退单页：%s" % exc)
        if pages:
            for (key, _label), page in zip(steps, pages):
                getattr(self, "_build_step_" + key)(page)
                try:
                    spring = self.ui.split(page, False)
                    if spring:
                        self.ui.split_add_pane(spring, 0)
                except Exception:
                    pass
        else:
            for key, _label in steps:
                getattr(self, "_build_step_" + key)(p)

        self.lb_status = self.ui.label(p, "worker：未启动")
        self.lb_detail = self.ui.label(p, "—")
        self.progress = self.ui.progress(p)
        self.ui.set_progress(self.progress, 0)
        self.stage_label = self.ui.label(p, "阶段：待命")

        # 老宿主无 ui.post 时，用 ui.timer 泵回退队列（B249+ 完全不激活）
        try:
            probe = bool(self.ui.on_ui_thread())
            del probe
            self._use_host_post = hasattr(self.ui, "post")
        except Exception:
            self._use_host_post = False
        if not self._use_host_post:
            try:
                self.ui.timer(p, 30, self._pump)
            except Exception:
                pass

    def _section(self, p, text):
        return self.ui.label(p, text)

    def _build_step_env(self, p):
        ui = self.ui
        self._section(p, "① 环境与 worker")
        self.btn_start = ui.button(p, "启动 worker", self.on_start)
        self.btn_stop = ui.button(p, "停止 worker", self.on_stop, enabled=False)
        self.btn_ping = ui.button(p, "心跳自检（echo）", self.on_ping, enabled=False)
        self.btn_scan_env = ui.button(p, "自动扫描环境", self.on_scan_env)
        self.env_label = ui.label(p, "尚未扫描")
        self.env_advice = ui.label(p, "等待扫描系统、硬件、依赖、模型与磁盘")
        ui.label(p, "worker Python（修改后需停止并重新启动 worker）")
        try:
            default_python = resolve_python()
        except Exception:
            default_python = os.environ.get("STALKER_VOICE_PYTHON",
                                            sys.executable)
        self.python_entry = ui.entry(p, default_python)
        version_note = ""
        try:
            import subprocess as _sp
            _ver = _sp.run([default_python, "-c",
                            "import sys;print('%d.%d' % sys.version_info[:2])"],
                           capture_output=True, text=True, timeout=30)
            if _ver.returncode == 0:
                _major, _minor = _ver.stdout.strip().split(".")
                if (int(_major), int(_minor)) >= (3, 14):
                    version_note = (
                        "⚠️ worker Python %s.%s：torch 尚无 3.14 wheel，"
                        "依赖安装会失败（No matching distribution）。"
                        "请安装 Python 3.12 x64 并填入其 python.exe。"
                        % (_major, _minor))
        except Exception:
            version_note = ""
        if version_note:
            ui.label(p, version_note)

    def _build_step_deps(self, p):
        ui = self.ui
        self._section(p, "② 依赖安装（仅写入 worker 环境）")
        ui.label(p, "检测到 NVIDIA GPU 时自动安装 CUDA torch；pip 镜像测速并逐个回退")
        self.btn_install_deps = ui.button(p, "安装/修复依赖", self.on_install_deps)
        self.deps_label = ui.label(p, "依赖状态：未检查")

    def _build_step_model(self, p):
        ui = self.ui
        self._section(p, "③ Qwen3-TTS / Whisper 模型")
        ui.label(p, "模型目录")
        default_model_dir = os.environ.get(
            "STALKER_VOICE_MODEL_DIR",
            os.path.join(os.path.expanduser("~"), "STALKER-Voice-Models"))
        self.model_dir_entry = ui.entry(p, default_model_dir)
        ui.label(p, "下载源（测速只排序，失败源仍保留回退）")
        source_names = [name for name, _url in self._model_sources()]
        self.model_source_combo = ui.combo(
            p, ["自动测速（保留全部来源）"] + source_names)
        self.btn_probe_model = ui.button(p, "多源测速", self.on_probe_model)
        self.btn_download_model = ui.button(p, "下载/校验模型", self.on_download_model)
        self.model_label = ui.label(p, "模型状态：未检查")
        self.model_advice = ui.label(p, "等待多源测速；本机结果只作排序，不剔除失败源")
        ui.label(p, "台词翻译模型（量化 / 体积 / 上下文 / 推荐后端与并发）")
        from stalker_voice_core.translation_models import (
            TRANSLATION_SOURCE_OPTIONS, translation_model_profiles,
        )
        root = self.ui.get_text(self.model_dir_entry)
        custom = os.environ.get("STALKER_VOICE_TRANSLATE_MODEL", "")
        profiles = translation_model_profiles(root, custom)
        self.translate_tier_combo = ui.combo(p, [
            "%s | %s | %s | %.1fGB | %dK | 后端自动 | 并发%d" % (
                row["tier"], row["quantization"], row["file"] or "本地 GGUF",
                row["size_gb"], row["ctx"] // 1024, row["recommended_parallel"])
            for row in profiles])
        ui.label(p, "翻译模型下载源")
        self.translate_source_combo = ui.combo(
            p, ["%s | %s" % item for item in TRANSLATION_SOURCE_OPTIONS])
        ui.label(p, "自定义下载 URL（支持 {repo}/{file}；仅 HTTP/HTTPS）")
        self.translate_url_entry = ui.entry(p, "")
        ui.label(p, "本地翻译 GGUF 路径（自定义档或本地源）")
        self.translate_local_entry = ui.entry(p, custom)
        ui.label(p, "上下文 token（留空按档位；自定义 GGUF 必填）")
        self.translate_ctx_entry = ui.entry(p, "")
        ui.label(p, "并发（0/留空按显存或内存预算建议，可覆盖 1..16）")
        self.translate_parallel_entry = ui.entry(p, "0")
        ui.label(p, "翻译引擎 llama-server 路径（留空=自动发现主汉化插件已装引擎或 PATH）")
        self.translate_engine_entry = ui.entry(p, "")
        ui.label(p, "翻译后端")
        self.translate_variant_combo = ui.combo(
            p, ["auto | 自动", "cpu | CPU", "cuda | CUDA",
                "cuda13 | CUDA 13", "vulkan | Vulkan"])
        self.btn_translate_preflight = ui.button(
            p, "翻译模型预检", self.on_translate_preflight)
        self.btn_translate_download = ui.button(
            p, "下载/解析翻译模型", self.on_translate_download)
        self.translate_model_label = ui.label(p, "翻译模型状态：未检查")

    def _build_step_prepare(self, p):
        ui = self.ui
        self._section(p, "④ 游戏体检、解包与台词表")
        ui.label(p, "游戏根目录")
        self.path_entry = ui.entry(p, "")
        self.btn_detect = ui.button(p, "体检", self.on_detect)
        self.btn_scan = ui.button(p, "扫描语音", self.on_scan)
        self.btn_extract = ui.button(p, "解包到 VOICE_SRC", self.on_extract)
        self.btn_text = ui.button(p, "生成台词表（需 ASR）", self.on_text)
        self.btn_translate = ui.button(p, "翻译台词表（共享运行时）", self.on_translate)

    def _build_step_tts(self, p):
        ui = self.ui
        self._section(p, "⑤ 原音色汉语合成")
        ui.label(p, "角色参考音目录（wolf.wav / sidorovich.wav…）")
        self.refs_entry = ui.entry(p, "")
        ui.label(p, "WAV 输出目录（含 _index.csv）")
        self.wav_entry = ui.entry(p, "")
        ui.label(p, "TTS 适配器（本机基线 0.6B；硬件更好可换更大权重或任意引擎）")
        self.tts_provider_entry = ui.entry(p, "qwen3_tts")
        ui.label(p, "TTS 模型路径（留空=模型目录下 Qwen3-TTS-12Hz-0.6B-Base；"
                    "command 适配器填自定义命令模板）")
        self.tts_model_entry = ui.entry(p, "")
        ui.label(p, "设备/精度（留空自动；如 cuda:0 / bfloat16）")
        self.tts_device_entry = ui.entry(p, "")
        self.btn_tts = ui.button(p, "开始 TTS 合成", self.on_tts)
        ui.label(p, "增量预览：每 N 个质量通过组发布一次可跨电脑测试的 Preview"
                    "（0=关闭，默认 100；输出 MODS/ZH_Voice_<名>_Preview + ZIP）")
        self.preview_interval_entry = ui.entry(p, "100")
        ui.label(p, "优先读取 translated_manifest.json；未翻译时兼容 dialogue_manifest.json")

    def _build_step_pack(self, p):
        ui = self.ui
        self._section(p, "⑥ JSGME 组包")
        ui.label(p, "MOD 名（输出 ZH_Voice_<名字>）")
        self.mod_entry = ui.entry(p, "NS7")
        self.btn_pack = ui.button(p, "组包到 MODS", self.on_pack)
        self.btn_preview = ui.button(p, "立即发布预览", self.on_preview_pack)
        self.pack_label = ui.label(p, "组包状态：未运行")

    # ---- 线程纪律：ui_call（精简自 ai_translate 同名实现）---------------
    def ui_call(self, fn, *a, **k):
        if self.ui is None:
            return
        try:
            if self.ui.on_ui_thread():
                fn(*a, **k)
                return
        except Exception:
            pass
        call = lambda: fn(*a, **k)
        if self._use_host_post:
            try:
                self.ui.post(call)
                return
            except Exception:
                pass
        with self._queue_lock:
            self._queue.append(call)

    def _pump(self):
        with self._queue_lock:
            pending, self._queue = self._queue[:], []
        for call in pending:
            try:
                call()
            except Exception as exc:
                self.api.log("UI 泵回调异常: %s — %s: %s"
                             % (call, type(exc).__name__, exc))

    # ---- 状态展示 --------------------------------------------------------
    def _set_status(self, text):
        try:
            self.ui.set_text(self.lb_status, text)
        except Exception:
            pass

    def _set_detail(self, text):
        try:
            self.ui.set_text(self.lb_detail, text)
        except Exception:
            pass

    def _set_buttons(self, started):
        self.ui.set_enabled(self.btn_start, not started)
        self.ui.set_enabled(self.btn_stop, started)
        self.ui.set_enabled(self.btn_ping, started)
        self.ui.set_enabled(self.btn_scan, started)
        self.ui.set_enabled(self.btn_extract, started)
        self.ui.set_enabled(self.btn_text, started)
        self.ui.set_enabled(self.btn_translate, started)
        self.ui.set_enabled(self.btn_translate_preflight, started)
        self.ui.set_enabled(self.btn_translate_download, started)
        self.ui.set_enabled(self.btn_tts, started)
        self.ui.set_enabled(self.btn_pack, started)

    # ---- 启动 / 停止 ------------------------------------------------------
    def on_start(self):
        self.ui.set_enabled(self.btn_start, False)
        threading.Thread(target=self._starter, daemon=True).start()

    def _starter(self):
        try:
            core_dir = resolve_core_dir()
            py = (self.ui.get_text(self.python_entry) or "").strip() or resolve_python()
            # 防线：绝不把宿主 exe 当解释器拉起（否则=再开一次平台）
            if not os.path.basename(py).lower().startswith("python"):
                raise RuntimeError("解析到的不是 python.exe：%s" % py)
        except Exception as exc:
            self.api.log("worker 启动失败：%s" % exc)
            self.ui_call(_label_set, self.env_advice,
                         "无法启动在线插件：%s。请安装 Python 3.12 x64，"
                         "或改用 Windows x64 完全离线独立包。" % exc)
            self.ui_call(self._set_status, "worker：启动失败（核心目录解析）")
            self.ui_call(self._set_buttons, False)
            return
        try:
            creationflags = CREATE_NO_WINDOW if os.name == "nt" else 0
            # ★ 嵌入式 Python 带 python314._pth（sys.path 只含 stdlib zip +
            #   解释器目录，cwd 与 PYTHONPATH 都被忽略）—— `-m 包名.模块`
            #   找不到插件侧代码。统一改用 -c 显式注入核心目录，
            #   对嵌入式与普通解释器同样成立。
            boot = ("import sys; sys.path.insert(0, %r); "
                    "from stalker_voice_core.worker import main; "
                    "sys.exit(main())" % core_dir)
            self.proc = subprocess.Popen(
                [py, "-c", boot],
                cwd=core_dir, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                creationflags=creationflags)
        except Exception as exc:
            self.api.log("worker 进程创建失败：%s: %s"
                         % (type(exc).__name__, exc))
            self.ui_call(_label_set, self.env_advice,
                         "worker 进程创建失败：%s。请检查 Python/权限，"
                         "或改用完全离线独立包。" % exc)
            self.ui_call(self._set_status, "worker：创建失败")
            self.ui_call(self._set_buttons, False)
            return

        from stalker_voice_core import protocol  # noqa: E402 延迟 import
        line = None
        deadline = time.time() + _HANDSHAKE_TIMEOUT
        while time.time() < deadline:
            raw = self.proc.stdout.readline()
            if not raw:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.05)
                continue
            line = raw.strip()
            break
        if not line:
            err = ""
            try:
                err = self.proc.stderr.read() or ""
            except Exception:
                pass
            self.api.log("worker 未握手（退出码 %s）%s"
                         % (self.proc.poll(), err[-300:]))
            self.ui_call(_label_set, self.env_advice,
                         "worker 未握手：%s。请检查 Python 3.12 x64 与核心文件，"
                         "或改用完全离线独立包。" % (err[-160:] or "无错误输出"))
            self.ui_call(self._set_status, "worker：握手失败")
            self.ui_call(self._set_buttons, False)
            return
        try:
            self.handshake = protocol.parse_handshake(line)
        except ValueError as exc:
            self.api.log("握手解析失败：%s — %r" % (exc, line[:200]))
            self.ui_call(_label_set, self.env_advice,
                         "worker 握手协议不符：%s。请更新插件/core，"
                         "或改用完全离线独立包。" % exc)
            self.ui_call(self._set_status, "worker：握手协议不符")
            self.ui_call(self._set_buttons, False)
            return

        self.endpoint = ("127.0.0.1", self.handshake["port"])
        self.misses = 0
        self.stop_flag.clear()
        self.poller = threading.Thread(target=self._poll_loop, daemon=True)
        self.poller.start()
        self.api.log("zh_voice worker 已接线：pid=%d port=%d v%s"
                     % (self.handshake["pid"], self.handshake["port"],
                        self.handshake["version"]))
        self.ui_call(self._set_status,
                     "worker：运行中 pid=%d port=%d"
                     % (self.handshake["pid"], self.handshake["port"]))
        self.ui_call(self._set_buttons, True)

    def _poll_loop(self):
        while not self.stop_flag.is_set():
            status, data = (None, None)
            try:
                status, data = local_http(
                    "GET", *self.endpoint, "/health",
                    timeout=_POLL_INTERVAL)
            except OSError:
                pass
            if status == 200 and data and data.get("ok"):
                self.misses = 0
                self.ui_call(self._set_detail,
                             "beat_age=%.2fs uptime=%.1fs 开放任务=%d"
                             % (data.get("beat_age_sec", -1),
                                data.get("uptime_sec", -1),
                                data.get("jobs_open", 0)))
            else:
                self.misses += 1
                if self.misses >= _MISS_LIMIT:
                    self.api.log("worker 连续 %d 次无心跳，判死"
                                 % self.misses)
                    self.ui_call(self._set_status, "worker：已失联（判死）")
                    self.ui_call(self._set_buttons, False)
                    self._reap()
                    return
            self.stop_flag.wait(_POLL_INTERVAL)

    def on_stop(self):
        self.ui.set_enabled(self.btn_stop, False)
        threading.Thread(target=self._stopper, daemon=True).start()

    def _stopper(self):
        self.stop_flag.set()
        if self.endpoint is not None:
            try:
                local_http("POST", *self.endpoint, "/shutdown", timeout=2.0)
            except OSError:
                pass
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=3)
            except Exception:
                # 骨架期用 terminate 兜底；正式版换成 ai_translate 同款
                # Job Object 管理以覆盖孙进程（如未来的 torch 起的子进程）。
                try:
                    proc.terminate()
                except OSError:
                    pass
        self._reap()
        self.ui_call(self._set_status, "worker：已停止")
        self.ui_call(self._set_buttons, False)
        self.api.log("zh_voice worker 已停止")

    def _reap(self):
        self.endpoint = None
        self.handshake = None

    # ---- 心跳自检（echo 任务总线验证）------------------------------------
    def on_ping(self):
        if self.endpoint is None:
            return
        self.ui.set_enabled(self.btn_ping, False)
        threading.Thread(target=self._ping, daemon=True).start()

    def _ping(self):
        ep = self.endpoint
        try:
            status, data = local_http(
                "POST", *ep, "/job",
                payload={"kind": "echo",
                         "payload": {"hello": "zh_voice",
                                     "ts": time.time()}},
                timeout=2.0)
        except OSError as exc:
            self.api.log("echo 提交失败：%s" % exc)
            self.ui_call(self._set_detail, "echo：提交失败")
            self.ui_call(self.ui.set_enabled, self.btn_ping, True)
            return
        if status != 202 or not (data and data.get("ok")):
            self.api.log("echo 提交被拒：HTTP %s %s" % (status, data))
            self.ui_call(self._set_detail, "echo：提交被拒（HTTP %d）" % status)
            self.ui_call(self.ui.set_enabled, self.btn_ping, True)
            return
        job_id = data["job_id"]
        deadline = time.time() + _PING_TIMEOUT
        while time.time() < deadline:
            status, data = local_http(
                "GET", *ep, "/job/%s" % job_id, timeout=2.0)
            job = (data or {}).get("job") or {}
            if job.get("status") in ("done", "error"):
                break
            time.sleep(0.2)
        if job.get("status") == "done":
            result = job.get("result") or {}
            self.api.log("echo 完成：worker_pid=%s echo=%r"
                         % (result.get("worker_pid"), result.get("echo")))
            self.ui_call(self._set_detail,
                         "echo：OK（worker_pid=%s）" % result.get("worker_pid"))
        else:
            self.api.log("echo 未按时完成：%s" % (job.get("status"),))
            self.ui_call(self._set_detail,
                         "echo：%s" % (job.get("status") or "超时"))
        self.ui_call(self.ui.set_enabled, self.btn_ping, True)

    # ---- 体检（骨架版：直接调 core/detect，走 worker 之外的最小路径）------
    def on_detect(self):
        root = ""
        try:
            root = (self.ui.get_text(self.path_entry) or "").strip()
        except Exception:
            pass
        if not root:
            self.api.log("体检：请先在输入框填游戏根目录")
            return
        try:
            from stalker_voice_core import detect  # 延迟 import
            survey = detect.survey(root)
        except Exception as exc:
            self.api.log("体检失败：%s: %s" % (type(exc).__name__, exc))
            return
        game = survey["game"]
        self.api.log("体检：%s | evidence=%s"
                     % (game["label"], "; ".join(game["evidence"]) or "-"))
        self.api.log("体检：$game_data$ 开关=%s | JSGME exe=%s MODS=%s "
                     "| 存档 %d 个"
                     % (survey["game_data_on"],
                        survey["jsgme"]["jsgme_exe"],
                        survey["jsgme"]["mods_dir"],
                        len(survey["archives"])))
        self.ui_call(self._set_detail,
                     "体检：%s（$game_data$=%s）"
                     % (game["kind"], survey["game_data_on"]))

    # ---- 环境 / 依赖 / 模型（多源）----------------------------------------
    def _model_sources(self):
        from stalker_voice_core.sources import model_download_sources
        return model_download_sources("Qwen/Qwen3-TTS-12Hz-0.6B-Base", "config.json")

    def on_scan_env(self):
        self.ui.set_enabled(self.btn_scan_env, False)
        threading.Thread(target=self._scan_env, daemon=True).start()

    def _scan_env(self):
        job = self._run_job("setup_scan", {}, "环境扫描", 60.0)
        if job and job.get("status") == "done":
            report = job.get("result") or {}
            packages = report.get("python", {}).get("packages", {})
            gpu = report.get("gpu") or {}
            text = ("Python %s | %s %s | GPU=%s %sMB | 可用磁盘 %.1fGB | "
                    "torch=%s qwen_tts=%s soundfile=%s ffmpeg=%s" % (
                        report.get("python", {}).get("version", "?"),
                        report.get("platform", {}).get("system", "?"),
                        report.get("platform", {}).get("architecture", "?"),
                        gpu.get("name", "未检测"),
                        gpu.get("memory_mb", "?"),
                        report.get("disk", {}).get("free_bytes", 0) / 1024 ** 3,
                        packages.get("torch"), packages.get("qwen_tts"),
                        packages.get("soundfile"), "有" if report.get("ffmpeg") else "无"))
            missing = report.get("missing") or []
            advice = report.get("recommendation") or ""
            if missing:
                advice += " 缺项：" + "、".join(missing)
            self.ui_call(_label_set, self.env_label, text)
            self.ui_call(_label_set, self.env_advice, advice)
            self.api.log("环境扫描：%s" % text)
        else:
            reason = (job or {}).get("error") or "worker 未启动"
            self.ui_call(_label_set, self.env_label, "环境扫描失败：%s" % reason)
            self.ui_call(_label_set, self.env_advice,
                         "无法完成在线环境扫描。请确认 Python 3.12 x64 与 worker 可启动；"
                         "若无法满足，请改用 Windows x64 完全离线独立包。")
        self.ui_call(self.ui.set_enabled, self.btn_scan_env, True)

    def on_install_deps(self):
        self.ui.set_enabled(self.btn_install_deps, False)
        threading.Thread(target=self._install_deps, daemon=True).start()

    def _install_deps(self):
        job = self._run_job("setup_deps", {}, "依赖安装", 7200.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            self.ui_call(_label_set, self.deps_label,
                         "依赖安装完成：%s" % result.get("source", "worker"))
        else:
            self.ui_call(_label_set, self.deps_label, "依赖安装失败：%s"
                         % ((job or {}).get("error") or (job or {}).get("status") or "worker 未启动"))
        self.ui_call(self.ui.set_enabled, self.btn_install_deps, True)

    def on_probe_model(self):
        self.ui.set_enabled(self.btn_probe_model, False)
        threading.Thread(target=self._probe_model, daemon=True).start()

    def _probe_model(self):
        job = self._run_job("setup_probe", {}, "多源测速", 300.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            results = result.get("model") or []
            summary = result.get("summary") or {}
            labels = ["自动测速（保留全部来源）"] + [
                "%s · %s" % (row["name"], "%.2f MB/s" % (
                    row.get("bytes_per_sec", 0) / 1048576.0) if row.get("ok") else "失败")
                for row in results]
            self.ui_call(self.ui.combo_set_items, self.model_source_combo, labels)
            text = " | ".join("%s:%s" % (
                row["name"], "%.2f MB/s" % (row.get("bytes_per_sec", 0) / 1048576.0)
                if row.get("ok") else "失败") for row in results)
            self.ui_call(_label_set, self.model_label, "测速：%s" % text)
            ok_count = sum(1 for row in results if row.get("ok"))
            if results and ok_count == 0:
                advice = ("全部下载源测速失败（0 字节）。常见原因：①本机网络"
                          "无法直连 HuggingFace/ModelScope，需在系统代理或"
                          "「自定义 URL」中指定可达镜像；②防火墙拦截 worker"
                          " Python 的出站连接。至少一个源可达后再下载；或改用"
                          "完全离线独立包（模型已内置）。")
            else:
                advice = (summary.get("recommendation")
                          or "测速完成；失败源仍保留。")
            self.ui_call(_label_set, self.model_advice, advice)
        else:
            self.ui_call(_label_set, self.model_label, "测速失败：%s"
                         % ((job or {}).get("error") or "worker 未启动"))
            self.ui_call(_label_set, self.model_advice,
                         "无法测速；请检查网络/代理，或改用完全离线独立包。")
        self.ui_call(self.ui.set_enabled, self.btn_probe_model, True)

    def on_download_model(self):
        self.ui.set_enabled(self.btn_download_model, False)
        threading.Thread(target=self._download_model, daemon=True).start()

    def _download_model(self):
        root = (self.ui.get_text(self.model_dir_entry) or "").strip()
        if not root:
            self.ui_call(_label_set, self.model_label, "请先填写模型目录")
            self.ui_call(self.ui.set_enabled, self.btn_download_model, True)
            return
        selected = (self.ui.combo_value(self.model_source_combo) or "")
        preferred = []
        if selected and not selected.startswith("自动"):
            preferred = [selected.split(" · ", 1)[0]]
            preferred += [name for name, _url in self._model_sources()
                          if name not in preferred]
        job = self._run_job("setup_model", {
            "root": root, "source_order": preferred,
        }, "模型下载", 14400.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            self.ui_call(_label_set, self.model_label,
                         "模型就绪：%s | ASR=%s" % (
                             result.get("tts_model", ""), result.get("asr_model", "")))
        else:
            self.ui_call(_label_set, self.model_label, "模型下载失败：%s"
                         % ((job or {}).get("error") or (job or {}).get("status") or "worker 未启动"))
        self.ui_call(self.ui.set_enabled, self.btn_download_model, True)

    def _translation_settings(self):
        """Read controls on the UI thread before starting a worker request."""
        tier = (self.ui.combo_value(self.translate_tier_combo) or "mt2").split("|", 1)[0].strip()
        source = (self.ui.combo_value(self.translate_source_combo)
                  or "official|官方 HuggingFace").split("|", 1)[0].strip()
        variant = (self.ui.combo_value(self.translate_variant_combo)
                   or "auto|自动").split("|", 1)[0].strip()
        settings = {
            "tier": tier, "source": source, "variant": variant,
            "model_root": (self.ui.get_text(self.model_dir_entry) or "").strip(),
            "custom_url": (self.ui.get_text(self.translate_url_entry) or "").strip(),
            "custom_model": (self.ui.get_text(self.translate_local_entry) or "").strip(),
            "local_model": (self.ui.get_text(self.translate_local_entry) or "").strip(),
            "runtime_exe": (self.ui.get_text(self.translate_engine_entry) or "").strip(),
        }
        ctx = (self.ui.get_text(self.translate_ctx_entry) or "").strip()
        parallel = (self.ui.get_text(self.translate_parallel_entry) or "").strip()
        try:
            if ctx:
                settings["ctx_size"] = int(ctx)
            if parallel and int(parallel) > 0:
                settings["parallel"] = int(parallel)
        except ValueError:
            self.api.log("翻译上下文/并发必须是整数；将使用档位与预算默认值")
        return settings

    def on_translate_preflight(self):
        self.ui.set_enabled(self.btn_translate_preflight, False)
        payload = self._translation_settings()
        threading.Thread(target=self._translate_preflight, args=(payload,),
                         daemon=True).start()

    def _translate_preflight(self, payload):
        job = self._run_job("setup_translate_preflight", payload, "翻译模型预检", 120.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            text = ("模型=%s | 量化=%s | %.2fGB | 上下文=%d | 后端=%s | "
                    "并发=%d（建议%d） | GGUF=%s runtime=%s" % (
                        result.get("tier", "?"), result.get("quantization", "?"),
                        result.get("size_gb", 0), result.get("ctx_size", 0),
                        result.get("recommended_backend", "?"),
                        result.get("parallel", 0), result.get("recommended_parallel", 0),
                        "就绪" if result.get("model_ready") else "缺失",
                        "就绪" if result.get("runtime_ready") else "缺失"))
            details = "；".join(result.get("errors") or result.get("warnings") or [])
            self.ui_call(_label_set, self.translate_model_label,
                         ("预检通过：" if result.get("ok") else "预检未通过：") + text)
            self.api.log("翻译模型预检：%s %s" % (text, details))
        else:
            self.ui_call(_label_set, self.translate_model_label, "翻译模型预检失败：%s"
                         % ((job or {}).get("error") or "worker 未启动"))
        self.ui_call(self.ui.set_enabled, self.btn_translate_preflight, True)

    def on_translate_download(self):
        self.ui.set_enabled(self.btn_translate_download, False)
        payload = self._translation_settings()
        threading.Thread(target=self._translate_download, args=(payload,),
                         daemon=True).start()

    def _translate_download(self, payload):
        job = self._run_job("setup_translate_model", payload, "翻译模型下载", 14400.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            self.ui_call(_label_set, self.translate_model_label,
                         "翻译模型就绪：%s（%s）" % (
                             result.get("model", ""), result.get("source", "")))
        else:
            self.ui_call(_label_set, self.translate_model_label, "翻译模型下载失败：%s"
                         % ((job or {}).get("error") or (job or {}).get("status")
                            or "worker 未启动"))
        self.ui_call(self.ui.set_enabled, self.btn_translate_download, True)

    # ---- M2/M3 worker 任务：扫描、解包、台词表、TTS、组包 -----------------------
    def _run_job(self, kind, payload, label, timeout):
        ep = self.endpoint
        if ep is None:
            self.api.log("%s：worker 未启动，先点「启动 worker」" % label)
            return None
        try:
            status, data = local_http(
                "POST", *ep, "/job", payload={"kind": kind, "payload": payload},
                timeout=2.0)
        except OSError as exc:
            self.api.log("%s提交失败：%s" % (label, exc))
            return None
        if status != 202 or not (data and data.get("ok")):
            self.api.log("%s提交被拒：HTTP %s %s" % (label, status, data))
            return None
        job_id = data["job_id"]
        deadline = time.time() + timeout
        job = {}
        while time.time() < deadline:
            try:
                status, data = local_http(
                    "GET", *ep, "/job/%s" % job_id, timeout=2.0)
            except OSError:
                status, data = 0, None
            job = (data or {}).get("job") or {}
            if job.get("status") in ("done", "error", "cancelled"):
                break
            progress = job.get("progress") or {}
            note = str(progress.get("note") or "").strip()
            if note:
                self.ui_call(_label_set, self.stage_label, "阶段：%s" % note[-160:])
            time.sleep(0.3)
        return job

    def on_scan(self):
        root = (self.ui.get_text(self.path_entry) or "").strip()
        if not root:
            self.api.log("扫描：请先在输入框填游戏根目录")
            return
        self.ui.set_enabled(self.btn_scan, False)
        threading.Thread(target=self._scan, args=(root,),
                         daemon=True).start()

    def _scan(self, game_root):
        job = self._run_job("scan", {"game_root": game_root}, "扫描", 60.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            speech = sum(s.get("speech_total", 0)
                         for s in result.get("extracted_sources", []))
            loose = sum(s.get("speech_total", 0)
                        for s in result.get("loose_gamedata", []))
            pending = len(result.get("archives_pending", []))
            eng = result.get("engine") or {}
            self.api.log("扫描完成：VOICE_SRC 语音 %d 条 | 散文件 gamedata "
                         "语音 %d 条 | 待解包存档 %d 个 | 引擎 ok=%s"
                         % (speech, loose, pending, eng.get("ok")))
            self.ui_call(self._set_detail,
                         "扫描：VOICE_SRC=%d 散文件=%d 待解=%d"
                         % (speech, loose, pending))
        else:
            self.api.log("扫描未完成：%s — %s"
                         % ((job or {}).get("status"), (job or {}).get("error")))
            self.ui_call(self._set_detail,
                         "扫描：%s" % ((job or {}).get("status") or "超时"))
        self.ui_call(self.ui.set_enabled, self.btn_scan, True)

    def on_extract(self):
        root = (self.ui.get_text(self.path_entry) or "").strip()
        if not root:
            self.api.log("解包：请先填游戏根目录")
            return
        self.ui.set_enabled(self.btn_extract, False)
        threading.Thread(target=self._extract, args=(root,),
                         daemon=True).start()

    def _extract(self, game_root):
        out_dir = os.path.join(game_root, "VOICE_SRC")
        job = self._run_job("extract", {
            "game_root": game_root, "out_dir": out_dir,
            "work_root": game_root,
        }, "解包", 1800.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            self.api.log("解包完成：%d 条，失败 %d"
                         % (result.get("extracted_total", 0),
                            result.get("failed_total", 0)))
            self.ui_call(self._set_detail, "解包：%s" % out_dir)
        else:
            self.api.log("解包未完成：%s — %s"
                         % ((job or {}).get("status"), (job or {}).get("error")))
        self.ui_call(self.ui.set_enabled, self.btn_extract, True)

    def on_text(self):
        root = (self.ui.get_text(self.path_entry) or "").strip()
        if not root:
            self.api.log("台词表：请先填游戏根目录")
            return
        audio_root = os.path.join(root, "VOICE_SRC")
        if not os.path.isdir(audio_root):
            self.api.log("台词表：未找到 %s，请先解包" % audio_root)
            return
        self.ui.set_enabled(self.btn_text, False)
        threading.Thread(target=self._text, args=(root, audio_root),
                         daemon=True).start()

    def _text(self, game_root, audio_root):
        manifest = os.path.join(game_root, "ZH_VOICE_TEXT",
                                "dialogue_manifest.json")
        payload = {
            "audio_root": audio_root, "manifest_file": manifest,
            "work_root": game_root,
        }
        model_root = (self.ui.get_text(self.model_dir_entry) or "").strip()
        if model_root:
            payload.update(
                asr_model=os.path.join(model_root, "faster-whisper-small"),
                asr_provider="faster_whisper")
        job = self._run_job("text", payload, "台词表", 7200.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            self.api.log("台词表完成：%d 条，失败 %d，续跑 %d"
                         % (result.get("transcribed", 0),
                            result.get("failed", 0),
                            result.get("resumed", 0)))
            self.ui_call(self._set_detail, "台词表：%s" % manifest)
        else:
            self.api.log("台词表未完成：%s — %s"
                         % ((job or {}).get("status"), (job or {}).get("error")))
        self.ui_call(self.ui.set_enabled, self.btn_text, True)

    def on_translate(self):
        root = (self.ui.get_text(self.path_entry) or "").strip()
        manifest = os.path.join(root, "ZH_VOICE_TEXT", "dialogue_manifest.json")
        if not root or not os.path.isfile(manifest):
            self.api.log("翻译：请先填写游戏根目录并生成台词表")
            return
        payload = {
            "work_root": root, "manifest_file": manifest,
            "translated_manifest_file": os.path.join(
                root, "ZH_VOICE_TEXT", "translated_manifest.json"),
            "translate": self._translation_settings(),
        }
        self.ui.set_enabled(self.btn_translate, False)
        threading.Thread(target=self._translate, args=(payload,),
                         daemon=True).start()

    def _translate(self, payload):
        job = self._run_job("translate", payload, "台词翻译", 14400.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            self.translated_manifest_file = result.get("manifest_file", "")
            self.api.log("台词翻译完成：唯一请求%d，去重%d，并发%d" % (
                result.get("translated", 0), result.get("deduplicated_entries", 0),
                result.get("parallel", 0)))
            self.ui_call(_label_set, self.stage_label,
                         "阶段：翻译完成 %s" % self.translated_manifest_file)
        else:
            self.api.log("台词翻译未完成：%s — %s" % (
                (job or {}).get("status"), (job or {}).get("error")))
        self.ui_call(self.ui.set_enabled, self.btn_translate, True)

    def on_tts(self):
        root = (self.ui.get_text(self.path_entry) or "").strip()
        refs_dir = (self.ui.get_text(self.refs_entry) or "").strip()
        wav_dir = (self.ui.get_text(self.wav_entry) or "").strip()
        if not root or not refs_dir or not wav_dir:
            self.api.log("TTS：请填写游戏根目录、参考音目录和 WAV 输出目录")
            return
        manifest = self.translated_manifest_file or os.path.join(
            root, "ZH_VOICE_TEXT", "dialogue_manifest.json")
        if not os.path.isfile(manifest):
            self.api.log("TTS：未找到台词表 %s，请先生成台词表" % manifest)
            return
        self.ui.set_enabled(self.btn_tts, False)
        threading.Thread(target=self._tts, args=(root, manifest, refs_dir, wav_dir),
                         daemon=True).start()

    def _tts(self, game_root, manifest, refs_dir, wav_dir):
        payload = {
            "manifest_file": manifest, "wav_dir": wav_dir,
            "refs_dir": refs_dir, "work_root": game_root,
        }
        provider = (self.ui.get_text(self.tts_provider_entry) or "").strip()
        model_path = (self.ui.get_text(self.tts_model_entry) or "").strip()
        device = (self.ui.get_text(self.tts_device_entry) or "").strip()
        model_root = (self.ui.get_text(self.model_dir_entry) or "").strip()
        if not model_path and model_root:
            model_path = os.path.join(model_root, "Qwen3-TTS-12Hz-0.6B-Base")
        if provider:
            payload["tts_provider"] = provider
        if model_path:
            payload["tts_model"] = model_path
        if device:
            payload["tts_device"] = device
        # 增量预览（计划 #94/#95）：0/留空关闭；>0 时 TTS 完成后按间隔发布
        try:
            interval = int((self.ui.get_text(self.preview_interval_entry)
                            or "0").strip() or "0")
        except ValueError:
            interval = 0
        if interval > 0:
            payload.update(
                preview_enabled=True, preview_interval=interval,
                preview_mode="latest", game_root=game_root,
                mod_name=(self.ui.get_text(self.mod_entry) or "").strip()
                or "ZH_Voice")
        job = self._run_job("tts", payload, "TTS", 14400.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            preview = result.get("preview") or {}
            self.api.log("TTS 完成：%d 条，失败 %d，续跑 %d"
                         % (result.get("generated", 0),
                            result.get("failed", 0),
                            result.get("resumed", 0)))
            detail = "TTS：%s" % result.get("wav_dir", "")
            if preview and preview.get("snapshot_index"):
                detail += " · 预览快照 %s（coverage=%s）→ %s" % (
                    preview.get("snapshot_index"), preview.get("coverage"),
                    preview.get("preview_mod", ""))
            self.ui_call(self._set_detail, detail)
        else:
            self.api.log("TTS 未完成：%s — %s"
                         % ((job or {}).get("status"), (job or {}).get("error")))
        self.ui_call(self.ui.set_enabled, self.btn_tts, True)

    def on_pack(self):
        root = (self.ui.get_text(self.path_entry) or "").strip()
        wav_dir = (self.ui.get_text(self.wav_entry) or "").strip()
        mod_name = (self.ui.get_text(self.mod_entry) or "").strip()
        if not root or not wav_dir or not mod_name:
            self.api.log("组包：请填写游戏根目录、WAV 目录和 MOD 名")
            return
        self.ui.set_enabled(self.btn_pack, False)
        threading.Thread(target=self._pack, args=(root, wav_dir, mod_name),
                         daemon=True).start()

    def on_preview_pack(self):
        """手动发布一次增量预览（节拍未达标时也会按当前进度发布快照）。"""
        root = (self.ui.get_text(self.path_entry) or "").strip()
        wav_dir = (self.ui.get_text(self.wav_entry) or "").strip()
        mod_name = (self.ui.get_text(self.mod_entry) or "").strip() or "ZH_Voice"
        if not root or not wav_dir:
            self.api.log("预览：请填写游戏根目录和 WAV 目录")
            return
        self.ui.set_enabled(self.btn_preview, False)
        self.ui_call(self._set_detail, "预览：发布中…")
        threading.Thread(target=self._preview_pack,
                         args=(root, wav_dir, mod_name),
                         daemon=True).start()

    def _preview_pack(self, game_root, wav_dir, mod_name):
        job = self._run_job("preview_pack", {
            "game_root": game_root, "wav_dir": wav_dir, "mod_name": mod_name,
        }, "预览发布", 7200.0)
        if job and job.get("status") == "done":
            preview = job.get("result") or {}
            self.api.log("预览已发布：快照 %s，已打包 %s 组，coverage=%s → %s"
                         % (preview.get("snapshot_index"),
                            preview.get("packed_groups"),
                            preview.get("coverage"),
                            preview.get("preview_mod", "")))
            self.ui_call(self._set_detail,
                         "预览快照 %s：%s" % (preview.get("snapshot_index"),
                                             preview.get("preview_mod", "")))
        else:
            self.api.log("预览未完成：%s — %s"
                         % ((job or {}).get("status"), (job or {}).get("error")))
            self.ui_call(self._set_detail, "预览：未完成")
        self.ui_call(self.ui.set_enabled, self.btn_preview, True)

    def _pack(self, game_root, wav_dir, mod_name):
        orig_root = os.path.join(game_root, "VOICE_SRC", "sounds")
        job = self._run_job("pack", {
            "game_root": game_root, "wav_dir": wav_dir,
            "mod_name": mod_name,
            "orig_root": orig_root if os.path.isdir(orig_root) else None,
        }, "组包", 7200.0)
        if job and job.get("status") == "done":
            result = job.get("result") or {}
            self.api.log("组包完成：%d 条，失败 %d，时长红标 %d → %s"
                         % (result.get("generated", 0),
                            result.get("failed", 0),
                            result.get("long_duration", 0),
                            result.get("mod_root", "")))
            self.ui_call(self._set_detail, "组包：%s" % result.get("mod_root", ""))
        else:
            self.api.log("组包未完成：%s — %s"
                         % ((job or {}).get("status"), (job or {}).get("error")))
        self.ui_call(self.ui.set_enabled, self.btn_pack, True)


# --------------------------------------------------------------------------
# 宿主入口
# --------------------------------------------------------------------------
def _label_set(w, text):
    """写标签文本（2.x `api.ui.set_text` 支持 QLabel）。

    ★ 2.0.30 修复：本插件 23 处 `ui_call(_label_set, ...)` 调用了本函数
    但漏了定义（从 ai_translate 复制调用时漏掉实现），任何触发路径都会
    在求参阶段抛 NameError 且 ui_call 的 try 保护不到。实现与
    ai_translate/plugin.py 的同名 helper 保持一致。
    """
    try:
        _UI.set_text(w, str(text))
    except Exception:
        pass


def register(api):
    """2.x 入口：注入 api.ui 后注册「中文语音」工具页。

    控件照官方插件惯例传 parent=None，宿主 resolve_parent() 回落到
    当前面板根（与 ai_translate 相同，避免 builder 多参 TypeError）。
    """
    global _UI, _HOST, _API
    _UI = api.ui
    _HOST = getattr(api, "host", None)
    _API = api
    try:
        # 部署态：插件目录自带 stalker_voice_core/ 同步副本（sync_core.py
        # 产物），必须把插件目录挂上 sys.path，后续线程里的 import 才成立。
        _core_dir = resolve_core_dir()
        if _core_dir not in sys.path:
            sys.path.insert(0, _core_dir)
        core_note = ""
    except RuntimeError as exc:
        core_note = "（警告：%s）" % exc
    ok = api.register_tool(
        "zh_voice", lambda: ZhVoiceTab(api, None),
        order=7, subtitle="Qwen3-TTS 俄语原声克隆中文语音",
        title="中文语音")
    api.log("中文语音插件 %s 已注册%s（宿主 UI 门面%s）"
            % (PLUGIN_INFO.get("version", "?"), core_note,
               "" if ok else "，注册被宿主拒绝"))
    return ok
