from __future__ import annotations

import json

import httpx
import pytest

from customer_support_agent.tools import SupportApiClient, _read_tool_result, build_tools


def test_support_client_uses_only_fixed_get_routes_and_bounded_recent_limits():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json=[] if request.url.path.endswith("recent") else {"orderNumber": "ORD/1"})

    client = SupportApiClient("http://support/api")
    client.client.close()
    client.client = httpx.Client(base_url="http://support/api", transport=httpx.MockTransport(handler))
    client.get_order("ORD-1")
    client.get_recent_orders()
    client.get_recent_orders(limit=10)
    client.check_return_eligibility("ORD-1")

    assert all(request.method == "GET" for request in seen)
    assert seen[0].url.path == "/api/orders/ORD-1"
    assert str(seen[1].url.params) == "limit=3"
    assert str(seen[2].url.params) == "limit=10"
    assert seen[3].url.path == "/api/orders/ORD-1/return-eligibility"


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


def test_support_client_retries_one_transient_server_failure():
    attempts = []

    def handler(request: httpx.Request):
        attempts.append(request)
        if len(attempts) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"orderNumber": "ORD-1"})

    client = SupportApiClient("http://support/api")
    client.client.close()
    client.client = httpx.Client(base_url="http://support/api", transport=httpx.MockTransport(handler))

    assert client.get_order("ORD-1") == {"orderNumber": "ORD-1"}
    assert len(attempts) == 2


def test_support_client_does_not_retry_permanent_client_error():
    attempts = []

    def handler(request: httpx.Request):
        attempts.append(request)
        return httpx.Response(404, json={"code": "NOT_FOUND"})

    client = SupportApiClient("http://support/api")
    client.client.close()
    client.client = httpx.Client(base_url="http://support/api", transport=httpx.MockTransport(handler))

    with pytest.raises(httpx.HTTPStatusError):
        client.get_order("ORD-MISSING")
    assert len(attempts) == 1


def test_read_tool_error_is_normalized_without_exposing_exception_text():
    response = httpx.Response(404, request=httpx.Request("GET", "http://support/api/orders/ORD-MISSING"))
    error = httpx.HTTPStatusError("private backend detail", request=response.request, response=response)

    def fail():
        raise error

    result = json.loads(_read_tool_result(fail))

    assert result == {"sourceError": "not_found"}
    assert "private backend detail" not in json.dumps(result)
