from __future__ import annotations

import logging
import os
import re
from contextlib import contextmanager
from typing import Any, Iterator

DEFAULT_SERVICE_NAME = "customer-support-agent"
os.environ.setdefault("OTEL_SERVICE_NAME", DEFAULT_SERVICE_NAME)

from langfuse import Langfuse, get_client, propagate_attributes
from langfuse.langchain import CallbackHandler
from langfuse.types import MaskOtelSpansParams, MaskOtelSpansResult, OtelSpanPatch

logger = logging.getLogger(__name__)

DEFAULT_LANGFUSE_BASE_URL = "https://us.cloud.langfuse.com"
DEFAULT_LANGFUSE_ENVIRONMENT = "development"
DEFAULT_LANGFUSE_RELEASE = "0.1.0"
EXPORT_TIMEOUT_SECONDS = 2
EXPORT_BATCH_SIZE = 32
EXPORT_INTERVAL_SECONDS = 2.0

_ORDER_NUMBER = re.compile(r"\bORD-[A-Z0-9][A-Z0-9-]*\b", re.IGNORECASE)
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_CARD_NUMBER = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_PHONE_CANDIDATE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
_STREET_ADDRESS = re.compile(
    r"\b\d{1,6}\s+[A-Z0-9.'-]+(?:\s+[A-Z0-9.'-]+){0,4}\s+"
    r"(?:street|st|road|rd|avenue|ave|boulevard|blvd|lane|ln|drive|dr|court|ct|way)\b",
    re.IGNORECASE,
)
_LABELLED_NAME = re.compile(
    r"\b(?:customer\s+name|recipient|name)\s*[:=]\s*"
    r"[A-Z][A-Z.'-]*(?:\s+[A-Z][A-Z.'-]*){0,2}",
    re.IGNORECASE,
)
_INTRODUCED_NAME = re.compile(
    r"\b(?:my name is|customer name is)\s+"
    r"[A-Z][A-Z.'-]*(?:\s+[A-Z][A-Z.'-]*){0,2}",
    re.IGNORECASE,
)


def is_development_environment() -> bool:
    return os.environ.get("LANGFUSE_ENVIRONMENT", DEFAULT_LANGFUSE_ENVIRONMENT).strip().casefold() == "development"


