from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from operator import itemgetter
from typing import Annotated, Any, Literal, NotRequired, TypedDict
from uuid import uuid4

import httpx
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.runnables import RunnableMap, RunnablePassthrough
from langchain_ollama import ChatOllama
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from ollama import ResponseError
from pydantic import ValidationError

from customer_support_agent.settings import (
    OLLAMA_BASE_URL,
    OLLAMA_CHAT_MODEL,
    OLLAMA_NUM_CTX,
    OLLAMA_PLANNER_NUM_PREDICT,
    OLLAMA_PLANNER_REASONING,
    OLLAMA_RESPONSE_REASONING,
    PRODUCT_MATCH_SCORE_MARGIN,
)
from customer_support_agent.product_catalog import (
    ProductCatalogService,
    ProductIndexUnavailable,
    resolve_product_orders,
)
from customer_support_agent.telemetry import get_configured_langfuse_client, safe_observation, safe_update_observation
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

logger = logging.getLogger(__name__)


class TurnEvidence(TypedDict):
    """One source result produced during the current customer turn."""

    evidence_id: str
    source: EvidenceSource
    outcome: EvidenceOutcome
    payload: Any
    error_kind: NotRequired[str]
    order_number: NotRequired[str]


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
    pending_order_context: dict[str, Any] | None
    confirmed_order_selection: dict[str, Any] | None
    citations: list[dict]
    task_failures: dict[str, str]
    policy_draft: str
    conversation_draft: str
    planner_diagnostics: dict[str, Any]
    product_candidates: list[dict[str, Any]]
    product_reference_results: list[dict[str, Any]]
    semantic_resolution_started_ns: int


