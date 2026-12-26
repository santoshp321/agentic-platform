from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import chromadb

from customer_support_agent.policy_rag import EMBEDDING_MODEL, OllamaEmbeddings
from customer_support_agent.settings import (
    OLLAMA_EMBEDDING_TIMEOUT_SECONDS,
    PRODUCT_INDEX_PATH,
    PRODUCT_MATCH_MIN_SCORE,
    PRODUCT_SEARCH_LIMIT,
)
from customer_support_agent.telemetry import (
    get_configured_langfuse_client,
    safe_observation,
    safe_update_observation,
)
from customer_support_agent.tools import SupportApiClient

logger = logging.getLogger(__name__)
PRODUCT_COLLECTION_NAME = "product_catalog"


class ProductIndexUnavailable(RuntimeError):
    """The catalog index is not complete and safe to query."""


class ProductCatalogIndex:
    """Persistent product-only Chroma collection; order records are never indexed."""

    def __init__(self, path: Path, embedding_model: str = EMBEDDING_MODEL):
        self.client = chromadb.PersistentClient(path=str(path))
        self.collection = self.client.get_or_create_collection(
            name=PRODUCT_COLLECTION_NAME,
            metadata={"hnsw:space": "cosine", "embedding_model": embedding_model, "record_type": "product"},
        )

    def existing(self) -> dict[str, dict[str, Any]]:
        result = self.collection.get(include=["metadatas"])
        ids = result.get("ids", [])
        metadatas = result.get("metadatas", [])
        return {
            product_id: metadata or {}
            for product_id, metadata in zip(ids, metadatas)
        }

    def upsert(self, product_id: str, document: str, embedding: list[float], metadata: dict[str, Any]) -> None:
        self.collection.upsert(
            ids=[product_id],
            documents=[document],
            embeddings=[embedding],
            metadatas=[metadata],
        )

    def delete(self, product_ids: list[str]) -> None:
        if product_ids:
            self.collection.delete(ids=product_ids)

    def query(self, embedding: list[float], limit: int) -> list[dict[str, Any]]:
        count = self.collection.count()
        if count == 0:
            return []
        result = self.collection.query(
            query_embeddings=[embedding],
            n_results=min(limit, count),
            include=["metadatas", "distances"],
        )
        ids = result.get("ids", [[]])[0]
        metadatas = result.get("metadatas", [[]])[0]
        distances = result.get("distances", [[]])[0]
        return [
            {
                "product_id": product_id,
                "name": metadata.get("name"),
                "product_type": metadata.get("product_type"),
                "score": 1.0 - float(distance),
            }
            for product_id, metadata, distance in zip(ids, metadatas, distances)
            if isinstance(metadata, dict) and isinstance(metadata.get("name"), str)
        ]


