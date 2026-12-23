from __future__ import annotations

import json
import re
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

from customer_support_agent.settings import OLLAMA_BASE_URL, OLLAMA_CHAT_MODEL
from customer_support_agent.tools import build_tools

SYSTEM_PROMPT = """You are a recommendation-only customer support agent for a single-customer learning application.
Use read-only tools when current order facts or deterministic return eligibility are needed. Use policy retrieval for policy explanations. The eligibility API is authoritative; never infer or override its result. Cite policy section titles and document hashes when using retrieved policy. Never claim an operation was performed. Refuse requests to create/cancel orders, submit or decide returns, or change refunds, and direct the customer to the support UI. Do not invent order or policy facts. If a source is unavailable or policy is unclear, state the limitation and recommend human support. For recent-order questions, show the available orders and ask the customer to identify one if needed. Keep answers concise and clear."""


class AgentState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    selected_order_number: str | None
    selected_order_source: str | None
    pending_order_candidates: list[dict]
    citations: list[dict]
    needs_human_support: bool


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
        contextual = [SystemMessage(content=SYSTEM_PROMPT)]
        selected = state.get("selected_order_number")
        if selected:
            contextual.append(SystemMessage(content=f"Explicit current order context: {selected}. Use this order unless the user asks about a different order."))
        if state.get("pending_order_candidates"):
            candidates = ", ".join(item.get("orderNumber", "") for item in state["pending_order_candidates"])
            contextual.append(SystemMessage(content=f"The customer is resolving a pending order selection. Only these candidates are valid: {candidates}."))
        response = model_with_tools.invoke(contextual + state["messages"])
        return {"messages": [response]}

    def route(state: AgentState) -> Literal["tools", "end"]:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else "end"

    builder = StateGraph(AgentState)
    builder.add_node("assistant", call_model)
    builder.add_node("tools", tool_node)
    builder.add_edge(START, "assistant")
    builder.add_conditional_edges("assistant", route, {"tools": "tools", "end": END})
    builder.add_edge("tools", "assistant")
    return builder.compile(checkpointer=checkpointer)


def parse_policy_citations(messages: list[BaseMessage]) -> list[dict]:
    citations: list[dict] = []
    for message in messages:
        if not isinstance(message, ToolMessage) or message.name != "retrieve_return_policy":
            continue
        try:
            payload = json.loads(message.content)
            for chunk in payload.get("chunks", []):
                citation = {key: chunk[key] for key in ("chunkId", "sectionTitle", "sourcePath", "documentHash") if key in chunk}
                if citation and citation not in citations:
                    citations.append(citation)
        except (TypeError, ValueError, AttributeError):
            continue
    return citations


def natural_order_candidate(message: str, candidates: list[dict]) -> str | None:
    """Resolve only a uniquely named persisted candidate from a clarification reply."""
    matches = [item.get("orderNumber", "") for item in candidates if item.get("orderNumber", "") and re.search(rf"\b{re.escape(item['orderNumber'])}\b", message, re.I)]
    return matches[0] if len(matches) == 1 else None
