from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal, NotRequired, TypedDict
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

from customer_support_agent.settings import OLLAMA_BASE_URL, OLLAMA_CHAT_MODEL
from customer_support_agent.tools import build_tools
from customer_support_agent.request_planning import RequestPlan, plan_request, resolve_recent_order_reference
from customer_support_agent.responses import compose_planned_response, guard_generated_response, policy_chunks

SYSTEM_PROMPT = """You are a recommendation-only customer support agent for a single-customer learning application.
Use read-only tools when current order facts or deterministic return eligibility are needed. Use policy retrieval only when the customer asks about policy. The eligibility API is authoritative; never infer or override its result. Cite readable policy section titles, not internal document metadata. Use only tool results from the current customer turn as factual evidence; earlier conversation may clarify references or a pending selection but is not evidence for order, eligibility, shipment, refund, or policy facts. Answer only the parts the customer requested. Never claim an operation was performed. Refuse requests to create/cancel orders, submit or decide returns, or change refunds, and direct the customer to the support UI. Do not invent order or policy facts. If a source is unavailable or policy is unclear, state the limitation and recommend human support. For recent-order questions, show the available orders and ask the customer to identify one if needed. Keep answers concise and clear."""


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
    pending_order_candidates: list[dict]
    citations: list[dict]


def create_graph(checkpointer: BaseCheckpointSaver | None = None, model=None, tools=None):
    tools = tools if tools is not None else build_tools()
    model = model if model is not None else ChatOllama(
        model=OLLAMA_CHAT_MODEL,
        base_url=OLLAMA_BASE_URL,
        temperature=0,
    )
    model_with_tools = model.bind_tools(tools)
    tool_node = ToolNode(tools, handle_tool_errors=True)

    def call_model(state: AgentState):
        plan = state.get("request_plan") or {}
        if plan.get("requested_tasks"):
            if "policy" not in plan.get("requested_tasks", []):
                return {"messages": []}
            chunks = policy_chunks(state.get("turn_evidence", []))
            if not chunks:
                return {"messages": [AIMessage(content="")]}
            turn_messages = current_turn_messages(state)
            user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
            passages = "\n\n".join(f"Section: {item['sectionTitle']}\nText: {item['text']}" for item in chunks)
            policy_prompt = SystemMessage(content=(
                "Answer only the customer's return/refund policy question using the retrieved passages below. "
                "Write one concise plain-text explanation. Do not add order, shipment, eligibility, or refund-status facts. "
                "If the customer asks for a quote, reproduce exact words from a passage and cite its readable section title. "
                "Do not mention hashes, internal metadata, APIs, tools, or system implementation.\n\n"
                f"Retrieved policy passages:\n{passages}"
            ))
            response = model.invoke([policy_prompt, HumanMessage(content=user_message)])
            return {"messages": [response], "turn_model_call_count": state.get("turn_model_call_count", 0) + 1}

        contextual = [SystemMessage(content=SYSTEM_PROMPT)]
        selected = state.get("selected_order_number")
        if selected:
            contextual.append(SystemMessage(content=f"Explicit current order context: {selected}. Use this order unless the user asks about a different order."))
        if state.get("pending_order_candidates"):
            candidates = ", ".join(item.get("orderNumber", "") for item in state["pending_order_candidates"])
            contextual.append(SystemMessage(content=f"The customer is resolving a pending order selection. Only these candidates are valid: {candidates}."))
        turn_messages = current_turn_messages(state)
        response = model_with_tools.invoke(contextual + turn_messages)
        return {"messages": [response], "turn_model_call_count": state.get("turn_model_call_count", 0) + 1}

    def capture_tool_evidence(state: AgentState):
        return {"turn_evidence": collect_current_turn_evidence(state)}

    def assemble_response(state: AgentState):
        plan = state.get("request_plan") or {}
        if not plan.get("requested_tasks"):
            turn_messages = current_turn_messages(state)
            draft = next((str(item.content) for item in reversed(turn_messages)
                          if isinstance(item, AIMessage) and not item.tool_calls), "")
            guarded, needs_human_support = guard_generated_response(draft, state.get("turn_evidence", []))
            if guarded == draft:
                return {}
            return {"messages": [AIMessage(content=guarded)], "needs_human_support": needs_human_support}
        turn_messages = current_turn_messages(state)
        policy_draft = ""
        if "policy" in plan.get("requested_tasks", []):
            policy_draft = next((str(item.content) for item in reversed(turn_messages)
                                 if isinstance(item, AIMessage) and not item.tool_calls), "")
        user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
        answer, needs_human_support = compose_planned_response(
            plan, state.get("turn_evidence", []), user_message, policy_draft
        )
        return {"messages": [AIMessage(content=answer)], "needs_human_support": needs_human_support}

    def plan_current_turn(state: AgentState):
        turn_messages = current_turn_messages(state)
        user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
        plan = plan_request(
            user_message,
            state.get("selected_order_number"),
            state.get("selected_order_source"),
        )
        terminal = plan.get("terminal_response")
        if terminal == "disclosure_boundary":
            return {"request_plan": plan, "messages": [AIMessage(content=(
                "I don't have verified information I can share about my ownership, model, hosting, or internal setup. "
                "I can help with an order or return-policy question."
            ))]}
        if terminal == "write_refusal":
            return {"request_plan": plan, "messages": [AIMessage(content=(
                "I can't create, cancel, approve, reject, or change orders, returns, or refunds. "
                "Please use the customer-support workflow in the app."
            ))]}
        calls = build_planned_tool_calls(plan, user_message)
        updates: dict[str, Any] = {"request_plan": plan}
        if calls:
            updates["messages"] = [AIMessage(content="", tool_calls=calls)]
        return updates

    def resolve_planned_order(state: AgentState):
        plan = dict(state.get("request_plan") or {})
        if plan.get("resolution_status") != "needs_recent_orders":
            return {}

        recent_evidence = next((item for item in reversed(state.get("turn_evidence", []))
                                if item.get("source") == "get_recent_orders"), None)
        if recent_evidence is None or recent_evidence.get("outcome") != "success":
            plan["resolution_status"] = "source_error"
            return {
                "request_plan": plan,
                "needs_human_support": True,
                "pending_order_candidates": [],
                "messages": [AIMessage(content="I couldn't retrieve recent orders right now. Please try again or contact customer support.")],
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
                "messages": [AIMessage(content="I couldn't read the recent order information right now. Please try again or contact customer support.")],
            }

        resolved_plan, candidates = resolve_recent_order_reference(plan, user_message, records)
        if resolved_plan.get("resolution_status") == "ready":
            order_number = resolved_plan.get("resolved_order_number")
            source = "UI" if resolved_plan.get("reference_kind") == "ui" else "NATURAL_LANGUAGE"
            calls = build_planned_tool_calls(resolved_plan, user_message)
            return {
                "request_plan": resolved_plan,
                "selected_order_number": order_number,
                "selected_order_source": source,
                "pending_order_candidates": [],
                "messages": [AIMessage(content="", tool_calls=calls)] if calls else [],
            }

        status = resolved_plan.get("resolution_status")
        if status == "no_orders":
            answer = "I couldn't find any recent orders in the available order history."
        elif status == "position_unavailable":
            answer = "I couldn't resolve a second-most-recent order from the available recent orders."
        elif status == "no_match":
            answer = "I couldn't match that product to the recent orders available here. Which order did you mean?"
        else:
            answer = "Please choose which of these orders you mean."
        return {
            "request_plan": resolved_plan,
            "pending_order_candidates": candidates,
            "messages": [AIMessage(content=answer)],
        }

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
        {"tools": "tools", "assistant": "assistant", "end": END},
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


def build_planned_tool_calls(plan: RequestPlan, user_message: str) -> list[dict]:
    calls = []
    order_number = plan.get("resolved_order_number")
    for source in plan.get("required_sources", []):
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


def route_planned_request(state: AgentState) -> Literal["tools", "assistant", "end"]:
    if (state.get("request_plan") or {}).get("terminal_response"):
        return "end"
    last = state.get("messages", [])[-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "assistant"


def route_after_resolution(state: AgentState) -> Literal["tools", "assistant", "assemble", "end"]:
    last = state.get("messages", [])[-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    status = (state.get("request_plan") or {}).get("resolution_status")
    if status in {"awaiting_selection", "no_match", "no_orders", "position_unavailable", "source_error"}:
        return "end"
    plan = state.get("request_plan") or {}
    if plan.get("requested_tasks"):
        return "assistant" if "policy" in plan.get("requested_tasks", []) else "assemble"
    return "assistant"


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