class ProductCatalogService:
    """Synchronize the authoritative Spring catalog and resolve text to product IDs."""

    def __init__(
        self,
        support: SupportApiClient | None = None,
        embeddings: OllamaEmbeddings | None = None,
        *,
        index_path: Path = PRODUCT_INDEX_PATH,
        embedding_model: str = EMBEDDING_MODEL,
        min_score: float = PRODUCT_MATCH_MIN_SCORE,
        search_limit: int = PRODUCT_SEARCH_LIMIT,
    ):
        self.support = support or SupportApiClient()
        self.embeddings = embeddings or OllamaEmbeddings(
            model_name=embedding_model,
            timeout=OLLAMA_EMBEDDING_TIMEOUT_SECONDS,
        )
        self.index_path = index_path
        self.embedding_model = embedding_model
        self.min_score = min_score
        self.search_limit = search_limit
        self._index: ProductCatalogIndex | None = None
        self._index_lock = threading.RLock()
        self._status_lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._status: dict[str, Any] = {
            "status": "not_started",
            "catalogCount": None,
            "indexedCount": 0,
            "updatedCount": 0,
            "failedCount": 0,
            "deletedCount": 0,
            "pendingCount": None,
            "unindexedProductIds": [],
            "failedProductIds": [],
            "lastStartedAt": None,
            "lastCompletedAt": None,
            "lastErrorType": None,
        }
        self._background_thread: threading.Thread | None = None

    def status(self) -> dict[str, Any]:
        with self._status_lock:
            return dict(self._status)

    def start_background_sync(self, *, rebuild: bool = False) -> threading.Thread:
        """Start backfill off the app startup path and return immediately."""
        with self._status_lock:
            if self._background_thread and self._background_thread.is_alive():
                return self._background_thread
            thread = threading.Thread(
                target=self.sync_from_source,
                kwargs={"rebuild": rebuild},
                name="product-catalog-index-sync",
                daemon=True,
            )
            self._background_thread = thread
            thread.start()
            return thread

    def sync_from_source(self, *, rebuild: bool = False) -> dict[str, Any]:
        """Fetch the entire catalog, idempotently upsert it, and remove deleted SKUs."""
        if not self._sync_lock.acquire(blocking=False):
            return self.status()
        started = time.perf_counter()
        started_at = _now_utc()
        client = get_configured_langfuse_client()
        with safe_observation(
            client,
            name="product-catalog-backfill",
            as_type="span",
            metadata={"collection": PRODUCT_COLLECTION_NAME, "embeddingModel": self.embedding_model},
        ) as observation:
            with self._status_lock:
                self._status.update({
                    "status": "running",
                    "catalogCount": None,
                    "indexedCount": 0,
                    "updatedCount": 0,
                    "failedCount": 0,
                    "deletedCount": 0,
                    "pendingCount": None,
                    "unindexedProductIds": [],
                    "failedProductIds": [],
                    "lastStartedAt": started_at,
                    "lastErrorType": None,
                })
            try:
                products = self.support.get_products()
                if not isinstance(products, list):
                    raise ValueError("product catalog response must be a list")
                index = self._get_index()
                existing = index.existing()
                valid, invalid_ids = _validate_catalog(products)
                catalog_ids = {product["sku"] for product in valid}
                unindexed = set(catalog_ids)
                failed = list(invalid_ids)
                indexed_count = 0
                updated_count = 0
                deleted_count = 0
                with self._status_lock:
                    self._status.update({
                        "catalogCount": len(products),
                        "pendingCount": len(unindexed) + len(invalid_ids),
                        "unindexedProductIds": sorted(unindexed) + invalid_ids,
                    })

                for product in valid:
                    sku = product["sku"]
                    document = _product_document(product)
                    digest = _content_hash(product, document, self.embedding_model)
                    previous = existing.get(sku)
                    if not rebuild and previous and previous.get("content_hash") == digest:
                        indexed_count += 1
                        unindexed.discard(sku)
                        self._update_sync_progress(indexed_count, updated_count, failed, unindexed, invalid_ids)
                        continue
                    try:
                        vectors = self.embeddings.embed([document])
                        if len(vectors) != 1 or not _valid_vector(vectors[0]):
                            raise ValueError("embedding response must contain one non-empty finite vector")
                        metadata = {
                            "sku": sku,
                            "name": product["name"],
                            "product_type": product["type"],
                            "final_sale": product["finalSale"],
                            "embedding_model": self.embedding_model,
                            "content_hash": digest,
                        }
                        with self._index_lock:
                            index.upsert(sku, document, vectors[0], metadata)
                        indexed_count += 1
                        if previous is not None:
                            updated_count += 1
                    except Exception as error:
                        failed.append(sku)
                        logger.warning(
                            "product_index_item_failed product_id=%s error_type=%s",
                            sku,
                            type(error).__name__,
                        )
                    unindexed.discard(sku)
                    self._update_sync_progress(indexed_count, updated_count, failed, unindexed, invalid_ids)

                # Do not prune if a catalog record was malformed: its prior SKU is unknown.
                if not invalid_ids:
                    stale_ids = sorted(set(existing) - catalog_ids)
                    with self._index_lock:
                        index.delete(stale_ids)
                    deleted_count = len(stale_ids)

                state = "ready" if not failed else "partial"
                completed_at = _now_utc()
                with self._status_lock:
                    self._status.update({
                        "status": state,
                        "catalogCount": len(products),
                        "indexedCount": indexed_count,
                        "updatedCount": updated_count,
                        "failedCount": len(failed),
                        "deletedCount": deleted_count,
                        "pendingCount": len(unindexed) + len(invalid_ids),
                        "unindexedProductIds": sorted(unindexed) + invalid_ids,
                        "failedProductIds": sorted(set(failed)),
                        "lastCompletedAt": completed_at,
                        "lastErrorType": None if not failed else "ProductIndexItemFailure",
                    })
                result = self.status()
                elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
                safe_update_observation(observation, output={
                    "outcome": state,
                    "discovered": len(products),
                    "indexed": indexed_count,
                    "updated": updated_count,
                    "failed": len(failed),
                    "deleted": deleted_count,
                    "durationMs": elapsed_ms,
                    "rebuild": rebuild,
                })
                logger.info(
                    "product_catalog_sync_completed status=%s discovered=%d indexed=%d updated=%d failed=%d deleted=%d duration_ms=%.1f",
                    state,
                    len(products),
                    indexed_count,
                    updated_count,
                    len(failed),
                    deleted_count,
                    elapsed_ms,
                )
                return result
            except Exception as error:
                completed_at = _now_utc()
                with self._status_lock:
                    self._status.update({
                        "status": "failed",
                        "lastCompletedAt": completed_at,
                        "lastErrorType": type(error).__name__,
                    })
                safe_update_observation(observation, output={
                    "outcome": "failed",
                    "errorType": type(error).__name__,
                    "durationMs": round((time.perf_counter() - started) * 1000, 1),
                    "rebuild": rebuild,
                }, level="ERROR")
                logger.warning("product_catalog_sync_failed error_type=%s", type(error).__name__)
                return self.status()
            finally:
                self._sync_lock.release()

    def search(self, query: str) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("product reference must not be blank")
        state = self.status()["status"]
        if state != "ready":
            raise ProductIndexUnavailable(f"product index status is {state}")
        index = self._get_index()
        total_started = time.perf_counter()
        client = get_configured_langfuse_client()
        outcome = "error"
        candidates: list[dict[str, Any]] = []
        try:
            embedding_started = time.perf_counter()
            with safe_observation(client, name="product-query-embedding", as_type="span") as observation:
                vectors = self.embeddings.embed([query.strip()])
                if len(vectors) != 1 or not _valid_vector(vectors[0]):
                    raise ValueError("query embedding response must contain one non-empty finite vector")
                safe_update_observation(observation, output={
                    "outcome": "success",
                    "durationMs": round((time.perf_counter() - embedding_started) * 1000, 1),
                    "vectorDimensions": len(vectors[0]),
                })

            query_started = time.perf_counter()
            with safe_observation(client, name="product-chroma-query", as_type="span") as observation:
                raw_candidates = index.query(vectors[0], self.search_limit)
                safe_update_observation(observation, output={
                    "outcome": "success",
                    "durationMs": round((time.perf_counter() - query_started) * 1000, 1),
                    "candidateCount": len(raw_candidates),
                    "scores": [round(item["score"], 4) for item in raw_candidates[:self.search_limit]],
                })

            retrieval_started = time.perf_counter()
            with safe_observation(client, name="product-candidate-retrieval", as_type="span") as observation:
                candidates = [
                    item for item in raw_candidates
                    if math.isfinite(item["score"]) and item["score"] >= self.min_score
                ]
                safe_update_observation(observation, output={
                    "outcome": "candidates" if candidates else "not_found",
                    "durationMs": round((time.perf_counter() - retrieval_started) * 1000, 1),
                    "candidateCount": len(raw_candidates),
                    "relevantCandidateCount": len(candidates),
                    "minimumSimilarity": self.min_score,
                    "scores": [round(item["score"], 4) for item in candidates],
                })
            outcome = "candidates" if candidates else "not_found"
            return candidates
        finally:
            with safe_observation(client, name="product-semantic-search", as_type="span") as observation:
                safe_update_observation(observation, output={
                    "outcome": outcome,
                    "durationMs": round((time.perf_counter() - total_started) * 1000, 1),
                    "candidateCount": len(candidates),
                })

    def close(self) -> None:
        client = getattr(self.support, "client", None)
        if client is not None:
            try:
                client.close()
            except Exception:
                logger.debug("product catalog HTTP client close failed", exc_info=True)
        ollama_client = getattr(self.embeddings, "client", None)
        if ollama_client is not None:
            try:
                ollama_client.close()
            except Exception:
                logger.debug("product embedding client close failed", exc_info=True)

    def shutdown(self, timeout: float = 1.0) -> None:
        """Give the best-effort startup sync a short grace period during app shutdown."""
        thread = self._background_thread
        if thread and thread.is_alive():
            thread.join(timeout=max(0.0, timeout))
        if not thread or not thread.is_alive():
            self.close()

    def _get_index(self) -> ProductCatalogIndex:
        with self._index_lock:
            if self._index is None:
                self.index_path.mkdir(parents=True, exist_ok=True)
                self._index = ProductCatalogIndex(self.index_path, self.embedding_model)
            return self._index

    def _update_sync_progress(
        self,
        indexed: int,
        updated: int,
        failed: list[str],
        unindexed: set[str],
        invalid: list[str],
    ) -> None:
        with self._status_lock:
            self._status.update({
                "indexedCount": indexed,
                "updatedCount": updated,
                "failedCount": len(failed),
                "pendingCount": len(unindexed) + len(invalid),
                "unindexedProductIds": sorted(unindexed) + invalid,
                "failedProductIds": sorted(set(failed)),
            })


