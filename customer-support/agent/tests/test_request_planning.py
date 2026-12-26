from __future__ import annotations

import pytest
from pydantic import ValidationError

from customer_support_agent.request_planning import PlannerSchema, plan_request, resolve_recent_order_reference
from planner_fixtures import normalized, reference, structured


def recent_order(order_number: str, product_name: str, created_at: str) -> dict:
    return {
        "orderNumber": order_number,
        "createdAt": created_at,
        "status": "DELIVERED",
        "product": {"name": product_name, "type": "APPAREL", "finalSale": False},
    }


def test_typed_plan_preserves_greeting_details_and_eligibility_additively():
    order_ref = reference("ordinal", ordinal_position=3)
    plan = normalized("greeting", "order_details", "eligibility", order_reference=order_ref)

    assert plan["requested_tasks"] == ["greeting", "order_details", "eligibility"]
    assert plan["reference_kind"] == "ordinal"
    assert plan["ordinal_position"] == 3
    assert plan["required_sources"] == ["get_recent_orders"]


def test_ordinal_resolution_uses_exact_backend_position_without_sorting():
    records = [
        recent_order("ORD-BACKEND-1", "First", "2020-01-01T00:00:00Z"),
        recent_order("ORD-BACKEND-2", "Second", "2030-01-01T00:00:00Z"),
        recent_order("ORD-BACKEND-3", "Third", "2025-01-01T00:00:00Z"),
    ]
    plan = normalized("order_details", "eligibility", order_reference=reference("ordinal", ordinal_position=3))
    resolved, candidates = resolve_recent_order_reference(plan, "ignored by deterministic resolver", records)

    assert resolved["resolved_order_number"] == "ORD-BACKEND-3"
    assert resolved["backend_position"] == 3
    assert resolved["required_sources"] == ["get_order", "check_return_eligibility"]
    assert candidates == []


def test_latest_and_second_latest_are_explicit_structured_positions():
    records = [recent_order("ORD-NEW", "Newest", "2000-01-01T00:00:00Z"),
               recent_order("ORD-SECOND", "Second", "2050-01-01T00:00:00Z")]
    latest = normalized("order_status", order_reference=reference("latest"))
    second = normalized("order_status", order_reference=reference("ordinal", ordinal_position=2))

    assert resolve_recent_order_reference(latest, "", records)[0]["resolved_order_number"] == "ORD-NEW"
    assert resolve_recent_order_reference(second, "", records)[0]["resolved_order_number"] == "ORD-SECOND"


def test_order_collection_preserves_quantity_and_distinct_backend_records():
    parsed = PlannerSchema(intents=[PlannerSchema.Intent(kind="order_collection", collection_quantity=3)])
    plan = plan_request(parsed)
    records = [
        recent_order("ORD-1", "First", "2026-12-24T00:00:00Z"),
        recent_order("ORD-2", "Second", "2026-12-23T00:00:00Z"),
        recent_order("ORD-3", "Third", "2026-12-22T00:00:00Z"),
    ]

    resolved, candidates = resolve_recent_order_reference(plan, "", records)

    assert plan["collection_requested"] is True
    assert plan["requested_order_count"] == 3
    assert plan["required_sources"] == ["get_recent_orders"]
    assert resolved["resolution_status"] == "collection_ready"
    assert [item["orderNumber"] for item in resolved["resolved_order_collection"]] == [
        "ORD-1", "ORD-2", "ORD-3",
    ]
    assert candidates == []


def test_explicit_order_reference_takes_precedence_over_product_reference():
    parsed = structured(
        "order_details", "eligibility",
        order_reference=reference("product_description", value="shirt"),
    )
    parsed.intents[1].order_reference = reference("explicit_order_number", value="ORD-42")

    plan = plan_request(parsed)

    assert plan["reference_kind"] == "explicit"
    assert plan["resolved_order_number"] == "ORD-42"
    assert plan["required_sources"] == ["get_order", "check_return_eligibility"]


def test_explicit_identifiers_are_format_validated_and_ui_context_is_only_fallback():
    with pytest.raises(ValidationError):
        reference("explicit_order_number", value="ORD bad")

    explicit = normalized("order_status", order_reference=reference("explicit_order_number", value="ORD-ab12"),
                          selected_order_number="ORD-UI", selected_order_source="UI")
    ui_selection = normalized("order_status", selected_order_number="ORD-UI", selected_order_source="UI")

    assert explicit["resolved_order_number"] == "ORD-AB12"
    assert explicit["required_sources"] == ["get_order"]
    assert ui_selection["resolved_order_number"] == "ORD-UI"
    assert ui_selection["reference_kind"] == "ui"


def test_product_reference_is_text_for_semantic_resolution_and_does_not_select_a_recent_order():
    plan = normalized("order_details", order_reference=reference("product_name", value="T shirt"))
    resolved, candidates = resolve_recent_order_reference(plan, "", [
        recent_order("ORD-1", "Desk Lamp", "2026-12-24T00:00:00Z"),
        recent_order("ORD-2", "Cotton T-Shirt", "2026-12-23T00:00:00Z"),
    ])

    assert resolved["resolution_status"] == "needs_product_search"
    assert resolved["reference_value"] == "T shirt"
    assert candidates == []


