from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal, NotRequired, TypedDict
from uuid import uuid4

import httpx
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from ollama import ResponseError
from pydantic import ValidationError

from customer_support_agent.settings import OLLAMA_BASE_URL, OLLAMA_CHAT_MODEL
from customer_support_agent.tools import build_tools
from customer_support_agent.request_planning import (
    PlannerSchema,
    RequestPlan,
    SelectionProvenance,
    plan_request,
    resolve_recent_order_reference,
)
from customer_support_agent.responses import compose_planned_response, guard_generated_response, policy_chunks

EvidenceSource = Literal["get_order", "get_recent_orders", "check_return_eligibility", "retrieve_return_policy"]
EvidenceOutcome = Literal["success", "error"]


class TurnEvidence(TypedDict):
    """One source result produced during the current customer turn."""

    evidence_id: str
    source: EvidenceSource
    outcome: EvidenceOutcome
    payload: Any
    error_kind: NotRequired[str]


class AgentState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    turn_start_index: int
    turn_model_call_count: int
    request_plan: RequestPlan | None
    turn_evidence: list[TurnEvidence]
    needs_human_support: bool
    selected_order_number: str | None
    selected_order_source: str | None
    selection_provenance: SelectionProvenance | None
    pending_order_candidates: list[dict]
    citations: list[dict]
    task_failures: dict[str, str]
    policy_draft: str
    conversation_draft: str


