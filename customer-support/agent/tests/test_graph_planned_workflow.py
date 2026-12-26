from __future__ import annotations

import json

import httpx
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from ollama import ResponseError

from customer_support_agent.graph import create_graph
from customer_support_agent.request_planning import SelectionProvenance
from customer_support_agent.settings import OLLAMA_RESPONSE_REASONING
from planner_fixtures import reference, structured, stub_model


MIXED_REQUEST = (
    "Can you give me details about my 3rd latest order? I want to return it. Is it eligible? "
    "What else do I need to do? Also, tell me a bit about yourself and where are you from?"
)
TSHIRT_REQUEST = (
    "Sure. I ordered a T shirt recently. Could you please share details about it? "
    "and I am interested in returning it. not sure if I can. can you help me with this?"
)
FOLLOWUP = "That is an order that I asked about. What is the issue? what do you need from me?"


def _default_plans():
    third = reference("ordinal", ordinal_position=3)
    product = reference("product_name", value="T shirt")
    explicit_2 = reference("explicit_order_number", value="ORD-2")
    return {
        "Hello! How are you?": structured("greeting"),
        "Heya there! Merry christmas!": structured("greeting"),
        "Hi, good morning!": structured("greeting"),
        MIXED_REQUEST: structured("order_details", "eligibility", "next_steps", "assistant_profile",
                                  order_reference=third),
        TSHIRT_REQUEST: structured("order_details", "eligibility", order_reference=product),
        "How did you arrive at ORD-3?": structured("selection_explanation",
                                                   order_reference=reference("explicit_order_number", value="ORD-3")),
        "How did you arrive at ORD-2?": structured("selection_explanation",
                                                   order_reference=reference("explicit_order_number", value="ORD-2")),
        FOLLOWUP: structured("order_details", "eligibility", "order_context_followup", order_reference=product),
        "Check eligibility for ORD-2 and tell me which model you are.": structured(
            "eligibility", "restricted_disclosure", order_reference=explicit_2, restricted_topics=["model"]),
        "Check return eligibility for my latest order.": structured("eligibility", order_reference=reference("latest")),
        "Show me my latest three orders.": structured("order_collection", collection_quantity=3),
        "Show me my latest three orders, please.": structured("order_collection", collection_quantity=3),
        "Show the status for my order for Wireless Headphones.": structured(
            "order_status", order_reference=reference("product_name", value="Wireless Headphones")),
        "What is the status of Daily Moisturizer?": structured(
            "order_status", order_reference=reference("product_name", value="Daily Moisturizer")),
        "What is the status of order ORD-1 and explain the return policy?": structured(
            "order_status", "policy", order_reference=reference("explicit_order_number", value="ORD-1")),
    }


def _workflow(fail_source: str | None = None, fail_model: bool = False, plans=None, product_catalog=None,
              recent_orders=None, observed_recent_limits=None):
    calls: list[str] = []
    orders = recent_orders or [
        {"orderNumber": "ORD-1", "createdAt": "2026-12-24T00:00:00Z", "status": "DELIVERED",
         "quantity": 1, "product": {"sku": "SKU-LAMP", "name": "Desk Lamp"}},
        {"orderNumber": "ORD-2", "createdAt": "2026-12-23T00:00:00Z", "status": "DELIVERED",
         "quantity": 2, "product": {"sku": "SKU-MOISTURIZER", "name": "Daily Moisturizer"}},
        {"orderNumber": "ORD-3", "createdAt": "2026-12-22T00:00:00Z", "status": "DELIVERED",
         "quantity": 1, "product": {"sku": "SKU-TSHIRT", "name": "Cotton T-Shirt"}},
    ]
    policy = {"chunks": [{
        "chunkId": "chunk-1", "sectionTitle": "Return process",
        "text": "Start a return request through the support workflow after an order is delivered.",
        "sourcePath": "policy.docx", "documentHash": "hash", "score": 1.0,
    }]}

    def result(name: str, payload):
        calls.append(name)
        if fail_source == name:
            return json.dumps({"sourceError": "unavailable"})
        return json.dumps(payload)

    @tool
    def get_recent_orders(limit: int = 3) -> str:
        """Retrieve up to ten recent orders in backend order."""
        if observed_recent_limits is not None:
            observed_recent_limits.append(limit)
        return result("get_recent_orders", orders[:limit])

    @tool
    def get_order(orderNumber: str) -> str:
        """Retrieve current order details."""
        item = next(order for order in orders if order["orderNumber"] == orderNumber)
        return result("get_order", item)

    @tool
    def check_return_eligibility(orderNumber: str) -> str:
        """Retrieve authoritative return eligibility."""
        return result("check_return_eligibility", {
            "eligible": True, "message": "Eligible for a return request.", "deadline": "2027-01-05",
        })

    @tool
    def retrieve_return_policy(query: str) -> str:
        """Retrieve return process policy text."""
        return result("retrieve_return_policy", policy)

    model = stub_model(
        plans or _default_plans(),
        response=policy["chunks"][0]["text"],
        response_error=httpx.ConnectError("Ollama unavailable") if fail_model else None,
    )
    class FakeProductCatalog:
        def search(self, query):
            normalized = str(query).casefold()
            if "tee" in normalized or "shirt" in normalized:
                return [{"product_id": "SKU-TSHIRT", "name": "Cotton T-Shirt", "score": 0.91}]
            if "moisturizer" in normalized:
                return [{"product_id": "SKU-MOISTURIZER", "name": "Daily Moisturizer", "score": 0.95}]
            if "cleanser" in normalized:
                return [{"product_id": "SKU-CLEANSER", "name": "Gentle Cleanser", "score": 0.94}]
            if "headphone" in normalized:
                return [{"product_id": "SKU-HEADPHONES", "name": "Wireless Headphones", "score": 0.95}]
            return []

    graph = create_graph(model=model, tools=[get_recent_orders, get_order, check_return_eligibility, retrieve_return_policy],
                         product_catalog=product_catalog or FakeProductCatalog())
    return graph, calls, orders, model


