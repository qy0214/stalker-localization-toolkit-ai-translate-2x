# -*- coding: utf-8 -*-
"""Default-off, privacy-safe OpenTelemetry helpers.

Only low-cardinality operational metadata is accepted.  Text, prompts, headers,
credentials and unknown metadata never reach a span, including exception events.
The OpenTelemetry SDK is imported only after an explicit opt-in, and an exporter
is attached only when the caller supplies one.
"""
from __future__ import annotations

import math
import re
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Final

_STRING_VALUES: Final[dict[str, frozenset[str]]] = {
    "component": frozenset({
        "core", "exchange", "tool", "pipeline", "lqa", "ci", "plugin",
        "online", "offline", "voice", "mcp",
    }),
    "operation": frozenset({
        "request", "translate", "pipeline.run", "job.run",
        "exchange.import", "exchange.export", "lqa.gate",
    }),
    "status": frozenset({"ok", "error"}),
    "format": frozenset({"tbx", "tmx", "csv", "json", "jsonl"}),
}
_COUNTERS: Final[frozenset[str]] = frozenset({
    "entry_count", "input_tokens", "output_tokens", "total_tokens",
})
_METRICS: Final[frozenset[str]] = frozenset({"duration_ms", "cost_usd"})
_ALLOWED_ATTRIBUTES: Final[frozenset[str]] = frozenset(
    set(_STRING_VALUES) | set(_COUNTERS) | set(_METRICS)
)
_SENSITIVE_KEY_MARKERS: Final[tuple[str, ...]] = (
    "source", "target", "text", "prompt", "header", "apikey", "authorization",
    "cookie", "credential", "password", "secret", "privatekey", "accesskey",
    "sessionkey", "connectionstring", "token",
)
_NAME_RE: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9_.:-]{0,127}\Z")
_SERVICE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")
_VERSION_RE: Final[re.Pattern[str]] = re.compile(r"[0-9][0-9A-Za-z.+_-]{0,31}\Z")
_MAX_COUNTER: Final[int] = 2**53 - 1
_MAX_METRIC: Final[float] = 1e15


def _normalise_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.casefold())


def sanitize_attributes(
    attributes: Mapping[str, object] | None,
) -> dict[str, str | int | float]:
    """Return allowlisted scalar metadata, rejecting sensitive field names.

    Unknown non-sensitive keys are dropped.  Sensitive keys are rejected even
    when their value is harmless, so a caller cannot accidentally establish a
    precedent for exporting text under a misleading alias.  Error messages do
    not include caller-provided keys or values.
    """
    if attributes is None:
        return {}
    if not isinstance(attributes, Mapping):
        raise TypeError("telemetry attributes must be a mapping")
    safe: dict[str, str | int | float] = {}
    for key, value in attributes.items():
        if type(key) is not str:
            raise TypeError("telemetry attribute keys must be strings")
        if key not in _ALLOWED_ATTRIBUTES:
            normalised = _normalise_key(key)
            if any(marker in normalised for marker in _SENSITIVE_KEY_MARKERS):
                raise ValueError("sensitive telemetry metadata is prohibited")
            continue
        if key in _STRING_VALUES:
            if type(value) is not str or value not in _STRING_VALUES[key]:
                raise ValueError("telemetry metadata failed allowlist validation")
            safe[key] = value
        elif key in _COUNTERS:
            if (type(value) is not int
                    or not 0 <= value <= _MAX_COUNTER):
                raise ValueError("telemetry counter failed validation")
            safe[key] = value
        else:
            if type(value) not in (int, float):
                raise ValueError("telemetry metric failed validation")
            metric = float(value)
            if not math.isfinite(metric) or not 0 <= metric <= _MAX_METRIC:
                raise ValueError("telemetry metric failed validation")
            safe[key] = metric
    return safe


def _safe_name(name: str, *, service: bool = False, version: bool = False) -> str:
    pattern = _VERSION_RE if version else (
        _SERVICE_NAME_RE if service else _NAME_RE)
    if (type(name) is not str or not pattern.fullmatch(name)
            or any(marker in _normalise_key(name)
                   for marker in _SENSITIVE_KEY_MARKERS)):
        raise ValueError("telemetry name failed validation")
    return name