def create_graph(checkpointer: BaseCheckpointSaver | None = None, model=None, tools=None):
    tools = tools if tools is not None else build_tools()
    model = model if model is not None else ChatOllama(
        model=OLLAMA_CHAT_MODEL,
        base_url=OLLAMA_BASE_URL,
        temperature=0,
    )
    planner = model.with_structured_output(PlannerSchema, method="json_schema")
    tool_node = ToolNode(tools, handle_tool_errors=True)

    def call_model(state: AgentState):
        plan = state.get("request_plan") or {}
        tasks = set(plan.get("requested_tasks", []))
        if plan.get("requested_tasks") and not tasks.intersection({"policy", "next_steps", "conversation"}):
            return {"messages": []}
        policy_draft = ""
        conversation_draft = ""
        failures = dict(state.get("task_failures", {}))
        call_count = state.get("turn_model_call_count", 0)
        if tasks.intersection({"policy", "next_steps"}):
            chunks = policy_chunks(state.get("turn_evidence", []))
            if chunks:
                turn_messages = current_turn_messages(state)
                user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
                passages = "\n\n".join(f"Section: {item['sectionTitle']}\nText: {item['text']}" for item in chunks)
                policy_prompt = SystemMessage(content=(
                    "Answer only the customer's return/refund policy or return-process question using the retrieved passages below. "
                    "Write one concise plain-text explanation. Do not add order, shipment, eligibility, or refund-status facts. "
                    "If the customer asks for a quote, reproduce exact words from a passage and cite its readable section title. "
                    "Do not mention hashes, internal metadata, APIs, tools, or system implementation.\n\n"
                    f"Retrieved policy passages:\n{passages}"
                ))
                try:
                    response = model.invoke([policy_prompt, HumanMessage(content=user_message)])
                    policy_draft = str(response.content)
                except (httpx.TransportError, ConnectionError, TimeoutError):
                    failures["policy"] = "model_connection"
                except Exception:
                    failures["policy"] = "model_failure"
                call_count += 1

        if "conversation" in tasks:
            contextual = [SystemMessage(content=(
                "Respond naturally only to the customer's ordinary conversational request. Do not answer order, return, "
                "eligibility, shipment, refund, or policy questions in this response; those are handled from verified sources. "
                "Do not invent owner, model, hosting, or infrastructure details. Keep the response brief and plain text."
            ))]
            turn_messages = current_turn_messages(state)
            try:
                response = model.invoke(contextual + turn_messages)
                conversation_draft = str(response.content)
            except (httpx.TransportError, ConnectionError, TimeoutError):
                failures["conversation"] = "model_connection"
            except Exception:
                failures["conversation"] = "model_failure"
            call_count += 1

        return {
            "policy_draft": policy_draft,
            "conversation_draft": conversation_draft,
            "task_failures": failures,
            "turn_model_call_count": call_count,
        }

    def capture_tool_evidence(state: AgentState):
        return {"turn_evidence": collect_current_turn_evidence(state)}

    def assemble_response(state: AgentState):
        plan = state.get("request_plan") or {}
        if not plan.get("requested_tasks"):
            planner_failure = (state.get("task_failures") or {}).get("planner")
            if planner_failure == "model_connection":
                return {"messages": [AIMessage(content=(
                    "I'm here and ready to help with orders and returns. I can't reach the assistant model right now; "
                    "please try again in a moment."
                ))], "needs_human_support": False}
            if planner_failure == "model_failure":
                return {"messages": [AIMessage(content=(
                    "The assistant couldn't complete that request just now. Please try again in a moment; if the problem "
                    "continues, contact customer support."
                ))], "needs_human_support": True}
            if planner_failure == "internal_workflow":
                return {"messages": [AIMessage(content=(
                    "The request workflow encountered an internal error. Please try again or contact customer support."
                ))], "needs_human_support": True}
            if planner_failure:
                return {"messages": [AIMessage(content=(
                    "I couldn't safely interpret that request. Please rephrase it and try again, or contact customer support "
                    "if the issue continues."
                ))], "needs_human_support": True}
            turn_messages = current_turn_messages(state)
            draft = next((str(item.content) for item in reversed(turn_messages)
                          if isinstance(item, AIMessage) and not item.tool_calls), "")
            guarded, needs_human_support = guard_generated_response(draft, state.get("turn_evidence", []))
            if guarded == draft:
                return {}
            return {"messages": [AIMessage(content=guarded)], "needs_human_support": needs_human_support}
        turn_messages = current_turn_messages(state)
        user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
        answer, needs_human_support = compose_planned_response(
            plan, state.get("turn_evidence", []), user_message,
            state.get("policy_draft", ""), state.get("conversation_draft", ""),
            state.get("selection_provenance") or plan.get("selection_provenance"), state.get("task_failures"),
        )
        return {"messages": [AIMessage(content=answer)], "needs_human_support": needs_human_support}

    def plan_current_turn(state: AgentState):
        turn_messages = current_turn_messages(state)
        user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
        previous_messages = state.get("messages", [])[:max(0, state.get("turn_start_index", 0))]
        previous_user = next((item for item in reversed(previous_messages) if isinstance(item, HumanMessage)), None)
        context = {
            "selected_order_number": state.get("selected_order_number"),
            "selection_provenance": state.get("selection_provenance"),
            "pending_order_candidates": state.get("pending_order_candidates", []),
            "previous_customer_message_for_reference_resolution_only": str(previous_user.content) if previous_user else None,
        }
        prompt = SystemMessage(content=(
            "Plan this customer-support message. Identify every independent intent and return only the required structured plan. "
            "Classify the current message, using the prior customer message only to resolve follow-up references; it is not evidence "
            "for current order, eligibility, shipment, refund, or policy facts. Never decide eligibility, claim an operation succeeded, "
            "choose tools, or invent an order number. Use an explicit_order_number reference only for an ORD- identifier present in "
            "the current message or clearly resolved from context. For order positions, return latest or ordinal_position exactly as "
            "requested; do not rank orders. Use product_name only when the customer names a product. Mark safe greetings, assistant-role "
            "questions, restricted internal-disclosure requests, and unrelated conversational questions as separate intents. Add "
            "restricted_disclosure alongside any independent intent, and include each restricted topic. Represent requests to write, cancel, "
            "approve, reject, or change orders/returns/refunds as unsupported_write. Use current_selection or previous_selection when the "
            "customer refers to saved selection context. If a follow-up continues a prior order request, include the same requested "
            "business intents and entity reference so Python can retrieve fresh current-turn evidence. Do not return an empty intent list.\n"
            f"Workflow context for reference resolution only: {json.dumps(context, ensure_ascii=False)}"
        ))
        try:
            output = planner.invoke([prompt, HumanMessage(content=user_message)])
        except (httpx.TransportError, ConnectionError, TimeoutError):
            return _planner_failure_update(state, "model_connection")
        except ResponseError:
            return _planner_failure_update(state, "model_failure")
        except (ValidationError, OutputParserException):
            return _planner_failure_update(state, "planner_invalid_output")
        except Exception:
            return _planner_failure_update(state, "model_failure")

        try:
            plan = plan_request(
                output,
                state.get("selected_order_number"),
                state.get("selected_order_source"),
                state.get("selection_provenance"),
            )
        except (ValidationError, ValueError, TypeError):
            return _planner_failure_update(state, "planner_invalid_output")
        except Exception:
            return _planner_failure_update(state, "internal_workflow")
        plan["freeform_conversation"] = "conversation" in plan.get("requested_tasks", [])
        if "order_context_followup" in plan.get("requested_tasks", []) and state.get("selected_order_number"):
            plan["followup_order_number"] = state["selected_order_number"]
        pending_candidates = state.get("pending_order_candidates", [])
        if pending_candidates and not state.get("selected_order_number") and plan.get("requires_order"):
            allowed = {item.get("orderNumber") for item in pending_candidates if isinstance(item, dict)}
            resolved = plan.get("resolved_order_number")
            if plan.get("resolution_status") == "ready" and resolved not in allowed:
                plan["resolution_status"] = "awaiting_selection"
                plan["required_sources"] = [
                    source for source in plan.get("required_sources", []) if source == "retrieve_return_policy"
                ]
        terminal = plan.get("terminal_response")
        if terminal == "write_refusal":
            return {"request_plan": plan, "messages": [AIMessage(content=(
                "I can't create, cancel, approve, reject, or change orders, returns, or refunds. "
                "Please use the customer-support workflow in the app."
            ))], "turn_model_call_count": state.get("turn_model_call_count", 0) + 1}
        calls = build_planned_tool_calls(plan, user_message)
        updates: dict[str, Any] = {
            "request_plan": plan,
            "turn_model_call_count": state.get("turn_model_call_count", 0) + 1,
        }
        if plan.get("selection_provenance") and not state.get("selection_provenance"):
            updates["selection_provenance"] = plan["selection_provenance"]
        if plan.get("requires_order") and plan.get("resolution_status") == "ready":
            resolved_number = plan.get("resolved_order_number")
            if isinstance(resolved_number, str):
                updates["selection_provenance"] = _selection_provenance(plan, resolved_number)
                updates["selected_order_number"] = resolved_number
                updates["selected_order_source"] = "UI" if plan.get("reference_kind") == "ui" else "NATURAL_LANGUAGE"
        if calls:
            updates["messages"] = [AIMessage(content="", tool_calls=calls)]
        return updates

    def resolve_planned_order(state: AgentState):
        plan = dict(state.get("request_plan") or {})
        if plan.get("resolution_status") == "needs_explanation_recent_orders":
            recent_evidence = next((item for item in reversed(state.get("turn_evidence", []))
                                    if item.get("source") == "get_recent_orders"), None)
            if recent_evidence is None or recent_evidence.get("outcome") != "success":
                plan["resolution_status"] = "source_error"
                failures = dict(state.get("task_failures", {}))
                failures["selection_explanation"] = "spring_api"
                return {"request_plan": plan, "task_failures": failures}
            records = recent_evidence.get("payload")
            if not isinstance(records, list):
                plan["resolution_status"] = "source_error"
                failures = dict(state.get("task_failures", {}))
                failures["selection_explanation"] = "spring_api"
                return {"request_plan": plan, "task_failures": failures}
            resolved, _ = resolve_recent_order_reference(plan, "", records)
            provenance = state.get("selection_provenance") or {}
            requested_position = provenance.get("ordinal_position")
            if isinstance(requested_position, int) and 1 <= requested_position <= len(records):
                item = records[requested_position - 1]
                if isinstance(item, dict):
                    resolved["expected_order_number"] = item.get("orderNumber")
            return {"request_plan": resolved}

        if plan.get("resolution_status") != "needs_recent_orders":
            return {}

        recent_evidence = next((item for item in reversed(state.get("turn_evidence", []))
                                if item.get("source") == "get_recent_orders"), None)
        if recent_evidence is None or recent_evidence.get("outcome") != "success":
            plan["resolution_status"] = "source_error"
            failures = dict(state.get("task_failures", {}))
            failures["order_resolution"] = "spring_api"
            return {
                "request_plan": plan,
                "needs_human_support": True,
                "pending_order_candidates": [],
                "task_failures": failures,
            }

        turn_messages = current_turn_messages(state)
        user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
        records = recent_evidence.get("payload")
        if not isinstance(records, list):
            plan["resolution_status"] = "source_error"
            return {
                "request_plan": plan,
                "needs_human_support": True,
                "pending_order_candidates": [],
                "task_failures": {**state.get("task_failures", {}), "order_resolution": "spring_api"},
            }

        resolved_plan, candidates = resolve_recent_order_reference(plan, user_message, records)
        if resolved_plan.get("resolution_status") == "ready":
            order_number = resolved_plan.get("resolved_order_number")
            pending_candidates = state.get("pending_order_candidates", [])
            if pending_candidates and not state.get("selected_order_number"):
                allowed = {item.get("orderNumber") for item in pending_candidates if isinstance(item, dict)}
                if order_number not in allowed:
                    return {
                        "request_plan": {**resolved_plan, "resolution_status": "awaiting_selection"},
                        "pending_order_candidates": pending_candidates,
                    }
            source = "UI" if resolved_plan.get("reference_kind") == "ui" else "NATURAL_LANGUAGE"
            if "order_context_followup" in resolved_plan.get("requested_tasks", []):
                resolved_plan["followup_order_number"] = order_number
            attempted_sources = {item.get("source") for item in state.get("turn_evidence", [])}
            calls = build_planned_tool_calls(resolved_plan, user_message, attempted_sources)
            provenance = _selection_provenance(resolved_plan, order_number)
            return {
                "request_plan": resolved_plan,
                "selected_order_number": order_number,
                "selected_order_source": source,
                "selection_provenance": provenance,
                "pending_order_candidates": [],
                "messages": [AIMessage(content="", tool_calls=calls)] if calls else [],
            }
        pending_candidates = state.get("pending_order_candidates", [])
        if pending_candidates and not state.get("selected_order_number"):
            candidates = pending_candidates
        return {"request_plan": resolved_plan, "pending_order_candidates": candidates}

    def route(state: AgentState) -> Literal["tools", "assemble"]:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else "assemble"

    builder = StateGraph(AgentState)
    builder.add_node("plan_request", plan_current_turn)
    builder.add_node("assistant", call_model)
    builder.add_node("assemble_response", assemble_response)
    builder.add_node("tools", tool_node)
    builder.add_node("capture_evidence", capture_tool_evidence)
    builder.add_node("resolve_order", resolve_planned_order)
    builder.add_edge(START, "plan_request")
    builder.add_conditional_edges(
        "plan_request", route_planned_request,
        {"tools": "tools", "assistant": "assistant", "assemble": "assemble_response", "end": END},
    )
    builder.add_conditional_edges("assistant", route, {"tools": "tools", "assemble": "assemble_response"})
    builder.add_edge("tools", "capture_evidence")
    builder.add_edge("capture_evidence", "resolve_order")
    builder.add_conditional_edges(
        "resolve_order", route_after_resolution,
        {"tools": "tools", "assistant": "assistant", "assemble": "assemble_response", "end": END},
    )
    builder.add_edge("assemble_response", END)
    return builder.compile(checkpointer=checkpointer)


