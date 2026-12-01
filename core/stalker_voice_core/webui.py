# -*- coding: utf-8 -*-
"""独立语音工坊 Web UI：本地向导 + worker 代理 + 多源安装任务。"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_HTML = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><title>中文语音工坊</title>
<style>
body{font:14px/1.55 system-ui,"Microsoft YaHei";margin:24px;background:#11151b;color:#e7edf5}
nav button{margin-right:6px;padding:8px 12px}section{display:none;max-width:860px;margin-top:18px}
section.active{display:block}input{width:min(680px,90%);padding:7px;margin:5px 0}
button{padding:7px 12px;margin:5px 4px 5px 0}pre{white-space:pre-wrap;background:#1c2430;padding:12px;border-radius:8px}
.log{max-height:280px;overflow:auto}.muted{color:#9fb0c5}
</style>
<nav id="tabs"></nav><main id="content"></main><pre id="log" class="log"></pre>
<script>
const steps=[["env","① 环境"],["deps","② 依赖"],["model","③ 模型"],["prepare","④ 解包/台词"],["tts","⑤ 合成"],["pack","⑥ 组包"]];
const forms={
env:`<h3>环境与 worker</h3><button onclick="scanEnv()">自动扫描环境</button><pre id="env">尚未扫描</pre>`,
deps:`<h3>依赖安装</h3><p class="muted">检测到 NVIDIA GPU 时多源安装 CUDA torch；pip 失败源逐个回退，仅写入 worker 环境。</p><input id="python" placeholder="worker Python 路径"><button onclick="installDeps()">安装/修复依赖</button>`,
model:`<h3>Qwen3-TTS / Whisper / 翻译模型</h3><p class="muted">语音模型 7 源测速；翻译 GGUF 可选官方、HF Mirror、ModelScope、自定义 URL 或本地。共享 runtime 协议与主插件版本解耦。</p><input id="modeldir" placeholder="模型目录"><button onclick="downloadModel()">下载/校验语音模型</button><h4>台词翻译模型</h4><select id="tr_tier"><option value="mt2">mt2 · Hy-MT2 1.8B · Q8_0 · 1.8GB · 16K</option><option value="mt3_q8">mt3_q8 · Hy-MT3 1.8B · Q8_0 · 1.8GB · 8K</option><option value="mt3_q4">mt3_q4 · Hy-MT3 1.8B · Q4_K_M · 1.3GB · 8K</option><option value="7b">7b · Hy-MT2 7B · Q4_K_M · 4.4GB · 8K</option><option value="custom">custom · 自定义 GGUF</option></select><select id="tr_source"><option value="official">官方 HuggingFace</option><option value="hf_mirror">HF Mirror</option><option value="modelscope">ModelScope</option><option value="custom">自定义 URL</option><option value="local">本地模型</option></select><input id="tr_url" placeholder="自定义 URL（支持 {repo}/{file}）"><input id="tr_local" placeholder="本地 GGUF 路径（custom/local）"><input id="tr_ctx" type="number" value="8192" min="256"><input id="tr_parallel" type="number" value="0" min="0" max="16" title="0=按显存/内存预算建议"><select id="tr_variant"><option value="auto">后端：自动</option><option value="cpu">CPU</option><option value="cuda">CUDA</option><option value="cuda13">CUDA 13</option><option value="vulkan">Vulkan</option></select><button onclick="preflightTranslate()">翻译模型预检</button><button onclick="downloadTranslateModel()">下载/解析翻译模型</button><pre id="tr_preflight">尚未预检</pre>`,
prepare:`<h3>游戏体检、解包、台词表与翻译</h3><input id="game" placeholder="游戏根目录"><button onclick="job('scan',{game_root:val('game')})">扫描</button><button onclick="job('extract',{game_root:val('game'),out_dir:val('game')+'/VOICE_SRC',work_root:val('game')})">解包</button><button onclick="job('text',{audio_root:val('game')+'/VOICE_SRC',manifest_file:val('game')+'/ZH_VOICE_TEXT/dialogue_manifest.json',work_root:val('game')})">台词表</button><button onclick="translateText()">翻译台词表</button><p class="muted">翻译按源语言+规范化原文去重；质量闸门失败不会提交半成品。</p>`,
tts:`<h3>原音色汉语合成</h3><input id="refs" placeholder="角色参考音目录"><input id="wav" placeholder="WAV 输出目录"><h4>TTS 模型（可插拔）</h4><select id="tts_provider"><option value="qwen3_tts">qwen3_tts · Qwen3-TTS 官方适配</option><option value="command">command · 自定义 TTS 命令（任意模型/引擎）</option></select><input id="tts_model" placeholder="TTS 模型路径（默认内置 0.6B；更大显存可指向更大权重）"><input id="tts_device" placeholder="设备（留空自动，如 cuda:0）"><input id="tts_dtype" placeholder="精度（留空自动，如 bfloat16）"><p class="muted">本机基线为 Qwen3-TTS-12Hz-0.6B-Base；硬件更好的用户可指向更大权重，或用 command 接任意本地 TTS 引擎（输出需为 WAV）。</p><h4>增量预览（边合成边发布）</h4><label><input id="preview_enabled" type="checkbox" checked> 每 N 个质量通过组发布一次可跨电脑测试的 Preview MOD/ZIP</label><select id="preview_interval"><option value="20">20（最快试听）</option><option value="100" selected>100（默认）</option><option value="200">200（大 MOD）</option></select><select id="preview_mode"><option value="latest" selected>latest · 只保留最新预览</option><option value="versioned">versioned · 保留版本快照</option></select><button onclick="job('tts',{manifest_file:translatedManifest||val('game')+'/ZH_VOICE_TEXT/dialogue_manifest.json',refs_dir:val('refs'),wav_dir:val('wav'),work_root:val('game'),tts_provider:val('tts_provider'),tts_model:val('tts_model')||undefined,tts_device:val('tts_device')||undefined,tts_dtype:val('tts_dtype')||undefined,preview_enabled:document.getElementById('preview_enabled').checked,preview_interval:Number(val('preview_interval')||100),preview_mode:val('preview_mode'),game_root:val('game'),mod_name:val('mod')||'ZH_Voice'})">开始 TTS</button><p class="muted">优先读取 translated_manifest.json；没有翻译产物时仍兼容原台词表。</p>`,
pack:`<h3>JSGME 组包</h3><input id="mod" value="NS7"><button onclick="job('pack',{game_root:val('game'),wav_dir:val('wav'),mod_name:val('mod'),orig_root:val('game')+'/VOICE_SRC/sounds'})">组包到 MODS</button><button onclick="job('preview_pack',{game_root:val('game'),wav_dir:val('wav'),mod_name:val('mod')||'ZH_Voice',preview_mode:val('preview_mode')||'latest'})">立即发布预览</button><p class="muted">预览输出 MODS/ZH_Voice_<名称>_Preview 与 ZH_VOICE_PREVIEW/ 下的 ZIP+SHA-256；失败/近静音条目不进入预览；正式包仍全量验收后发布。</p>`};
const tabs=document.getElementById('tabs'),content=document.getElementById('content'),log=document.getElementById('log');
let modelRoot='',translatedManifest='';
steps.forEach(([key,label],i)=>{const b=document.createElement('button');b.textContent=label;b.onclick=()=>show(key);tabs.appendChild(b)});
function show(key){document.querySelectorAll('section').forEach(x=>x.classList.remove('active'));content.innerHTML='<section class="active">'+forms[key]+'</section>'}
function val(id){return (document.getElementById(id)||{}).value||''}
function out(text){log.textContent=typeof text==='string'?text:JSON.stringify(text,null,2)}
async function api(path,body){const r=await fetch(path,{method:body?'POST':'GET',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});const d=await r.json();if(!r.ok)throw new Error(JSON.stringify(d));return d}
async function scanEnv(){out(await api('/api/setup/scan'))}
async function installDeps(){out(await api('/api/setup/deps',{python:val('python')}))}
async function downloadModel(){modelRoot=val('modeldir');out(await api('/api/setup/model',{root:modelRoot}))}
function translateSettings(){return {tier:val('tr_tier'),source:val('tr_source'),custom_url:val('tr_url'),custom_model:val('tr_local'),local_model:val('tr_local'),model_root:val('modeldir'),ctx_size:Number(val('tr_ctx')||8192),parallel:Number(val('tr_parallel')||0)||'auto',variant:val('tr_variant')}}
async function preflightTranslate(){try{out(await api('/api/translate/preflight',translateSettings()))}catch(e){out(String(e))}}
async function pollSetup(id){let t;do{await new Promise(r=>setTimeout(r,700));t=await api('/api/setup/status/'+id)}while(t.status==='running');out(t)}
async function downloadTranslateModel(){try{const d=await api('/api/setup/translate/model',translateSettings());await pollSetup(d.task_id)}catch(e){out(String(e))}}
async function translateText(){if(!val('game')){out('请先填写游戏根目录');return}const payload={game_root:val('game'),work_root:val('game'),manifest_file:val('game')+'/ZH_VOICE_TEXT/dialogue_manifest.json',translated_manifest_file:val('game')+'/ZH_VOICE_TEXT/translated_manifest.json',translate:translateSettings()};const j=await job('translate',payload);if(j.job&&j.job.status==='done')translatedManifest=j.job.result.manifest_file}
async function job(kind,payload){if(kind==='text'&&modelRoot)payload.asr_model=modelRoot+'/faster-whisper-small',payload.asr_provider='faster_whisper';if(kind==='tts'&&modelRoot)payload.tts_model=modelRoot+'/Qwen3-TTS-12Hz-0.6B-Base',payload.tts_provider='qwen3_tts';const d=await api('/api/jobs',{kind,payload});let j;do{await new Promise(r=>setTimeout(r,700));j=await api('/api/jobs/'+d.job_id)}while(['queued','running'].includes(j.job.status));out(j);return j}
show('env');
</script></html>"""