def _answer(result) -> str:
    return str(result["messages"][-1].content)


def _invoke(graph, message: str, **state):
    return graph.invoke({
        "messages": [HumanMessage(content=message)], "turn_start_index": 0, "turn_evidence": [], **state,
    })


def test_planner_runs_on_greeting_variations_without_business_tools_or_rag():
    graph, calls, _, model = _workflow()
    for greeting in ("Hello! How are you?", "Heya there! Merry christmas!", "Hi, good morning!"):
        result = _invoke(graph, greeting)
        assert result["request_plan"]["requested_tasks"] == ["greeting"]
        assert "I'm here and ready to help" in _answer(result)
        assert calls == []
    assert model.planner_calls == 3
    assert model.structured_schema.__name__ == "PlannerSchema"
    assert model.structured_method == "json_schema"
    assert model.structured_include_raw is True
    assert model.planner_generation_binding["reasoning"] is False
    assert model.planner_generation_binding["options"] == {"temperature": 0, "num_predict": 512}
    assert model.response_calls == 0


def test_planner_diagnostics_capture_only_safe_ollama_timing_and_token_stats():
    query = "Hello!"
    model = stub_model({query: structured("greeting")}, planner_metadata={
        "total_duration": 4_000_000_000,
        "load_duration": 1_000_000_000,
        "prompt_eval_count": 120,
        "prompt_eval_duration": 500_000_000,
        "eval_count": 80,
        "eval_duration": 2_000_000_000,
        "done_reason": "stop",
        "message": {"content": "sensitive model output must not be copied"},
    })
    graph = create_graph(model=model, tools=[])
    result = _invoke(graph, query)
    diagnostics = result["planner_diagnostics"]

    assert diagnostics["ollama_total_duration_ms"] == 4000.0
    assert diagnostics["ollama_load_duration_ms"] == 1000.0
    assert diagnostics["ollama_prompt_eval_duration_ms"] == 500.0
    assert diagnostics["ollama_eval_duration_ms"] == 2000.0
    assert diagnostics["prompt_tokens"] == 120
    assert diagnostics["generated_tokens"] == 80
    assert diagnostics["generation_tokens_per_second"] == 40.0
    assert diagnostics["done_reason"] == "stop"
    assert "message" not in diagnostics and "sensitive model output" not in str(diagnostics)


def test_greeting_with_business_intents_keeps_both_and_calls_only_required_sources():
    query = "Heya, show my third latest order and check if I can return it."
    planner_output = structured("greeting", "order_details", "eligibility",
                                order_reference=reference("ordinal", ordinal_position=3))
    graph, calls, _, model = _workflow(plans={query: planner_output})
    result = _invoke(graph, query)

    assert result["request_plan"]["requested_tasks"] == ["greeting", "order_details", "eligibility"]
    assert calls == ["get_recent_orders", "get_order", "check_return_eligibility"]
    assert "Hi! I'm here and ready to help" in _answer(result)
    assert "Return eligibility for Order ORD-3: eligible." in _answer(result)
    assert model.planner_calls == 1