def create_graph(
    checkpointer: BaseCheckpointSaver | None = None,
    model=None,
    tools=None,
    product_catalog: ProductCatalogService | None = None,
):
    tools = tools if tools is not None else build_tools()
    model = model if model is not None else ChatOllama(
        model=OLLAMA_CHAT_MODEL,
        base_url=OLLAMA_BASE_URL,
        temperature=0,
        num_ctx=OLLAMA_NUM_CTX,
    )
    planner = _build_structured_planner(model)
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
                    response = model.invoke(
                        [policy_prompt, HumanMessage(content=user_message)],
                        reasoning=OLLAMA_RESPONSE_REASONING,
                    )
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
                response = model.invoke(
                    contextual + turn_messages,
                    reasoning=OLLAMA_RESPONSE_REASONING,
                )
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
            "the current message or clearly resolved from context. Current-message order, product, and ordinal references take precedence "
            "over saved selection context. Distinguish product identity from order recency: 'the shirt I ordered recently', "
            "'my recently purchased tee', and similar wording are product_description references; 'recently' describes when "
            "the product was ordered and does not mean the latest order. Use kind=latest only when the customer directly asks "
            "for the latest/most recent order by position, such as 'show my latest order'. When a product is named or described, "
            "extract those product words as product_description instead of converting an order-time modifier into latest. "
            "When one message asks for order details about two or more distinct products, return exactly one order_details intent "
            "with product_references as an array of the customer's separate product phrases (at least two); do not repeat the "
            "order_details intent and do not merge the phrases into one reference. Resolve each phrase independently in Python. "
            "Follow the order-reference fields exactly: ordinal requires kind=ordinal "
            "with ordinal_position as an integer from 1 through 100 and no value; latest uses kind=latest with no ordinal_position; "
            "explicit_order_number requires a valid ORD- value and no ordinal_position; product_description requires the customer's "
            "own product words as a non-empty value and no ordinal_position. Do not canonicalize the product or invent a SKU/product ID. "
            "product_name is accepted as a legacy alias. No order ID is embedded in a product reference. Never set ordinal_position for another kind; "
            "For order positions, return latest or ordinal_position exactly "
            "as requested; do not rank orders. Use product_name only when the customer names a product. Mark safe greetings, assistant-role "
            "questions, restricted internal-disclosure requests, and unrelated conversational questions as separate intents. Add "
            "restricted_disclosure alongside any independent intent, and include each restricted topic. A question about return eligibility "
            "or how the return process works is a read/guidance request, not a request to initiate a return. Only classify an explicit request "
            "to perform, submit, cancel, approve, reject, or change an order/return/refund as unsupported_write; preserve any independent "
            "read or conversational intents in the same message. For a request to show/list multiple orders, use one order_collection "
            "intent and set collection_quantity to the requested number from 1 through 10 (for example, latest three orders means 3). "
            "Do not represent a collection as one order_details intent or add a second order_details intent for the same collection. "
            "Use current_selection or previous_selection when the "
            "customer refers to saved selection context. If a follow-up continues a prior order request, include the same requested "
            "business intents and entity reference so Python can retrieve fresh current-turn evidence. Do not return an empty intent list.\n"
            f"Workflow context for reference resolution only: {json.dumps(context, ensure_ascii=False)}"
        ))
        planner_wall_start_ns = time.time_ns()
        planner_monotonic_start = time.perf_counter()
        try:
            output = planner.invoke([prompt, HumanMessage(content=user_message)])
        except (httpx.TransportError, ConnectionError, TimeoutError) as error:
            return _planner_exception_update(
                state, "model_connection", "model_invoke", planner_wall_start_ns, planner_monotonic_start, error
            )
        except ResponseError as error:
            return _planner_exception_update(
                state, "model_failure", "model_invoke", planner_wall_start_ns, planner_monotonic_start, error
            )
        except (ValidationError, OutputParserException) as error:
            return _planner_exception_update(
                state, "planner_invalid_output", "model_invoke", planner_wall_start_ns,
                planner_monotonic_start, error,
            )
        except Exception as error:
            return _planner_exception_update(
                state, "model_failure", "model_invoke", planner_wall_start_ns, planner_monotonic_start, error
            )

        planner_timing = _planner_timing_diagnostics(planner_wall_start_ns, planner_monotonic_start)
        planner_elapsed_ms = planner_timing["planner_monotonic_ms"]
        planner_diagnostics = _planner_diagnostics(output, planner_elapsed_ms)
        planner_diagnostics.update(planner_timing)
        planner_diagnostics["planner_num_predict"] = OLLAMA_PLANNER_NUM_PREDICT
        planner_diagnostics["planner_num_ctx"] = OLLAMA_NUM_CTX
        planner_diagnostics["planner_reasoning"] = OLLAMA_PLANNER_REASONING
        if isinstance(output, dict) and "raw" in output and "parsed" in output:
            if output.get("parsing_error") is not None or output.get("parsed") is None:
                planner_diagnostics["structured_parse_error"] = True
                planner_diagnostics["planner_failure_stage"] = "structured_output_parse"
                planner_diagnostics.update(_planner_raw_shape_diagnostics(output))
                planner_diagnostics.update(_planner_parse_error_diagnostics(output.get("parsing_error")))
                _log_planner_diagnostics("planner_structured_output_rejected", planner_diagnostics, logging.WARNING)
                return _planner_failure_update(state, "planner_invalid_output", planner_elapsed_ms,
                                               planner_diagnostics)
            output = output["parsed"]

        confirmed_selection = state.get("confirmed_order_selection")
        pending_order_context = state.get("pending_order_context") or {}
        if confirmed_selection and isinstance(output, PlannerSchema):
            # The API validated this selection against the persisted candidate set.
            output = output.model_copy(update={
                "intents": [
                    intent.model_copy(update={
                        "order_reference": PlannerSchema.OrderReference(kind="previous_selection"),
                    }) if intent.kind in {
                        "order_details", "order_status", "shipment_status", "eligibility", "refund_status",
                        "selection_explanation",
                    } else intent
                    for intent in output.intents
                ]
            })

        try:
            plan = plan_request(
                output,
                state.get("selected_order_number"),
                state.get("selected_order_source"),
                state.get("selection_provenance"),
            )
        except (ValidationError, ValueError, TypeError) as error:
            planner_diagnostics["planner_failure_stage"] = "plan_validation"
            planner_diagnostics["planner_error_type"] = type(error).__name__
            _log_planner_diagnostics("planner_plan_validation_failed", planner_diagnostics, logging.WARNING)
            return _planner_failure_update(state, "planner_invalid_output", planner_elapsed_ms,
                                           planner_diagnostics)
        except Exception as error:
            planner_diagnostics["planner_failure_stage"] = "plan_normalization"
            planner_diagnostics["planner_error_type"] = type(error).__name__
            _log_planner_diagnostics("planner_normalization_failed", planner_diagnostics, logging.ERROR)
            return _planner_failure_update(state, "internal_workflow", planner_elapsed_ms,
                                           planner_diagnostics)
        if confirmed_selection and pending_order_context:
            prior_tasks = pending_order_context.get("requested_tasks", [])
            if isinstance(prior_tasks, list):
                plan["requested_tasks"] = list(dict.fromkeys([*prior_tasks, *plan.get("requested_tasks", [])]))
                plan["requires_order"] = bool(set(plan["requested_tasks"]).intersection({
                    "order_details", "order_status", "shipment_status", "eligibility", "refund_status",
                }))
                plan["required_sources"] = list(dict.fromkeys([
                    *plan.get("required_sources", []),
                    *( ["get_order"] if plan["requires_order"] else [] ),
                    *( ["check_return_eligibility"] if "eligibility" in plan["requested_tasks"] else [] ),
                    *( ["retrieve_return_policy"] if {"policy", "next_steps"}.intersection(plan["requested_tasks"]) else [] ),
                ]))
            selected_number = confirmed_selection.get("order_number")
            if isinstance(selected_number, str):
                plan.update({
                    "reference_kind": "context",
                    "reference_value": selected_number,
                    "resolved_order_number": selected_number,
                    "resolution_status": "ready",
                })
            if pending_order_context.get("source") == "multi_product":
                references = pending_order_context.get("requested_product_references", [])
                original_results = pending_order_context.get("multi_product_results", [])
                reference_indexes = confirmed_selection.get("reference_indexes", [])
                selected_number = confirmed_selection.get("order_number")
                selected_candidates = []
                if isinstance(reference_indexes, list) and isinstance(original_results, list):
                    for reference_index in reference_indexes:
                        if not isinstance(reference_index, int) or not 0 <= reference_index < len(original_results):
                            continue
                        result = original_results[reference_index]
                        if not isinstance(result, dict):
                            continue
                        order = next((candidate for candidate in result.get("orders", [])
                                      if isinstance(candidate, dict) and candidate.get("orderNumber") == selected_number), None)
                        if order:
                            selected_candidates.append({"reference_index": reference_index, "order": order})
                plan.update({
                    "requested_tasks": list(dict.fromkeys([
                        *pending_order_context.get("requested_tasks", []), *plan.get("requested_tasks", []),
                    ])),
                    "requires_order": True,
                    "reference_kind": "products",
                    "requested_product_references": references,
                    "product_reference_requested": True,
                    "resolution_status": "needs_product_search",
                    "required_sources": [],
                    "confirmed_multi_product_choice": {
                        "order_number": selected_number,
                        "candidate_records": selected_candidates,
                    },
                })
        planner_diagnostics["planner_reference_kind"] = plan.get("reference_kind") or "none"
        planner_diagnostics["planner_resolution_status"] = plan.get("resolution_status") or "none"
        planner_diagnostics["planner_product_reference"] = plan.get("reference_kind") in {"product", "products"}
        is_slow_planner = planner_diagnostics.get("planner_wall_ms", 0) >= 10_000
        _log_planner_diagnostics(
            "planner_inference_slow" if is_slow_planner else "planner_inference_completed",
            planner_diagnostics,
            logging.WARNING if is_slow_planner else logging.INFO,
        )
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
        calls = [] if plan.get("resolution_status") == "needs_product_search" else build_planned_tool_calls(plan, user_message)
        updates: dict[str, Any] = {
            "request_plan": plan,
            "planner_diagnostics": planner_diagnostics,
            "turn_model_call_count": state.get("turn_model_call_count", 0) + 1,
        }
        if plan.get("reference_kind") in {"explicit", "latest", "ordinal", "product", "products", "unspecified"}:
            # Do not leak a saved selection into a new explicit/product/positional lookup.
            updates.update({
                "selected_order_number": None,
                "selected_order_source": None,
                "selection_provenance": None,
            })
        if plan.get("selection_provenance") and not state.get("selection_provenance"):
            updates["selection_provenance"] = plan["selection_provenance"]
        if plan.get("requires_order") and plan.get("resolution_status") == "ready":
            resolved_number = plan.get("resolved_order_number")
            if isinstance(resolved_number, str):
                current_provenance = state.get("selection_provenance")
                updates["selection_provenance"] = (
                    current_provenance if current_provenance and current_provenance.get("order_number") == resolved_number
                    else _selection_provenance(plan, resolved_number)
                )
                updates["selected_order_number"] = resolved_number
                updates["selected_order_source"] = "UI" if plan.get("reference_kind") == "ui" else "NATURAL_LANGUAGE"
        updates["confirmed_order_selection"] = None
        if confirmed_selection:
            updates["pending_order_context"] = None
        if calls:
            updates["messages"] = [AIMessage(content="", tool_calls=calls)]
        return updates

    def search_product_reference(state: AgentState):
        """Resolve customer product words to catalog SKUs before looking at orders."""
        plan = dict(state.get("request_plan") or {})
        if plan.get("reference_kind") == "products":
            multi_started_ns = time.perf_counter_ns()
            references = plan.get("requested_product_references", [])
            search_results: list[dict[str, Any]] = []
            for reference in references if isinstance(references, list) else []:
                candidates: list[dict[str, Any]] = []
                if product_catalog is None:
                    outcome = "PRODUCT_INDEX_UNAVAILABLE"
                else:
                    try:
                        candidates = product_catalog.search(reference)
                        outcome = "CANDIDATES" if candidates else "PRODUCT_NOT_FOUND"
                    except Exception as error:
                        outcome = "PRODUCT_INDEX_UNAVAILABLE"
                        logger.warning("multi_product_semantic_search_failed error_type=%s", type(error).__name__)
                search_results.append({"reference": reference, "candidates": candidates, "outcome": outcome})

            policy_sources = [source for source in plan.get("required_sources", [])
                              if source == "retrieve_return_policy"]
            has_candidates = any(item.get("candidates") for item in search_results)
            plan["required_sources"] = (["get_recent_orders"] if has_candidates else []) + policy_sources
            plan["resolution_status"] = "needs_product_orders" if has_candidates else "multi_product_ready"
            turn_messages = current_turn_messages(state)
            user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
            calls = build_planned_tool_calls(plan, user_message)
            result: dict[str, Any] = {
                "request_plan": plan,
                "product_reference_results": search_results,
                "semantic_resolution_started_ns": multi_started_ns,
                "task_failures": state.get("task_failures", {}),
                "messages": [AIMessage(content="", tool_calls=calls)] if calls else [],
            }
            if not has_candidates:
                plan["multi_product_results"] = [
                    {"reference": item["reference"], "outcome": item["outcome"], "orders": [],
                     "candidate_products": [], "matched_product_ids": []}
                    for item in search_results
                ]
                result["request_plan"] = plan
                _record_semantic_resolution(
                    outcome="MULTI_PRODUCT_READY",
                    duration_ms=(time.perf_counter_ns() - multi_started_ns) / 1_000_000,
                    product_candidate_count=0,
                    order_candidate_count=0,
                )
            return result

        query = plan.get("reference_value")
        started_ns = time.perf_counter_ns()
        candidates: list[dict[str, Any]] = []
        failure = None
        if product_catalog is None:
            failure = "product_index_unavailable"
        else:
            try:
                candidates = product_catalog.search(query)
            except Exception as error:
                failure = "product_index_unavailable"
                logger.warning("product_semantic_search_failed error_type=%s", type(error).__name__)

        plan["required_sources"] = [
            source for source in plan.get("required_sources", []) if source == "retrieve_return_policy"
        ]
        if failure:
            plan["resolution_status"] = "product_index_unavailable"
            task_failures = {**state.get("task_failures", {}), "product_resolution": "product_index"}
        elif not candidates:
            plan["resolution_status"] = "product_not_found"
            task_failures = state.get("task_failures", {})
        else:
            plan["resolution_status"] = "needs_product_orders"
            plan["required_sources"] = ["get_recent_orders", *plan["required_sources"]]
            task_failures = state.get("task_failures", {})

        turn_messages = current_turn_messages(state)
        user_message = next((item.content for item in reversed(turn_messages) if isinstance(item, HumanMessage)), "")
        calls = build_planned_tool_calls(plan, user_message)
        result: dict[str, Any] = {
            "request_plan": plan,
            "product_candidates": candidates,
            "semantic_resolution_started_ns": started_ns,
            "task_failures": task_failures,
            "messages": [AIMessage(content="", tool_calls=calls)] if calls else [],
        }
        if plan.get("resolution_status") != "needs_product_orders":
            _record_semantic_resolution(
                outcome=plan.get("resolution_status", "error"),
                duration_ms=(time.perf_counter_ns() - started_ns) / 1_000_000,
                product_candidate_count=len(candidates),
                order_candidate_count=0,
            )
        return result

    def resolve_planned_order(state: AgentState):
        plan = dict(state.get("request_plan") or {})
        if plan.get("resolution_status") == "needs_multi_product_details":
            details_by_number = {
                str(item.get("payload", {}).get("orderNumber", "")).upper(): item.get("payload")
                for item in state.get("turn_evidence", [])
                if item.get("source") == "get_order" and item.get("outcome") == "success"
                and isinstance(item.get("payload"), dict)
            }
            eligibility_by_number = {
                str(item.get("order_number", "")).upper(): item.get("payload")
                for item in state.get("turn_evidence", [])
                if item.get("source") == "check_return_eligibility" and item.get("order_number")
            }
            multi_results = plan.get("multi_product_results", [])
            task_failures = dict(state.get("task_failures", {}))
            for product_result in multi_results:
                if product_result.get("outcome") != "MATCHED":
                    continue
                refreshed = []
                for order in product_result.get("orders", []):
                    number = order.get("orderNumber") if isinstance(order, dict) else None
                    current = details_by_number.get(str(number).upper()) if number else None
                    if isinstance(current, dict):
                        current = dict(current)
                        eligibility = eligibility_by_number.get(str(number).upper())
                        if isinstance(eligibility, dict):
                            current["returnEligibility"] = eligibility
                        refreshed.append(current)
                    else:
                        product_result["outcome"] = "SOURCE_ERROR"
                        product_result["orders"] = []
                        task_failures["multi_product_order_details"] = "spring_api"
                        break
                else:
                    product_result["orders"] = refreshed
            plan["multi_product_results"] = multi_results
            plan["resolution_status"] = "multi_product_ready"
            pending, pending_context = _multi_product_pending_selection(
                multi_results,
                plan.get("requested_product_references", []),
                plan.get("requested_tasks", []),
            )
            _record_semantic_resolution(
                outcome="MULTI_PRODUCT_READY",
                duration_ms=_elapsed_ms(state.get("semantic_resolution_started_ns")),
                product_candidate_count=sum(len(item.get("candidate_products", [])) for item in multi_results),
                order_candidate_count=sum(len(item.get("orders", [])) for item in multi_results),
            )
            return {
                "request_plan": plan,
                "pending_order_candidates": pending,
                "pending_order_context": pending_context,
                "task_failures": task_failures,
                "needs_human_support": bool(task_failures.get("multi_product_order_details")),
            }

        if plan.get("resolution_status") == "needs_product_orders" and plan.get("reference_kind") == "products":
            started_ns = state.get("semantic_resolution_started_ns")
            recent_evidence = next((item for item in reversed(state.get("turn_evidence", []))
                                    if item.get("source") == "get_recent_orders"), None)
            search_results = state.get("product_reference_results", [])
            if recent_evidence is None or recent_evidence.get("outcome") != "success" \
                    or not isinstance(recent_evidence.get("payload"), list):
                results = [
                    {
                        "reference": item.get("reference"),
                        "outcome": "SOURCE_ERROR" if item.get("candidates") else item.get("outcome", "PRODUCT_NOT_FOUND"),
                        "orders": [],
                        "candidate_products": item.get("candidates", []),
                        "matched_product_ids": [],
                    }
                    for item in search_results
                ]
                plan.update({"multi_product_results": results, "resolution_status": "multi_product_ready"})
                failures = {**state.get("task_failures", {}), "order_resolution": "spring_api"}
                _record_semantic_resolution(
                    outcome="order_source_error",
                    duration_ms=_elapsed_ms(started_ns),
                    product_candidate_count=sum(len(item.get("candidates", [])) for item in search_results),
                    order_candidate_count=0,
                )
                return {"request_plan": plan, "task_failures": failures, "needs_human_support": True}

            records = recent_evidence["payload"]
            multi_results: list[dict[str, Any]] = []
            for search_result in search_results:
                candidates = search_result.get("candidates", [])
                search_outcome = search_result.get("outcome")
                if search_outcome != "CANDIDATES":
                    multi_results.append({
                        "reference": search_result.get("reference"),
                        "outcome": search_outcome,
                        "orders": [],
                        "candidate_products": candidates,
                        "matched_product_ids": [],
                    })
                    continue
                resolved = resolve_product_orders(
                    candidates, records, score_margin=PRODUCT_MATCH_SCORE_MARGIN
                )
                matched_ids = resolved.get("matched_product_ids", [])
                multi_results.append({
                    "reference": search_result.get("reference"),
                    "outcome": {
                        "MATCHED": "MATCHED",
                        "AMBIGUOUS_ORDERS": "AMBIGUOUS_ORDERS",
                        "AMBIGUOUS_PRODUCTS": "AMBIGUOUS_PRODUCTS",
                        "NOT_FOUND": "ORDER_NOT_FOUND",
                    }.get(resolved.get("outcome"), "SOURCE_ERROR"),
                    "orders": resolved.get("orders", []),
                    "candidate_products": [candidate for candidate in candidates
                                           if candidate.get("product_id") in matched_ids],
                    "matched_product_ids": matched_ids,
                })

            confirmed_choice = plan.get("confirmed_multi_product_choice") or {}
            for selected in confirmed_choice.get("candidate_records", []):
                index = selected.get("reference_index")
                if not isinstance(index, int) or not 0 <= index < len(multi_results):
                    continue
                order = selected.get("order")
                if not isinstance(order, dict) or order.get("orderNumber") != confirmed_choice.get("order_number"):
                    continue
                multi_results[index].update({
                    "outcome": "MATCHED",
                    "orders": [order],
                })

            unique_order_numbers = list(dict.fromkeys(
                order.get("orderNumber")
                for item in multi_results if item.get("outcome") == "MATCHED"
                for order in item.get("orders", [])
                if isinstance(order, dict) and isinstance(order.get("orderNumber"), str)
            ))
            plan["multi_product_results"] = multi_results
            if unique_order_numbers:
                plan.update({
                    "multi_product_order_numbers": unique_order_numbers,
                    "resolution_status": "needs_multi_product_details",
                    "required_sources": ["get_order", *(
                        ["check_return_eligibility"] if "eligibility" in plan.get("requested_tasks", []) else []
                    ), *(
                        ["retrieve_return_policy"]
                        if {"policy", "next_steps"}.intersection(plan.get("requested_tasks", [])) else []
                    )],
                })
                attempted = {item.get("source") for item in state.get("turn_evidence", [])}
                calls = build_planned_tool_calls(plan, "", attempted)
                return {
                    "request_plan": plan,
                    "messages": [AIMessage(content="", tool_calls=calls)] if calls else [],
                }

            plan["resolution_status"] = "multi_product_ready"
            pending, pending_context = _multi_product_pending_selection(
                multi_results,
                plan.get("requested_product_references", []),
                plan.get("requested_tasks", []),
            )
            _record_semantic_resolution(
                outcome="MULTI_PRODUCT_READY",
                duration_ms=_elapsed_ms(started_ns),
                product_candidate_count=sum(len(item.get("candidate_products", [])) for item in multi_results),
                order_candidate_count=sum(len(item.get("orders", [])) for item in multi_results),
            )
            return {"request_plan": plan, "pending_order_candidates": pending,
                    "pending_order_context": pending_context}

        if plan.get("resolution_status") == "needs_product_orders":
            started_ns = state.get("semantic_resolution_started_ns")
            recent_evidence = next((item for item in reversed(state.get("turn_evidence", []))
                                    if item.get("source") == "get_recent_orders"), None)
            if recent_evidence is None or recent_evidence.get("outcome") != "success":
                plan["resolution_status"] = "source_error"
                failures = {**state.get("task_failures", {}), "order_resolution": "spring_api"}
                _record_semantic_resolution(
                    outcome="order_source_error", duration_ms=_elapsed_ms(started_ns),
                    product_candidate_count=len(state.get("product_candidates", [])), order_candidate_count=0,
                )
                return {"request_plan": plan, "task_failures": failures, "needs_human_support": True}
            records = recent_evidence.get("payload")
            if not isinstance(records, list):
                plan["resolution_status"] = "source_error"
                failures = {**state.get("task_failures", {}), "order_resolution": "spring_api"}
                _record_semantic_resolution(
                    outcome="invalid_order_source", duration_ms=_elapsed_ms(started_ns),
                    product_candidate_count=len(state.get("product_candidates", [])), order_candidate_count=0,
                )
                return {"request_plan": plan, "task_failures": failures, "needs_human_support": True}

            resolution_started = time.perf_counter()
            with safe_observation(
                get_configured_langfuse_client(), name="semantic-order-resolution", as_type="span"
            ) as observation:
                resolved = resolve_product_orders(
                    state.get("product_candidates", []), records, score_margin=PRODUCT_MATCH_SCORE_MARGIN
                )
                safe_update_observation(observation, output={
                    "outcome": resolved["outcome"],
                    "durationMs": round((time.perf_counter() - resolution_started) * 1000, 1),
                    "productCandidateCount": len(state.get("product_candidates", [])),
                    "recentOrderCount": len(records),
                    "matchingOrderCount": len(resolved.get("orders", [])),
                    "matchedProductCount": len(resolved.get("matched_product_ids", [])),
                })

            outcome = resolved.get("outcome")
            if plan.get("collection_requested") and outcome in {"MATCHED", "AMBIGUOUS_ORDERS"}:
                collection = resolved.get("orders", [])[:plan.get("requested_order_count", 3)]
                plan.update({
                    "resolved_order_collection": collection,
                    "available_order_count": len(collection),
                    "resolution_status": "collection_ready" if collection else "product_order_not_found",
                    "required_sources": [],
                })
                _record_semantic_resolution(
                    outcome="COLLECTION_READY" if collection else "NOT_FOUND",
                    duration_ms=_elapsed_ms(started_ns),
                    product_candidate_count=len(state.get("product_candidates", [])),
                    order_candidate_count=len(collection),
                )
                return {"request_plan": plan, "pending_order_candidates": [], "pending_order_context": None}
            if outcome == "MATCHED":
                order = resolved["orders"][0]
                order_number = order.get("orderNumber") if isinstance(order, dict) else None
                product = order.get("product") if isinstance(order, dict) else None
                product_name = product.get("name") if isinstance(product, dict) else None
                if not isinstance(order_number, str) or not re.fullmatch(r"ORD-[A-Z0-9][A-Z0-9-]*", order_number, re.I):
                    plan["resolution_status"] = "source_error"
                    _record_semantic_resolution(
                        outcome="invalid_order_record", duration_ms=_elapsed_ms(started_ns),
                        product_candidate_count=len(state.get("product_candidates", [])),
                        order_candidate_count=len(resolved.get("orders", [])),
                    )
                    return {"request_plan": plan, "needs_human_support": True}
                plan.update({
                    "resolution_status": "ready",
                    "resolved_order_number": order_number,
                    "matched_product_name": product_name,
                    "required_sources": [
                        "get_order",
                        *( ["check_return_eligibility"] if "eligibility" in plan.get("requested_tasks", []) else [] ),
                        *( ["retrieve_return_policy"] if {"policy", "next_steps"}.intersection(plan.get("requested_tasks", [])) else [] ),
                    ],
                })
                attempted = {item.get("source") for item in state.get("turn_evidence", [])}
                calls = build_planned_tool_calls(plan, "", attempted)
                provenance = _selection_provenance(plan, order_number)
                if isinstance(product_name, str):
                    provenance["product_name"] = product_name
                _record_semantic_resolution(
                    outcome="MATCHED", duration_ms=_elapsed_ms(started_ns),
                    product_candidate_count=len(state.get("product_candidates", [])),
                    order_candidate_count=1,
                )
                return {
                    "request_plan": plan,
                    "selected_order_number": order_number,
                    "selected_order_source": "NATURAL_LANGUAGE",
                    "selection_provenance": provenance,
                    "pending_order_candidates": [],
                    "pending_order_context": None,
                    "messages": [AIMessage(content="", tool_calls=calls)] if calls else [],
                }
            if outcome == "AMBIGUOUS_PRODUCTS":
                plan["resolution_status"] = "product_ambiguous"
                _record_semantic_resolution(
                    outcome="AMBIGUOUS_PRODUCTS", duration_ms=_elapsed_ms(started_ns),
                    product_candidate_count=len(state.get("product_candidates", [])),
                    order_candidate_count=len(resolved.get("orders", [])),
                )
                return {"request_plan": plan, "pending_order_candidates": [], "pending_order_context": None}
            if outcome == "AMBIGUOUS_ORDERS":
                plan["resolution_status"] = "awaiting_selection"
                pending = resolved.get("orders", [])
                _record_semantic_resolution(
                    outcome="AMBIGUOUS", duration_ms=_elapsed_ms(started_ns),
                    product_candidate_count=len(state.get("product_candidates", [])),
                    order_candidate_count=len(pending),
                )
                return {
                    "request_plan": plan,
                    "pending_order_candidates": pending,
                    "pending_order_context": {
                        "source": "product",
                        "reference_kind": "product",
                        "matched_product_ids": resolved.get("matched_product_ids", []),
                        "product_candidates": [
                            {key: item.get(key) for key in ("product_id", "name", "score")}
                            for item in state.get("product_candidates", []) if isinstance(item, dict)
                        ],
                        "requested_tasks": plan.get("requested_tasks", []),
                    },
                }

            plan["resolution_status"] = "product_order_not_found"
            _record_semantic_resolution(
                outcome="NOT_FOUND", duration_ms=_elapsed_ms(started_ns),
                product_candidate_count=len(state.get("product_candidates", [])),
                order_candidate_count=0,
            )
            return {"request_plan": plan, "pending_order_candidates": [], "pending_order_context": None}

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
        if resolved_plan.get("resolution_status") == "collection_ready":
            return {
                "request_plan": resolved_plan,
                "pending_order_candidates": [],
                "pending_order_context": None,
                "selected_order_number": None,
                "selected_order_source": None,
                "selection_provenance": None,
            }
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
            current_provenance = state.get("selection_provenance")
            provenance = (
                current_provenance if current_provenance and current_provenance.get("order_number") == order_number
                else _selection_provenance(resolved_plan, order_number)
            )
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
        pending_context = state.get("pending_order_context")
        if candidates and not isinstance(pending_context, dict):
            pending_context = {
                "source": "recent_orders",
                "reference_kind": plan.get("reference_kind", "unspecified"),
                "requested_tasks": plan.get("requested_tasks", []),
            }
        return {
            "request_plan": resolved_plan,
            "pending_order_candidates": candidates,
            "pending_order_context": pending_context if candidates else None,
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
    builder.add_node("search_product_reference", search_product_reference)
    builder.add_edge(START, "plan_request")
    builder.add_conditional_edges(
        "plan_request", route_planned_request,
        {"tools": "tools", "assistant": "assistant", "assemble": "assemble_response",
         "product_search": "search_product_reference", "end": END},
    )
    builder.add_conditional_edges(
        "search_product_reference", route,
        {"tools": "tools", "assemble": "assemble_response"},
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


def _planner_failure_update(
    state: AgentState, failure: str, duration_ms: float = 0, diagnostics: dict[str, Any] | None = None
) -> dict:
    safe_diagnostics = dict(diagnostics or {})
    safe_diagnostics.setdefault("planner_client_ms", round(duration_ms, 1))
    return {
        "request_plan": {"requested_tasks": [], "required_sources": []},
        "planner_diagnostics": safe_diagnostics,
        "task_failures": {**state.get("task_failures", {}), "planner": failure},
        "turn_model_call_count": state.get("turn_model_call_count", 0) + 1,
    }


def _build_structured_planner(model):
    """Build the JSON-Schema planner on the shared model with planner-only options.

    ChatOllama.with_structured_output binds the format schema internally but does
    not expose generation options. Bind the schema and planner settings together
    on the existing model before applying the same Pydantic raw/parsed wrapper.
    """
    schema = PlannerSchema.model_json_schema()
    planner_model = model.bind(
        format=schema,
        options=_planner_generation_options(model),
        reasoning=OLLAMA_PLANNER_REASONING,
        ls_structured_output_format={"kwargs": {"method": "json_schema"}, "schema": PlannerSchema},
    )
    parser = PydanticOutputParser(pydantic_object=PlannerSchema)
    parser_assign = RunnablePassthrough.assign(parsed=itemgetter("raw") | parser, parsing_error=lambda _: None)
    parser_fallback = parser_assign.with_fallbacks(
        [RunnablePassthrough.assign(parsed=lambda _: None)], exception_key="parsing_error"
    )
    return RunnableMap(raw=planner_model) | parser_fallback


def _planner_generation_options(model) -> dict[str, Any]:
    option_names = (
        "mirostat", "mirostat_eta", "mirostat_tau", "num_ctx", "num_gpu", "num_thread",
        "repeat_last_n", "repeat_penalty", "temperature", "seed", "stop", "tfs_z", "top_k", "top_p",
    )
    options = {
        name: value for name in option_names
        if (value := getattr(model, name, None)) is not None
    }
    options["num_predict"] = OLLAMA_PLANNER_NUM_PREDICT
    return options


def _planner_exception_update(
    state: AgentState,
    failure: str,
    failure_stage: str,
    wall_start_ns: int,
    monotonic_start: float,
    error: Exception,
) -> dict:
    diagnostics = _planner_timing_diagnostics(wall_start_ns, monotonic_start)
    diagnostics["planner_failure_stage"] = failure_stage
    diagnostics["planner_error_type"] = type(error).__name__
    status_code = getattr(error, "status_code", None)
    if isinstance(status_code, int):
        diagnostics["planner_error_status_code"] = status_code
    _log_planner_diagnostics("planner_inference_failed", diagnostics, logging.WARNING)
    return _planner_failure_update(
        state, failure, diagnostics["planner_monotonic_ms"], diagnostics
    )


def _planner_timing_diagnostics(wall_start_ns: int, monotonic_start: float) -> dict[str, Any]:
    wall_end_ns = time.time_ns()
    monotonic_end = time.perf_counter()
    return {
        "planner_wall_start_utc": _utc_timestamp(wall_start_ns),
        "planner_wall_end_utc": _utc_timestamp(wall_end_ns),
        "planner_wall_ms": round((wall_end_ns - wall_start_ns) / 1_000_000, 1),
        "planner_monotonic_ms": round((monotonic_end - monotonic_start) * 1000, 1),
    }


def _utc_timestamp(epoch_ns: int) -> str:
    value = datetime.fromtimestamp(epoch_ns / 1_000_000_000, tz=timezone.utc)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _planner_raw_shape_diagnostics(output: object) -> dict[str, Any]:
    """Describe planner output shape without logging its text or reasoning content."""
    raw = output.get("raw") if isinstance(output, dict) else None
    content = getattr(raw, "content", None)
    additional_kwargs = getattr(raw, "additional_kwargs", None)
    additional_kwargs = additional_kwargs if isinstance(additional_kwargs, dict) else {}
    reasoning_content = additional_kwargs.get("reasoning_content")
    if isinstance(content, list):
        text_parts = [part.get("text", "") for part in content if isinstance(part, dict)]
        if text_parts and all(isinstance(part, str) for part in text_parts):
            content = "\n".join(text_parts)
    result: dict[str, Any] = {
        "planner_raw_message_type": type(raw).__name__ if raw is not None else None,
        "planner_raw_content_type": type(content).__name__ if content is not None else "NoneType",
    }
    if isinstance(content, str):
        visible, think_chars, think_open_count, think_close_count = _remove_think_blocks(content)
        stripped = visible.strip()
        result.update({
            "planner_raw_content_chars": len(content),
            "planner_think_open_count": think_open_count,
            "planner_think_close_count": think_close_count,
            "planner_think_text_chars": think_chars,
            "planner_visible_content_chars": len(visible),
            "planner_visible_starts_with_object": stripped.startswith("{"),
            "planner_visible_ends_with_object": stripped.endswith("}"),
            "planner_visible_has_markdown_fence": "```" in visible,
        })
        if stripped.startswith("{"):
            result.update(_planner_visible_json_diagnostics(stripped))
    if isinstance(reasoning_content, str):
        result["planner_reasoning_channel_chars"] = len(reasoning_content)
    return result


def _planner_visible_json_diagnostics(content: str) -> dict[str, Any]:
    candidate = content
    if candidate.startswith("```"):
        first_newline = candidate.find("\n")
        if first_newline >= 0:
            candidate = candidate[first_newline + 1:]
        if candidate.rstrip().endswith("```"):
            candidate = candidate.rstrip()[:-3].rstrip()
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as error:
        return {
            "planner_visible_json_syntax_valid": False,
            "planner_visible_json_error": error.msg[:120],
            "planner_visible_json_error_position": error.pos,
        }
    result: dict[str, Any] = {"planner_visible_json_syntax_valid": True}
    try:
        PlannerSchema.model_validate(value)
        result["planner_visible_schema_valid"] = True
    except ValidationError as error:
        result.update({
            "planner_visible_schema_valid": False,
            **_planner_schema_error_summary(error),
        })
    return result


def _remove_think_blocks(content: str) -> tuple[str, int, int, int]:
    pieces: list[str] = []
    cursor = 0
    think_chars = 0
    open_count = 0
    close_count = 0
    while True:
        start = content.find("<think>", cursor)
        if start < 0:
            pieces.append(content[cursor:])
            break
        pieces.append(content[cursor:start])
        open_count += 1
        body_start = start + len("<think>")
        end = content.find("</think>", body_start)
        if end < 0:
            think_chars += len(content) - body_start
            break
        think_chars += end - body_start
        close_count += 1
        cursor = end + len("</think>")
    return "".join(pieces), think_chars, open_count, close_count


def _planner_parse_error_diagnostics(error: object) -> dict[str, Any]:
    if error is None:
        return {"planner_parse_error_type": "missing"}
    result: dict[str, Any] = {"planner_parse_error_type": type(error).__name__}
    cause = getattr(error, "__cause__", None)
    if cause is not None:
        result["planner_parse_cause_type"] = type(cause).__name__
    json_error = cause if isinstance(cause, json.JSONDecodeError) else error
    if isinstance(json_error, json.JSONDecodeError):
        result["planner_parse_error_reason"] = json_error.msg[:120]
        result["planner_parse_error_position"] = json_error.pos
    validation_error = cause if isinstance(cause, ValidationError) else error
    if isinstance(validation_error, ValidationError):
        result.update(_planner_schema_error_summary(validation_error))
    return result


def _planner_schema_error_summary(error: ValidationError) -> dict[str, Any]:
    issues = error.errors(include_input=False, include_url=False)
    return {
        "planner_schema_error_count": len(issues),
        "planner_schema_error_types": [str(item.get("type", "unknown"))[:80] for item in issues[:8]],
        "planner_schema_error_messages": [str(item.get("msg", "unknown"))[:160] for item in issues[:8]],
        "planner_schema_error_locations": [
            _safe_schema_error_location(item.get("loc", ())) for item in issues[:8]
        ],
    }


def _safe_schema_error_location(location: object) -> list[str | int]:
    allowed_fields = {
        "intents", "kind", "order_reference", "value", "ordinal_position", "collection_quantity",
        "restricted_topics",
    }
    if not isinstance(location, (list, tuple)):
        return []
    return [
        part if isinstance(part, int) else str(part) if part in allowed_fields else "unrecognized_field"
        for part in location
    ]


def _log_planner_diagnostics(event: str, diagnostics: dict[str, Any], level: int) -> None:
    logger.log(level, "%s %s", event, json.dumps(diagnostics, sort_keys=True))


def _planner_diagnostics(output: object, client_duration_ms: float) -> dict[str, Any]:
    """Extract safe timing/token counters from ChatOllama without retaining prompts or completions."""
    raw = output.get("raw") if isinstance(output, dict) else None
    metadata = getattr(raw, "response_metadata", None)
    metadata = metadata if isinstance(metadata, dict) else {}
    usage = getattr(raw, "usage_metadata", None)
    usage = usage if isinstance(usage, dict) else {}
    result: dict[str, Any] = {"planner_client_ms": round(client_duration_ms, 1)}
    duration_fields = {
        "ollama_total_duration_ms": "total_duration",
        "ollama_load_duration_ms": "load_duration",
        "ollama_prompt_eval_duration_ms": "prompt_eval_duration",
        "ollama_eval_duration_ms": "eval_duration",
    }
    for result_key, metadata_key in duration_fields.items():
        value = metadata.get(metadata_key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            result[result_key] = round(value / 1_000_000, 1)
    prompt_tokens = metadata.get("prompt_eval_count", usage.get("input_tokens"))
    generated_tokens = metadata.get("eval_count", usage.get("output_tokens"))
    if isinstance(prompt_tokens, int) and not isinstance(prompt_tokens, bool) and prompt_tokens >= 0:
        result["prompt_tokens"] = prompt_tokens
    if isinstance(generated_tokens, int) and not isinstance(generated_tokens, bool) and generated_tokens >= 0:
        result["generated_tokens"] = generated_tokens
    eval_duration = metadata.get("eval_duration")
    if isinstance(generated_tokens, int) and isinstance(eval_duration, (int, float)) and eval_duration > 0:
        result["generation_tokens_per_second"] = round(generated_tokens * 1_000_000_000 / eval_duration, 2)
    done_reason = metadata.get("done_reason")
    if isinstance(done_reason, str):
        result["done_reason"] = done_reason[:40]
    return result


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


def _multi_product_pending_selection(
    results: list[dict[str, Any]], references: list[str], requested_tasks: list[str]
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    candidates: list[dict[str, Any]] = []
    candidate_indexes: dict[str, list[int]] = {}
    by_order_number: dict[str, dict[str, Any]] = {}
    for index, result in enumerate(results):
        if result.get("outcome") != "AMBIGUOUS_ORDERS":
            continue
        for order in result.get("orders", []):
            order_number = order.get("orderNumber") if isinstance(order, dict) else None
            if not isinstance(order_number, str) or not re.fullmatch(r"ORD-[A-Z0-9][A-Z0-9-]*", order_number, re.I):
                continue
            normalized = order_number.upper()
            by_order_number.setdefault(normalized, order)
            candidate_indexes.setdefault(normalized, []).append(index)
    candidates.extend(by_order_number.values())
    if not candidates:
        return [], None
    context = {
        "source": "multi_product",
        "reference_kind": "products",
        "requested_tasks": requested_tasks,
        "requested_product_references": references,
        "multi_product_results": results,
        "candidate_reference_indexes": candidate_indexes,
    }
    return candidates, context


def build_planned_tool_calls(
    plan: RequestPlan, user_message: str, attempted_sources: set[str] | None = None
) -> list[dict]:
    calls = []
    order_number = plan.get("resolved_order_number")
    for source in plan.get("required_sources", []):
        if attempted_sources and source in attempted_sources:
            continue
        if source == "get_recent_orders":
            if plan.get("collection_requested") and plan.get("reference_kind") != "product":
                limit = plan.get("requested_order_count", 3)
            else:
                limit = 10 if plan.get("reference_kind") in {"product", "products", "ordinal"} else 3
            args = {"limit": limit}
        elif source in {"get_order", "check_return_eligibility"} \
                and plan.get("reference_kind") == "products" \
                and plan.get("resolution_status") == "needs_multi_product_details":
            order_numbers = plan.get("multi_product_order_numbers", [])
            for requested_number in dict.fromkeys(order_numbers if isinstance(order_numbers, list) else []):
                if not isinstance(requested_number, str):
                    continue
                calls.append({
                    "name": source,
                    "args": {"orderNumber": requested_number},
                    "id": str(uuid4()),
                    "type": "tool_call",
                })
            continue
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


def route_planned_request(state: AgentState) -> Literal["tools", "assistant", "assemble", "product_search", "end"]:
    plan = state.get("request_plan") or {}
    if plan.get("resolution_status") == "needs_product_search":
        return "product_search"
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


def _elapsed_ms(started_ns: object) -> float:
    if not isinstance(started_ns, int):
        return 0.0
    return round((time.perf_counter_ns() - started_ns) / 1_000_000, 1)


def _record_semantic_resolution(
    *, outcome: str, duration_ms: float, product_candidate_count: int, order_candidate_count: int
) -> None:
    with safe_observation(
        get_configured_langfuse_client(), name="semantic-resolution-total", as_type="span"
    ) as observation:
        safe_update_observation(observation, output={
            "outcome": outcome,
            "durationMs": round(duration_ms, 1),
            "productCandidateCount": product_candidate_count,
            "orderCandidateCount": order_candidate_count,
        })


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
    call_order_numbers: dict[str, str] = {}

    for index, message in enumerate(state.get("messages", [])[start:], start):
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                call_id = call.get("id")
                args = call.get("args")
                number = args.get("orderNumber") if isinstance(args, dict) else None
                if isinstance(call_id, str) and isinstance(number, str):
                    call_order_numbers[call_id] = number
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
        order_number = call_order_numbers.get(evidence_id)
        if order_number:
            item["order_number"] = order_number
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
    """Resolve only one order number or ordinal choice from persisted candidates."""
    matches = [item.get("orderNumber", "") for item in candidates if item.get("orderNumber", "") and re.search(rf"\b{re.escape(item['orderNumber'])}\b", message, re.I)]
    if len(matches) == 1:
        return matches[0]
    if matches:
        return None
    ordinal_words = {
        "first": 1, "1st": 1,
        "second": 2, "2nd": 2,
        "third": 3, "3rd": 3,
        "fourth": 4, "4th": 4,
        "fifth": 5, "5th": 5,
        "sixth": 6, "6th": 6,
        "seventh": 7, "7th": 7,
        "eighth": 8, "8th": 8,
        "ninth": 9, "9th": 9,
        "tenth": 10, "10th": 10,
    }
    found = {number for word, number in ordinal_words.items()
             if re.search(rf"\b(?:{re.escape(word)})\b", message, re.I)}
    explicit_option = re.search(r"\b(?:option|choice|order)\s+(\d{1,2})\b", message, re.I)
    if explicit_option:
        found.add(int(explicit_option.group(1)))
    if len(found) != 1:
        return None
    position = next(iter(found)) - 1
    if 0 <= position < len(candidates):
        selected = candidates[position].get("orderNumber")
        return selected if isinstance(selected, str) else None
    return None
