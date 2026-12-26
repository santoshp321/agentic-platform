from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from customer_support_agent.request_planning import RequestPlan


def latest_evidence(evidence: list[dict], source: str) -> dict | None:
    return next((item for item in reversed(evidence)
                 if item.get("source") == source and item.get("outcome") == "success"), None)


def source_failed(evidence: list[dict], source: str) -> bool:
    return any(item.get("source") == source and item.get("outcome") == "error" for item in evidence)


def _source_error_kind(evidence: list[dict], source: str) -> str | None:
    for item in reversed(evidence):
        if item.get("source") != source or item.get("outcome") != "error":
            continue
        kind = item.get("error_kind")
        if isinstance(kind, str):
            return kind
        payload = item.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("sourceError"), str):
            return payload["sourceError"]
    return None


def _missing_order_text(plan: RequestPlan, evidence: list[dict], subject: str) -> str:
    kind = _source_error_kind(evidence, "get_order")
    order_number = plan.get("resolved_order_number")
    if kind == "not_found":
        return f"I couldn't find Order {order_number} in the available order records." if order_number \
            else "I couldn't find that order in the available order records."
    if kind == "unavailable":
        return f"I couldn't retrieve current order {subject}. Please try again or contact customer support."
    if kind in {"spring_api_unavailable", "spring_api_failure"}:
        return f"I couldn't retrieve current order {subject} from the order service. Please try again or contact customer support."
    return _order_limitation(subject)


def policy_chunks(evidence: list[dict]) -> list[dict]:
    result = latest_evidence(evidence, "retrieve_return_policy")
    payload = result.get("payload") if result else None
    chunks = payload.get("chunks") if isinstance(payload, dict) else None
    if not isinstance(chunks, list):
        return []
    return [item for item in chunks if isinstance(item, dict) and isinstance(item.get("text"), str)
            and item["text"].strip() and isinstance(item.get("sectionTitle"), str)]


