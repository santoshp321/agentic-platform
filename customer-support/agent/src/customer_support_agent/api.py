from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, ConfigDict, Field

from customer_support_agent.graph import create_graph, natural_order_candidate, parse_policy_citations
from customer_support_agent.settings import AGENT_CHECKPOINT_PATH
from customer_support_agent.telemetry import (
    close_langfuse_tracing,
    create_langfuse_tracing,
    safe_observation,
    safe_session_context,
    safe_update_observation,
)

logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    thread_id: UUID | None = Field(default=None, alias="threadId")
    message: str = Field(min_length=1, max_length=8000)
    selected_order_number: str | None = Field(default=None, alias="selectedOrderNumber", max_length=100)


class ChatResponse(BaseModel):
    thread_id: UUID = Field(alias="threadId")
    answer: str
    selected_order_number: str | None = Field(alias="selectedOrderNumber")
    selected_order_source: Literal["UI", "NATURAL_LANGUAGE"] | None = Field(alias="selectedOrderSource")
    pending_order_selection: list[dict] | None = Field(alias="pendingOrderSelection")
    citations: list[dict]
    needs_human_support: bool = Field(alias="needsHumanSupport")


def create_app(graph=None, checkpoint_path=AGENT_CHECKPOINT_PATH) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(checkpoint_path), check_same_thread=False)
        saver = SqliteSaver(connection)
        saver.setup()
        app.state.graph = graph or create_graph(saver)
        app.state.langfuse_client, app.state.langfuse_handler = create_langfuse_tracing()
        yield
        close_langfuse_tracing(
            getattr(app.state, "langfuse_client", None),
            getattr(app.state, "langfuse_handler", None),
        )
        connection.close()

    app = FastAPI(title="Customer Support Agent", version="0.1.0", lifespan=lifespan)
    if graph is not None:
        # Allows direct route tests with an injected graph before ASGI lifespan startup.
        app.state.graph = graph
        app.state.langfuse_client = None
        app.state.langfuse_handler = None

    @app.get("/health")
    def health():
        return {"status": "UP"}

    @app.post("/agent/chat", response_model=ChatResponse, response_model_by_alias=True)
    def chat(request: ChatRequest):
        thread_id = request.thread_id or uuid4()
        config = {"configurable": {"thread_id": str(thread_id)}, "recursion_limit": 12}
        old = app.state.graph.get_state(config)
        old_values = old.values if old else {}
        pending = old_values.get("pending_order_candidates") or []
        selected = old_values.get("selected_order_number")
        source = old_values.get("selected_order_source")

        if pending:
            incoming = request.selected_order_number
            if incoming is None:
                incoming = natural_order_candidate(request.message, pending)
            candidate_numbers = {item.get("orderNumber") for item in pending}
            if incoming not in candidate_numbers:
                answer = "Please choose one of the orders listed above by its order number."
                return ChatResponse(threadId=thread_id, answer=answer,
                                    selectedOrderNumber=selected, selectedOrderSource=source,
                                    pendingOrderSelection=pending, citations=[], needsHumanSupport=False)
            selected, source = incoming, "UI" if request.selected_order_number else "NATURAL_LANGUAGE"
            pending = []
        elif "selected_order_number" in request.model_fields_set:
            selected, source = request.selected_order_number, "UI" if request.selected_order_number else None

        try:
            callbacks = []
            handler = getattr(app.state, "langfuse_handler", None)
            if handler is not None:
                callbacks.append(handler)
            langfuse_client = getattr(app.state, "langfuse_client", None)
            safe_input = {
                "messageProvided": bool(request.message.strip()),
                "messageLength": len(request.message),
                "selectedOrderContextProvided": selected is not None,
            }
            with safe_observation(
                langfuse_client,
                name="process-customer-support-chat",
                as_type="agent",
                input=safe_input,
            ) as root_observation:
                with safe_session_context(str(thread_id)):
                    result = app.state.graph.invoke(
                        {"messages": [HumanMessage(content=request.message)],
                         "selected_order_number": selected, "selected_order_source": source,
                         "pending_order_candidates": pending, "needs_human_support": False},
                        config={
                            **config,
                            "callbacks": callbacks,
                            "run_name": "langgraph-workflow",
                        },
                    )
                safe_update_observation(root_observation, output={
                    "answerProduced": bool(result.get("messages")),
                    "selectedOrderResolved": bool(selected),
                    "citationCount": len(parse_policy_citations(result.get("messages", []))),
                    "needsHumanSupport": bool(result.get("needs_human_support", False)),
                })
        except Exception:
            logger.exception("Agent graph execution failed for thread %s", thread_id)
            return ChatResponse(threadId=thread_id,
                                answer="I couldn't retrieve the information right now. Please try again or contact human customer support.",
                                selectedOrderNumber=selected, selectedOrderSource=source,
                                pendingOrderSelection=pending or None, citations=[], needsHumanSupport=True)
        messages = result.get("messages", [])
        answer = str(messages[-1].content) if messages else "I couldn't produce a response. Please contact customer support."
        # Preserve candidate choices when the model explicitly asks the customer to identify an order.
        if any(term in answer.lower() for term in ("which order", "choose an order", "identify the order")):
            for message in messages:
                if getattr(message, "name", None) == "get_recent_orders":
                    try:
                        values = json.loads(message.content)
                        if isinstance(values, list):
                            pending = values
                    except (ValueError, TypeError):
                        pass
        last_user_text = request.message.upper()
        if selected is None:
            # Only persist a natural-language order number when it is supported by a read tool result.
            tool_order_numbers = {item.get("orderNumber") for message in messages if getattr(message, "name", None) == "get_order"
                                  for item in [json.loads(message.content)] if isinstance(item, dict)}
            found = [number for number in tool_order_numbers if number and number.upper() in last_user_text]
            if len(found) == 1:
                selected, source = found[0], "NATURAL_LANGUAGE"
        if pending or selected:
            app.state.graph.update_state(config, {
                "pending_order_candidates": pending,
                "selected_order_number": selected,
                "selected_order_source": source,
            })
        citations = parse_policy_citations(messages)
        return ChatResponse(threadId=thread_id, answer=answer, selectedOrderNumber=selected,
                            selectedOrderSource=source, pendingOrderSelection=pending or None,
                            citations=citations, needsHumanSupport=bool(result.get("needs_human_support", False)))

    return app


app = create_app()
