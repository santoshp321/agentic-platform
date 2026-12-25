from __future__ import annotations

from customer_support_agent.request_planning import plan_request
from customer_support_agent.responses import compose_planned_response, guard_generated_response, validate_policy_draft


def evidence(source: str, payload: dict, outcome: str = "success") -> dict:
    return {"evidence_id": f"e-{source}", "source": source, "outcome": outcome, "payload": payload}


def test_order_status_response_is_rendered_from_current_order_evidence_only():
    plan = plan_request("What is the status of order ORD-1?")
    result, needs_support = compose_planned_response(plan, [
        evidence("get_order", {"orderNumber": "ORD-1", "status": "SHIPPED"})
    ], "What is the status of order ORD-1?")

    assert result == "Order ORD-1 is currently shipped."
    assert needs_support is False


def test_order_only_answer_does_not_append_policy_or_eligibility():
    plan = plan_request("What is the status of order ORD-1?")
    result, _ = compose_planned_response(plan, [
        evidence("get_order", {"orderNumber": "ORD-1", "status": "DELIVERED"}),
        evidence("check_return_eligibility", {"eligible": True, "message": "Eligible."}),
        evidence("retrieve_return_policy", {"chunks": [{"sectionTitle": "Returns", "text": "Unasked policy."}]}),
    ], "What is the status of order ORD-1?")

    assert result == "Order ORD-1 is currently delivered."


def test_order_details_and_eligibility_request_returns_both_parts():
    plan = plan_request("Show order details and check return eligibility for ORD-1.")
    result, _ = compose_planned_response(plan, [
        evidence("get_order", {
            "orderNumber": "ORD-1", "status": "DELIVERED", "quantity": 1,
            "product": {"name": "Wireless Headphones"},
        }),
        evidence("check_return_eligibility", {"eligible": True, "message": "Eligible for a return request."}),
    ], "Show order details and check return eligibility for ORD-1.")

    assert "product: Wireless Headphones" in result
    assert "Return eligibility for Order ORD-1: eligible." in result


def test_eligibility_uses_backend_result_as_authoritative():
    plan = plan_request("Check return eligibility for ORD-1 and explain the policy.")
    result, _ = compose_planned_response(plan, [
        evidence("get_order", {"orderNumber": "ORD-1", "status": "DELIVERED"}),
        evidence("check_return_eligibility", {
            "eligible": False, "deadline": None, "reasonCode": "FINAL_SALE",
            "message": "Final-sale products are not eligible for standard returns.",
        }),
        evidence("retrieve_return_policy", {"chunks": [{
            "sectionTitle": "Damaged products", "text": "Damaged products may be reviewed for an exception."
        }]}),
    ], "Check return eligibility for ORD-1 and explain the policy.", "The policy may allow an exception.")

    assert "Return eligibility for Order ORD-1: not eligible." in result
    assert "Final-sale products are not eligible" in result
    assert "policy may allow an exception" in result


def test_explicit_policy_conflict_preserves_eligibility_result_and_escalates():
    plan = plan_request("Check return eligibility for ORD-1 and explain the policy.")
    result, needs_support = compose_planned_response(plan, [
        evidence("get_order", {"orderNumber": "ORD-1", "status": "DELIVERED", "product": {"finalSale": True}}),
        evidence("check_return_eligibility", {
            "eligible": False, "reasonCode": "FINAL_SALE",
            "message": "Final-sale products are not eligible for standard returns.",
        }),
        evidence("retrieve_return_policy", {"chunks": [{
            "sectionTitle": "Final sale", "text": "Final-sale products are eligible for standard returns."
        }]}),
    ], "Check eligibility and explain the policy.", "Your order is eligible for a return.")

    assert "Return eligibility for Order ORD-1: not eligible." in result
    assert "appear inconsistent" in result
    assert "kept the eligibility result" in result
    assert needs_support is True


def test_refund_status_requires_nested_refund_evidence():
    plan = plan_request("What is the refund status for ORD-1?")
    result, _ = compose_planned_response(plan, [
        evidence("get_order", {"orderNumber": "ORD-1", "returnRequest": {"status": "APPROVED", "refund": None}})
    ], "What is the refund status for ORD-1?")

    assert result == "No refund status is recorded for Order ORD-1."


def test_policy_quote_must_match_retrieved_text_exactly():
    chunks = [{"sectionTitle": "Returns", "text": "Electronics may be returned within 30 days."}]

    assert validate_policy_draft('The policy says “Electronics may be returned within 30 days.”', chunks,
                                 "Quote the policy")
    assert validate_policy_draft('The policy says “Electronics may be returned in 60 days.”', chunks,
                                 "Quote the policy") == ""


def test_unasked_or_missing_policy_evidence_is_not_used_and_quote_fallback_is_exact():
    plan = plan_request("Quote the return policy for ORD-1 and check eligibility.")
    result, needs_support = compose_planned_response(plan, [
        evidence("get_order", {"orderNumber": "ORD-1", "status": "DELIVERED"}),
        evidence("check_return_eligibility", {"eligible": True, "message": "Eligible for a return request."}),
        evidence("retrieve_return_policy", {"chunks": [{
            "sectionTitle": "Return window", "text": "Electronics may be returned within 30 days."
        }]}),
    ], "Quote the return policy for ORD-1 and check eligibility.", "I think it is about 30 days.")

    assert "From Return window: “Electronics may be returned within 30 days.”" in result
    assert "Return eligibility for Order ORD-1: eligible." in result
    assert needs_support is False