def compose_planned_response(
    plan: RequestPlan,
    evidence: list[dict],
    request_text: str,
    policy_draft: str = "",
    conversation_draft: str = "",
    selection_provenance: dict | None = None,
    task_failures: dict[str, str] | None = None,
) -> tuple[str, bool]:
    """Compose each recognized intent from its own current-turn evidence or safe response."""
    tasks = plan.get("requested_tasks", [])
    task_failures = task_failures or {}
    selection_provenance = selection_provenance or plan.get("selection_provenance") or {}
    parts: list[str] = []
    needs_human_support = False
    order_tasks = {"order_details", "order_status", "shipment_status", "refund_status"}
    collection_requested = bool(plan.get("collection_requested"))
    multi_product_requested = (
        plan.get("reference_kind") == "products"
        and isinstance(plan.get("multi_product_results"), list)
    )
    order: dict[str, Any] | None = None
    if not collection_requested and not multi_product_requested and any(task in tasks for task in order_tasks):
        source_result = latest_evidence(evidence, "get_order")
        payload = source_result.get("payload") if source_result else None
        if isinstance(payload, dict):
            order = payload
        else:
            needs_human_support = True

    resolution_status = plan.get("resolution_status")
    unresolved_order = resolution_status in {
        "needs_recent_orders", "no_orders", "position_unavailable", "awaiting_selection", "no_match", "source_error",
        "needs_product_search", "product_not_found", "product_order_not_found", "product_index_unavailable", "product_ambiguous",
    }
    if collection_requested:
        unresolved_order = True
    if resolution_status in {"product_not_found", "product_order_not_found", "product_ambiguous"}:
        needs_human_support = False
    if collection_requested:
        if resolution_status == "collection_ready":
            collection = plan.get("resolved_order_collection", [])
            requested = plan.get("requested_order_count", 3)
            if not collection:
                parts.append("I couldn't find any recent orders in the available order history.")
            else:
                if len(collection) < requested:
                    parts.append(f"You asked for {requested} recent orders; I found {len(collection)} available:")
                elif plan.get("reference_kind") == "product":
                    parts.append(f"Here are the latest {len(collection)} matching recent orders:")
                else:
                    parts.append(f"Here are your latest {len(collection)} orders:")
                lines = [_format_collection_order(item) for item in collection]
                parts.extend(line for line in lines if line)
        else:
            parts.append(_order_resolution_message(plan, evidence))
            needs_human_support = resolution_status in {"source_error", "product_index_unavailable"}
    if multi_product_requested:
        multi_parts, multi_needs_support = _multi_product_response(plan, tasks)
        parts.extend(multi_parts)
        needs_human_support = needs_human_support or multi_needs_support
    if not collection_requested and not multi_product_requested and unresolved_order and order_tasks.intersection(tasks):
        resume_no_match = (
            "order_context_followup" in tasks
            and plan.get("followup_previous_reference")
            and resolution_status == "no_match"
        )
        if not resume_no_match:
            parts.append(_order_resolution_message(plan, evidence))
        needs_human_support = needs_human_support or resolution_status in {"source_error", "product_index_unavailable"}

    if not collection_requested and not multi_product_requested and "order_status" in tasks:
        order_number = order.get("orderNumber") if order else None
        status = order.get("status") if order else None
        if unresolved_order:
            pass
        elif order_number and isinstance(status, str):
            parts.append(f"Order {order_number} is currently {status.replace('_', ' ').lower()}.")
        else:
            parts.append(_missing_order_text(plan, evidence, "status"))
            needs_human_support = True

    if not collection_requested and not multi_product_requested and "order_details" in tasks:
        if unresolved_order:
            pass
        elif not order:
            parts.append(_missing_order_text(plan, evidence, "details"))
            needs_human_support = True
        else:
            details = []
            order_number = order.get("orderNumber")
            product = order.get("product") if isinstance(order.get("product"), dict) else {}
            product_name = product.get("name")
            if order_number:
                details.append(f"Order {order_number}")
            if isinstance(product_name, str):
                details.append(f"product: {product_name}")
            quantity = order.get("quantity")
            if isinstance(quantity, int):
                details.append(f"quantity: {quantity}")
            status = order.get("status")
            if isinstance(status, str):
                details.append(f"status: {status.replace('_', ' ').lower()}")
            if details:
                parts.append("; ".join(details) + ".")
            else:
                parts.append(_order_limitation("details"))
                needs_human_support = True

    if not collection_requested and not multi_product_requested and "shipment_status" in tasks:
        order_number = order.get("orderNumber") if order else None
        shipment = order.get("shipment") if order and isinstance(order.get("shipment"), dict) else None
        if unresolved_order:
            pass
        elif not order:
            parts.append(_missing_order_text(plan, evidence, "shipment status"))
            needs_human_support = True
        elif shipment is None:
            parts.append(f"No shipment is recorded for Order {order_number}.")
        elif isinstance(shipment.get("status"), str):
            sentence = f"Shipment status for Order {order_number}: {shipment['status'].replace('_', ' ').lower()}."
            delivered_at = shipment.get("deliveredAt")
            if isinstance(delivered_at, str) and re.search(r"\bwhen\b|\bdate\b|\bdelivered\s+on\b", request_text, re.I):
                sentence += f" Delivery date: {delivered_at}."
            parts.append(sentence)
        else:
            parts.append(_order_limitation("shipment status"))
            needs_human_support = True

    if not collection_requested and not multi_product_requested and "refund_status" in tasks:
        if unresolved_order:
            pass
        elif not order:
            parts.append(_missing_order_text(plan, evidence, "refund status"))
            needs_human_support = True
        elif "returnRequest" not in order:
            parts.append(_order_limitation("refund status"))
            needs_human_support = True
        else:
            order_number = order.get("orderNumber")
            return_request = order.get("returnRequest")
            refund = return_request.get("refund") if isinstance(return_request, dict) else None
            if not isinstance(refund, dict) or not isinstance(refund.get("status"), str):
                parts.append(f"No refund status is recorded for Order {order_number}.")
            else:
                parts.append(f"Refund status for Order {order_number}: {refund['status'].replace('_', ' ').lower()}.")

    if "eligibility" in tasks and not multi_product_requested:
        if collection_requested:
            parts.append("I can check return eligibility for one specific order. Please choose an order number from the list.")
            needs_human_support = False
            eligibility_result = None
            payload = None
        else:
            eligibility_result = latest_evidence(evidence, "check_return_eligibility")
            payload = eligibility_result.get("payload") if eligibility_result else None
        if not isinstance(payload, dict) or not isinstance(payload.get("eligible"), bool):
            kind = _source_error_kind(evidence, "check_return_eligibility")
            if kind == "not_found":
                order_number = plan.get("resolved_order_number")
                parts.append(f"I couldn't find Order {order_number} in the available order records." if order_number
                             else "I couldn't find that order in the available order records.")
            elif unresolved_order:
                pass
            else:
                parts.append("I couldn't verify return eligibility right now. Please try again or contact customer support.")
            needs_human_support = needs_human_support or not unresolved_order
        else:
            order_number = order.get("orderNumber") if order else plan.get("resolved_order_number")
            verdict = "eligible" if payload["eligible"] else "not eligible"
            sentence = f"Return eligibility for Order {order_number}: {verdict}." if order_number else f"Return eligibility: {verdict}."
            message = payload.get("message")
            if isinstance(message, str) and message.strip():
                sentence += f" {message.strip()}"
            deadline = payload.get("deadline")
            if isinstance(deadline, str) and deadline:
                sentence += f" Deadline: {deadline}."
            parts.append(sentence)

    if {"policy", "next_steps"}.intersection(tasks):
        chunks = policy_chunks(evidence)
        if not chunks:
            error_kind = _source_error_kind(evidence, "retrieve_return_policy")
            if error_kind in {"stale_policy_index", "policy_not_indexed"}:
                parts.append("I couldn't access current return policy information. Please contact customer support for help.")
            elif source_failed(evidence, "retrieve_return_policy"):
                parts.append("I couldn't retrieve the current return-process guidance from the policy source. Any order and eligibility information above is still available. Please try again or contact customer support.")
            elif latest_evidence(evidence, "retrieve_return_policy"):
                parts.append("I couldn't find relevant text in the current return policy information. Please contact customer support for help.")
            else:
                parts.append("I couldn't verify the current return policy information. Please contact customer support for help.")
            needs_human_support = True
        else:
            policy_answer = validate_policy_draft(policy_draft, chunks, request_text)
            if not policy_answer:
                policy_answer = extractive_policy_answer(chunks[0])
            eligibility_result = latest_evidence(evidence, "check_return_eligibility")
            eligibility_payload = eligibility_result.get("payload") if eligibility_result else None
            if not multi_product_requested and "eligibility" in tasks and isinstance(eligibility_payload, dict) \
                    and isinstance(eligibility_payload.get("eligible"), bool) \
                    and _policy_conflicts_with_eligibility(policy_answer, chunks, eligibility_payload):
                parts.append(
                    "The retrieved policy wording and the current return eligibility result appear inconsistent. "
                    "I have kept the eligibility result for this order. Please contact customer support to review it."
                )
                needs_human_support = True
            else:
                parts.append(policy_answer)

    if "selection_explanation" in tasks:
        explanation = _selection_explanation(plan, selection_provenance)
        parts.append(explanation)
        if "selection_explanation" in task_failures:
            parts.append("I couldn't verify the current order-list position. Please try again or contact customer support.")
            needs_human_support = True

    if "order_context_followup" in tasks:
        if plan.get("followup_order_number") or selection_provenance.get("order_number"):
            parts.append(
                "You're right—you've already told me which order you mean. I have the order selection saved, "
                "so I don't need anything else from you to identify it."
            )
        elif plan.get("followup_previous_reference") and plan.get("resolution_status") == "source_error":
            parts.append(
                "I understand you're referring to the order you mentioned earlier, but I couldn't check it just now. "
                "Please try again or contact customer support."
            )
        elif plan.get("followup_previous_reference") and plan.get("resolution_status") == "no_match":
            parts.append(
                "I understand you're referring to the product you mentioned earlier, but I couldn't match it to the "
                "recent orders available here. Please send its order number or the exact product name shown in your order history."
            )
        elif plan.get("followup_previous_reference") and plan.get("resolution_status") == "awaiting_selection":
            parts.append("I found multiple matching orders. Please choose the matching order from the list above.")
        else:
            parts.append(
                "I haven't resolved which order you mean yet. Please send its order number or the exact product name "
                "shown in your order history, and I can check its details and return eligibility."
            )

    if "greeting" in tasks:
        parts.append("Hi! I'm here and ready to help. What can I help you with?")

    if "assistant_profile" in tasks:
        parts.append("I'm an AI customer-support assistant for this app. I don't have a personal hometown or country of origin, but I can help with orders and returns.")

    if "restricted_disclosure" in tasks:
        topics = set(plan.get("restricted_topics", []))
        if topics.intersection({"owner", "model", "hosting", "infrastructure", "instructions", "internal_tools", "secrets", "document_metadata"}):
            parts.append("I can describe my role as an AI customer-support assistant, but I can't provide or verify private owner, model, hosting, or internal setup details.")
        else:
            parts.append("I can't provide that internal information. I can still help with orders and return questions.")

    if "conversation" in tasks:
        if conversation_draft:
            guarded, conversation_needs_support = guard_generated_response(conversation_draft, evidence)
            parts.append(guarded)
            needs_human_support = needs_human_support or conversation_needs_support
        elif task_failures.get("conversation") == "model_connection":
            parts.append("I'm here to help with orders and returns. What can I help you with?")
        elif task_failures.get("conversation"):
            parts.append("I'm having trouble answering that just now. I can still help with an order or return question.")
            needs_human_support = True

    if "unsupported_write" in tasks:
        parts.append(
            "I can't initiate or submit a return, or create, cancel, approve, reject, or change an order, return, or refund. "
            "I can still help with order details, return eligibility, and return-process guidance."
        )

    return "\n\n".join(part for part in parts if part), needs_human_support


