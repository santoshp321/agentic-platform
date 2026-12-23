from __future__ import annotations

import json

import httpx

from customer_support_agent.tools import SupportApiClient, build_tools


def test_support_client_uses_only_fixed_get_routes_and_recent_limit_three():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json=[] if request.url.path.endswith("recent") else {"orderNumber": "ORD/1"})

    client = SupportApiClient("http://support/api")
    client.client.close()
    client.client = httpx.Client(base_url="http://support/api", transport=httpx.MockTransport(handler))
    client.get_order("ORD-1")
    client.get_recent_orders()
    client.check_return_eligibility("ORD-1")

    assert all(request.method == "GET" for request in seen)
    assert seen[0].url.path == "/api/orders/ORD-1"
    assert str(seen[1].url.params) == "limit=3"
    assert seen[2].url.path == "/api/orders/ORD-1/return-eligibility"


def test_registry_contains_only_fixed_read_only_tools():
    class FakeSupport:
        def get_order(self, order_number): return {"orderNumber": order_number}
        def get_recent_orders(self): return []
        def check_return_eligibility(self, order_number): return {"eligible": True}

    class FakeIndex:
        def search(self, query, policy_path, limit): return []

    tools = build_tools(FakeSupport(), FakeIndex())
    assert {item.name for item in tools} == {"get_order", "get_recent_orders", "check_return_eligibility", "retrieve_return_policy"}
    assert all(item.name not in {"create_order", "request_return", "change_status"} for item in tools)
    policy_result = next(item for item in tools if item.name == "retrieve_return_policy").invoke({"query": "returns"})
    assert json.loads(policy_result) == {"chunks": []}