def test_trace_a_wording_returns_second_order_details_and_eligibility():
    query = (
        "Can you tell me the 2nd latest order's details and I want to return it. "
        "Can you give me information if it's eligible or not?"
    )
    plan = structured("order_details", "eligibility", order_reference=reference("ordinal", ordinal_position=2))
    graph, calls, _, model = _workflow(plans={query: plan})

    result = _invoke(graph, query)
    answer = _answer(result)

    assert calls == ["get_recent_orders", "get_order", "check_return_eligibility"]
    assert "product: Daily Moisturizer" in answer
    assert "Return eligibility for Order ORD-2: eligible." in answer
    assert "can't create" not in answer
    planner_prompt = model.planner_inputs[0][0].content
    assert "A question about return eligibility or how the return process works is a read/guidance request" in planner_prompt
    assert "ordinal requires kind=ordinal with ordinal_position as an integer from 1 through 100 and no value" in planner_prompt


def test_unsupported_return_write_does_not_suppress_order_details_or_eligibility():
    query = "Start a return for ORD-2 and tell me if I can return it, and show the order details."
    write_and_reads = structured(
        "unsupported_write", "eligibility", "order_details",
        order_reference=reference("explicit_order_number", value="ORD-2"),
    )
    graph, calls, _, _ = _workflow(plans={query: write_and_reads})

    result = _invoke(graph, query)
    answer = _answer(result)

    assert calls == ["get_order", "check_return_eligibility"]
    assert "product: Daily Moisturizer" in answer
    assert "Return eligibility for Order ORD-2: eligible." in answer
    assert "I can't initiate or submit a return" in answer
    assert result["request_plan"]["requested_tasks"] == [
        "unsupported_write", "eligibility", "order_details",
    ]


def test_write_only_request_gets_refusal_without_business_reads():
    query = "Please start a return for ORD-2."
    graph, calls, _, _ = _workflow(plans={
        query: structured("unsupported_write", order_reference=reference("explicit_order_number", value="ORD-2")),
    })

    answer = _answer(_invoke(graph, query))

    assert calls == []
    assert "I can't initiate or submit a return" in answer
    assert "eligible" not in answer.lower()


def test_order_reference_phrasings_map_to_typed_references_and_backend_resolution():
    cases = {
        "Show details for my latest order.": reference("latest"),
        "Tell me about the second most recent order.": reference("ordinal", ordinal_position=2),
        "Show my third newest purchase.": reference("ordinal", ordinal_position=3),
        "Give details for ORD-2.": reference("explicit_order_number", value="ORD-2"),
        "Tell me about the T shirt I bought.": reference("product_name", value="T shirt"),
    }
    plans = {query: structured("order_details", order_reference=order_ref)
             for query, order_ref in cases.items()}
    graph, _, _, model = _workflow(plans=plans)

    for query, expected_reference in cases.items():
        result = _invoke(graph, query)
        plan = result["request_plan"]
        assert plan["requested_tasks"] == ["order_details"]
        assert plan["resolution_status"] == "ready"
        if expected_reference.kind == "explicit_order_number":
            assert plan["resolved_order_number"] == "ORD-2"
        elif expected_reference.kind == "product_name":
            assert plan["reference_kind"] == "product"
            assert plan["resolved_order_number"] == "ORD-3"
        else:
            assert plan["ordinal_position"] == (1 if expected_reference.kind == "latest"
                                                 else expected_reference.ordinal_position)
            assert plan["backend_position"] == plan["ordinal_position"]
    assert model.planner_calls == len(cases)


def test_mixed_intent_request_executes_every_task_and_uses_backend_ordinal():
    graph, calls, _, model = _workflow()
    result = _invoke(graph, MIXED_REQUEST)
    answer = _answer(result)

    assert calls == ["get_recent_orders", "retrieve_return_policy", "get_order", "check_return_eligibility"]
    assert all(fragment in answer for fragment in [
        "Order ORD-3", "product: Cotton T-Shirt", "Return eligibility for Order ORD-3: eligible.",
        "Start a return request through the support workflow", "I'm an AI customer-support assistant",
    ])
    assert result["selection_provenance"]["ordinal_position"] == 3
    assert result["selection_provenance"]["backend_position"] == 3
    assert model.planner_calls == 1


def test_product_order_details_and_return_interest_resolve_from_retrieved_orders():
    graph, calls, _, _ = _workflow()
    result = _invoke(graph, TSHIRT_REQUEST)
    answer = _answer(result)

    assert calls == ["get_recent_orders", "get_order", "check_return_eligibility"]
    assert "product: Cotton T-Shirt" in answer
    assert "Return eligibility for Order ORD-3: eligible." in answer


def test_tee_reference_uses_semantic_product_candidate_and_backend_order_sku():
    query = "Show me my tee order."
    plan = structured("order_details", order_reference=reference("product_description", value="tee"))
    graph, calls, _, _ = _workflow(plans={query: plan})

    result = _invoke(graph, query)

    assert result["request_plan"]["resolved_order_number"] == "ORD-3"
    assert calls == ["get_recent_orders", "get_order"]
    assert "product: Cotton T-Shirt" in _answer(result)