def _multi_product_response(plan: RequestPlan, tasks: list[str]) -> tuple[list[str], bool]:
    """Render each requested product independently, retaining partial supported results."""
    parts: list[str] = []
    needs_human_support = False
    results = plan.get("multi_product_results", [])
    for item in results:
        if not isinstance(item, dict):
            continue
        reference = item.get("reference")
        label = f'For “{reference}”: ' if isinstance(reference, str) and reference else "For that product: "
        outcome = item.get("outcome")
        if outcome == "MATCHED":
            orders = item.get("orders", [])
            if not isinstance(orders, list) or not orders:
                parts.append(label + "I couldn't retrieve verified order details.")
                needs_human_support = True
                continue
            for order in orders:
                if not isinstance(order, dict):
                    continue
                details: list[str] = []
                number = order.get("orderNumber")
                product = order.get("product") if isinstance(order.get("product"), dict) else {}
                if isinstance(number, str):
                    details.append(f"Order {number}")
                if isinstance(product.get("name"), str):
                    details.append(f"product: {product['name']}")
                quantity = order.get("quantity")
                if isinstance(quantity, int):
                    details.append(f"quantity: {quantity}")
                status = order.get("status")
                if isinstance(status, str):
                    details.append(f"status: {status.replace('_', ' ').lower()}")
                if details:
                    parts.append(label + "; ".join(details) + ".")
                else:
                    parts.append(label + "I couldn't retrieve verified order details.")
                    needs_human_support = True
                if "eligibility" in tasks:
                    eligibility = order.get("returnEligibility")
                    if isinstance(eligibility, dict) and isinstance(eligibility.get("eligible"), bool):
                        verdict = "eligible" if eligibility["eligible"] else "not eligible"
                        sentence = f"Return eligibility for Order {number}: {verdict}." if number else f"Return eligibility: {verdict}."
                        message = eligibility.get("message")
                        if isinstance(message, str) and message.strip():
                            sentence += f" {message.strip()}"
                        deadline = eligibility.get("deadline")
                        if isinstance(deadline, str) and deadline:
                            sentence += f" Deadline: {deadline}."
                        parts.append(sentence)
                    else:
                        parts.append(f"I couldn't verify return eligibility for Order {number or ''}. Please try again or contact customer support.")
                        needs_human_support = True
                if "shipment_status" in tasks:
                    shipment = order.get("shipment")
                    if isinstance(shipment, dict) and isinstance(shipment.get("status"), str):
                        parts.append(f"Shipment status for Order {number}: {shipment['status'].replace('_', ' ').lower()}.")
                    else:
                        parts.append(f"No shipment is recorded for Order {number}." if number else "No shipment is recorded for that order.")
                if "refund_status" in tasks:
                    request = order.get("returnRequest")
                    refund = request.get("refund") if isinstance(request, dict) else None
                    if isinstance(refund, dict) and isinstance(refund.get("status"), str):
                        parts.append(f"Refund status for Order {number}: {refund['status'].replace('_', ' ').lower()}.")
                    else:
                        parts.append(f"No refund status is recorded for Order {number}." if number else "No refund status is recorded for that order.")
        elif outcome == "AMBIGUOUS_ORDERS":
            parts.append(label + "I found multiple matching orders:")
            for order in item.get("orders", []):
                if isinstance(order, dict) and isinstance(order.get("orderNumber"), str):
                    product = order.get("product") if isinstance(order.get("product"), dict) else {}
                    product_name = product.get("name")
                    suffix = f" ({product_name})" if isinstance(product_name, str) else ""
                    parts.append(f"- Order {order['orderNumber']}{suffix}")
            parts.append("Please choose an order number for this product reference.")
        elif outcome == "AMBIGUOUS_PRODUCTS":
            parts.append(label + "I found multiple similarly relevant catalog products. Please clarify which product you mean.")
        elif outcome == "PRODUCT_NOT_FOUND":
            parts.append(label + "I couldn't find a sufficiently close product in the current catalog.")
        elif outcome == "ORDER_NOT_FOUND":
            parts.append(
                label + "I found a catalog product, but no matching order in the ten most recent orders available here. "
                "That doesn't confirm you have never ordered it."
            )
        elif outcome == "PRODUCT_INDEX_UNAVAILABLE":
            parts.append(label + "Product search is unavailable or still syncing. Please try again shortly.")
            needs_human_support = True
        else:
            parts.append(label + "I couldn't verify the matching order right now. Please try again or contact customer support.")
            needs_human_support = True
    return parts, needs_human_support


