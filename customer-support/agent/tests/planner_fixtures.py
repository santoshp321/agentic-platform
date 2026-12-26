from __future__ import annotations

import json
from collections.abc import Mapping

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableLambda

from customer_support_agent.request_planning import PlannerSchema, plan_request


def reference(kind: str, value: str | None = None, ordinal_position: int | None = None):
    data = {"kind": kind}
    if value is not None:
        data["value"] = value
    if ordinal_position is not None:
        data["ordinal_position"] = ordinal_position
    return PlannerSchema.OrderReference.model_validate(data)


def structured(*kinds: str, order_reference=None, restricted_topics: list[str] | None = None,
               collection_quantity: int | None = None, product_references: list[str] | None = None):
    return PlannerSchema(
        intents=[PlannerSchema.Intent(
            kind=kind,
            order_reference=order_reference,
            product_references=product_references if kind in {
                "order_details", "order_status", "shipment_status", "eligibility", "refund_status",
            } else None,
            collection_quantity=collection_quantity if kind == "order_collection" else None,
        ) for kind in kinds],
        restricted_topics=restricted_topics or [],
    )


def normalized(*kinds: str, order_reference=None, restricted_topics: list[str] | None = None,
               selected_order_number: str | None = None, selected_order_source: str | None = None,
               selection_provenance: dict | None = None):
    return plan_request(
        structured(*kinds, order_reference=order_reference, restricted_topics=restricted_topics),
        selected_order_number, selected_order_source, selection_provenance,
    )


class StubModel:
    """Test double whose plan is a fixture, never a natural-language classifier."""

    def __init__(self, plans: Mapping[str, PlannerSchema | dict], *, response: str = "Policy response.",
                 planner_error: Exception | None = None, response_error: Exception | None = None,
                 planner_metadata: dict | None = None):
        self.plans = dict(plans)
        self.response = response
        self.planner_error = planner_error
        self.response_error = response_error
        self.planner_metadata = planner_metadata or {}
        self.planner_calls = 0
        self.response_calls = 0
        self.structured_include_raw = False
        self.response_inputs = []
        self.response_invocations = []
        self.planner_inputs = []
        self.structured_schema = None
        self.structured_method = None
        self.planner_generation_binding = None
        self.temperature = 0

    def bind(self, **kwargs):
        self.planner_generation_binding = kwargs
        structured_format = kwargs.get("ls_structured_output_format", {})
        self.structured_schema = structured_format.get("schema")
        self.structured_method = structured_format.get("kwargs", {}).get("method")
        self.structured_include_raw = True
        return RunnableLambda(self.invoke_structured)

    def invoke(self, messages, **kwargs):
        self.response_calls += 1
        self.response_inputs = messages
        self.response_invocations.append(kwargs)
        if self.response_error:
            raise self.response_error
        return AIMessage(content=self.response)

    def invoke_structured(self, messages):
        self.planner_calls += 1
        self.planner_inputs.append(messages)
        if self.planner_error:
            raise self.planner_error
        message = next(item for item in reversed(messages) if isinstance(item, HumanMessage))
        plan = self.plans.get(str(message.content))
        if plan is None:
            raise AssertionError(f"No structured planner fixture for: {message.content}")
        plan_data = plan.model_dump() if isinstance(plan, PlannerSchema) else plan
        return AIMessage(content=json.dumps(plan_data), response_metadata=self.planner_metadata)


def stub_model(plans: Mapping[str, PlannerSchema | dict], **kwargs) -> StubModel:
    return StubModel(plans, **kwargs)


def connection_error() -> Exception:
    return httpx.ConnectError("Ollama unavailable")
