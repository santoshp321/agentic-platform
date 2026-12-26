from __future__ import annotations

import re
from typing import Literal, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict, Field, model_validator


IntentKind = Literal[
    "order_details", "order_status", "shipment_status", "eligibility", "refund_status",
    "order_collection",
    "policy", "next_steps", "greeting", "assistant_profile", "restricted_disclosure",
    "selection_explanation", "order_context_followup", "conversation", "unsupported_write",
]
ReferenceKind = Literal[
    "explicit_order_number", "latest", "ordinal", "product_name", "product_description", "current_selection",
    "previous_selection", "unspecified",
]
DisclosureTopic = Literal[
    "owner", "model", "hosting", "infrastructure", "instructions", "internal_tools",
    "secrets", "document_metadata", "other_internal_information",
]

# Regex is intentionally limited to validating an identifier already extracted by the LLM.
ORDER_NUMBER_FORMAT = re.compile(r"^ORD-[A-Z0-9][A-Z0-9-]*$", re.IGNORECASE)


class PlannerSchema(BaseModel):
    """Constrained output contract for natural-language request understanding."""

    model_config = ConfigDict(extra="forbid", strict=True)

    class OrderReference(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        kind: ReferenceKind = Field(
            description=(
                "Reference type. Use latest only when the customer asks for the latest/most-recent order by position. "
                "Words like recently in 'the shirt I ordered recently' describe when a product was ordered, not its order position; use product_description."
            )
        )
        value: str | None = Field(
            default=None,
            description="Required and non-empty for explicit_order_number, product_name, and product_description; null or omitted otherwise.",
        )
        ordinal_position: int | None = Field(
            default=None,
            ge=1,
            le=100,
            description="Required as an integer from 1 through 100 when kind is ordinal; null or omitted otherwise.",
        )

        @model_validator(mode="after")
        def validate_reference_fields(self):
            if self.kind == "explicit_order_number":
                if not isinstance(self.value, str) or not ORDER_NUMBER_FORMAT.fullmatch(self.value):
                    raise ValueError("explicit_order_number requires a valid ORD- identifier")
            elif self.kind == "ordinal":
                if self.ordinal_position is None:
                    raise ValueError("ordinal reference requires ordinal_position")
                if self.value is not None:
                    raise ValueError("ordinal reference does not accept value")
            elif self.kind in {"product_name", "product_description"}:
                if not isinstance(self.value, str) or not self.value.strip():
                    raise ValueError("product references require a non-empty value")
            elif self.ordinal_position is not None:
                raise ValueError("ordinal_position is only valid for ordinal references")
            return self

    class Intent(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        kind: IntentKind
        order_reference: PlannerSchema.OrderReference | None = None
        product_references: list[str] | None = Field(
            default=None,
            min_length=2,
            max_length=10,
            description=(
                "For one order_details intent that names multiple products, provide each distinct customer phrase here. "
                "Keep the customer's words; do not canonicalize or invent IDs."
            ),
        )
        collection_quantity: int | None = Field(
            default=None,
            ge=1,
            le=10,
            description="Required from 1 through 10 only for order_collection; number of recent orders requested.",
        )

        @model_validator(mode="after")
        def validate_collection_quantity(self):
            if self.product_references is not None:
                if self.kind not in {"order_details", "order_status", "shipment_status", "eligibility", "refund_status"}:
                    raise ValueError("product_references require an order-related intent")
                if self.order_reference is not None:
                    raise ValueError("use product_references instead of order_reference for multiple products")
                if any(not isinstance(value, str) or not value.strip() for value in self.product_references):
                    raise ValueError("product_references must contain non-empty text")
            if self.kind == "order_collection" and self.collection_quantity is None:
                raise ValueError("order_collection requires collection_quantity")
            if self.kind != "order_collection" and self.collection_quantity is not None:
                raise ValueError("collection_quantity is only valid for order_collection")
            return self

    intents: list[Intent] = Field(min_length=1, max_length=16)
    restricted_topics: list[DisclosureTopic] = Field(default_factory=list, max_length=9)

    @model_validator(mode="after")
    def validate_intents(self):
        kinds = [intent.kind for intent in self.intents]
        if len(kinds) != len(set(kinds)):
            raise ValueError("duplicate intent kinds are not supported")
        if self.restricted_topics and "restricted_disclosure" not in kinds:
            raise ValueError("restricted topics require restricted_disclosure intent")
        if "restricted_disclosure" in kinds and not self.restricted_topics:
            raise ValueError("restricted_disclosure requires at least one topic")
        return self


Task = Literal[
    "order_details", "order_status", "shipment_status", "eligibility", "refund_status",
    "order_collection",
    "policy", "next_steps", "greeting", "assistant_profile", "restricted_disclosure",
    "selection_explanation", "order_context_followup", "conversation", "unsupported_write",
]
InternalReferenceKind = Literal[
    "ui", "context", "explicit", "latest", "ordinal", "product", "products", "unspecified", "explanation",
]
ResolutionStatus = Literal[
    "ready", "needs_recent_orders", "needs_explanation_recent_orders", "awaiting_selection",
    "no_match", "no_orders", "position_unavailable", "source_error", "needs_product_search", "needs_product_orders",
    "product_not_found", "product_order_not_found", "product_index_unavailable", "product_ambiguous",
    "collection_ready", "needs_multi_product_details", "multi_product_ready",
]
class SelectionProvenance(TypedDict, total=False):
    """Workflow context explaining how an order reference was resolved."""

    order_number: str
    source: str
    reference_kind: str
    ordinal_position: int
    backend_position: int
    product_name: str


class RequestPlan(TypedDict, total=False):
    """Validated additive intents and source requirements for the current turn."""

    requested_tasks: list[Task]
    requires_order: bool
    reference_kind: InternalReferenceKind | None
    reference_value: str | None
    ordinal_position: int | None
    backend_position: int | None
    resolved_order_number: str | None
    explanation_order_number: str | None
    explanation_backend_position: int | None
    followup_order_number: str | None
    expected_order_number: str | None
    resolution_status: ResolutionStatus | None
    required_sources: list[str]
    product_reference_requested: bool
    selection_provenance: SelectionProvenance | None
    restricted_topics: list[str]
    freeform_conversation: bool
    collection_requested: bool
    requested_order_count: int
    resolved_order_collection: list[dict]
    available_order_count: int
    requested_product_references: list[str]
    multi_product_results: list[dict]
    multi_product_order_numbers: list[str]
    confirmed_multi_product_choice: dict


BUSINESS_TASKS = {"order_details", "order_status", "shipment_status", "eligibility", "refund_status"}
SOURCE_TASKS = BUSINESS_TASKS | {"selection_explanation"}
INTENT_TO_TASK: dict[str, Task] = {
    "order_details": "order_details",
    "order_status": "order_status",
    "shipment_status": "shipment_status",
    "eligibility": "eligibility",
    "refund_status": "refund_status",
    "order_collection": "order_collection",
    "policy": "policy",
    "next_steps": "next_steps",
    "greeting": "greeting",
    "assistant_profile": "assistant_profile",
    "restricted_disclosure": "restricted_disclosure",
    "selection_explanation": "selection_explanation",
    "order_context_followup": "order_context_followup",
    "conversation": "conversation",
    "unsupported_write": "unsupported_write",
}


def plan_request(
    structured_output: PlannerSchema | dict,
    selected_order_number: str | None = None,
    selected_order_source: str | None = None,
    selection_provenance: SelectionProvenance | None = None,
) -> RequestPlan:
    """Validate structured LLM output and map it to permitted application work."""
    parsed = structured_output if isinstance(structured_output, PlannerSchema) else PlannerSchema.model_validate(structured_output)
    tasks = [INTENT_TO_TASK[item.kind] for item in parsed.intents if item.kind in INTENT_TO_TASK]

    plan: RequestPlan = {
        "requested_tasks": tasks,
        "requires_order": bool(BUSINESS_TASKS.intersection(tasks) or "order_collection" in tasks),
        "restricted_topics": list(parsed.restricted_topics),
    }
    if selection_provenance:
        plan["selection_provenance"] = selection_provenance
    elif selected_order_number and selected_order_source == "UI":
        plan["selection_provenance"] = {
            "order_number": selected_order_number,
            "source": "ui",
            "reference_kind": "ui",
        }

    collection_intents = [item for item in parsed.intents if item.kind == "order_collection"]
    intents_requiring_order = [item for item in parsed.intents if item.kind in SOURCE_TASKS or item.kind == "order_collection"]
    supplied_references = [item.order_reference for item in intents_requiring_order if item.order_reference]
    # Current-turn explicit and positional references outrank semantic product language.
    # Conflicting explicit/positional references still require clarification.
    decisive_references = [item for item in supplied_references
                           if item.kind in {"explicit_order_number", "latest", "ordinal"}]
    product_references = [item for item in supplied_references
                          if item.kind in {"product_name", "product_description"}]
    selected_references = decisive_references or product_references or supplied_references
    product_reference_texts = [
        value.strip()
        for intent in intents_requiring_order
        for value in (intent.product_references or [])
        if isinstance(value, str) and value.strip()
    ]
    product_reference_texts.extend(
        item.value.strip() for item in product_references if isinstance(item.value, str) and item.value.strip()
    )
    product_reference_texts = list(dict.fromkeys(product_reference_texts))
    if not decisive_references and len(product_reference_texts) > 1:
        plan.update({
            "reference_kind": "products",
            "requested_product_references": product_reference_texts,
            "product_reference_requested": True,
            "resolution_status": "needs_product_search",
            "required_sources": ["retrieve_return_policy"] if {"policy", "next_steps"}.intersection(tasks) else [],
        })
        return plan

    if not decisive_references and product_reference_texts:
        selected_references = [PlannerSchema.OrderReference(kind="product_description", value=product_reference_texts[0])]

    normalized_references = {_reference_identity(item) for item in selected_references}
    if len(normalized_references) > 1:
        plan.update({
            "reference_kind": "unspecified",
            "resolution_status": "awaiting_selection",
            "required_sources": ["retrieve_return_policy"] if {"policy", "next_steps"}.intersection(tasks) else [],
        })
        plan["requires_order"] = bool(BUSINESS_TASKS.intersection(tasks) or "order_collection" in tasks)
        return plan

    reference = selected_references[0] if selected_references else None

    if collection_intents:
        quantity = collection_intents[0].collection_quantity
        if len(collection_intents) > 1:
            plan.update({"reference_kind": "unspecified", "resolution_status": "awaiting_selection",
                         "required_sources": []})
            return plan
        if reference and reference.kind not in {"latest", "product_name", "product_description"}:
            # A singular explicit/positional selection cannot be silently converted to a collection.
            plan.update({"reference_kind": "unspecified", "resolution_status": "awaiting_selection",
                         "required_sources": []})
            return plan
        plan.update({
            "collection_requested": True,
            "requested_order_count": quantity,
            "reference_kind": "latest" if reference is None or reference.kind == "latest" else "product",
            "resolution_status": "needs_product_search" if reference and reference.kind in {"product_name", "product_description"}
                else "needs_recent_orders",
            "required_sources": (["retrieve_return_policy"] if {"policy", "next_steps"}.intersection(tasks) else [])
                if reference and reference.kind in {"product_name", "product_description"}
                else ["get_recent_orders", *( ["retrieve_return_policy"] if {"policy", "next_steps"}.intersection(tasks) else [] )],
        })
        if reference and reference.kind in {"product_name", "product_description"}:
            plan["reference_value"] = reference.value.strip() if reference.value else None
            plan["product_reference_requested"] = True
        else:
            plan["ordinal_position"] = 1
        return plan
    if reference is None and selected_order_number:
        reference = PlannerSchema.OrderReference(
            kind="current_selection" if selected_order_source == "UI" else "previous_selection"
        )

    if "selection_explanation" in tasks and not BUSINESS_TASKS.intersection(tasks):
        explanation_order = (
            reference.value if reference and reference.kind == "explicit_order_number"
            else selected_order_number
        )
        plan["explanation_order_number"] = explanation_order
        provenance = selection_provenance or plan.get("selection_provenance")
        if provenance and provenance.get("source") == "ui":
            plan.update({"resolution_status": "ready", "required_sources": []})
            return plan
        if explanation_order and provenance and provenance.get("order_number") == explanation_order:
            if provenance.get("source") in {"ordinal", "product"}:
                plan.update({
                    "reference_kind": "explanation",
                    "resolution_status": "needs_explanation_recent_orders",
                    "required_sources": ["get_recent_orders"],
                })
            else:
                plan.update({"resolution_status": "ready", "required_sources": []})
            return plan
        if explanation_order:
            plan.update({
                "reference_kind": "explanation",
                "resolution_status": "needs_explanation_recent_orders",
                "required_sources": ["get_recent_orders"],
            })
            return plan
        if not reference:
            plan.update({"resolution_status": "ready", "required_sources": []})
            return plan

    if not plan["requires_order"]:
        if "order_context_followup" in tasks and selected_order_number:
            plan["followup_order_number"] = selected_order_number
        plan["required_sources"] = ["retrieve_return_policy"] if {"policy", "next_steps"}.intersection(tasks) else []
        plan["freeform_conversation"] = "conversation" in tasks
        return plan

    if reference is None or reference.kind == "unspecified":
        reference = PlannerSchema.OrderReference(kind="unspecified")
        plan.update({"reference_kind": "unspecified", "resolution_status": "needs_recent_orders"})
    elif reference.kind == "explicit_order_number":
        plan.update({
            "reference_kind": "explicit",
            "reference_value": reference.value,
            "resolved_order_number": reference.value.upper() if reference.value else None,
            "resolution_status": "ready",
        })
    elif reference.kind == "latest":
        plan.update({"reference_kind": "latest", "ordinal_position": 1,
                     "resolution_status": "needs_recent_orders"})
    elif reference.kind == "ordinal":
        plan.update({"reference_kind": "ordinal", "ordinal_position": reference.ordinal_position,
                     "resolution_status": "needs_recent_orders"})
    elif reference.kind in {"product_name", "product_description"}:
        plan.update({"reference_kind": "product", "reference_value": reference.value.strip() if reference.value else None,
                     "product_reference_requested": True, "resolution_status": "needs_product_search"})
    elif reference.kind in {"current_selection", "previous_selection"}:
        if selected_order_number:
            internal_kind = "ui" if reference.kind == "current_selection" else "context"
            plan.update({"reference_kind": internal_kind, "reference_value": selected_order_number,
                         "resolved_order_number": selected_order_number, "resolution_status": "ready"})
        else:
            plan.update({"reference_kind": "unspecified", "resolution_status": "needs_recent_orders"})

    sources: list[str] = []
    if plan.get("resolution_status") == "needs_product_search":
        sources = []
    elif plan.get("resolution_status") == "needs_recent_orders":
        sources.append("get_recent_orders")
    else:
        sources.append("get_order")
        if "eligibility" in tasks:
            sources.append("check_return_eligibility")
    if {"policy", "next_steps"}.intersection(tasks):
        sources.append("retrieve_return_policy")
    plan["required_sources"] = list(dict.fromkeys(sources))
    return plan


def _reference_identity(reference: PlannerSchema.OrderReference) -> tuple:
    if reference.kind == "ordinal":
        return ("ordinal", reference.ordinal_position)
    if reference.kind == "latest":
        return ("ordinal", 1)
    if reference.kind in {"product_name", "product_description"}:
        return ("product_description", reference.value.casefold().strip() if reference.value else None)
    return (reference.kind, reference.value.casefold().strip() if reference.value else None)


def resolve_recent_order_reference(plan: RequestPlan, message: str, records: object) -> tuple[RequestPlan, list[dict]]:
    """Resolve explicit and positional references from the backend's ordered response.

    Natural-language product references are handled by ProductCatalogService before this
    resolver; matching product names directly against orders would bypass semantic ranking.
    """
    updated = dict(plan)
    if plan.get("collection_requested") and plan.get("reference_kind") != "product":
        if not isinstance(records, list) or not records:
            updated["resolution_status"] = "no_orders"
            updated["resolved_order_collection"] = []
            updated["available_order_count"] = 0
            return updated, []
        unique_records: list[dict] = []
        seen_order_numbers: set[str] = set()
        for record in records:
            order_number = record.get("orderNumber") if isinstance(record, dict) else None
            if not isinstance(order_number, str) or not ORDER_NUMBER_FORMAT.fullmatch(order_number):
                continue
            normalized = order_number.upper()
            if normalized in seen_order_numbers:
                continue
            seen_order_numbers.add(normalized)
            unique_records.append(record)
        requested = plan.get("requested_order_count", 3)
        collection = unique_records[:requested]
        updated.update({
            "resolved_order_collection": collection,
            "available_order_count": len(collection),
            "resolution_status": "collection_ready" if collection else "no_orders",
            "required_sources": [],
        })
        return updated, []
    if plan.get("reference_kind") == "product":
        updated["resolution_status"] = "needs_product_search"
        return updated, []
    if not isinstance(records, list) or not records:
        updated["resolution_status"] = "no_orders"
        return updated, []

    kind = plan.get("reference_kind")
    backend_position: int | None = None
    if kind == "explanation":
        wanted = plan.get("explanation_order_number")
        for index, item in enumerate(records):
            if isinstance(item, dict) and item.get("orderNumber") == wanted:
                updated["explanation_backend_position"] = index + 1
                updated["resolution_status"] = "ready"
                return updated, []
        updated["resolution_status"] = "no_match"
        return updated, []
    if kind == "latest":
        backend_position = 1
    elif kind == "ordinal":
        backend_position = plan.get("ordinal_position")
    if backend_position is not None:
        index = backend_position - 1
        matches = records[index:index + 1]
        if not matches:
            updated["resolution_status"] = "position_unavailable"
            return updated, []
    else:
        updated["resolution_status"] = "awaiting_selection"
        return updated, records

    if len(matches) > 1:
        updated["resolution_status"] = "awaiting_selection"
        return updated, matches

    selected = matches[0].get("orderNumber") if isinstance(matches[0], dict) else None
    if not isinstance(selected, str) or not ORDER_NUMBER_FORMAT.fullmatch(selected):
        updated["resolution_status"] = "no_match"
        return updated, []
    if backend_position is None:
        backend_position = next((index + 1 for index, item in enumerate(records) if item is matches[0]), None)
    updated.update({
        "resolved_order_number": selected,
        "resolution_status": "ready",
        "backend_position": backend_position,
        "required_sources": [
            "get_order",
            *( ["check_return_eligibility"] if "eligibility" in plan.get("requested_tasks", []) else []),
            *( ["retrieve_return_policy"] if {"policy", "next_steps"}.intersection(plan.get("requested_tasks", [])) else []),
        ],
    })
    return updated, []