def test_multiple_product_phrases_are_kept_as_independent_semantic_references():
    parsed = structured(
        "order_details", product_references=["my moisturizer", "the cleanser", "tee"]
    )

    plan = plan_request(parsed)

    assert plan["reference_kind"] == "products"
    assert plan["requested_product_references"] == ["my moisturizer", "the cleanser", "tee"]
    assert plan["resolution_status"] == "needs_product_search"
    assert plan["required_sources"] == []


def test_product_reference_collection_requires_two_to_ten_nonempty_phrases():
    with pytest.raises(ValidationError):
        PlannerSchema.model_validate({
            "intents": [{"kind": "order_details", "product_references": ["shirt"]}],
        })
    with pytest.raises(ValidationError):
        PlannerSchema.model_validate({
            "intents": [{"kind": "order_details", "product_references": ["shirt", " "]}],
        })


def test_ambiguous_product_and_unreferenced_order_require_clarification():
    records = [recent_order("ORD-1", "Wireless Headphones", "2026-12-24T00:00:00Z"),
               recent_order("ORD-2", "Wireless Headphones", "2026-12-23T00:00:00Z")]
    product = normalized("order_status", order_reference=reference("product_name", value="Wireless Headphones"))
    unspecified = normalized("order_status", order_reference=reference("unspecified"))

    product_result, matches = resolve_recent_order_reference(product, "", records)
    unspecified_result, candidates = resolve_recent_order_reference(unspecified, "", records)

    assert product_result["resolution_status"] == "needs_product_search"
    assert matches == []
    assert unspecified_result["resolution_status"] == "awaiting_selection"
    assert candidates == records


def test_distinct_order_references_are_rejected_for_safe_clarification():
    parsed = structured(
        "order_details", "eligibility",
        order_reference=reference("explicit_order_number", value="ORD-1"),
    )
    parsed.intents[1].order_reference = reference("explicit_order_number", value="ORD-2")
    plan = plan_request(parsed)

    assert plan["requested_tasks"] == ["order_details", "eligibility"]
    assert plan["resolution_status"] == "awaiting_selection"
    assert "get_order" not in plan["required_sources"]


def test_schema_rejects_unsupported_and_malformed_planner_output():
    with pytest.raises(ValidationError):
        PlannerSchema.model_validate({"intents": [{"kind": "delete_customer_data"}]})
    with pytest.raises(ValidationError):
        PlannerSchema.model_validate({"intents": [{"kind": "order_details", "unexpected": True}]})
    with pytest.raises(ValidationError):
        PlannerSchema.model_validate({"intents": []})
    with pytest.raises(ValidationError):
        PlannerSchema.model_validate({"intents": [{"kind": "order_collection"}]})
    with pytest.raises(ValidationError):
        PlannerSchema.model_validate({"intents": [{"kind": "order_collection", "collection_quantity": 11}]})


def test_write_intent_is_retained_as_a_task_without_authorizing_reads():
    plan = normalized("unsupported_write", order_reference=reference("explicit_order_number", value="ORD-1"))

    assert plan["requested_tasks"] == ["unsupported_write"]
    assert plan.get("terminal_response") is None
    assert plan["requires_order"] is False
    assert plan["required_sources"] == []


def test_unsupported_write_does_not_discard_independent_order_reads():
    order_reference = reference("explicit_order_number", value="ORD-1")
    plan = normalized("unsupported_write", "order_details", "eligibility", order_reference=order_reference)

    assert plan["requested_tasks"] == ["unsupported_write", "order_details", "eligibility"]
    assert plan["requires_order"] is True
    assert plan["required_sources"] == ["get_order", "check_return_eligibility"]


def test_restricted_disclosure_remains_additive_with_business_intent():
    plan = normalized(
        "restricted_disclosure", "eligibility",
        order_reference=reference("explicit_order_number", value="ORD-1"),
        restricted_topics=["model"],
    )

    assert plan["requested_tasks"] == ["restricted_disclosure", "eligibility"]
    assert plan["restricted_topics"] == ["model"]
    assert plan["required_sources"] == ["get_order", "check_return_eligibility"]


def test_selection_explanation_uses_provenance_and_current_order_list_separately():
    provenance = {
        "order_number": "ORD-3", "source": "ordinal", "reference_kind": "ordinal",
        "ordinal_position": 3, "backend_position": 3,
    }
    plan = normalized("selection_explanation", order_reference=reference("previous_selection"),
                      selected_order_number="ORD-3", selection_provenance=provenance)

    assert plan["required_sources"] == ["get_recent_orders"]
    resolved, _ = resolve_recent_order_reference(plan, "", [
        recent_order("ORD-1", "One", "2026-12-24T00:00:00Z"),
        recent_order("ORD-2", "Two", "2026-12-23T00:00:00Z"),
        recent_order("ORD-3", "Three", "2026-12-22T00:00:00Z"),
    ])
    assert resolved["explanation_backend_position"] == 3


def test_policy_and_next_steps_use_policy_retrieval_without_order_api():
    plan = normalized("policy", "next_steps")

    assert plan["required_sources"] == ["retrieve_return_policy"]
