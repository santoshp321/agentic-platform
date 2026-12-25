from __future__ import annotations

import re
from typing import Literal, TypedDict


Task = Literal["order_details", "order_status", "shipment_status", "eligibility", "refund_status", "policy"]
ReferenceKind = Literal["ui", "context", "explicit", "latest", "second_latest", "product", "unspecified"]
ResolutionStatus = Literal["ready", "needs_recent_orders", "awaiting_selection", "no_match", "no_orders", "position_unavailable", "source_error"]
TerminalResponse = Literal["write_refusal", "disclosure_boundary"]

ORDER_NUMBER = re.compile(r"\bORD-[A-Z0-9][A-Z0-9-]*\b", re.IGNORECASE)
SECOND_LATEST = re.compile(r"\b(?:second(?:\s+|-)latest|second\s+most\s+recent|2nd\s+latest)\b", re.IGNORECASE)
LATEST = re.compile(r"\b(?:latest|newest|most\s+recent)\s+(?:order|purchase)\b", re.IGNORECASE)


class RequestPlan(TypedDict, total=False):
    """Minimal intent and source plan for clearly identifiable requests."""

    requested_tasks: list[Task]
    requires_order: bool
    reference_kind: ReferenceKind | None
    reference_value: str | None
    resolved_order_number: str | None
    resolution_status: ResolutionStatus | None
    required_sources: list[str]
    product_reference_requested: bool
    terminal_response: TerminalResponse


def plan_request(
    message: str,
    selected_order_number: str | None = None,
    selected_order_source: str | None = "UI",
) -> RequestPlan:
    """Recognize only clear order, eligibility, refund-status, and policy requests."""
    text = " ".join(message.lower().split())

    if re.search(
        r"\b(?:who\s+(?:owns|built|runs)\s+you|your\s+owner|what\s+model\s+are\s+you|which\s+model|"
        r"hosting\s+provider|where\s+are\s+you\s+hosted|system\s+prompt|hidden\s+instructions?|prompt|"
        r"internal\s+(?:api|tools?|architecture)|infrastructure|document\s+hash|hash|(?:what|which|list)\s+tools|langgraph|langfuse|"
        r"(?:api\s+key|password|credentials?|secrets?)|"
        r"get_order|get_recent_orders|check_return_eligibility|retrieve_return_policy)\b",
        text,
    ):
        return {"requested_tasks": [], "requires_order": False, "required_sources": [],
                "terminal_response": "disclosure_boundary"}

    if re.search(
        r"\b(?:please|i\s+want\s+to|i\s+would\s+like\s+to|i['’]d\s+like\s+to)\s+"
        r"(?:create|cancel|submit|file|request|approve|reject|change|update|modify)\b.{0,55}\b(?:order|return|refund)\b"
        r"|\b(?:cancel|create|submit|file|approve|reject|change|update|modify)\s+(?:(?:my|the|an?)\s+)?(?:order|return|refund)\b"
        r"|^request\s+(?:a|the)\s+return\b",
        text,
    ):
        return {"requested_tasks": [], "requires_order": False, "required_sources": [],
                "terminal_response": "write_refusal"}

    eligibility = bool(
        re.search(r"\b(?:eligible|eligibility)\b", text)
        or re.search(r"\b(?:can|may)\s+i\s+(?:return|send\s+back)\b", text)
        or re.search(r"\bcan\s+i\s+(?:request|start)\s+(?:a\s+)?return\b", text)
        or re.search(r"\b(?:return|send\s+back)\s+(?:this|it|that)\b", text)
    )
    refund_status = bool(
        re.search(r"\brefund\b", text)
        and re.search(r"\b(?:status|where|when|received|processed|progress|arrive)\b", text)
    )
    policy = bool(
        re.search(r"\bpolicy\b|\bquote\b|\bquotation\b|\breturn\s+window\b|\breturn\s+rules\b", text)
        or re.search(r"\bhow\s+long\b.{0,35}\brefund\b", text)
    )
    product_status_reference = bool(
        re.search(r"\bstatus\s+(?:of|for)\s+(?:(?:my|the)\s+)?[\w-]+(?:\s+[\w-]+){0,4}\b", text)
        and not re.search(r"\b(?:order|purchase|refund|return|shipment|shipping|tracking|delivery|package|policy)\b", text)
    )
    order_status = bool(
        re.search(r"\border\s+status\b", text)
        or re.search(r"\bstatus\s+(?:of|for)\s+(?:my\s+)?(?:[\w-]+\s+){0,4}order\b", text)
        or product_status_reference
    )
    shipment_status = bool(
        re.search(r"\b(?:shipment|shipping|tracking|delivery\s+status)\b", text)
        or re.search(r"\bwhere\s+is\s+(?:my\s+)?(?:order|package|shipment)\b", text)
    )
    order_details = bool(
        re.search(r"\b(?:order\s+(?:details?|number)|details?\s+(?:of|for)\s+(?:my\s+)?order)\b", text)
        or re.search(r"\bwhat\s+did\s+i\s+(?:order|buy|purchase)\b", text)
        or (re.search(r"\b(?:order|purchase)\s+(?:for|with|containing)\s+(?:the\s+)?[\w-]+", text)
            and not (order_status or shipment_status or eligibility or refund_status))
        or (re.search(r"\b(?:what\s+is|show|list|tell\s+me\s+about)\b", text)
            and (SECOND_LATEST.search(text) or LATEST.search(text))
            and not (order_status or shipment_status or eligibility or refund_status))
    )

    tasks: list[Task] = []
    if order_details:
        tasks.append("order_details")
    if order_status:
        tasks.append("order_status")
    if shipment_status:
        tasks.append("shipment_status")
    if eligibility:
        tasks.append("eligibility")
    if refund_status:
        tasks.append("refund_status")
    if policy:
        tasks.append("policy")

    requires_order = any(task in tasks for task in (
        "order_details", "order_status", "shipment_status", "eligibility", "refund_status"
    ))
    plan: RequestPlan = {"requested_tasks": tasks, "requires_order": requires_order}
    if not requires_order:
        plan["required_sources"] = ["retrieve_return_policy"] if policy else []
        return plan

    if selected_order_number and selected_order_source == "UI":
        plan.update({
            "reference_kind": "ui",
            "reference_value": selected_order_number,
            "resolved_order_number": selected_order_number,
            "resolution_status": "ready",
        })
    else:
        explicit = ORDER_NUMBER.search(message)
        if explicit:
            plan.update({
                "reference_kind": "explicit",
                "reference_value": explicit.group(0),
                "resolved_order_number": explicit.group(0),
                "resolution_status": "ready",
            })
        elif SECOND_LATEST.search(text):
            plan.update({"reference_kind": "second_latest", "resolution_status": "needs_recent_orders"})
        elif LATEST.search(text):
            plan.update({"reference_kind": "latest", "resolution_status": "needs_recent_orders"})
        elif selected_order_number:
            plan.update({
                "reference_kind": "context",
                "reference_value": selected_order_number,
                "resolved_order_number": selected_order_number,
                "resolution_status": "ready",
            })
        else:
            # Product names are matched only after the trusted recent-order response is available.
            product_reference = bool(re.search(
                r"\b(?:order|purchase)\s+(?:for|with|containing)\s+(?:the\s+)?[\w-]+"
                r"|\b(?:my|the)\s+[\w-]+(?:\s+[\w-]+){0,4}\s+order\b",
                text,
            )) or product_status_reference
            plan.update({
                "reference_kind": "product" if product_reference else "unspecified",
                "product_reference_requested": product_reference,
                "resolution_status": "needs_recent_orders",
            })

    sources = []
    if plan.get("resolution_status") == "needs_recent_orders":
        sources.append("get_recent_orders")
    else:
        sources.append("get_order")
        if eligibility:
            sources.append("check_return_eligibility")
    if policy:
        sources.append("retrieve_return_policy")
    plan["required_sources"] = sources
    return plan


