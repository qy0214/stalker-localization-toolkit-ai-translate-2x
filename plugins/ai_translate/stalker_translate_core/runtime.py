# -*- coding: utf-8 -*-
"""Shared translation runtime primitives.

This module is host-neutral.  It contains no plugin version checks and no UI
dependencies.  HTTP transports and process-job policies are injected by the
host so the 2.x plugin and the voice worker can share the same runtime contract.
"""
from __future__ import annotations

import ctypes
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Protocol

RUNTIME_PROTOCOL_VERSION = 1
PARALLEL_CAP = 16
PARALLEL_GPU_BUDGET = 0.9
PARALLEL_CPU_BUDGET = 0.7
GPU_VARIANTS = ("cuda", "cuda13", "vulkan")
VARIANT_ORDER = ("cpu", "cuda", "cuda13", "vulkan")

_VENDOR_IO_LOCK = threading.Lock()
_IGPU_MARKERS = (
    "microsoft basic", "basic display", "remote", "citrix", "parsec",
    "vmware", "virtual", "hyper-v", "meta display", "oray", "sunlogin",
    "todesk", "gameviewer", "usb display",
)
_GGUF_TYPES = {
    0: ("B", 1), 1: ("b", 1), 2: ("H", 2), 3: ("h", 2),
    4: ("I", 4), 5: ("i", 4), 6: ("f", 4), 7: ("?", 1),
    10: ("Q", 8), 11: ("q", 8), 12: ("d", 8),
}


class capture_stdout:
    def __init__(self):
        self._buf = io.StringIO()
        self._old = None
        self._held = False

    def __enter__(self):
        self._held = _VENDOR_IO_LOCK.acquire(timeout=30)
        if self._held:
            self._old = sys.stdout
            sys.stdout = self._buf
        return self

    def __exit__(self, *exc_info):
        if self._held:
            sys.stdout = self._old
            _VENDOR_IO_LOCK.release()
        return False

    def lines(self):
        return [
            line.strip() for line in self._buf.getvalue().splitlines()
            if line.strip()
        ]


class HttpResponse(Protocol):
    status: int

    def read(self, size: int = -1) -> bytes: ...

    def __enter__(self): ...

    def __exit__(self, *_exc_info): ...