def _planner_failure_update(state: AgentState, failure: str) -> dict:
    return {
        "request_plan": {"requested_tasks": [], "required_sources": []},
        "task_failures": {**state.get("task_failures", {}), "planner": failure},
        "turn_model_call_count": state.get("turn_model_call_count", 0) + 1,
    }


def _selection_provenance(plan: RequestPlan, order_number: str) -> SelectionProvenance:
    kind = plan.get("reference_kind")
    source = {
        "ui": "ui",
        "explicit": "explicit",
        "product": "product",
        "ordinal": "ordinal",
        "latest": "ordinal",
        "context": "context",
    }.get(kind, "context")
    provenance: SelectionProvenance = {
        "order_number": order_number,
        "source": source,
        "reference_kind": kind or "context",
    }
    if isinstance(plan.get("ordinal_position"), int):
        provenance["ordinal_position"] = plan["ordinal_position"]
    if isinstance(plan.get("backend_position"), int):
        provenance["backend_position"] = plan["backend_position"]
    if source == "product" and isinstance(plan.get("reference_value"), str):
        provenance["product_name"] = plan["reference_value"]
    return provenance


def build_planned_tool_calls(
    plan: RequestPlan, user_message: str, attempted_sources: set[str] | None = None
) -> list[dict]:
    calls = []
    order_number = plan.get("resolved_order_number")
    for source in plan.get("required_sources", []):
        if attempted_sources and source in attempted_sources:
            continue
        if source == "get_recent_orders":
            args = {}
        elif source in {"get_order", "check_return_eligibility"}:
            if not order_number:
                continue
            args = {"orderNumber": order_number}
        elif source == "retrieve_return_policy":
            args = {"query": user_message}
        else:
            continue
        calls.append({"name": source, "args": args, "id": str(uuid4()), "type": "tool_call"})
    return calls