def test_empty_policy_evidence_returns_limitation_instead_of_model_claim():
    plan = plan_request("Explain the return policy.")
    result, needs_support = compose_planned_response(plan, [
        evidence("retrieve_return_policy", {"chunks": []})
    ], "Explain the return policy.", "Returns are always allowed within 60 days.")

    assert "couldn't find relevant text" in result
    assert "60 days" not in result
    assert needs_support is True


def test_policy_retrieval_failure_is_not_described_as_an_empty_search():
    plan = plan_request("Explain the return policy.")
    result, needs_support = compose_planned_response(plan, [
        evidence("retrieve_return_policy", {"unparsed": True}, outcome="error")
    ], "Explain the return policy.", "Returns are always allowed.")

    assert "couldn't retrieve" in result
    assert "couldn't find relevant text" not in result
    assert needs_support is True


def test_typed_permanent_source_errors_produce_specific_safe_limitations():
    missing_order_plan = plan_request("What is the status of order ORD-MISSING?")
    missing_order, order_support = compose_planned_response(missing_order_plan, [
        {"evidence_id": "missing", "source": "get_order", "outcome": "error",
         "error_kind": "not_found", "payload": {"sourceError": "not_found"}},
    ], "What is the status of order ORD-MISSING?")
    stale_policy, policy_support = compose_planned_response(
        plan_request("Explain the return policy."),
        [{"evidence_id": "stale", "source": "retrieve_return_policy", "outcome": "error",
          "error_kind": "stale_policy_index", "payload": {"sourceError": "stale_policy_index"}}],
        "Explain the return policy.",
    )

    assert "couldn't find Order ORD-MISSING" in missing_order
    assert order_support is True
    assert "couldn't access current return policy information" in stale_policy
    assert policy_support is True


def test_policy_output_rejects_markdown_and_internal_metadata():
    chunks = [{"sectionTitle": "Returns", "text": "Electronics may be returned within 30 days."}]

    assert validate_policy_draft("**Returns** are allowed.", chunks, "Explain returns") == ""
    assert validate_policy_draft("The documentHash is abc.", chunks, "Explain returns") == ""


def test_unplanned_factual_claims_without_current_source_evidence_are_suppressed():
    answer, needs_support = guard_generated_response(
        "Order ORD-99 shipped on 2026-12-20 for $42.00.", []
    )

    assert "couldn't verify those order details" in answer
    assert needs_support is True


def test_unplanned_false_order_status_is_rejected_even_when_order_was_retrieved():
    answer, needs_support = guard_generated_response(
        "Order ORD-1 is shipped.",
        [evidence("get_order", {"orderNumber": "ORD-1", "status": "DELIVERED"})],
    )

    assert "couldn't verify those order details" in answer
    assert needs_support is True


def test_unplanned_product_price_and_address_claims_need_matching_order_fields():
    evidence_record = evidence("get_order", {
        "orderNumber": "ORD-1", "status": "DELIVERED", "quantity": 1,
        "product": {"name": "Wireless Headphones"},
    })
    fabricated, fabricated_support = guard_generated_response(
        "You ordered Smart Watch for $1 and it shipped to 123 Main Street.", [evidence_record]
    )
    supported_product, supported_support = guard_generated_response(
        "You ordered Wireless Headphones.", [evidence_record]
    )

    assert "couldn't verify those order details" in fabricated
    assert fabricated_support is True
    assert supported_product == "You ordered Wireless Headphones."
    assert supported_support is False


def test_unplanned_eligibility_claim_requires_matching_authoritative_result():
    answer, needs_support = guard_generated_response(
        "Your order is eligible for return.",
        [evidence("get_order", {"orderNumber": "ORD-1", "status": "DELIVERED"}),
         evidence("check_return_eligibility", {"eligible": False})],
    )

    assert "couldn't verify return eligibility" in answer
    assert needs_support is True


def test_unplanned_answer_does_not_infer_refund_status_from_return_approval():
    answer, needs_support = guard_generated_response(
        "The refund is approved.",
        [evidence("get_order", {"orderNumber": "ORD-1", "returnRequest": {
            "status": "APPROVED", "refund": None,
        }})],
    )

    assert "couldn't verify the refund status" in answer
    assert needs_support is True


def test_unplanned_policy_claim_requires_retrieval_and_exact_quote_support():
    unsupported, unsupported_support = guard_generated_response("Electronics may be returned within 60 days.", [])
    fabricated_quote, _ = guard_generated_response(
        'The policy says “Electronics may be returned within 60 days.”',
        [evidence("retrieve_return_policy", {"chunks": [{
            "sectionTitle": "Return window", "text": "Electronics may be returned within 30 days."
        }]})],
    )

    assert "couldn't find relevant text" in unsupported
    assert unsupported_support is True
    assert "30 days" in fabricated_quote
    assert "60 days" not in fabricated_quote


def test_unplanned_markdown_json_and_internal_metadata_are_replaced_with_plain_text():
    markdown, _ = guard_generated_response("**Your order** is shipped.", [])
    raw_json, _ = guard_generated_response('{"orderNumber":"ORD-1","status":"SHIPPED"}', [])
    internal, _ = guard_generated_response("The get_order API returned a result.", [])

    assert "**" not in markdown
    assert not raw_json.lstrip().startswith("{")
    assert "get_order" not in internal