class RuntimeHttpTransport(Protocol):
    def get(
        self, url: str, headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse: ...

    def post(
        self, url: str, data: bytes, headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> HttpResponse: ...


def detect_nvidia_gpu():
    def query(fields):
        return subprocess.run(
            ["nvidia-smi", "--query-gpu=" + fields,
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    try:
        result = query("name,memory.total,driver_version,compute_cap")
        legacy = False
        if result.returncode != 0:
            result = query("name,memory.total")
            legacy = True
        if result.returncode != 0:
            return None
        lines = (result.stdout or "").strip().splitlines()
        if not lines:
            return None
        parts = [item.strip() for item in lines[0].split(",")]
        name = parts[0] if parts else ""
        memory = "".join(
            char for char in (parts[1] if len(parts) > 1 else "")
            if char.isdigit()
        )
        driver = "" if legacy or len(parts) <= 2 else parts[2]
        try:
            compute_cap = (
                0.0 if legacy or len(parts) <= 3 else float(parts[3])
            )
        except (TypeError, ValueError):
            compute_cap = 0.0
        return name, int(memory) if memory else 0, driver, compute_cap
    except Exception:
        return None


def cuda13_supported(driver, compute_cap):
    try:
        major = int(str(driver).strip().split(".")[0])
    except (TypeError, ValueError):
        return False
    try:
        capability = float(compute_cap)
    except (TypeError, ValueError):
        return False
    return major >= 580 and capability >= 7.5


def _gpu_registry_vram():
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "Get-ChildItem 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Class\\"
        "{4d36e968-e325-11ce-bfc1-08002be10318}' "
        "-ErrorAction SilentlyContinue | ForEach-Object {"
        "$p=Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue;"
        "if ($p.DriverDesc -and $p.'HardwareInformation.qwMemorySize') "
        "{ \"$($p.DriverDesc)|$($p.'HardwareInformation.qwMemorySize')\" } }"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = result.stdout.decode("utf-8", "ignore")
    except Exception:
        return {}
    table = {}
    for line in output.splitlines():
        name, _, value = line.strip().partition("|")
        value = value.strip()
        if name and value.isdigit() and int(value) > 0:
            table[name] = int(value)
    return table


def _is_integrated_gpu(low_name):
    if any(marker in low_name for marker in _IGPU_MARKERS):
        return True
    if "intel" in low_name and "arc" not in low_name:
        return True
    if "radeon" in low_name or "amd" in low_name:
        if any(marker in low_name for marker in (
            "rx ", " rx", "pro ", "instinct", "vii",
        )):
            return False
        return True
    return False


def detect_all_gpus():
    vram_table = _gpu_registry_vram()
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "Get-CimInstance Win32_VideoController | ForEach-Object {"
        "$n=$_.Name; $m=[int64]($_.AdapterRAM); \"$n|$m\"}"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = result.stdout.decode("utf-8", "ignore")
        gpus = []
        for line in output.splitlines():
            name, _, memory = line.strip().partition("|")
            if not name:
                continue
            memory_mb = 0
            real = vram_table.get(name)
            if real:
                memory_mb = int(real // (1024 * 1024))
            elif memory.isdigit():
                memory_mb = int(memory) // 1024 // 1024
                if memory_mb > 4095:
                    memory_mb = 0
            gpus.append((name, memory_mb))
        return gpus
    except Exception:
        return []


def recommend_hardware(nvidia, gpus):
    discrete_other = None
    for name, vram in gpus:
        low_name = name.lower()
        if "nvidia" in low_name or _is_integrated_gpu(low_name):
            continue
        discrete_other = (name, vram)
    if nvidia:
        name, vram, driver, compute_cap = nvidia
        cuda13_ok = cuda13_supported(driver, compute_cap)
        tier = "7b" if vram >= 5120 else "mt2"
        short = "%s %dGB → CUDA 12.4 + %s%s" % (
            name.replace("NVIDIA GeForce ", ""), round(vram / 1024, 1),
            {"7b": "精雕7B", "mt2": "精准Hy-MT2 1.8B"}[tier],
            "（CUDA 13.4 可用）" if cuda13_ok else "",
        )
        return {
            "variant": "cuda", "tier": tier, "gpu_name": name,
            "vram": vram, "short": short, "driver": driver,
            "compute_cap": compute_cap, "cuda13_ok": cuda13_ok,
        }
    if discrete_other:
        name, vram = discrete_other
        return {
            "variant": "vulkan", "tier": "mt2", "gpu_name": name,
            "vram": vram,
            "short": "%s → Vulkan + 精准Hy-MT2 1.8B" % name,
        }
    return {
        "variant": "cpu", "tier": "mt2", "gpu_name": "", "vram": 0,
        "short": "未检测到独显 → CPU + 精准Hy-MT2 1.8B",
    }


def detect_hardware():
    return recommend_hardware(detect_nvidia_gpu(), detect_all_gpus())


def read_gguf_meta(
    path,
    want=(
        "tokenizer.chat_template", "tokenizer.ggml.eos_token_id",
        "general.name", "general.architecture",
    ),
    max_elements=4000000,
    head_bytes=96 * 1024 * 1024,
):
    import struct

    output = {}

    def read_string(handle):
        length = struct.unpack("<Q", handle.read(8))[0]
        if length > 100 * 1024 * 1024:
            raise ValueError("KV 字符串长度异常")
        return handle.read(length).decode("utf-8", "replace")

    budget = [max_elements]

    def read_value(handle, value_type):
        if value_type == 8:
            return read_string(handle)
        if value_type == 9:
            element_type = struct.unpack("<I", handle.read(4))[0]
            count = struct.unpack("<Q", handle.read(8))[0]
            if budget[0] - count < 0:
                raise ValueError("KV 数组元素数超出预算")
            budget[0] -= count
            if count > 8:
                for _ in range(count):
                    read_value(handle, element_type)
                return "<array %d>" % count
            return [read_value(handle, element_type) for _ in range(count)]
        fmt, size = _GGUF_TYPES[value_type]
        return struct.unpack("<" + fmt, handle.read(size))[0]

    complete = False
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            head = handle.read(min(size, head_bytes))
        stream = io.BytesIO(head)
        if stream.read(4) != b"GGUF":
            return output
        struct.unpack("<I", stream.read(4))[0]
        struct.unpack("<Q", stream.read(8))[0]
        key_count = struct.unpack("<Q", stream.read(8))[0]
        for _ in range(key_count):
            key = read_string(stream)
            value_type = struct.unpack("<I", stream.read(4))[0]
            if key in want:
                output[key] = read_value(stream, value_type)
            else:
                read_value(stream, value_type)
        complete = True
    except Exception:
        pass
    if not complete:
        output["__partial__"] = True
    return output


def estimate_vram_mib(model, ctx_per_route, parallel=1, gpu_layers=99):
    output = {
        "weights": 0, "kv": 0, "compute": 68, "total": 68,
        "approx": True, "ok": False,
    }
    if not model or not os.path.isfile(model):
        return output
    try:
        base = read_gguf_meta(model, want=("general.architecture",))
        architecture = str(base.get("general.architecture") or "").strip()
        wanted = ()
        if architecture:
            wanted = tuple(
                architecture + "." + suffix for suffix in (
                    "block_count", "attention.head_count_kv",
                    "attention.key_length", "attention.value_length",
                )
            )
        metadata = read_gguf_meta(model, want=wanted)
        layers = int(metadata.get(architecture + ".block_count", 0))
        heads = int(metadata.get(
            architecture + ".attention.head_count_kv", 0,
        ))
        key_length = int(metadata.get(
            architecture + ".attention.key_length", 0,
        ))
        value_length = int(metadata.get(
            architecture + ".attention.value_length", 0,
        ))
        if min(layers, heads, key_length, value_length) <= 0:
            raise ValueError("GGUF 缺少 KV 结构字段")
        per_token = layers * heads * (key_length + value_length) * 2
        output["approx"] = False
    except Exception:
        per_token = 64 * 1024
    kv_bytes = int(ctx_per_route) * max(1, int(parallel)) * per_token
    output["kv"] = kv_bytes // (1024 * 1024)
    try:
        weights_bytes = (
            os.path.getsize(model) if int(gpu_layers) > 0 else 0
        )
    except OSError:
        weights_bytes = 0
    output["weights"] = weights_bytes // (1024 * 1024)
    output["total"] = (
        output["weights"] + output["kv"] + output["compute"]
    )
    output["ok"] = True
    return output


def physical_ram_mb():
    if sys.platform != "win32":
        return 0

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    try:
        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return 0
        return int(status.ullTotalPhys // (1024 * 1024))
    except Exception:
        return 0


def parallel_max_routes(
    budget_mib, weights_mib, kv_per_route_mib, compute_mib=68,
):
    budget = int(budget_mib or 0)
    if budget <= 0:
        return 0
    fixed = int(weights_mib or 0) + int(compute_mib or 0)
    if fixed >= budget:
        return 1
    marginal = max(1, int(kv_per_route_mib or 0))
    return max(1, min(PARALLEL_CAP, (budget - fixed) // marginal))


def pick_local_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


@dataclass(frozen=True)
class ServerConfig:
    exe: str
    model: str
    variant: str = "cpu"
    ctx_size: int = 8192
    tier: str = ""
    gpu_layers: int = 99
    parallel: int = 1
    temperature: float = 0.1
    top_p: float | None = None
    top_k: int | None = None
    repetition_penalty: float | None = None

    def __post_init__(self):
        if self.variant not in VARIANT_ORDER:
            raise ValueError("不支持的 runtime 后端：%s" % self.variant)
        if int(self.ctx_size) <= 0:
            raise ValueError("ctx_size 必须为正数")
        if int(self.parallel) <= 0:
            raise ValueError("parallel 必须为正数")


def build_server_argv(config: ServerConfig, port: int) -> list[str]:
    parallel = max(1, min(PARALLEL_CAP, int(config.parallel)))
    gpu_layers = 0 if config.variant == "cpu" else int(config.gpu_layers)
    args = [
        config.exe,
        "--model", config.model,
        "--host", "127.0.0.1",
        "--port", str(int(port)),
        "--ctx-size", str(int(config.ctx_size) * parallel),
        "--n-gpu-layers", str(gpu_layers),
        "--parallel", str(parallel),
        "--temp", "%g" % float(config.temperature),
    ]
    if config.top_p is not None:
        args += ["--top-p", "%g" % float(config.top_p)]
    if config.top_k is not None:
        args += ["--top-k", str(int(config.top_k))]
    if config.repetition_penalty is not None:
        args += [
            "--repeat-penalty", "%g" % float(config.repetition_penalty),
        ]
    if parallel > 1:
        args += ["--slot-prompt-similarity", "0"]
    if config.variant in GPU_VARIANTS:
        args += ["-lv", "4"]
    return args


class LlamaServerClient:
    def __init__(
        self, base_url: str, model_id: str, transport: RuntimeHttpTransport,
        protocol_version: int = RUNTIME_PROTOCOL_VERSION,
    ):
        if int(protocol_version) != RUNTIME_PROTOCOL_VERSION:
            raise ValueError("runtime 协议版本不兼容")
        self.base_url = str(base_url).rstrip("/")
        self.model_id = str(model_id)
        self.transport = transport
        self.protocol_version = int(protocol_version)

    def health(self, timeout: float = 5.0) -> dict:
        with self.transport.get(
            self.base_url + "/health", timeout=timeout,
        ) as response:
            if response.status != 200:
                raise IOError("runtime health HTTP %d" % response.status)
            payload = json.loads(response.read().decode("utf-8", "ignore"))
        if not isinstance(payload, dict):
            raise ValueError("runtime health 响应不是对象")
        return payload

    def chat_completion(
        self, messages: list[dict[str, str]], *, temperature: float = 0.1,
        max_tokens: int = 512, timeout: float = 180.0,
    ) -> str:
        body = json.dumps({
            "model": self.model_id,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
            "stream": False,
        }, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-STALKER-Runtime-Protocol": str(self.protocol_version),
        }
        with self.transport.post(
            self.base_url + "/v1/chat/completions", body,
            headers=headers, timeout=timeout,
        ) as response:
            if response.status != 200:
                raise IOError(
                    "runtime chat HTTP %d" % response.status
                )
            payload = json.loads(response.read().decode("utf-8", "ignore"))
        choices = payload.get("choices") or []
        if not choices:
            raise ValueError("runtime 响应缺少 choices")
        choice = choices[0]
        if choice.get("finish_reason") == "length":
            raise ValueError("runtime 输出达到 max_tokens 上限")
        content = (choice.get("message") or {}).get("content", "")
        return str(content or "").strip()


__all__ = [
    "GPU_VARIANTS", "LlamaServerClient", "PARALLEL_CAP",
    "PARALLEL_CPU_BUDGET", "PARALLEL_GPU_BUDGET", "RUNTIME_PROTOCOL_VERSION",
    "RuntimeHttpTransport", "ServerConfig", "VARIANT_ORDER", "build_server_argv",
    "capture_stdout", "cuda13_supported", "detect_all_gpus", "detect_hardware",
    "detect_nvidia_gpu", "estimate_vram_mib", "parallel_max_routes",
    "physical_ram_mb", "pick_local_port", "read_gguf_meta", "recommend_hardware",
]