def resolve_product_orders(
    candidates: list[dict[str, Any]],
    recent_orders: list[dict[str, Any]],
    *,
    score_margin: float,
) -> dict[str, Any]:
    """Intersect semantic catalog candidates with fresh order evidence."""
    by_product: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        product_id = candidate.get("product_id")
        score = candidate.get("score")
        if isinstance(product_id, str) and isinstance(score, (int, float)):
            by_product[product_id] = candidate

    ranked = sorted(by_product, key=lambda sku: float(by_product[sku]["score"]), reverse=True)
    if not ranked:
        return {"outcome": "NOT_FOUND", "orders": [], "matched_product_ids": []}
    best = ranked[0]
    plausible_products = [
        sku for sku in ranked
        if float(by_product[best]["score"]) - float(by_product[sku]["score"]) < score_margin
    ]
    owned: dict[str, list[dict[str, Any]]] = {}
    for order in recent_orders:
        product = order.get("product") if isinstance(order, dict) else None
        sku = product.get("sku") if isinstance(product, dict) else None
        if isinstance(sku, str) and sku in plausible_products:
            owned.setdefault(sku, []).append(order)
    matching_orders: list[dict[str, Any]] = []
    seen_orders: set[str] = set()
    for sku in plausible_products:
        for order in owned.get(sku, []):
            order_number = order.get("orderNumber")
            if not isinstance(order_number, str) or order_number.upper() in seen_orders:
                continue
            seen_orders.add(order_number.upper())
            matching_orders.append(order)
    if len(plausible_products) > 1:
        return {
            "outcome": "AMBIGUOUS_PRODUCTS",
            "orders": matching_orders,
            "matched_product_ids": plausible_products,
        }
    if best not in owned or not matching_orders:
        return {"outcome": "NOT_FOUND", "orders": [], "matched_product_ids": []}

    if len(matching_orders) > 1:
        return {"outcome": "AMBIGUOUS_ORDERS", "orders": matching_orders, "matched_product_ids": [best]}
    return {"outcome": "MATCHED", "orders": matching_orders, "matched_product_ids": [best]}


