from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Any, Iterator

from langfuse import Langfuse, get_client, propagate_attributes
from langfuse.langchain import CallbackHandler
from langfuse.types import MaskOtelSpansParams, MaskOtelSpansResult, OtelSpanPatch

logger = logging.getLogger(__name__)

DEFAULT_LANGFUSE_BASE_URL = "https://us.cloud.langfuse.com"
EXPORT_TIMEOUT_SECONDS = 2
EXPORT_BATCH_SIZE = 32
EXPORT_INTERVAL_SECONDS = 2.0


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
            observation_name = attributes.get("langfuse.observation.name")
            safe_payload_attributes = {
                "process-customer-support-chat": {
                    "langfuse.observation.input", "langfuse.observation.output",
                },
                "retrieve-return-policy": {"langfuse.observation.output"},
            }.get(observation_name, set())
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
def safe_observation(client: Langfuse | None, *, name: str, as_type: str, input: Any = None) -> Iterator[Any]:
    if client is None:
        yield None
        return
    context = None
    observation = None
    try:
        context = client.start_as_current_observation(as_type=as_type, name=name, input=input)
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
