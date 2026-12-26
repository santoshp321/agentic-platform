from __future__ import annotations

import asyncio

from customer_support_agent import api as agent_api
from customer_support_agent.api import create_app
from customer_support_agent.product_catalog import ProductCatalogService


class FakeSupport:
    def get_products(self):
        return [
            {"sku": "SKU-TEE", "name": "Cotton T-Shirt", "type": "APPAREL", "finalSale": False},
            {"sku": "SKU-SHOES", "name": "Running Shoes", "type": "FOOTWEAR", "finalSale": False},
        ]


class FakeEmbeddings:
    model_name = "test-embedding-model"

    def embed(self, texts):
        return [[1.0, 0.0] if "shirt" in text.casefold() or "tee" in text.casefold() else [0.0, 1.0] for text in texts]


def test_api_startup_automatically_backfills_all_products(tmp_path, monkeypatch):
    service = ProductCatalogService(
        FakeSupport(), FakeEmbeddings(), index_path=tmp_path / "product-index", min_score=0.5,
    )
    monkeypatch.setattr(agent_api, "ProductCatalogService", lambda: service)
    monkeypatch.setattr(agent_api, "create_langfuse_tracing", lambda: (None, None))
    app = create_app(graph=object(), checkpoint_path=tmp_path / "checkpoints.sqlite")

    async def exercise_lifespan():
        async with app.router.lifespan_context(app):
            service._background_thread.join(timeout=3)
            status = service.status()
            assert status["status"] == "ready"
            assert status["catalogCount"] == 2
            assert status["indexedCount"] == 2
            assert set(service._get_index().existing()) == {"SKU-TEE", "SKU-SHOES"}
            assert service.search("tee")[0]["product_id"] == "SKU-TEE"
            status_route = next(route.endpoint for route in app.routes if getattr(route, "path", None) == "/products/index")
            assert status_route()["status"] == "ready"

            sync_route = next(route.endpoint for route in app.routes
                              if getattr(route, "path", None) == "/products/index/sync")
            accepted = sync_route(rebuild=True)
            assert accepted.status_code == 202
            service._background_thread.join(timeout=3)
            assert service.status()["status"] == "ready"
            assert service.status()["updatedCount"] == 2

    asyncio.run(exercise_lifespan())