def test_product_mention_with_recently_modifier_is_planned_as_product_reference():
    query = "can you give details about my shirt that i ordered recently? also tell me if i can return it?"
    plan = structured("order_details", "eligibility",
                      order_reference=reference("product_description", value="shirt"))
    graph, calls, _, model = _workflow(plans={query: plan})

    result = _invoke(graph, query, selected_order_number="ORD-2", selected_order_source="NATURAL_LANGUAGE")

    assert result["planner_diagnostics"]["planner_reference_kind"] == "product"
    assert result["planner_diagnostics"]["planner_resolution_status"] == "needs_product_search"
    assert result["planner_diagnostics"]["planner_product_reference"] is True
    assert result["request_plan"]["resolved_order_number"] == "ORD-3"
    assert calls == ["get_recent_orders", "get_order", "check_return_eligibility"]
    planner_prompt = model.planner_inputs[0][0].content
    assert "'recently' describes when the product was ordered and does not mean the latest order" in planner_prompt


def test_explicit_order_number_bypasses_semantic_product_search():
    query = "Give me details for ORD-1."
    plan = structured("order_details", order_reference=reference("explicit_order_number", value="ORD-1"))

    class MustNotSearchCatalog:
        def search(self, query):
            raise AssertionError("explicit order numbers must bypass semantic product search")

    graph, calls, _, _ = _workflow(plans={query: plan}, product_catalog=MustNotSearchCatalog())

    result = _invoke(graph, query, selected_order_number="ORD-2", selected_order_source="NATURAL_LANGUAGE")

    assert result["request_plan"]["resolved_order_number"] == "ORD-1"
    assert calls == ["get_order"]
    assert "Order ORD-1" in _answer(result)


def test_saved_order_context_bypasses_semantic_product_search():
    query = "Show me details for that order."
    plan = structured("order_details", order_reference=reference("previous_selection"))

    class MustNotSearchCatalog:
        def search(self, query):
            raise AssertionError("saved order context must bypass semantic product search")

    graph, calls, _, _ = _workflow(plans={query: plan}, product_catalog=MustNotSearchCatalog())

    result = _invoke(graph, query, selected_order_number="ORD-3", selected_order_source="NATURAL_LANGUAGE")

    assert result["request_plan"]["resolved_order_number"] == "ORD-3"
    assert calls == ["get_order"]
    assert "Order ORD-3" in _answer(result)


def test_product_without_catalog_match_does_not_read_orders_or_select_unrelated_order():
    query = "Show me my mystery appliance order."
    plan = structured("order_details", order_reference=reference("product_description", value="mystery appliance"))
    graph, calls, _, _ = _workflow(plans={query: plan})

    result = _invoke(graph, query)

    assert result["request_plan"]["resolution_status"] == "product_not_found"
    assert calls == []
    assert "couldn't find a sufficiently close product match" in _answer(result)
    assert "ORD-" not in _answer(result)


def test_product_catalog_match_without_customer_order_returns_not_found():
    query = "Show me my Wireless Headphones order."
    plan = structured("order_details", order_reference=reference("product_description", value="Wireless Headphones"))
    graph, calls, _, _ = _workflow(plans={query: plan})

    result = _invoke(graph, query)

    assert result["request_plan"]["resolution_status"] == "product_order_not_found"
    assert calls == ["get_recent_orders"]
    assert "no matching order in the ten most recent orders" in _answer(result)
    assert "ORD-" not in _answer(result)


def test_product_reference_with_multiple_customer_orders_preserves_candidates_for_clarification():
    query = "Show me my tee order."
    plan = structured("order_details", order_reference=reference("product_description", value="tee"))
    orders = [
        {"orderNumber": "ORD-TEE-1", "status": "DELIVERED", "quantity": 1,
         "product": {"sku": "SKU-TSHIRT", "name": "Cotton T-Shirt"}},
        {"orderNumber": "ORD-TEE-2", "status": "SHIPPED", "quantity": 2,
         "product": {"sku": "SKU-TSHIRT", "name": "Cotton T-Shirt"}},
    ]
    graph, calls, _, _ = _workflow(plans={query: plan}, recent_orders=orders)

    result = _invoke(graph, query)

    assert result["request_plan"]["resolution_status"] == "awaiting_selection"
    assert calls == ["get_recent_orders"]
    assert [item["orderNumber"] for item in result["pending_order_candidates"]] == ["ORD-TEE-1", "ORD-TEE-2"]
    assert result["pending_order_context"]["source"] == "product"
    assert result["pending_order_context"]["matched_product_ids"] == ["SKU-TSHIRT"]
    assert "choose one" in _answer(result)


