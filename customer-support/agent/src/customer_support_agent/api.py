from __future__ import annotations

import json
import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, ConfigDict, Field

from customer_support_agent.graph import (
    collect_current_turn_evidence,
    create_graph,
    natural_order_candidate,
    parse_policy_citations,
)
from customer_support_agent.responses import compose_planned_response
from customer_support_agent.product_catalog import ProductCatalogService
from customer_support_agent.settings import (
    AGENT_CHECKPOINT_PATH,
    OLLAMA_CHAT_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_PLANNER_REASONING,
    OLLAMA_RESPONSE_REASONING,
)
from customer_support_agent.telemetry import (
    DEFAULT_SERVICE_NAME,
    close_langfuse_tracing,
    create_langfuse_tracing,
    development_text_field,
    safe_observation,
    safe_session_context,
    safe_update_observation,
)

logger = logging.getLogger(__name__)
CHAT_TRACE_NAME = "process-customer-support-chat"

TRACE_TOOL_NAMES = frozenset({
    "get_order", "get_recent_orders", "check_return_eligibility", "retrieve_return_policy",
})


def _safe_tool_name(raw_name: object) -> str:
    return raw_name if isinstance(raw_name, str) and raw_name in TRACE_TOOL_NAMES else "unregistered_tool"


def summarize_tool_requests(messages: list) -> list[str]:
    """Record only requested tool names, never model-generated arguments."""
    names = []
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            names.append(_safe_tool_name(call.get("name")))
    return names


def summarize_tool_executions(messages: list) -> list[dict[str, str]]:
    """Return executed tool names and normalized outcomes, never arguments/results."""
    summaries = []
    for message in messages:
        if not isinstance(message, ToolMessage):
            continue
        name = _safe_tool_name(getattr(message, "name", None))
        raw_status = getattr(message, "status", None)
        outcome = raw_status if raw_status in {"success", "error"} else "unknown"
        if outcome == "success":
            try:
                payload = json.loads(message.content)
                if isinstance(payload, dict) and payload.get("sourceError"):
                    outcome = "error"
            except (TypeError, ValueError):
                pass
        summaries.append({"name": name, "outcome": outcome})
    return summaries


class ChatRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    thread_id: UUID | None = Field(default=None, alias="threadId")
    message: str = Field(min_length=1, max_length=8000)
    selected_order_number: str | None = Field(default=None, alias="selectedOrderNumber", max_length=100)
    selected_order_source: Literal["UI", "NATURAL_LANGUAGE"] | None = Field(default=None, alias="selectedOrderSource")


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
        app.state.langfuse_client, app.state.langfuse_handler = create_langfuse_tracing()
        product_catalog = ProductCatalogService()
        app.state.product_catalog = product_catalog
        app.state.graph = graph or create_graph(saver, product_catalog=product_catalog)
        product_catalog.start_background_sync()
        yield
        close_langfuse_tracing(
            getattr(app.state, "langfuse_client", None),
            getattr(app.state, "langfuse_handler", None),
        )
        product_catalog.shutdown()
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

    @app.get("/products/index")
    def product_index_status():
        service = getattr(app.state, "product_catalog", None)
        return service.status() if service is not None else {"status": "not_started"}

    @app.post("/products/index/sync")
    def sync_product_index(rebuild: bool = False):
        service = getattr(app.state, "product_catalog", None)
        if service is None:
            return JSONResponse(status_code=503, content={"status": "not_started"})
        service.start_background_sync(rebuild=rebuild)
        return JSONResponse(status_code=202, content=service.status())

    @app.post("/agent/chat", response_model=ChatResponse, response_model_by_alias=True)
    def chat(request: ChatRequest):
        thread_id = request.thread_id or uuid4()
        config = {"configurable": {"thread_id": str(thread_id)}, "recursion_limit": 12}
        old = app.state.graph.get_state(config)
        old_values = old.values if old else {}
        prior_message_count = len(old_values.get("messages") or [])
        pending = old_values.get("pending_order_candidates") or []
        pending_order_context = old_values.get("pending_order_context")
        confirmed_order_selection = None
        selected = old_values.get("selected_order_number")
        source = old_values.get("selected_order_source")
        selection_provenance = old_values.get("selection_provenance")

        if pending:
            incoming = request.selected_order_number
            if incoming is None:
                incoming = natural_order_candidate(request.message, pending)
            candidate_numbers = {item.get("orderNumber") for item in pending}
            if incoming in candidate_numbers:
                selected = incoming
                source = request.selected_order_source or ("UI" if request.selected_order_number else "NATURAL_LANGUAGE")
                selected_record = next((item for item in pending if item.get("orderNumber") == incoming), {})
                if isinstance(pending_order_context, dict):
                    product = selected_record.get("product") if isinstance(selected_record, dict) else None
                    selection_provenance = {
                        "order_number": incoming,
                        "source": pending_order_context.get("source", "clarification"),
                        "reference_kind": pending_order_context.get("reference_kind", "clarification"),
                        "candidate_order_numbers": sorted(candidate_numbers),
                    }
                    if pending_order_context.get("source") == "product":
                        selection_provenance["matched_product_ids"] = pending_order_context.get("matched_product_ids", [])
                        if isinstance(product, dict) and isinstance(product.get("name"), str):
                            selection_provenance["product_name"] = product["name"]
                    confirmed_order_selection = {"order_number": incoming}
                    if pending_order_context.get("source") == "multi_product":
                        reference_indexes = pending_order_context.get("candidate_reference_indexes", {}).get(incoming, [])
                        if isinstance(reference_indexes, list):
                            confirmed_order_selection["reference_indexes"] = reference_indexes
                        selection_provenance["requested_product_references"] = pending_order_context.get(
                            "requested_product_references", []
                        )
                        selection_provenance["reference_indexes"] = reference_indexes
                elif selected != old_values.get("selected_order_number") or source != old_values.get("selected_order_source"):
                    selection_provenance = None
                pending = []
            else:
                # Keep the unresolved candidate set, but still send every message through the planner.
                selected, source, selection_provenance = None, None, None
        elif "selected_order_number" in request.model_fields_set:
            selected = request.selected_order_number
            source = (request.selected_order_source or "UI") if selected else None
            if selected != old_values.get("selected_order_number") or source != old_values.get("selected_order_source"):
                selection_provenance = None

        root_observation = None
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
                "selectedOrderSource": source,
                "pendingClarification": bool(pending),
                **development_text_field("redactedUserMessage", request.message),
            }
            with safe_observation(
                langfuse_client,
                name=CHAT_TRACE_NAME,
                as_type="agent",
                input=safe_input,
                metadata={
                    "serviceName": os.environ.get("OTEL_SERVICE_NAME", DEFAULT_SERVICE_NAME),
                    "chatModel": OLLAMA_CHAT_MODEL,
                    "ollamaNumCtx": OLLAMA_NUM_CTX,
                    "plannerThinking": OLLAMA_PLANNER_REASONING,
                    "responseThinking": OLLAMA_RESPONSE_REASONING,
                },
            ) as root_observation:
                with safe_session_context(str(thread_id)):
                    result = app.state.graph.invoke(
                        {"messages": [HumanMessage(content=request.message)],
                         "turn_start_index": prior_message_count,
                         "turn_model_call_count": 0,
                         "request_plan": None,
                         "turn_evidence": [],
                         "task_failures": {},
                         "selected_order_number": selected, "selected_order_source": source,
                         "selection_provenance": selection_provenance,
                         "pending_order_candidates": pending,
                         "pending_order_context": pending_order_context,
                         "confirmed_order_selection": confirmed_order_selection,
                         "needs_human_support": False},
                        config={
                            **config,
                            "callbacks": callbacks,
                            "run_name": "langgraph-workflow",
                            "metadata": {"ls_model_name": OLLAMA_CHAT_MODEL},
                        },
                    )
                all_messages = result.get("messages", []) or []
                turn_messages = all_messages[prior_message_count:]
                selected = result.get("selected_order_number", selected)
                source = result.get("selected_order_source", source)
                selection_provenance = result.get("selection_provenance", selection_provenance)
                pending = result.get("pending_order_candidates", pending) or []
                pending_order_context = result.get("pending_order_context", pending_order_context)
                tool_requests = summarize_tool_requests(turn_messages)
                tool_executions = summarize_tool_executions(turn_messages)
                has_tool_error = any(call["outcome"] == "error" for call in tool_executions)
                needs_human_support = bool(result.get("needs_human_support", False))
                failure_categories = _failure_categories(
                    turn_messages, result.get("task_failures", {})
                )
                if "planner_invalid_output" in failure_categories:
                    workflow_outcome = "planner_output_rejected"
                elif "internal_workflow" in failure_categories:
                    workflow_outcome = "internal_workflow_failure"
                elif failure_categories.intersection({"model_connection", "model_failure"}):
                    workflow_outcome = "completed_with_model_error"
                elif needs_human_support:
                    workflow_outcome = "human_support_required"
                elif has_tool_error:
                    workflow_outcome = "completed_with_tool_error"
                else:
                    workflow_outcome = "completed"
                final_message = all_messages[-1] if all_messages else None
                assistant_answer = str(final_message.content) if isinstance(final_message, AIMessage) else None
                safe_update_observation(root_observation, output={
                    "answerProduced": bool(all_messages and isinstance(all_messages[-1], AIMessage)),
                    "selectedOrderContextUsed": bool(selected),
                    "selectedOrderSource": source,
                    "workflowOutcome": workflow_outcome,
                    "graphExecuted": True,
                    "modelCallCount": int(result.get("turn_model_call_count", 0)),
                    "plannerDiagnostics": result.get("planner_diagnostics", {}),
                    "toolRequestCount": len(tool_requests),
                    "toolRequests": tool_requests,
                    "toolExecutionCount": len(tool_executions),
                    "toolExecutions": tool_executions,
                    "failureCategories": sorted(failure_categories),
                    "citationCount": len(parse_policy_citations(turn_messages)),
                    "needsHumanSupport": needs_human_support,
                    **development_text_field("redactedAssistantAnswer", assistant_answer),
                })
        except Exception:
            logger.exception("Agent graph execution failed for thread %s", thread_id)
            if root_observation is not None:
                safe_update_observation(root_observation, output={
                    "answerProduced": False,
                    "workflowOutcome": "internal_workflow_failure",
                    "graphExecuted": True,
                    "failureCategories": ["internal_workflow"],
                    "errorType": "InternalWorkflowError",
                    "needsHumanSupport": True,
                })
            recovered = _recover_partial_answer(app.state.graph, config, request.message)
            if recovered:
                answer, selected, source, selection_provenance, pending = recovered
                return ChatResponse(threadId=thread_id, answer=answer,
                                    selectedOrderNumber=selected, selectedOrderSource=source,
                                    pendingOrderSelection=pending or None, citations=[], needsHumanSupport=True)
            return ChatResponse(threadId=thread_id,
                                answer="The agent workflow encountered an internal error before it could complete your request. Please try again or contact customer support.",
                                selectedOrderNumber=selected, selectedOrderSource=source,
                                pendingOrderSelection=pending or None, citations=[], needsHumanSupport=True)
        messages = result.get("messages", [])
        answer = str(messages[-1].content) if messages else "I couldn't produce a response. Please contact customer support."
        last_user_text = request.message.upper()
        if selected is None:
            # Only persist a natural-language order number when it is supported by a read tool result.
            tool_order_numbers = {item.get("orderNumber") for message in turn_messages if getattr(message, "name", None) == "get_order"
                                  for item in [json.loads(message.content)] if isinstance(item, dict)}
            found = [number for number in tool_order_numbers if number and number.upper() in last_user_text]
            if len(found) == 1:
                selected, source = found[0], "NATURAL_LANGUAGE"
        if pending or selected or pending_order_context is not None or old_values.get("pending_order_context") is not None:
            app.state.graph.update_state(config, {
                "pending_order_candidates": pending,
                "pending_order_context": pending_order_context if pending else None,
                "confirmed_order_selection": None,
                "selected_order_number": selected,
                "selected_order_source": source,
                "selection_provenance": selection_provenance,
            })
        citations = parse_policy_citations(turn_messages)
        return ChatResponse(threadId=thread_id, answer=answer, selectedOrderNumber=selected,
                            selectedOrderSource=source, pendingOrderSelection=pending or None,
                            citations=citations, needsHumanSupport=bool(result.get("needs_human_support", False)))

    return app