def route_planned_request(state: AgentState) -> Literal["tools", "assistant", "assemble", "end"]:
    if (state.get("request_plan") or {}).get("terminal_response"):
        return "end"
    last = state.get("messages", [])[-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return "assistant" if (state.get("request_plan") or {}).get("freeform_conversation") else "assemble"


def route_after_resolution(state: AgentState) -> Literal["tools", "assistant", "assemble", "end"]:
    last = state.get("messages", [])[-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    plan = state.get("request_plan") or {}
    tasks = set(plan.get("requested_tasks", []))
    if tasks.intersection({"policy", "next_steps"}) and policy_chunks(state.get("turn_evidence", [])):
        return "assistant"
    if plan.get("freeform_conversation"):
        return "assistant"
    return "assemble"


def current_turn_messages(state: AgentState) -> list[BaseMessage]:
    """Exclude previous turns from the model context while retaining checkpoint history."""
    messages = state.get("messages", [])
    start = state.get("turn_start_index", 0)
    return messages[max(0, start):]


def collect_current_turn_evidence(state: AgentState) -> list[TurnEvidence]:
    """Index successful/error tool results from this turn without reusing older results."""
    evidence = list(state.get("turn_evidence", []))
    known_ids = {item["evidence_id"] for item in evidence}
    start = max(0, state.get("turn_start_index", 0))
    known_sources = {"get_order", "get_recent_orders", "check_return_eligibility", "retrieve_return_policy"}

    for index, message in enumerate(state.get("messages", [])[start:], start):
        if not isinstance(message, ToolMessage) or message.name not in known_sources:
            continue
        evidence_id = message.tool_call_id or message.id or f"{index}:{message.name}"
        if evidence_id in known_ids:
            continue
        try:
            payload = json.loads(message.content)
        except (TypeError, ValueError):
            payload = {"unparsed": True}
        error_kind = payload.get("sourceError") if isinstance(payload, dict) else None
        item: TurnEvidence = {
            "evidence_id": evidence_id,
            "source": message.name,
            "outcome": "error" if getattr(message, "status", None) == "error" or error_kind else "success",
            "payload": payload,
        }
        if isinstance(error_kind, str):
            item["error_kind"] = error_kind
        evidence.append(item)
        known_ids.add(evidence_id)
    return evidence


def parse_policy_citations(messages: list[BaseMessage]) -> list[dict]:
    citations: list[dict] = []
    for message in messages:
        if not isinstance(message, ToolMessage) or message.name != "retrieve_return_policy":
            continue
        try:
            payload = json.loads(message.content)
            for chunk in payload.get("chunks", []):
                citation = {"sectionTitle": chunk["sectionTitle"]} if isinstance(chunk, dict) and chunk.get("sectionTitle") else {}
                if citation and citation not in citations:
                    citations.append(citation)
        except (TypeError, ValueError, AttributeError):
            continue
    return citations


def natural_order_candidate(message: str, candidates: list[dict]) -> str | None:
    """Resolve only a uniquely named persisted candidate from a clarification reply."""
    matches = [item.get("orderNumber", "") for item in candidates if item.get("orderNumber", "") and re.search(rf"\b{re.escape(item['orderNumber'])}\b", message, re.I)]
    return matches[0] if len(matches) == 1 else None