def _format_collection_order(order: Any) -> str:
    if not isinstance(order, dict):
        return ""
    details: list[str] = []
    order_number = order.get("orderNumber")
    if isinstance(order_number, str):
        details.append(f"Order {order_number}")
    product = order.get("product") if isinstance(order.get("product"), dict) else {}
    if isinstance(product.get("name"), str):
        details.append(f"product: {product['name']}")
    quantity = order.get("quantity")
    if isinstance(quantity, int):
        details.append(f"quantity: {quantity}")
    status = order.get("status")
    if isinstance(status, str):
        details.append(f"status: {status.replace('_', ' ').lower()}")
    return "- " + "; ".join(details) + "." if details else ""


def _order_resolution_message(plan: RequestPlan, evidence: list[dict]) -> str:
    status = plan.get("resolution_status")
    if status == "product_not_found":
        return "I couldn't find a sufficiently close product match in the current catalog. Please try the product's name or describe it another way."
    if status == "product_order_not_found":
        return (
            "I found a possible catalog product, but no matching order in the ten most recent orders available here. "
            "That doesn't confirm you have never ordered it. Please provide the order number or check your full order history."
        )
    if status == "product_ambiguous":
        return "I found multiple similarly relevant products in the catalog. Which product name did you mean?"
    if status == "product_index_unavailable":
        return "I can't safely match that product right now because the product search index is unavailable or still syncing. Please try again shortly or contact customer support."
    if status == "source_error":
        kind = _source_error_kind(evidence, "get_recent_orders")
        if kind in {"spring_api_unavailable", "spring_api_failure", "unavailable"}:
            return "I couldn't retrieve recent orders from the order service. Please try again or contact customer support."
        return "I couldn't resolve the requested order from the available order information. Please try again or contact customer support."
    if status == "no_orders":
        return "I couldn't find any recent orders in the available order history."
    if status == "position_unavailable":
        position = plan.get("ordinal_position")
        return f"I couldn't resolve the {position}{_ordinal_suffix(position)} order because it isn't in the returned recent-order list." if position else "I couldn't resolve that order position from the returned recent-order list."
    if status == "no_match":
        if plan.get("reference_kind") == "explanation":
            return "I couldn't find that order in the current recent-order list, so I can't verify its selection position."
        return "I couldn't match that product to the recent orders available here. Which order did you mean?"
    if status == "awaiting_selection":
        return "I found more than one matching order. Please choose one from the recent-order list."
    return "I couldn't resolve the requested order from the available recent-order information. Please try again or contact customer support."