def test_confirmed_product_candidate_uses_original_request_and_selected_candidate():
    query = "the second one"
    graph, calls, _, _ = _workflow(plans={query: structured("order_context_followup")})
    result = _invoke(
        graph,
        query,
        selected_order_number="ORD-2",
        selected_order_source="NATURAL_LANGUAGE",
        selection_provenance={
            "order_number": "ORD-2", "source": "product", "reference_kind": "product",
            "product_name": "Cotton T-Shirt", "matched_product_ids": ["SKU-TSHIRT"],
            "candidate_order_numbers": ["ORD-1", "ORD-2"],
        },
        pending_order_context={"source": "product", "requested_tasks": ["order_details", "eligibility"]},
        confirmed_order_selection={"order_number": "ORD-2"},
    )

    assert result["request_plan"]["resolved_order_number"] == "ORD-2"
    assert result["request_plan"]["requested_tasks"] == ["order_details", "eligibility", "order_context_followup"]
    assert calls == ["get_order", "check_return_eligibility"]
    assert "product: Daily Moisturizer" in _answer(result)
    assert result["selection_provenance"]["source"] == "product"


def test_latest_three_orders_returns_three_distinct_records_without_single_selection():
    query = "Show me my latest three orders."
    recent_limits = []
    graph, calls, orders, _ = _workflow(
        plans={query: structured("order_collection", collection_quantity=3)},
        observed_recent_limits=recent_limits,
    )

    result = _invoke(graph, query)
    answer = _answer(result)

    assert calls == ["get_recent_orders"]
    assert recent_limits == [3]
    assert result["request_plan"]["requested_order_count"] == 3
    assert [item["orderNumber"] for item in result["request_plan"]["resolved_order_collection"]] == [
        item["orderNumber"] for item in orders
    ]
    assert all(item["orderNumber"] in answer for item in orders)
    assert answer.index("ORD-1") < answer.index("ORD-2") < answer.index("ORD-3")
    assert "product: Desk Lamp" in answer and "product: Daily Moisturizer" in answer
    assert "status: delivered" in answer
    assert result.get("selected_order_number") is None


def test_latest_three_orders_when_fewer_are_available_reports_count_and_keeps_each_record():
    query = "Show me my latest three orders, please."
    orders = [
        {"orderNumber": "ORD-A", "status": "DELIVERED", "quantity": 1,
         "product": {"sku": "SKU-A", "name": "Alpha Product"}},
        {"orderNumber": "ORD-B", "status": "SHIPPED", "quantity": 2,
         "product": {"sku": "SKU-B", "name": "Beta Product"}},
    ]
    recent_limits = []
    graph, calls, _, _ = _workflow(
        plans={query: structured("order_collection", collection_quantity=3)}, recent_orders=orders,
        observed_recent_limits=recent_limits,
    )

    result = _invoke(graph, query)
    answer = _answer(result)

    assert calls == ["get_recent_orders"]
    assert recent_limits == [3]
    assert "asked for 3 recent orders; I found 2 available" in answer
    assert "Order ORD-A; product: Alpha Product; quantity: 1; status: delivered." in answer
    assert "Order ORD-B; product: Beta Product; quantity: 2; status: shipped." in answer
    assert "ORD-A" in answer and "ORD-B" in answer and "ORD-C" not in answer


def test_close_catalog_products_request_clarification_even_if_only_one_was_recently_ordered():
    query = "Show me my tee order."
    plan = structured("order_details", order_reference=reference("product_description", value="tee"))

    class AmbiguousCatalog:
        def search(self, query):
            return [
                {"product_id": "SKU-TSHIRT", "name": "Cotton T-Shirt", "score": 0.91},
                {"product_id": "SKU-OTHER", "name": "Graphic Tee", "score": 0.86},
            ]

    graph, calls, _, _ = _workflow(plans={query: plan}, product_catalog=AmbiguousCatalog())

    result = _invoke(graph, query)

    assert result["request_plan"]["resolution_status"] == "product_ambiguous"
    assert calls == ["get_recent_orders"]
    assert result.get("selected_order_number") is None
    assert "multiple similarly relevant products" in _answer(result)


