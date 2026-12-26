from __future__ import annotations

import pytest
import threading

from customer_support_agent.product_catalog import (
    ProductCatalogService,
    ProductIndexUnavailable,
    resolve_product_orders,
)


class FakeEmbeddings:
    model_name = "fake-semantic-embeddings"

    def __init__(self):
        self.calls: list[str] = []
        self.fail_on: set[str] = set()

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            self.calls.append(text)
            if text in self.fail_on:
                raise RuntimeError("simulated embedding failure")
            normalized = text.casefold()
            if "shirt" in normalized or "tee" in normalized or normalized == "cotton":
                vectors.append([1.0, 0.0, 0.0])
            elif "moisturizer" in normalized:
                vectors.append([0.0, 1.0, 0.0])
            else:
                vectors.append([0.0, 0.0, 1.0])
        return vectors


class FakeSupport:
    def __init__(self, products):
        self.products = products

    def get_products(self):
        return list(self.products)


def product(sku: str, name: str, product_type: str = "APPAREL"):
    return {"sku": sku, "name": name, "type": product_type, "finalSale": False}


def test_startup_backfill_indexes_entire_catalog_and_is_idempotent(tmp_path):
    support = FakeSupport([product("SKU-TEE", "Cotton T-Shirt"), product("SKU-MOIST", "Daily Moisturizer", "BEAUTY")])
    embeddings = FakeEmbeddings()
    service = ProductCatalogService(support, embeddings, index_path=tmp_path / "products", min_score=0.5)
    try:
        first = service.sync_from_source()
        embedding_call_count = len(embeddings.calls)

        assert first["status"] == "ready"
        assert first["catalogCount"] == 2
        assert first["indexedCount"] == 2
        assert first["failedCount"] == 0
        assert service._get_index().existing().keys() == {"SKU-TEE", "SKU-MOIST"}
        assert service.search("tee") == [pytest.approx({"product_id": "SKU-TEE", "name": "Cotton T-Shirt", "product_type": "APPAREL", "score": 1.0})]
        embedding_call_count = len(embeddings.calls)

        second = service.sync_from_source()

        assert second["status"] == "ready"
        assert second["indexedCount"] == 2
        assert second["updatedCount"] == 0
        assert len(embeddings.calls) == embedding_call_count
        assert service._get_index().collection.count() == 2
    finally:
        service.close()


def test_catalog_updates_and_deletions_reconcile_existing_sku_records(tmp_path):
    support = FakeSupport([product("SKU-TEE", "Cotton T-Shirt"), product("SKU-MOIST", "Daily Moisturizer", "BEAUTY")])
    service = ProductCatalogService(support, FakeEmbeddings(), index_path=tmp_path / "products")
    try:
        service.sync_from_source()
        support.products = [product("SKU-TEE", "Organic Cotton T-Shirt")]

        updated = service.sync_from_source()

        assert updated["status"] == "ready"
        assert updated["updatedCount"] == 1
        assert updated["deletedCount"] == 1
        indexed = service._get_index().existing()
        assert set(indexed) == {"SKU-TEE"}
        assert indexed["SKU-TEE"]["name"] == "Organic Cotton T-Shirt"
    finally:
        service.close()


def test_partial_embedding_failure_is_observable_and_retryable(tmp_path):
    support = FakeSupport([product("SKU-TEE", "Cotton T-Shirt"), product("SKU-MOIST", "Daily Moisturizer", "BEAUTY")])
    embeddings = FakeEmbeddings()
    embeddings.fail_on.add("Product name: Daily Moisturizer. Product category: BEAUTY.")
    service = ProductCatalogService(support, embeddings, index_path=tmp_path / "products")
    try:
        result = service.sync_from_source()
        assert result["status"] == "partial"
        assert result["failedCount"] == 1
        assert result["failedProductIds"] == ["SKU-MOIST"]
        assert result["unindexedProductIds"] == []
        with pytest.raises(ProductIndexUnavailable):
            service.search("tee")

        embeddings.fail_on.clear()
        retried = service.sync_from_source()
        assert retried["status"] == "ready"
        assert retried["failedCount"] == 0
        assert retried["indexedCount"] == 2
    finally:
        service.close()


def test_background_catalog_sync_returns_while_authoritative_fetch_is_still_running(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class BlockingSupport(FakeSupport):
        def get_products(self):
            started.set()
            assert release.wait(timeout=3)
            return [product("SKU-TEE", "Cotton T-Shirt")]

    service = ProductCatalogService(BlockingSupport([]), FakeEmbeddings(), index_path=tmp_path / "products")
    try:
        thread = service.start_background_sync()
        assert started.wait(timeout=1)
        assert thread.is_alive()
        release.set()
        thread.join(timeout=3)
        assert not thread.is_alive()
        assert service.status()["status"] == "ready"
    finally:
        release.set()
        service.close()


def test_semantic_candidates_must_be_owned_and_close_products_are_ambiguous():
    candidate_a = {"product_id": "SKU-A", "name": "Cotton T-Shirt", "score": 0.91}
    candidate_b = {"product_id": "SKU-B", "name": "Graphic Tee", "score": 0.86}
    orders = [
        {"orderNumber": "ORD-A", "product": {"sku": "SKU-A", "name": "Cotton T-Shirt"}},
        {"orderNumber": "ORD-B", "product": {"sku": "SKU-B", "name": "Graphic Tee"}},
    ]

    result = resolve_product_orders([candidate_a, candidate_b], orders, score_margin=0.08)

    assert result["outcome"] == "AMBIGUOUS_PRODUCTS"
    assert [item["orderNumber"] for item in result["orders"]] == ["ORD-A", "ORD-B"]
    assert set(result["matched_product_ids"]) == {"SKU-A", "SKU-B"}

    no_ownership = resolve_product_orders([candidate_a], [
        {"orderNumber": "ORD-OTHER", "product": {"sku": "SKU-OTHER", "name": "Desk Lamp"}},
    ], score_margin=0.08)
    assert no_ownership["outcome"] == "NOT_FOUND"


def test_multiple_orders_for_one_semantic_product_are_ambiguous():
    result = resolve_product_orders(
        [{"product_id": "SKU-TEE", "name": "Cotton T-Shirt", "score": 0.95}],
        [
            {"orderNumber": "ORD-1", "product": {"sku": "SKU-TEE"}},
            {"orderNumber": "ORD-2", "product": {"sku": "SKU-TEE"}},
        ],
        score_margin=0.08,
    )

    assert result["outcome"] == "AMBIGUOUS_ORDERS"
    assert len(result["orders"]) == 2