def _selection_explanation(plan: RequestPlan, provenance: dict) -> str:
    selected = plan.get("explanation_order_number") or provenance.get("order_number")
    source = provenance.get("source")
    kind = provenance.get("reference_kind")
    requested_position = provenance.get("ordinal_position")
    current_position = plan.get("explanation_backend_position")
    expected_order = plan.get("expected_order_number")

    if source == "ui":
        reason = f"I used {selected}, the order selected in the UI." if selected else "I used the order selected in the UI."
    elif kind == "ordinal" and isinstance(requested_position, int):
        reason = f"I interpreted your request as the {requested_position}{_ordinal_suffix(requested_position)} latest order."
    elif source == "product":
        reason = "I matched the requested product name against the recent orders returned by the order service."
    elif source == "explicit" or kind == "explicit":
        reason = f"I used the order number you provided{f' ({selected})' if selected else ''}."
    elif isinstance(current_position, int):
        reason = f"The current recent-order response places {selected} at position {current_position}. I can't verify that this was the basis of the earlier selection."
    else:
        reason = "I don't have enough saved selection context to verify the earlier selection basis."

    if isinstance(requested_position, int) and isinstance(current_position, int) and current_position != requested_position:
        correction = f" The current list places {selected} at position {current_position}, not position {requested_position}."
        if expected_order:
            correction += f" Its position {requested_position} entry is {expected_order}; the earlier selection was incorrect."
        else:
            correction += " The earlier selection was incorrect."
        reason += correction
    elif isinstance(requested_position, int) and isinstance(current_position, int):
        reason += f" The current recent-order list also places {selected} at position {current_position}."
    return reason