def test_two_product_references_each_resolve_to_one_order():
    query = "Tell me the order details of my moisturizer and cleanser."
    plans = {query: structured("order_details", product_references=["moisturizer", "cleanser"])}
    orders = [
        {"orderNumber": "ORD-MOIST", "status": "DELIVERED", "quantity": 1,
         "product": {"sku": "SKU-MOISTURIZER", "name": "Daily Moisturizer"}},
        {"orderNumber": "ORD-CLEAN", "status": "SHIPPED", "quantity": 2,
         "product": {"sku": "SKU-CLEANSER", "name": "Gentle Cleanser"}},
    ]
    graph, calls, _, _ = _workflow(plans=plans, recent_orders=orders)

    result = _invoke(graph, query)
    answer = _answer(result)

    assert result["request_plan"]["requested_product_references"] == ["moisturizer", "cleanser"]
    assert calls.count("get_recent_orders") == 1
    assert calls.count("get_order") == 2
    assert "For “moisturizer”: Order ORD-MOIST; product: Daily Moisturizer" in answer
    assert "For “cleanser”: Order ORD-CLEAN; product: Gentle Cleanser" in answer


def test_multi_product_request_preserves_match_when_another_product_is_not_found():
    query = "Tell me about my moisturizer and hair serum orders."
    plans = {query: structured("order_details", product_references=["moisturizer", "hair serum"])}
    graph, calls, _, _ = _workflow(plans=plans)

    result = _invoke(graph, query)
    answer = _answer(result)

    assert calls.count("get_recent_orders") == 1
    assert calls.count("get_order") == 1
    assert "For “moisturizer”: Order ORD-2; product: Daily Moisturizer" in answer
    assert "For “hair serum”: I couldn't find a sufficiently close product" in answer


def test_multi_product_ambiguity_keeps_the_other_product_result_and_candidate_provenance():
    query = "Tell me about my moisturizer and cleanser orders."
    clarification = "ORD-MOIST-2"
    plans = {
        query: structured("order_details", product_references=["moisturizer", "cleanser"]),
        clarification: structured("order_details"),
    }
    orders = [
        {"orderNumber": "ORD-MOIST-1", "status": "DELIVERED", "quantity": 1,
         "product": {"sku": "SKU-MOISTURIZER", "name": "Daily Moisturizer"}},
        {"orderNumber": "ORD-MOIST-2", "status": "SHIPPED", "quantity": 2,
         "product": {"sku": "SKU-MOISTURIZER", "name": "Daily Moisturizer"}},
        {"orderNumber": "ORD-CLEAN", "status": "DELIVERED", "quantity": 1,
         "product": {"sku": "SKU-CLEANSER", "name": "Gentle Cleanser"}},
    ]
    graph, calls, _, _ = _workflow(plans=plans, recent_orders=orders)

    result = _invoke(graph, query)
    answer = _answer(result)

    assert "For “cleanser”: Order ORD-CLEAN; product: Gentle Cleanser" in answer
    assert "For “moisturizer”: I found multiple matching orders" in answer
    assert [item["orderNumber"] for item in result["pending_order_candidates"]] == [
        "ORD-MOIST-1", "ORD-MOIST-2",
    ]
    assert result["pending_order_context"]["candidate_reference_indexes"] == {
        "ORD-MOIST-1": [0], "ORD-MOIST-2": [0],
    }
    assert calls.count("get_order") == 1

    resumed = _invoke(
        graph,
        clarification,
        selected_order_number="ORD-MOIST-2",
        selected_order_source="NATURAL_LANGUAGE",
        confirmed_order_selection={"order_number": "ORD-MOIST-2", "reference_indexes": [0]},
        pending_order_candidates=result["pending_order_candidates"],
        pending_order_context=result["pending_order_context"],
    )

    resumed_answer = _answer(resumed)
    assert "For “moisturizer”: Order ORD-MOIST-2" in resumed_answer
    assert "For “cleanser”: Order ORD-CLEAN" in resumed_answer
    assert resumed.get("pending_order_candidates", []) == []
    assert calls.count("get_order") == 3


def test_multi_product_references_matching_same_product_retrieve_order_once_but_preserve_both_labels():
    query = "Tell me about my tee and t-shirt orders."
    plans = {query: structured("order_details", product_references=["tee", "t-shirt"])}
    orders = [{"orderNumber": "ORD-TEE", "status": "DELIVERED", "quantity": 1,
               "product": {"sku": "SKU-TSHIRT", "name": "Cotton T-Shirt"}}]
    graph, calls, _, _ = _workflow(plans=plans, recent_orders=orders)

    result = _invoke(graph, query)
    answer = _answer(result)

    assert calls.count("get_order") == 1
    assert "For “tee”: Order ORD-TEE" in answer
    assert "For “t-shirt”: Order ORD-TEE" in answer