def _failure_categories(messages: list, task_failures: object) -> set[str]:
    categories: set[str] = set()
    if isinstance(task_failures, dict):
        for value in task_failures.values():
            if value in {"model_connection", "model_failure"}:
                categories.add(value)
            elif value == "spring_api":
                categories.add("spring_api")
            elif value == "policy_retrieval":
                categories.add("policy_retrieval")
            elif value == "planner_invalid_output":
                categories.add("planner_invalid_output")
            elif value == "internal_workflow":
                categories.add("internal_workflow")
            elif value == "product_index":
                categories.add("product_index_unavailable")
    for message in messages:
        if not isinstance(message, ToolMessage):
            continue
        failed = getattr(message, "status", None) == "error"
        if not failed:
            try:
                payload = json.loads(message.content)
                failed = isinstance(payload, dict) and bool(payload.get("sourceError"))
            except (TypeError, ValueError):
                failed = False
        if failed:
            categories.add("policy_retrieval" if message.name == "retrieve_return_policy" else "spring_api")
    return categories


def _recover_partial_answer(graph, config: dict, request_message: str):
    """Assemble available current-turn evidence if a later graph node failed."""
    try:
        snapshot = graph.get_state(config)
        state = snapshot.values if snapshot else {}
        plan = state.get("request_plan")
        if not isinstance(plan, dict) or not plan.get("requested_tasks"):
            return None
        messages = state.get("messages", [])
        turn_start_index = max(0, state.get("turn_start_index", 0))
        current_messages = messages[turn_start_index:]
        if not any(isinstance(message, HumanMessage) and message.content == request_message
                   for message in current_messages):
            return None
        current_evidence = collect_current_turn_evidence({
            "messages": messages, "turn_start_index": turn_start_index, "turn_evidence": [],
        })
        answer, _ = compose_planned_response(
            plan,
            current_evidence,
            request_message,
            selection_provenance=state.get("selection_provenance"),
            task_failures={**(state.get("task_failures") or {}), "workflow": "internal_workflow"},
        )
        if not answer:
            return None
        answer += "\n\nThe agent workflow stopped before every requested task could be completed. Please try again or contact customer support."
        return (
            answer,
            state.get("selected_order_number"),
            state.get("selected_order_source"),
            state.get("selection_provenance"),
            state.get("pending_order_candidates"),
        )
    except Exception:
        logger.exception("Could not assemble partial agent response")
        return None


app = create_app()