def redact_trace_text(value: str) -> str:
    """Redact common direct identifiers before optional development text tracing."""
    value = _ORDER_NUMBER.sub("[REDACTED_ORDER_ID]", value)
    value = _EMAIL.sub("[REDACTED_EMAIL]", value)
    value = _CARD_NUMBER.sub("[REDACTED_CARD_NUMBER]", value)

    def redact_phone(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        return "[REDACTED_PHONE]" if 10 <= len(digits) <= 15 else match.group(0)

    value = _PHONE_CANDIDATE.sub(redact_phone, value)
    value = _STREET_ADDRESS.sub("[REDACTED_ADDRESS]", value)
    value = _LABELLED_NAME.sub("name: [REDACTED_NAME]", value)
    return _INTRODUCED_NAME.sub("my name is [REDACTED_NAME]", value)


def development_text_field(field_name: str, value: str | None) -> dict[str, str]:
    if not is_development_environment() or value is None:
        return {}
    return {field_name: redact_trace_text(value)}


def mask_otel_spans(*, params: MaskOtelSpansParams) -> MaskOtelSpansResult | None:
    """Remove payload-like fields before spans leave the process.

    Keep span names, model/tool identity, timing and status. Remove prompts,
    messages, arguments, tool results and exception text, which may contain
    customer or order details.
    """
    patches = {}
    sensitive_tokens = (
        "input", "output", "prompt", "completion", "message", "argument", "parameter", "metadata", "status_message",
        "exception.message", "exception.stacktrace",
    )
    for identifier, span in params.spans.items():
        try:
            attributes = span.attributes or {}
            is_app_root = attributes.get("langfuse.internal.is_app_root") is True
            safe_payload_attributes = (
                {
                    "langfuse.observation.input",
                    "langfuse.observation.output",
                    "langfuse.observation.metadata.serviceName",
                    "langfuse.observation.metadata.chatModel",
                    "langfuse.observation.metadata.plannerThinking",
                    "langfuse.observation.metadata.responseThinking",
                }
                if is_app_root
                else {"langfuse.observation.output"}
                if getattr(span, "name", None) == "retrieve-return-policy"
                else set()
            )
            to_delete = [
                key for key in attributes
                if key not in safe_payload_attributes
                and not any(metric in key.lower() for metric in ("token", "cost", "duration"))
                and any(token in key.lower() for token in sensitive_tokens)
            ]
            if to_delete:
                patches[identifier] = OtelSpanPatch(delete_attributes=to_delete)
        except Exception:
            # A masking failure must not send unmasked data. Drop this span.
            logger.exception("Could not apply Langfuse span masking")
            patches[identifier] = None
    return MaskOtelSpansResult(span_patches=patches) if patches else None


def get_configured_langfuse_client() -> Langfuse | None:
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY", "").strip()
    if not public_key or not os.environ.get("LANGFUSE_SECRET_KEY", "").strip():
        return None
    try:
        return get_client(public_key=public_key)
    except Exception:
        logger.exception("Could not get Langfuse client; continuing without this observation")
        return None


def safe_update_observation(observation: Any, **updates: Any) -> None:
    if observation is None:
        return
    try:
        observation.update(**updates)
    except Exception:
        logger.exception("Langfuse observation update failed; agent execution will continue")


@contextmanager
def safe_observation(
    client: Langfuse | None,
    *,
    name: str,
    as_type: str,
    input: Any = None,
    metadata: Any = None,
) -> Iterator[Any]:
    if client is None:
        yield None
        return
    context = None
    observation = None
    try:
        context = client.start_as_current_observation(
            as_type=as_type, name=name, input=input, metadata=metadata
        )
        observation = context.__enter__()
    except Exception:
        logger.exception("Could not start Langfuse observation %s; continuing without tracing it", name)
        if context is not None:
            try:
                context.__exit__(None, None, None)
            except Exception:
                logger.exception("Could not close partial Langfuse observation %s", name)
        yield None
        return

    try:
        yield observation
    except BaseException as error:
        safe_update_observation(
            observation, level="ERROR", output={"outcome": "error", "errorType": type(error).__name__}
        )
        try:
            context.__exit__(None, None, None)
        except Exception:
            logger.exception("Could not end Langfuse observation %s", name)
        raise
    else:
        try:
            context.__exit__(None, None, None)
        except Exception:
            logger.exception("Could not end Langfuse observation %s; agent response is unaffected", name)


@contextmanager
def safe_session_context(session_id: str) -> Iterator[None]:
    context = None
    try:
        context = propagate_attributes(
            session_id=session_id,
            trace_name="customer-support-chat",
            tags=["customer-support-agent", "local-learning"],
        )
        context.__enter__()
    except Exception:
        logger.exception("Could not propagate Langfuse session; agent execution will continue")
        if context is not None:
            try:
                context.__exit__(None, None, None)
            except Exception:
                logger.exception("Could not close partial Langfuse session context")
        yield None
        return
    try:
        yield None
    finally:
        try:
            context.__exit__(None, None, None)
        except Exception:
            logger.exception("Could not close Langfuse session context; agent response is unaffected")


def create_langfuse_tracing() -> tuple[Langfuse | None, CallbackHandler | None]:
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY", "").strip()
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY", "").strip()
    if not public_key and not secret_key:
        logger.info("Langfuse tracing is disabled; API keys are not configured")
        return None, None
    if not public_key or not secret_key:
        logger.warning("Langfuse tracing is disabled; both project API keys are required")
        return None, None

    try:
        client = Langfuse(
            public_key=public_key,
            secret_key=secret_key,
            base_url=os.environ.get("LANGFUSE_BASE_URL", DEFAULT_LANGFUSE_BASE_URL),
            environment=os.environ.get("LANGFUSE_ENVIRONMENT", DEFAULT_LANGFUSE_ENVIRONMENT),
            release=os.environ.get("LANGFUSE_RELEASE", DEFAULT_LANGFUSE_RELEASE),
            timeout=EXPORT_TIMEOUT_SECONDS,
            flush_at=EXPORT_BATCH_SIZE,
            flush_interval=EXPORT_INTERVAL_SECONDS,
            mask_otel_spans=mask_otel_spans,
        )
        handler = CallbackHandler(public_key=public_key)
        logger.info("Langfuse execution tracing enabled")
        return client, handler
    except Exception:
        logger.exception("Could not initialize Langfuse; continuing without tracing")
        return None, None


def close_langfuse_tracing(
    client: Langfuse | None, handler: CallbackHandler | None = None
) -> None:
    clients = [client, getattr(handler, "_langfuse_client", None)]
    closed: set[int] = set()
    for active_client in clients:
        resource = getattr(active_client, "_resources", active_client)
        if active_client is None or id(resource) in closed:
            continue
        closed.add(id(resource))
        try:
            active_client.shutdown()
        except Exception:
            logger.exception("Langfuse shutdown failed; agent shutdown will continue")
