from __future__ import annotations

import json
from urllib.parse import quote
from typing import Any

import httpx
from langchain_core.tools import tool

from customer_support_agent.policy_rag import OllamaEmbeddings, PolicyIndex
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

    def get_order(self, order_number: str) -> dict[str, Any]:
        response = self.client.get(f"/orders/{quote(order_number, safe='')}")
        response.raise_for_status()
        return response.json()

    def get_recent_orders(self) -> list[dict[str, Any]]:
        response = self.client.get("/orders/recent", params={"limit": 3})
        response.raise_for_status()
        return response.json()

    def check_return_eligibility(self, order_number: str) -> dict[str, Any]:
        response = self.client.get(f"/orders/{quote(order_number, safe='')}/return-eligibility")
        response.raise_for_status()
        return response.json()


def build_tools(
    support: SupportApiClient | None = None,
    policy_index: PolicyIndex | None = None,
) -> list[Any]:
    support = support or SupportApiClient()
    policy_index = policy_index or PolicyIndex(POLICY_INDEX_PATH, OllamaEmbeddings())

    @tool
    def get_order(orderNumber: str) -> str:
        """Retrieve the current status and details for one order identified by its order number."""
        return json.dumps(support.get_order(orderNumber))

    @tool
    def get_recent_orders() -> str:
        """Retrieve exactly the three most recently created orders for the single demo customer."""
        return json.dumps(support.get_recent_orders())

    @tool
    def check_return_eligibility(orderNumber: str) -> str:
        """Retrieve the authoritative deterministic return eligibility result for a known order."""
        return json.dumps(support.check_return_eligibility(orderNumber))

    @tool
    def retrieve_return_policy(query: str, productType: str | None = None) -> str:
        """Retrieve policy passages relevant to a return or refund policy question."""
        search_query = f"{productType}: {query}" if productType else query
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
        return json.dumps({"chunks": [
            {"chunkId": item.chunk_id, "sectionTitle": item.section_title, "text": item.text,
             "sourcePath": item.source_path, "documentHash": item.document_hash, "score": item.score}
            for item in results
        ]})

    return [get_order, get_recent_orders, check_return_eligibility, retrieve_return_policy]
