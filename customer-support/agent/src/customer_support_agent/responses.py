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
    return next((item.get("error_kind") for item in reversed(evidence)
                 if item.get("source") == source and item.get("outcome") == "error"), None)


def _missing_order_text(plan: RequestPlan, evidence: list[dict], subject: str) -> str:
    kind = _source_error_kind(evidence, "get_order")
    order_number = plan.get("resolved_order_number")
    if kind == "not_found":
        return f"I couldn't find Order {order_number} in the available order records." if order_number \
            else "I couldn't find that order in the available order records."
    if kind == "unavailable":
        return f"I couldn't retrieve current order {subject}. Please try again or contact customer support."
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
) -> tuple[str, bool]:
    """Compose recognized business facts from source payloads and policy text from retrieved chunks."""
    tasks = plan.get("requested_tasks", [])
    parts: list[str] = []
    needs_human_support = False
    order_tasks = {"order_details", "order_status", "shipment_status", "refund_status"}
    order: dict[str, Any] | None = None
    if any(task in tasks for task in order_tasks):
        source_result = latest_evidence(evidence, "get_order")
        payload = source_result.get("payload") if source_result else None
        if isinstance(payload, dict):
            order = payload
        else:
            needs_human_support = True

    if "order_status" in tasks:
        order_number = order.get("orderNumber") if order else None
        status = order.get("status") if order else None
        if order_number and isinstance(status, str):
            parts.append(f"Order {order_number} is currently {status.replace('_', ' ').lower()}.")
        else:
            parts.append(_missing_order_text(plan, evidence, "status"))
            needs_human_support = True

    if "order_details" in tasks:
        if not order:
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

    if "shipment_status" in tasks:
        order_number = order.get("orderNumber") if order else None
        shipment = order.get("shipment") if order and isinstance(order.get("shipment"), dict) else None
        if not order:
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

    if "refund_status" in tasks:
        if not order:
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

    if "eligibility" in tasks:
        eligibility_result = latest_evidence(evidence, "check_return_eligibility")
        payload = eligibility_result.get("payload") if eligibility_result else None
        if not isinstance(payload, dict) or not isinstance(payload.get("eligible"), bool):
            kind = _source_error_kind(evidence, "check_return_eligibility")
            if kind == "not_found":
                order_number = plan.get("resolved_order_number")
                parts.append(f"I couldn't find Order {order_number} in the available order records." if order_number
                             else "I couldn't find that order in the available order records.")
            else:
                parts.append("I couldn't verify return eligibility right now. Please try again or contact customer support.")
            needs_human_support = True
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

    if "policy" in tasks:
        chunks = policy_chunks(evidence)
        if not chunks:
            error_kind = _source_error_kind(evidence, "retrieve_return_policy")
            if error_kind in {"stale_policy_index", "policy_not_indexed"}:
                parts.append("I couldn't access current return policy information. Please contact customer support for help.")
            elif source_failed(evidence, "retrieve_return_policy"):
                parts.append("I couldn't retrieve the current return policy information. Please try again or contact customer support.")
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
            if "eligibility" in tasks and isinstance(eligibility_payload, dict) \
                    and isinstance(eligibility_payload.get("eligible"), bool) \
                    and _policy_conflicts_with_eligibility(policy_answer, chunks, eligibility_payload):
                parts.append(
                    "The retrieved policy wording and the current return eligibility result appear inconsistent. "
                    "I have kept the eligibility result for this order. Please contact customer support to review it."
                )
                needs_human_support = True
            else:
                parts.append(policy_answer)

    return "\n\n".join(part for part in parts if part), needs_human_support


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