def _ordinal_suffix(position: int | None) -> str:
    if position is None:
        return "th"
    if position % 100 in {11, 12, 13}:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(position % 10, "th")


def guard_generated_response(answer: str, evidence: list[dict]) -> tuple[str, bool]:
    """Suppress concrete claims in unplanned LLM replies that lack current-turn support."""
    text = answer.strip()
    if not text:
        return "I couldn't produce a supported response. Please contact customer support.", True
    if _has_raw_markdown_or_json(text) or _contains_internal_metadata(text):
        return "I couldn't provide a supported plain-text answer. Please contact customer support for help.", True

    order_evidence = [item for item in evidence if item.get("source") in {"get_order", "get_recent_orders"}]
    order_text = _normalized_evidence_text(order_evidence)
    if any(order_id.lower() not in order_text for order_id in re.findall(r"\bORD-[A-Z0-9][A-Z0-9-]*\b", text, re.I)):
        return _unsupported_order_fallback(text), True
    product_claims = re.findall(
        r"\b(?:you\s+(?:ordered|bought|purchased)|your\s+(?:product|item)\s+is|product\s+(?:name\s+)?is)\s+(?:the\s+)?([A-Z][\w-]*(?:\s+[A-Z][\w-]*){0,3})",
        text,
        re.I,
    )
    if any(product.lower() not in order_text for product in product_claims):
        return _unsupported_order_fallback(text), True
    address_claims = re.findall(
        r"\b\d{1,5}\s+[A-Z][\w.]+(?:\s+[A-Z][\w.]+){0,4}\s+(?:Street|St|Road|Rd|Avenue|Ave|Boulevard|Blvd|Lane|Ln)\b[^\n,.]*",
        text,
        re.I,
    )
    if any(address.lower() not in order_text for address in address_claims):
        return _unsupported_order_fallback(text), True
    for date_value in re.findall(r"\b20\d{2}-\d{2}-\d{2}\b", text):
        if date_value.lower() not in order_text:
            return _unsupported_order_fallback(text), True
    for amount in re.findall(r"(?<!\w)(?:\$|USD\s*)\d+(?:\.\d{1,2})?\b", text, re.I):
        if not _amount_supported(amount, order_evidence):
            return _unsupported_order_fallback(text), True

    refund_status_claims = re.findall(
        r"\brefund\b.{0,40}\b(pending|success|successful|failed|approved|rejected|processed)\b",
        text.lower().replace("_", " "), re.I,
    )
    if refund_status_claims:
        order_result = latest_evidence(evidence, "get_order")
        payload = order_result.get("payload") if order_result else None
        request = payload.get("returnRequest") if isinstance(payload, dict) else None
        refund = request.get("refund") if isinstance(request, dict) else None
        recorded_status = refund.get("status") if isinstance(refund, dict) else None
        if not isinstance(recorded_status, str):
            return "I couldn't verify the refund status from current order information. Please try again or contact customer support.", True
        normalized_recorded = recorded_status.lower().replace("refund_", "").replace("_", " ")
        if any(claim.lower() not in {normalized_recorded, "successful" if normalized_recorded == "success" else normalized_recorded}
               for claim in refund_status_claims):
            return "I couldn't verify the refund status from current order information. Please try again or contact customer support.", True

    statuses = (
        "delivery failed", "refund pending", "refund success", "refund failed", "in progress",
        "shipped", "delivered", "cancelled", "canceled", "failed", "approved", "rejected",
    )
    normalized_text = text.lower().replace("_", " ")
    for status in statuses:
        if re.search(rf"\b{re.escape(status)}\b", normalized_text, re.I) and not _status_supported(text, status, order_evidence):
            return _unsupported_order_fallback(text), True

    current_eligibility_claim = bool(
        re.search(r"\beligib\w*\b", text, re.I)
        and re.search(r"\bORD-[A-Z0-9][A-Z0-9-]*\b|\b(?:your|this|that|the)\s+(?:order|item|product)\b", text, re.I)
    )
    if current_eligibility_claim:
        authoritative = latest_evidence(evidence, "check_return_eligibility")
        payload = authoritative.get("payload") if authoritative else None
        if not isinstance(payload, dict) or not isinstance(payload.get("eligible"), bool):
            return "I couldn't verify return eligibility right now. Please try again or contact customer support.", True
        claims_ineligible = bool(re.search(r"\b(?:not eligible|ineligible|cannot be returned|can't be returned)\b", text, re.I))
        if claims_ineligible == payload["eligible"]:
            return "I couldn't verify return eligibility from the available current-turn evidence. Please contact customer support.", True

    policy_claim = bool(re.search(r"\b(?:return\s+window|return\s+policy|refund\s+within|may\s+be\s+returned|can\s+be\s+returned|\d+\s+days?)\b", text, re.I))
    if policy_claim:
        chunks = policy_chunks(evidence)
        if not chunks:
            return "I couldn't find relevant text in the current return policy information. Please contact customer support for help.", True
        quoted = _quoted_text(text)
        if any(not any(item in chunk["text"] for chunk in chunks) for item in quoted):
            return extractive_policy_answer(chunks[0]), True
        policy_evidence = [item for item in evidence if item.get("source") == "retrieve_return_policy"]
        policy_text = _normalized_evidence_text(policy_evidence)
        if any(day for day in re.findall(r"\b\d+\s+days?\b", text, re.I)
               if day.lower() not in policy_text):
            return extractive_policy_answer(chunks[0]), True

    return text, False