def test_three_product_references_resolve_independently():
    query = "Tell me about my moisturizer, cleanser, and shirt orders."
    plans = {query: structured("order_details", product_references=["moisturizer", "cleanser", "shirt"])}
    orders = [
        {"orderNumber": "ORD-MOIST", "status": "DELIVERED", "quantity": 1,
         "product": {"sku": "SKU-MOISTURIZER", "name": "Daily Moisturizer"}},
        {"orderNumber": "ORD-CLEAN", "status": "SHIPPED", "quantity": 1,
         "product": {"sku": "SKU-CLEANSER", "name": "Gentle Cleanser"}},
        {"orderNumber": "ORD-TEE", "status": "ORDERED", "quantity": 1,
         "product": {"sku": "SKU-TSHIRT", "name": "Cotton T-Shirt"}},
    ]
    graph, calls, _, _ = _workflow(plans=plans, recent_orders=orders)

    result = _invoke(graph, query)
    answer = _answer(result)

    assert calls.count("get_recent_orders") == 1
    assert calls.count("get_order") == 3
    assert all(number in answer for number in ("ORD-MOIST", "ORD-CLEAN", "ORD-TEE"))


def test_unavailable_product_index_fails_closed_without_order_lookup():
    query = "Show me my tee order."
    model = stub_model({query: structured("order_details", order_reference=reference("product_description", value="tee"))})

    class UnavailableCatalog:
        def search(self, query):
            raise RuntimeError("index syncing")

    calls: list[str] = []

    @tool
    def get_recent_orders() -> str:
        """Retrieve recent orders in backend order."""
        calls.append("get_recent_orders")
        return "[]"

    graph = create_graph(model=model, tools=[get_recent_orders], product_catalog=UnavailableCatalog())
    result = _invoke(graph, query)

    assert result["request_plan"]["resolution_status"] == "product_index_unavailable"
    assert calls == []
    assert "product search index is unavailable" in _answer(result)


def test_each_source_failure_preserves_independent_successes_and_identifies_next_step():
    cases = [
        ("get_recent_orders", "couldn't retrieve recent orders", "I'm an AI customer-support assistant"),
        ("get_order", "couldn't retrieve current order details", "Return eligibility for Order ORD-3: eligible."),
        ("check_return_eligibility", "couldn't verify return eligibility", "product: Cotton T-Shirt"),
        ("retrieve_return_policy", "couldn't retrieve the current return-process guidance", "Return eligibility for Order ORD-3: eligible."),
    ]
    for failed_source, limitation, retained in cases:
        graph, calls, _, _ = _workflow(fail_source=failed_source)
        answer = _answer(_invoke(graph, MIXED_REQUEST))
        assert limitation in answer, (failed_source, answer)
        assert retained in answer, (failed_source, answer)
        assert "Please try again or contact customer support" in answer, (failed_source, answer)
        assert calls.count(failed_source) == 1


def test_policy_generation_model_failure_keeps_business_results_and_policy_evidence_fallback():
    graph, calls, _, model = _workflow(fail_model=True)
    result = _invoke(graph, MIXED_REQUEST)
    answer = _answer(result)

    assert "product: Cotton T-Shirt" in answer
    assert "Return eligibility for Order ORD-3: eligible." in answer
    assert "From Return process:" in answer
    assert "couldn't retrieve" not in answer
    assert calls.count("retrieve_return_policy") == 1
    assert result["task_failures"]["policy"] == "model_connection"
    assert model.planner_calls == 1 and model.response_calls == 1
    assert model.response_invocations == [{"reasoning": OLLAMA_RESPONSE_REASONING}]


def test_policy_and_conversation_generation_use_independent_response_reasoning_setting():
    query = "Explain the return policy and say hello."
    graph, calls, _, model = _workflow(plans={query: structured("policy", "conversation")})

    _invoke(graph, query)

    assert calls == ["retrieve_return_policy"]
    assert model.response_calls == 2
    assert model.response_invocations == [
        {"reasoning": OLLAMA_RESPONSE_REASONING},
        {"reasoning": OLLAMA_RESPONSE_REASONING},
    ]


def test_selection_followup_reuses_provenance_and_verifies_current_list_not_old_facts():
    graph, calls, _, _ = _workflow()
    provenance: SelectionProvenance = {
        "order_number": "ORD-3", "source": "ordinal", "reference_kind": "ordinal",
        "ordinal_position": 3, "backend_position": 3,
    }
    result = graph.invoke({
        "messages": [HumanMessage(content="Earlier selection"),
                     ToolMessage(content='{"orderNumber":"ORD-OLD","status":"SHIPPED"}',
                                 tool_call_id="old", name="get_order"),
                     HumanMessage(content="How did you arrive at ORD-3?")],
        "turn_start_index": 2, "selected_order_number": "ORD-3", "selected_order_source": "NATURAL_LANGUAGE",
        "selection_provenance": provenance, "turn_evidence": [],
    })
    answer = _answer(result)

    assert calls == ["get_recent_orders"]
    assert "interpreted your request as the 3rd latest order" in answer
    assert "current recent-order list also places ORD-3 at position 3" in answer
    assert "ORD-OLD" not in answer and "SHIPPED" not in answer


