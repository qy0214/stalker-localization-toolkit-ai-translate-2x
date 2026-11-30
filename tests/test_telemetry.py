# -*- coding: utf-8 -*-
"""遥测默认关闭、严格元数据白名单与 canary 防泄漏回归。"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

from stalker_translate_core import telemetry  # noqa: E402


class FakeSpan:
    def __init__(self, name, attributes, processors=()):
        self.name = name
        self.attributes = dict(attributes)
        self.processors = tuple(processors)
        self.ended = False
        self.events = []

    def set_attribute(self, key, value):
        self.attributes[key] = value

    def end(self):
        self.ended = True
        for processor in self.processors:
            processor.on_end(self)


class FakeTracer:
    def __init__(self, processors=()):
        self.processors = tuple(processors)
        self.spans = []

    def start_span(self, name, attributes=None):
        span = FakeSpan(name, attributes or {}, self.processors)
        self.spans.append(span)
        return span


class FakeProvider:
    def __init__(self):
        self.processors = []
        self.tracer = FakeTracer()
        self.shutdown_called = False

    def add_span_processor(self, processor):
        self.processors.append(processor)
        self.tracer.processors = tuple(self.processors)

    def get_tracer(self, name, version):
        return self.tracer

    def shutdown(self):
        self.shutdown_called = True


class FakeExporter:
    def __init__(self):
        self.batches = []

    def export(self, spans):
        self.batches.append(tuple(spans))


class FakeProcessor:
    def __init__(self, exporter):
        self.exporter = exporter

    def on_end(self, span):
        self.exporter.export((span,))


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        telemetry.shutdown_telemetry()

    def tearDown(self):
        telemetry.shutdown_telemetry()

    def test_default_off_does_not_import_sdk_or_create_exporter(self):
        with patch.object(telemetry, "_import_sdk") as load_sdk:
            configured = telemetry.configure_telemetry()
            self.assertFalse(configured.enabled)
            self.assertFalse(configured.available)
            self.assertFalse(configured.exporter_configured)
            with configured.span("translate", {"entry_count": 1}) as span:
                self.assertIsNone(span)
            load_sdk.assert_not_called()

    def test_disabled_facade_never_attaches_a_supplied_exporter(self):
        exporter = FakeExporter()
        with patch.object(telemetry, "_import_sdk") as load_sdk:
            configured = telemetry.Telemetry(enabled=False, exporter=exporter)
        self.assertFalse(configured.enabled)
        self.assertFalse(configured.exporter_configured)
        load_sdk.assert_not_called()

    def test_missing_optional_sdk_degrades_to_noop(self):
        with patch.object(telemetry, "_import_sdk", return_value=None) as load_sdk:
            configured = telemetry.configure_telemetry(enabled=True)
            self.assertTrue(load_sdk.called)
            self.assertFalse(configured.enabled)
            with configured.span("lqa.gate", {"format": "json"}) as span:
                self.assertIsNone(span)

    def test_sdk_without_explicit_exporter_stays_local(self):
        created = []

        class ProviderFactory(FakeProvider):
            def __init__(self, resource=None):
                super().__init__()
                self.resource = resource
                created.append(self)

        sdk = {
            "Resource": lambda attrs: attrs,
            "TracerProvider": ProviderFactory,
            "SimpleSpanProcessor": FakeProcessor,
        }
        with patch.object(telemetry, "_import_sdk", return_value=sdk):
            configured = telemetry.configure_telemetry(
                enabled=True, service_version="1.0.2")
        self.assertTrue(configured.enabled)
        self.assertFalse(configured.exporter_configured)
        self.assertEqual(created[0].resource, {
            "service.name": "stalker-ai-translate",
            "service.version": "1.0.2",
        })
        self.assertEqual(created[0].processors, [])
        configured.shutdown()
        self.assertTrue(created[0].shutdown_called)
        self.assertFalse(configured.enabled)

    def test_exporter_is_attached_only_when_explicitly_supplied(self):
        provider = FakeProvider()
        exporter = FakeExporter()
        sdk = {"SimpleSpanProcessor": FakeProcessor}
        with patch.object(telemetry, "_import_sdk", return_value=sdk):
            configured = telemetry.Telemetry(
                enabled=True, tracer_provider=provider, exporter=exporter)
        self.assertTrue(configured.exporter_configured)
        self.assertEqual(len(provider.processors), 1)
        with configured.span("exchange.export", {"format": "csv"}) as span:
            self.assertIsNotNone(span)
        self.assertEqual(exporter.batches[0][0].name, "exchange.export")
        configured.shutdown()
        self.assertFalse(provider.shutdown_called)

    def test_unknown_metadata_is_dropped_and_values_are_strict(self):
        safe = telemetry.sanitize_attributes({
            "component": "core",
            "operation": "translate",
            "status": "ok",
            "format": "tmx",
            "entry_count": 3,
            "input_tokens": 10,
            "duration_ms": 1.5,
            "cost_usd": 0,
            "custom_label": "not exported",
        })
        self.assertEqual(safe, {
            "component": "core", "operation": "translate", "status": "ok",
            "format": "tmx", "entry_count": 3, "input_tokens": 10,
            "duration_ms": 1.5, "cost_usd": 0.0,
        })
        invalid = [
            {"component": "arbitrary"},
            {"entry_count": True},
            {"entry_count": -1},
            {"duration_ms": math.inf},
            {"cost_usd": "0.1"},
        ]
        for attributes in invalid:
            with self.subTest(attributes=attributes):
                with self.assertRaises(ValueError):
                    telemetry.sanitize_attributes(attributes)

    def test_sensitive_and_secret_aliases_are_rejected_without_echoing_values(self):
        canary = "CANARY_SECRET_VALUE_7b91"
        keys = [
            "source", "source_text", "target", "targetText", "prompt",
            "system_prompt", "headers", "Authorization", "x-api-key",
            "api_key", "access_token", "password", "client_secret",
            "credential", "private_key", "connection_string",
        ]
        for key in keys:
            with self.subTest(key=key):
                with self.assertRaises(ValueError) as caught:
                    telemetry.sanitize_attributes({key: canary})
                self.assertNotIn(canary, str(caught.exception))
                self.assertNotIn(key, str(caught.exception))

    def test_canaries_never_reach_spans_or_exporter_even_on_exception(self):
        source = "CANARY_SOURCE_TEXT_41c7"
        target = "CANARY_TARGET_TEXT_b62e"
        prompt = "CANARY_PROMPT_TEXT_930d"
        header = "CANARY_HEADER_VALUE_a18f"
        api_key = "sk-canary-api-key-5f0d7491"
        secret = "CANARY_OTHER_SECRET_c473"
        provider = FakeProvider()
        exporter = FakeExporter()
        sdk = {"SimpleSpanProcessor": FakeProcessor}
        with patch.object(telemetry, "_import_sdk", return_value=sdk):
            configured = telemetry.Telemetry(
                enabled=True, tracer_provider=provider, exporter=exporter)
        sensitive = {
            "source_text": source,
            "target_text": target,
            "prompt": prompt,
            "headers": {"Authorization": header},
            "api_key": api_key,
            "client_secret": secret,
        }
        with self.assertRaises(ValueError):
            with configured.span("translate", sensitive):
                self.fail("sensitive metadata must be rejected before tracing")
        self.assertEqual(provider.tracer.spans, [])

        with self.assertRaises(RuntimeError):
            with configured.span("translate", {"component": "core"}) as span:
                self.assertIsNotNone(span)
                raise RuntimeError(" ".join((source, target, prompt, header,
                                             api_key, secret)))
        span = provider.tracer.spans[0]
        self.assertTrue(span.ended)
        self.assertEqual(span.events, [])
        self.assertEqual(span.attributes, {"component": "core", "status": "error"})
        serialized = repr(vars(span)) + repr(exporter.batches)
        for canary in (source, target, prompt, header, api_key, secret):
            self.assertNotIn(canary, serialized)

    def test_span_and_service_names_cannot_carry_arbitrary_payload(self):
        configured = telemetry.Telemetry()
        for name in ("CANARY_SOURCE_TEXT_41c7", "canary-source-text-41c7",
                     "sk-canary-api-key-5f0d7491", "translate source text",
                     "translate\nsecret"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    with configured.span(name):
                        pass
        with self.assertRaises(ValueError):
            telemetry.Telemetry(service_name="CANARY_SERVICE_SECRET")


if __name__ == "__main__":
    unittest.main(verbosity=2)