def validate_policy_draft(draft: str, chunks: list[dict], request_text: str) -> str:
    text = draft.strip()
    if not text or _has_raw_markdown_or_json(text) or _contains_internal_metadata(text):
        return ""
    source_texts = [item["text"] for item in chunks]
    quoted = _quoted_text(text)
    if any(not any(quote in source for source in source_texts) for quote in quoted):
        return ""
    if _explicit_quote_requested(request_text) and not any(quote in source for quote in quoted for source in source_texts):
        return ""
    return text


def extractive_policy_answer(chunk: dict) -> str:
    title = chunk.get("sectionTitle")
    text = chunk.get("text")
    if not isinstance(title, str) or not isinstance(text, str) or not text.strip():
        return "I couldn't provide a policy answer from the retrieved information. Please contact customer support."
    return f'From {title}: “{text.strip()}”'


def _order_limitation(subject: str) -> str:
    return f"I couldn't verify the {subject} from the available order information. Please try again or contact customer support."


def _explicit_quote_requested(text: str) -> bool:
    return bool(re.search(r"\b(?:quote|quotation|exact\s+wording|word\s+for\s+word)\b", text, re.I))


def _quoted_text(text: str) -> list[str]:
    patterns = (r'"([^"\n]+)"', r"“([^”\n]+)”", r"‘([^’\n]+)’")
    return [match for pattern in patterns for match in re.findall(pattern, text)]


def _has_raw_markdown_or_json(text: str) -> bool:
    return bool(
        "**" in text or "```" in text or "`" in text
        or re.search(r"(^|\n)\s*#{1,6}\s", text)
        or re.search(r"\[[^\]]+\]\([^)]+\)", text)
        or text.lstrip().startswith(("{", "["))
    )


def _contains_internal_metadata(text: str) -> bool:
    return bool(
        re.search(
            r"\b(?:documentHash|sourcePath|chunkId|LangGraph|Langfuse|retrieve_return_policy|get_order|"
            r"get_recent_orders|check_return_eligibility|system\s+prompt|hidden\s+instructions?|internal\s+apis?|"
            r"credentials?|secrets?|api\s+key)\b",
            text,
            re.I,
        )
        or re.search(r"\b[a-f0-9]{32,64}\b", text, re.I)
    )


def _policy_conflicts_with_eligibility(policy_answer: str, chunks: list[dict], eligibility: dict) -> bool:
    answer_says_ineligible = bool(re.search(r"\b(?:your|this|that|the)\s+(?:order|item|product)\b.{0,60}\b(?:not eligible|ineligible|cannot be returned|can't be returned)\b", policy_answer, re.I))
    answer_says_eligible = bool(re.search(r"\b(?:your|this|that|the)\s+(?:order|item|product)\b.{0,60}\b(?:eligible|returnable|can be returned)\b", policy_answer, re.I)) and not answer_says_ineligible
    if answer_says_eligible and not eligibility["eligible"]:
        return True
    if answer_says_ineligible and eligibility["eligible"]:
        return True

    reason = eligibility.get("reasonCode")
    combined_policy = " ".join(item["text"] for item in chunks)
    if not eligibility["eligible"] and reason == "FINAL_SALE":
        return bool(re.search(
            r"\bfinal[- ]sale\b.{0,80}\b(?:eligible|returnable|may be returned|can be returned)\b",
            combined_policy,
            re.I,
        ))
    return False