def _import_sdk() -> dict[str, Any] | None:
    """Load the optional SDK lazily; never consult exporter environment vars."""
    try:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    except ImportError:
        return None
    return {
        "Resource": Resource,
        "TracerProvider": TracerProvider,
        "SimpleSpanProcessor": SimpleSpanProcessor,
    }


def _ignore_instrumentation_failure(
    callable_: Callable[..., object], *args: object,
) -> None:
    """Telemetry must remain optional even if a local processor misbehaves."""
    try:
        callable_(*args)
    except Exception:
        # Do not log exception text: it can contain prompts, headers or secrets.
        pass


class Telemetry:
    """A local tracer facade with no implicit exporter or global registration."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        exporter: object | None = None,
        tracer_provider: object | None = None,
        service_name: str = "stalker-ai-translate",
        service_version: str = "1",
    ) -> None:
        self._service_name = _safe_name(service_name, service=True)
        self._service_version = _safe_name(service_version, version=True)
        self._requested = bool(enabled)
        self._enabled = False
        self._available = False
        self._exporter_configured = False
        self._tracer_provider: object | None = None
        self._owns_provider = False
        self._tracer: object | None = None
        if not self._requested:
            return

        provider = tracer_provider
        if provider is None:
            sdk = _import_sdk()
            if sdk is None:
                return
            resource = sdk["Resource"]({
                "service.name": self._service_name,
                "service.version": self._service_version,
            })
            provider = sdk["TracerProvider"](resource=resource)
            self._owns_provider = True
        if exporter is not None:
            sdk = _import_sdk()
            if sdk is None:
                raise RuntimeError(
                    "an explicit exporter requires the OpenTelemetry SDK")
            provider.add_span_processor(sdk["SimpleSpanProcessor"](exporter))
            self._exporter_configured = True
        self._tracer_provider = provider
        self._tracer = provider.get_tracer(
            self._service_name, self._service_version)
        self._available = True
        self._enabled = True

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def available(self) -> bool:
        return self._available

    @property
    def exporter_configured(self) -> bool:
        return self._exporter_configured

    @contextmanager
    def span(
        self,
        name: str,
        attributes: Mapping[str, object] | None = None,
    ) -> Iterator[object | None]:
        """Create a sanitized span without recording exception messages."""
        safe_name = _safe_name(name)
        safe_attributes = sanitize_attributes(attributes)
        if not self._enabled or self._tracer is None:
            yield None
            return
        try:
            span = self._tracer.start_span(safe_name, attributes=safe_attributes)
        except Exception:
            yield None
            return
        try:
            yield span
        except Exception:
            _ignore_instrumentation_failure(
                span.set_attribute, "status", "error")
            raise
        else:
            _ignore_instrumentation_failure(
                span.set_attribute, "status", "ok")
        finally:
            _ignore_instrumentation_failure(span.end)

    def shutdown(self) -> None:
        """Shut down only providers owned by this facade, never global state."""
        provider = self._tracer_provider
        self._enabled = False
        self._tracer = None
        self._tracer_provider = None
        if self._owns_provider and provider is not None:
            _ignore_instrumentation_failure(provider.shutdown)
        self._owns_provider = False


_default_telemetry = Telemetry()
_telemetry_lock = threading.RLock()


def get_telemetry() -> Telemetry:
    with _telemetry_lock:
        return _default_telemetry


def configure_telemetry(
    *,
    enabled: bool = False,
    exporter: object | None = None,
    tracer_provider: object | None = None,
    service_name: str = "stalker-ai-translate",
    service_version: str = "1",
) -> Telemetry:
    """Explicitly replace the process-local facade; the default is disabled."""
    global _default_telemetry
    configured = Telemetry(
        enabled=enabled,
        exporter=exporter,
        tracer_provider=tracer_provider,
        service_name=service_name,
        service_version=service_version,
    )
    with _telemetry_lock:
        previous = _default_telemetry
        _default_telemetry = configured
    previous.shutdown()
    return configured


def shutdown_telemetry() -> None:
    configure_telemetry(enabled=False)


@contextmanager
def telemetry_span(
    name: str,
    attributes: Mapping[str, object] | None = None,
) -> Iterator[object | None]:
    with get_telemetry().span(name, attributes) as span:
        yield span