class _State:
    def __init__(self, worker_url):
        self.worker_url = worker_url
        self.setup_tasks = {}
        self.lock = threading.Lock()


def _start_worker():
    core_dir = Path(__file__).resolve().parent.parent
    boot = ("import sys; sys.path.insert(0, %r); "
            "from stalker_voice_core.worker import main; sys.exit(main())" % str(core_dir))
    proc = subprocess.Popen(
        [sys.executable, "-c", boot], cwd=str(core_dir),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8")
    line = proc.stdout.readline().strip()
    if not line:
        raise RuntimeError("worker 未握手：%s" % (proc.stderr.read()[-300:]))
    data = json.loads(line)
    return proc, "http://127.0.0.1:%d" % int(data["port"])


def create_server(host="127.0.0.1", port=0, worker_url=None):
    proc = None
    if worker_url is None:
        proc, worker_url = _start_worker()
    state = _State(worker_url)
    state.worker_process = proc

    class Handler(BaseHTTPRequestHandler):
        server_version = "zh_voice_webui/0.3"

        def log_message(self, *_args):
            pass

        def _send(self, code, payload, content_type="application/json"):
            if content_type == "application/json":
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            else:
                body = str(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length <= 0 or length > 1024 * 1024:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _proxy(self, method, path, payload=None):
            data = None if payload is None else json.dumps(
                payload, ensure_ascii=False).encode("utf-8")
            request = urllib.request.Request(
                state.worker_url + path, data=data, method=method,
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return response.status, json.loads(response.read())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read())

        def do_GET(self):
            if self.path == "/":
                self._send(200, _HTML, "text/html; charset=utf-8")
                return
            if self.path == "/api/health":
                code, data = self._proxy("GET", "/health")
                self._send(code, data)
                return
            if self.path.startswith("/api/jobs/"):
                code, data = self._proxy("GET", "/job/" + self.path[len("/api/jobs/"):])
                self._send(code, data)
                return
            if self.path == "/api/translate/models":
                from .setup import translation_model_catalog
                self._send(200, {"ok": True,
                                 "models": translation_model_catalog()})
                return
            if self.path.startswith("/api/setup/status/"):
                task_id = self.path.rsplit("/", 1)[-1]
                with state.lock:
                    task = state.setup_tasks.get(task_id)
                    payload = dict(task) if task else {"status": "missing"}
                self._send(200 if task else 404, payload)
                return
            self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            try:
                body = self._body()
            except ValueError:
                self._send(400, {"ok": False, "error": "invalid json"})
                return
            if self.path == "/api/setup/scan":
                from .setup import scan_environment
                self._send(200, scan_environment(body.get("python") or sys.executable))
                return
            if self.path == "/api/translate/preflight":
                from .setup import preflight_translation_model
                try:
                    self._send(200, preflight_translation_model(body))
                except Exception as exc:
                    self._send(200, {"ok": False, "errors": [str(exc)]})
                return
            if self.path in ("/api/setup/deps", "/api/setup/model",
                             "/api/setup/translate/model"):
                task_id = "%06d" % (len(state.setup_tasks) + 1)
                with state.lock:
                    state.setup_tasks[task_id] = {
                        "status": "running", "logs": [], "created": time.time()}
                threading.Thread(target=self._setup, args=(task_id, self.path, body),
                                 daemon=True).start()
                self._send(202, {"ok": True, "task_id": task_id})
                return
            if self.path == "/api/jobs":
                code, data = self._proxy("POST", "/job", body)
                self._send(code, data)
                return
            if self.path.startswith("/api/jobs/") and self.path.endswith("/cancel"):
                job_id = self.path[len("/api/jobs/"):-len("/cancel")]
                code, data = self._proxy("POST", "/job/%s/cancel" % job_id, {})
                self._send(code, data)
                return
            if self.path == "/api/shutdown":
                self._send(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self._send(404, {"ok": False, "error": "not found"})

        def _setup(self, task_id, path, body):
            from .setup import (
                download_model, download_translation_model, install_dependencies,
                install_torch_cuda, scan_environment)

            def log(message):
                with state.lock:
                    task = state.setup_tasks[task_id]
                    task["logs"].append(str(message)[-300:])
                    del task["logs"][:-100]

            try:
                if path.endswith("translate/model"):
                    result = download_translation_model(
                        body, progress=lambda row: log(row))
                elif path.endswith("deps"):
                    python = body.get("python") or sys.executable
                    environment = scan_environment(python)
                    if (environment.get("gpu")
                            and not environment.get("torch", {}).get("cuda")):
                        install_torch_cuda(
                            python, progress=lambda row: log(
                                row.get("line") or row.get("source")))
                    result = install_dependencies(
                        python,
                        progress=lambda row: log(row.get("line") or row.get("source")))
                else:
                    root = body.get("root")
                    if not root:
                        raise ValueError("模型目录不能为空")
                    download_model("Qwen/Qwen3-TTS-12Hz-0.6B-Base",
                                   str(Path(root) / "Qwen3-TTS-12Hz-0.6B-Base"),
                                   progress=lambda row: log(row))
                    download_model("Systran/faster-whisper-small",
                                   str(Path(root) / "faster-whisper-small"),
                                   progress=lambda row: log(row))
                    result = {"root": root}
                with state.lock:
                    state.setup_tasks[task_id].update(status="done", result=result)
            except Exception as exc:
                log(str(exc))
                with state.lock:
                    state.setup_tasks[task_id].update(status="error", error=str(exc))

    server = ThreadingHTTPServer((host, port), Handler)
    server.state = state
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    server = create_server(args.host, args.port)
    url = "http://%s:%d" % server.server_address
    print(json.dumps({"url": url, "service": "zh_voice_webui"}, ensure_ascii=False),
          flush=True)
    # 自动弹出浏览器（STALKER_VOICE_NO_BROWSER=1 可禁用，供无头/自动化场景）
    if os.environ.get("STALKER_VOICE_NO_BROWSER") != "1":
        import threading
        import webbrowser
        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        proc = getattr(server.state, "worker_process", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