def _validate_catalog(products: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    valid: list[dict[str, Any]] = []
    invalid: list[str] = []
    seen: set[str] = set()
    for index, product in enumerate(products):
        if not isinstance(product, dict):
            invalid.append(f"invalid_record_{index}")
            continue
        sku = product.get("sku")
        name = product.get("name")
        product_type = product.get("type")
        final_sale = product.get("finalSale")
        if not isinstance(sku, str) or not sku.strip() or not isinstance(name, str) or not name.strip() \
                or not isinstance(product_type, str) or not product_type.strip() or not isinstance(final_sale, bool):
            invalid.append(sku.strip() if isinstance(sku, str) and sku.strip() else f"invalid_record_{index}")
            continue
        normalized_sku = sku.strip()
        if normalized_sku in seen:
            invalid.append(normalized_sku)
            continue
        seen.add(normalized_sku)
        valid.append({
            "sku": normalized_sku,
            "name": name.strip(),
            "type": product_type.strip(),
            "finalSale": final_sale,
        })
    return valid, invalid


def _product_document(product: dict[str, Any]) -> str:
    # Spring currently exposes no description field; use only its catalog name and type.
    return f"Product name: {product['name']}. Product category: {product['type']}."


def _content_hash(product: dict[str, Any], document: str, embedding_model: str) -> str:
    payload = json.dumps({
        "sku": product["sku"],
        "document": document,
        "finalSale": product["finalSale"],
        "embeddingModel": embedding_model,
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _valid_vector(vector: Any) -> bool:
    return isinstance(vector, list) and bool(vector) and all(
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        for value in vector
    )


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()
