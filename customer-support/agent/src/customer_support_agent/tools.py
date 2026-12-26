from __future__ import annotations

import json
from urllib.parse import quote
from typing import Any

import httpx
from langchain_core.tools import tool

from customer_support_agent.policy_rag import OllamaEmbeddings, PolicyIndex, PolicyNotIndexedError, StalePolicyIndexError
from customer_support_agent.settings import (
    POLICY_DOCUMENT_PATH,
    POLICY_INDEX_PATH,
    SUPPORT_API_BASE_URL,
    SUPPORT_API_TIMEOUT_SECONDS,
)
from customer_support_agent.telemetry import (
    get_configured_langfuse_client,
    safe_observation,
    safe_update_observation,
)


class SupportApiClient:
    """Small, fixed-path client for the Spring application's read APIs."""

    def __init__(self, base_url: str = SUPPORT_API_BASE_URL, timeout: float = SUPPORT_API_TIMEOUT_SECONDS):
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(base_url=self.base_url, timeout=timeout)

    def _get_json(self, path: str, params: dict | None = None) -> Any:
        """Retry a transient read failure once; never retry a client/business error."""
        for attempt in range(2):
            try:
                response = self.client.get(path, params=params)
            except httpx.TransportError:
                if attempt == 0:
                    continue
                raise
            if response.status_code >= 500 and attempt == 0:
                continue
            response.raise_for_status()
            return response.json()
        raise RuntimeError("Read request retry loop ended unexpectedly")

    def get_order(self, order_number: str) -> dict[str, Any]:
        return self._get_json(f"/orders/{quote(order_number, safe='')}")

    def get_recent_orders(self, limit: int = 3) -> list[dict[str, Any]]:
        if not 1 <= limit <= 10:
            raise ValueError("recent-order limit must be between 1 and 10")
        return self._get_json("/orders/recent", params={"limit": limit})

    def get_products(self) -> list[dict[str, Any]]:
        """Retrieve the complete, unpaginated product catalog from Spring Boot."""
        return self._get_json("/products")

    def check_return_eligibility(self, order_number: str) -> dict[str, Any]:
        return self._get_json(f"/orders/{quote(order_number, safe='')}/return-eligibility")


def _read_tool_result(operation) -> str:
    """Keep downstream errors typed and customer-safe without exposing exception details."""
    try:
        return json.dumps(operation())
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        kind = "not_found" if status == 404 else "invalid_request" if 400 <= status < 500 else "unavailable"
        return json.dumps({"sourceError": kind})
    except (httpx.TransportError, TimeoutError):
        return json.dumps({"sourceError": "unavailable"})
    except StalePolicyIndexError:
        return json.dumps({"sourceError": "stale_policy_index"})
    except PolicyNotIndexedError:
        return json.dumps({"sourceError": "policy_not_indexed"})
    except Exception:
        return json.dumps({"sourceError": "unavailable"})


def build_tools(
    support: SupportApiClient | None = None,
    policy_index: PolicyIndex | None = None,
) -> list[Any]:
    support = support or SupportApiClient()
    policy_index = policy_index or PolicyIndex(POLICY_INDEX_PATH, OllamaEmbeddings())

    @tool
    def get_order(orderNumber: str) -> str:
        """Retrieve the current status and details for one order identified by its order number."""
        return _read_tool_result(lambda: support.get_order(orderNumber))

    @tool
    def get_recent_orders(limit: int = 3) -> str:
        """Retrieve recent orders for the single demo customer, up to ten in backend order."""
        return _read_tool_result(lambda: support.get_recent_orders(limit))

    @tool
    def check_return_eligibility(orderNumber: str) -> str:
        """Retrieve the authoritative deterministic return eligibility result for a known order."""
        return _read_tool_result(lambda: support.check_return_eligibility(orderNumber))

    @tool
    def retrieve_return_policy(query: str, productType: str | None = None) -> str:
        """Retrieve policy passages relevant to a return or refund policy question."""
        search_query = f"{productType}: {query}" if productType else query
        def retrieve():
            with safe_observation(
                get_configured_langfuse_client(),
                name="retrieve-return-policy",
                as_type="retriever",
            ) as observation:
                results = policy_index.search(search_query, POLICY_DOCUMENT_PATH, limit=3)
                safe_update_observation(observation, output={
                    "chunkCount": len(results),
                    "sectionTitles": list(dict.fromkeys(item.section_title for item in results)),
                    "documentHashes": list(dict.fromkeys(item.document_hash for item in results)),
                })
            return {"chunks": [
                {"chunkId": item.chunk_id, "sectionTitle": item.section_title, "text": item.text,
                 "sourcePath": item.source_path, "documentHash": item.document_hash, "score": item.score}
                for item in results
            ]}

        return _read_tool_result(retrieve)

    return [get_order, get_recent_orders, check_return_eligibility, retrieve_return_policy]