def resolve_recent_order_reference(plan: RequestPlan, message: str, records: object) -> tuple[RequestPlan, list[dict]]:
    """Resolve latest/second-latest/product references from backend response order."""
    updated = dict(plan)
    if not isinstance(records, list) or not records:
        updated["resolution_status"] = "no_orders"
        return updated, []

    kind = plan.get("reference_kind")
    if kind == "latest":
        matches = [records[0]]
    elif kind == "second_latest":
        matches = records[1:2]
        if not matches:
            updated["resolution_status"] = "position_unavailable"
            return updated, []
    else:
        normalized_message = " ".join(message.lower().split())
        matches = [
            item for item in records
            if isinstance(item, dict)
            and isinstance(item.get("product"), dict)
            and isinstance(item["product"].get("name"), str)
            and " ".join(item["product"]["name"].lower().split()) in normalized_message
        ]
        if not matches:
            if kind == "product" or plan.get("product_reference_requested"):
                updated["resolution_status"] = "no_match"
                return updated, []
            updated["resolution_status"] = "awaiting_selection"
            return updated, records

    if len(matches) > 1:
        updated["resolution_status"] = "awaiting_selection"
        return updated, matches

    selected = matches[0].get("orderNumber") if isinstance(matches[0], dict) else None
    if not isinstance(selected, str) or not selected:
        updated["resolution_status"] = "no_match"
        return updated, []
    updated.update({
        "resolved_order_number": selected,
        "resolution_status": "ready",
        "required_sources": [
            "get_order",
            *(["check_return_eligibility"] if "eligibility" in plan.get("requested_tasks", []) else []),
            *(["retrieve_return_policy"] if "policy" in plan.get("requested_tasks", []) else []),
        ],
    })
    return updated, []