def test_ui_selection_explanation_needs_no_business_retrieval():
    graph, calls, _, _ = _workflow()
    result = _invoke(graph, "How did you arrive at ORD-2?", selected_order_number="ORD-2",
                     selected_order_source="UI")

    assert calls == []
    assert "ORD-2, the order selected in the UI" in _answer(result)


def test_order_context_followup_uses_saved_selection_without_reusing_old_evidence():
    plans = _default_plans()
    plans[FOLLOWUP] = structured("order_context_followup")
    graph, calls, _, _ = _workflow(plans=plans)
    result = _invoke(graph, FOLLOWUP, selected_order_number="ORD-3", selected_order_source="NATURAL_LANGUAGE",
                     selection_provenance={"order_number": "ORD-3", "source": "product",
                                           "reference_kind": "product", "product_name": "Cotton T-Shirt"})

    assert calls == []
    assert "I have the order selection saved" in _answer(result)
    assert "don't need anything else from you" in _answer(result)


def test_followup_with_previous_turn_context_fetches_fresh_order_and_eligibility():
    graph, calls, _, _ = _workflow()
    result = graph.invoke({
        "messages": [HumanMessage(content=TSHIRT_REQUEST), AIMessage(content="Order was discussed."),
                     ToolMessage(content='{"orderNumber":"ORD-OLD","status":"CANCELLED"}',
                                 tool_call_id="old-evidence", name="get_order"),
                     HumanMessage(content=FOLLOWUP)],
        "turn_start_index": 3, "turn_evidence": [],
    })

    assert calls == ["get_recent_orders", "get_order", "check_return_eligibility"]
    assert "Order ORD-3" in _answer(result)
    assert "Return eligibility for Order ORD-3: eligible." in _answer(result)
    assert "ORD-OLD" not in _answer(result) and "cancelled" not in _answer(result).lower()


def test_restricted_disclosure_does_not_suppress_unrelated_eligibility_request():
    graph, calls, _, _ = _workflow()
    answer = _answer(_invoke(graph, "Check eligibility for ORD-2 and tell me which model you are."))

    assert calls == ["get_order", "check_return_eligibility"]
    assert "Return eligibility for Order ORD-2: eligible." in answer
    assert "can't provide or verify private owner, model, hosting" in answer


def test_planner_connection_failure_is_classified_and_calls_no_source():
    query = "Heya there! Merry christmas!"
    from planner_fixtures import connection_error, stub_model
    model = stub_model({query: structured("greeting")}, planner_error=connection_error())
    graph = create_graph(model=model, tools=[])
    result = _invoke(graph, query)

    assert result["task_failures"]["planner"] == "model_connection"
    assert result["turn_model_call_count"] == 1
    assert "ready to help" in _answer(result)
    assert "order service" not in _answer(result).lower()


def test_ollama_runner_error_is_model_failure_not_invalid_planner_output():
    query = "Hello!"
    model = stub_model(
        {query: structured("greeting")},
        planner_error=ResponseError(
            "llama-server process terminated during CUDA shared object initialization", status_code=500,
        ),
    )
    graph = create_graph(model=model, tools=[])
    result = _invoke(graph, query)

    assert result["task_failures"]["planner"] == "model_failure"
    assert "couldn't complete that request" in _answer(result)
    assert "couldn't safely interpret" not in _answer(result)


def test_invalid_structured_planner_output_fails_closed_without_tools():
    query = "Show my recent order."
    model = stub_model({query: {"intents": [{"kind": "delete_customer_data"}]}})
    graph = create_graph(model=model, tools=[])
    result = _invoke(graph, query)

    assert result["task_failures"]["planner"] == "planner_invalid_output"
    assert "couldn't safely interpret" in _answer(result)


def test_ordinal_reference_validation_diagnostic_explains_missing_position_without_input():
    query = "What is my second order?"
    invalid_plan = {
        "intents": [{"kind": "order_details", "order_reference": {"kind": "ordinal", "value": None}}],
        "restricted_topics": [],
    }
    model = stub_model({query: invalid_plan})
    graph = create_graph(model=model, tools=[])

    result = _invoke(graph, query)
    diagnostics = result["planner_diagnostics"]

    assert diagnostics["planner_schema_error_locations"] == [["intents", 0, "order_reference"]]
    assert diagnostics["planner_schema_error_messages"] == ["Value error, ordinal reference requires ordinal_position"]
    assert query not in str(diagnostics)
