from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from langfuse.types import MaskOtelSpansParams, OtelSpanIdentifier

from customer_support_agent import telemetry


def test_langfuse_is_disabled_without_keys(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    constructor = Mock()
    monkeypatch.setattr(telemetry, "Langfuse", constructor)

    client, handler = telemetry.create_langfuse_tracing()

    assert client is None
    assert handler is None
    constructor.assert_not_called()


def test_incomplete_langfuse_credentials_disable_tracing(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "public")
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    constructor = Mock()
    monkeypatch.setattr(telemetry, "Langfuse", constructor)

    assert telemetry.create_langfuse_tracing() == (None, None)
    constructor.assert_not_called()


def test_configured_langfuse_uses_us_endpoint_and_bounded_background_export(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "public")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "secret")
    constructor = Mock(return_value=object())
    handler = Mock()
    monkeypatch.setattr(telemetry, "Langfuse", constructor)
    monkeypatch.setattr(telemetry, "CallbackHandler", Mock(return_value=handler))

    client, actual_handler = telemetry.create_langfuse_tracing()

    assert client is constructor.return_value
    assert actual_handler is handler
    constructor.assert_called_once_with(
        public_key="public", secret_key="secret",
        base_url="https://us.cloud.langfuse.com", timeout=2,
        flush_at=32, flush_interval=2.0, mask_otel_spans=telemetry.mask_otel_spans,
    )


def test_span_masking_removes_payloads_and_exception_text_but_keeps_debug_metadata():
    span = SimpleNamespace(
        attributes={
            "langfuse.observation.name": "get_order",
            "langfuse.observation.input": "ORD-123",
            "langfuse.observation.output": "complete order response",
            "tool.arguments": "ORD-123",
            "exception.type": "httpx.ConnectError",
            "exception.message": "connection failed for order ORD-123",
            "duration_ms": 41,
        },
    )

    identifier = OtelSpanIdentifier(trace_id=f"{1:032x}", span_id=f"{2:016x}")
    result = telemetry.mask_otel_spans(params=MaskOtelSpansParams(spans={identifier: span}))

    patch = result.span_patches[identifier]
    assert set(patch.delete_attributes) == {
        "langfuse.observation.input", "langfuse.observation.output", "exception.message",
        "tool.arguments",
    }
    assert "exception.type" not in patch.delete_attributes
    assert "duration_ms" not in patch.delete_attributes


def test_root_keeps_only_explicitly_safe_summary_and_token_metrics():
    span = SimpleNamespace(attributes={
        "langfuse.observation.name": "process-customer-support-chat",
        "langfuse.observation.input": "safe summary object",
        "langfuse.observation.output": "safe result summary object",
        "gen_ai.usage.input_tokens": 24,
        "gen_ai.usage.output_tokens": 8,
        "langfuse.observation.metadata": "raw metadata should not appear",
    })
    identifier = OtelSpanIdentifier(trace_id=f"{5:032x}", span_id=f"{6:016x}")

    result = telemetry.mask_otel_spans(params=MaskOtelSpansParams(spans={identifier: span}))

    patch = result.span_patches[identifier]
    assert set(patch.delete_attributes) == {"langfuse.observation.metadata"}
    assert "gen_ai.usage.input_tokens" not in patch.delete_attributes
    assert "gen_ai.usage.output_tokens" not in patch.delete_attributes


def test_safe_observation_is_noop_when_tracing_is_disabled():
    with telemetry.safe_observation(None, name="test", as_type="agent") as observation:
        assert observation is None


def test_masking_failure_drops_span_instead_of_exporting_raw_values():
    class BrokenSpan:
        @property
        def attributes(self):
            raise RuntimeError("masking inspection failed")

    identifier = OtelSpanIdentifier(trace_id=f"{3:032x}", span_id=f"{4:016x}")
    result = telemetry.mask_otel_spans(params=MaskOtelSpansParams(spans={identifier: BrokenSpan()}))
    assert result is not None
    assert result.span_patches[identifier] is None