def _normalized_evidence_text(evidence: list[dict | None]) -> str:
    import json

    successful = [item for item in evidence if isinstance(item, dict) and item.get("outcome") == "success"]
    return json.dumps(successful, ensure_ascii=False, sort_keys=True).lower().replace("_", " ")


def _amount_supported(amount: str, evidence: list[dict]) -> bool:
    try:
        asserted = Decimal(re.sub(r"[^\d.]", "", amount))
        values: list[str] = []
        for item in evidence:
            _collect_amount_values(item.get("payload"), values)
        recorded = [Decimal(value) for value in values]
        return asserted in recorded
    except InvalidOperation:
        return False


def _collect_amount_values(value: Any, found: list[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if "price" in key.lower():
                raw = str(child)
                found.extend(re.findall(r"\d+(?:\.\d+)?", raw))
            else:
                _collect_amount_values(child, found)
    elif isinstance(value, list):
        for child in value:
            _collect_amount_values(child, found)


def _status_supported(answer: str, asserted_status: str, evidence: list[dict]) -> bool:
    asserted = asserted_status.lower().replace("_", " ")
    matching_fields = []
    if re.search(r"\brefund\b", answer, re.I):
        matching_fields = ["refund"]
        asserted = asserted.removeprefix("refund ")
    elif re.search(r"\b(?:shipment|shipping|package|delivery|tracking)\b", answer, re.I):
        matching_fields = ["shipment"]
    elif re.search(r"\breturn\b", answer, re.I):
        matching_fields = ["return"]
    elif re.search(r"\b(?:order|purchase)\b", answer, re.I):
        matching_fields = ["order"]

    recorded: set[str] = set()
    for item in evidence:
        payload = item.get("payload")
        if not isinstance(payload, dict):
            continue
        if isinstance(payload.get("status"), str):
            recorded.add(payload["status"].lower().replace("_", " "))
        shipment = payload.get("shipment")
        if isinstance(shipment, dict) and isinstance(shipment.get("status"), str):
            recorded.add(shipment["status"].lower().replace("_", " "))
        if isinstance(payload.get("returnStatus"), str):
            recorded.add(payload["returnStatus"].lower().replace("_", " "))
        if isinstance(payload.get("refundStatus"), str):
            recorded.add(payload["refundStatus"].lower().replace("_", " "))
        return_request = payload.get("returnRequest")
        if isinstance(return_request, dict):
            if isinstance(return_request.get("status"), str):
                recorded.add(return_request["status"].lower().replace("_", " "))
            refund = return_request.get("refund")
            if isinstance(refund, dict) and isinstance(refund.get("status"), str):
                recorded.add(refund["status"].lower().replace("_", " "))

    if not matching_fields:
        return any(asserted in status for status in recorded)
    for item in evidence:
        payload = item.get("payload")
        if not isinstance(payload, dict):
            continue
        if "order" in matching_fields and isinstance(payload.get("status"), str):
            if payload["status"].lower().replace("_", " ") == asserted:
                return True
        if "shipment" in matching_fields:
            shipment = payload.get("shipment")
            if isinstance(shipment, dict) and isinstance(shipment.get("status"), str) \
                    and shipment["status"].lower().replace("_", " ") == asserted:
                return True
        if "return" in matching_fields:
            return_request = payload.get("returnRequest")
            if isinstance(payload.get("returnStatus"), str) \
                    and payload["returnStatus"].lower().replace("_", " ") == asserted:
                return True
            if isinstance(return_request, dict) and isinstance(return_request.get("status"), str) \
                    and return_request["status"].lower().replace("_", " ") == asserted:
                return True
        if "refund" in matching_fields:
            return_request = payload.get("returnRequest")
            if isinstance(payload.get("refundStatus"), str) \
                    and payload["refundStatus"].lower().replace("refund_", "").replace("_", " ") == asserted:
                return True
            refund = return_request.get("refund") if isinstance(return_request, dict) else None
            if isinstance(refund, dict) and isinstance(refund.get("status"), str) \
                    and refund["status"].lower().replace("refund_", "").replace("_", " ") == asserted:
                return True
    return False


def _unsupported_order_fallback(answer: str) -> str:
    if re.search(r"\brefund\b", answer, re.I):
        return "I couldn't verify the refund status from current order information. Please try again or contact customer support."
    if re.search(r"\beligib", answer, re.I):
        return "I couldn't verify return eligibility right now. Please try again or contact customer support."
    return "I couldn't verify those order details from current information. Please try again or contact customer support."
