from __future__ import annotations

from collections.abc import Mapping

import httpx
from langchain_core.messages import AIMessage, HumanMessage

from customer_support_agent.request_planning import PlannerSchema, plan_request


def reference(kind: str, value: str | None = None, ordinal_position: int | None = None):
    data = {"kind": kind}
    if value is not None:
        data["value"] = value
    if ordinal_position is not None:
        data["ordinal_position"] = ordinal_position
    return PlannerSchema.OrderReference.model_validate(data)


def structured(*kinds: str, order_reference=None, restricted_topics: list[str] | None = None):
    return PlannerSchema(
        intents=[PlannerSchema.Intent(kind=kind, order_reference=order_reference) for kind in kinds],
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
        self.structured_schema = None
        self.structured_method = None

    def with_structured_output(self, schema, method: str):
        self.structured_schema = schema
        self.structured_method = method
        return self

    def invoke(self, messages):
        self.response_calls += 1
        self.response_inputs = messages
        if self.response_error:
            raise self.response_error
        return AIMessage(content=self.response)

    def invoke_structured(self, messages):
        self.planner_calls += 1
        if self.planner_error:
            raise self.planner_error
        message = next(item for item in reversed(messages) if isinstance(item, HumanMessage))
        plan = self.plans.get(str(message.content))
        if plan is None:
            raise AssertionError(f"No structured planner fixture for: {message.content}")
        if self.structured_include_raw:
            return {
                "raw": AIMessage(content="", response_metadata=self.planner_metadata),
                "parsed": plan,
                "parsing_error": None,
            }
        return plan


class StubStructuredRunnable:
    def __init__(self, model: StubModel):
        self.model = model

    def invoke(self, messages):
        return self.model.invoke_structured(messages)


def stub_model(plans: Mapping[str, PlannerSchema | dict], **kwargs) -> StubModel:
    model = StubModel(plans, **kwargs)
    model.with_structured_output = lambda schema, method, include_raw=False: _bind_structured(
        model, schema, method, include_raw
    )
    return model


def _bind_structured(model: StubModel, schema, method, include_raw=False):
    model.structured_schema = schema
    model.structured_method = method
    model.structured_include_raw = include_raw
    return StubStructuredRunnable(model)


def connection_error() -> Exception:
    return httpx.ConnectError("Ollama unavailable")
