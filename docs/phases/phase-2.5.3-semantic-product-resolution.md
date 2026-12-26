# Phase 2.5.3 — Semantic Product Resolution

**Status:** Implementation and deterministic verification complete. Live acceptance against the developer's running Spring Boot and Ollama services remains pending. The implementation does not claim a measured production latency improvement.

## 1. Problem statement

Exact product-name matching cannot reliably resolve ordinary customer wording such as “tee,” “my t-shirt,” or a product description that differs from the catalog label. A product phrase is also not an order identifier: choosing the first or most recent order can return the wrong item. The planner must extract the customer's words, while deterministic retrieval and backend records establish which product and order those words support.

## 2. Goals and non-goals

### Goals

- Resolve product references from customer text to stable catalog SKUs using Ollama embeddings and persistent Chroma.
- Keep the Spring Boot product catalog and order APIs authoritative.
- Verify catalog candidates against actual order SKUs before retrieving or presenting order details.
- Handle weak matches, close product matches, repeated orders, missing backend results, and index outages without inventing a match.
- Backfill and reconcile the full product catalog automatically without blocking normal application startup.
- Make indexing progress, failures, resolution outcomes, candidate scores, and latency observable.

### Non-goals and current limits

- Do not embed or store orders in Chroma.
- Do not introduce a product CRUD API, event bus, Kafka, reranker, or second LLM call.
- The current catalog API has no description field; product embeddings use name and category.
- Spring currently returns at most ten recent orders. A product absent from that window is not evidence that the customer never purchased it.
- There is no product-change event mechanism. Catalog changes become visible after startup synchronization or an explicitly requested synchronization.
- Latest-N order collection retrieval is a separate intent from resolving one or more named products. Collection requests return a set of recent orders; product requests retain a result for each product phrase.
- Existing single-customer demo assumptions remain; this work does not add customer identity or authentication.

## 3. Architecture

```mermaid
flowchart LR
    Customer[Customer message] --> Planner[Request planner]
    Planner --> Words[Validated product words]
    Words --> Embed[Ollama nomic-embed-text:v1.5]
    Embed --> Query[Chroma product_catalog query]
    Query --> Candidates[SKU candidates + cosine scores]
    Candidates --> Orders[Python intersects with Spring recent orders]
    Orders -->|one supported order| GetOrder[Spring get_order + requested evidence]
    Orders -->|multiple plausible matches| Clarify[Ask customer to clarify]
    Orders -->|no supported match| Safe[Safe no-match response]
    GetOrder --> Assemble[Deterministic response assembly]
    Catalog[Spring GET /api/products] --> Backfill[Background full-catalog sync]
    Backfill --> Embed
    Backfill --> Chroma[Persistent Chroma product_catalog]
```

Chroma is a derived index. `GET /api/products` and the Spring order APIs remain the source of truth. Product search returns SKU candidates; Python then requests up to ten recent orders and compares the returned `product.sku` values. Only after one order is resolved does the graph request its authoritative order details and any separately requested eligibility/policy data.

An explicit order number follows the existing direct Spring order lookup. Positional requests use Spring's returned order order. Saved UI/current-selection context remains supported. The current turn's explicit, product, or positional reference clears a saved selection before resolution, so stale context cannot override a new reference.

## 4. Component responsibilities

| Component | Responsibility |
|---|---|
| Planner / `PlannerSchema` | Classify intents and extract the customer's product reference as text (`product_description`; `product_name` remains a legacy alias). It does not canonicalize products or emit product/order IDs. |
| Ollama `nomic-embed-text:v1.5` | Embed catalog documents during indexing and the extracted query during resolution. Calls use the configured embedding timeout. |
| Chroma `product_catalog` collection | Persist product-only embeddings, keyed by Spring SKU, with catalog metadata. Uses cosine distance. |
| `ProductCatalogService` | Fetch/reconcile the full catalog, create embeddings, upsert/delete Chroma records, report sync status, and return candidates over the minimum similarity threshold. |
| Python LangGraph resolver | Compare candidate similarity and top-candidate margin; intersect candidate SKUs with fresh recent-order records; return a unique match, ambiguity, or no match. |
| Spring Boot | Authoritative complete product list, recent order list, order details, and eligibility result. |
| Langfuse integration | Record independent embedding, Chroma, candidate filtering, order-resolution, total-resolution, and backfill spans. Telemetry exceptions are swallowed by the existing safe-observation helpers. |

## 5. Data design

- Collection: `product_catalog`.
- Chroma ID: stable product `sku` returned by Spring; it is not an order ID.
- Document embedded today: `Product name: {name}. Product category: {type}.`
- Current `GET /api/products` shape is `sku`, `name`, `type`, and `finalSale`. It exposes no description field.
- Metadata: `sku`, `name`, `product_type`, `final_sale`, `embedding_model`, and a content hash.
- Embedding model: `OLLAMA_EMBEDDING_MODEL`, default `nomic-embed-text:v1.5`.
- The index uses a separate Chroma collection from the policy RAG collection. By default both collections share the existing local persistence directory (`data/chroma`).
- Customer references, order numbers, and order data are never persisted to the product index.

The content hash covers SKU, embedded catalog text, `finalSale`, and embedding-model tag. A changed hash triggers an upsert for that same SKU. Chroma cosine distance is converted to similarity as `1 - distance` for thresholding and diagnostics.

## 6. Index lifecycle and backfill

1. FastAPI lifespan creates `ProductCatalogService` and starts a daemon worker after graph setup. Startup returns without waiting for the catalog API or embedding calls.
2. The worker fetches the complete unpaginated `GET /api/products` response. The existing Spring route calls `findAll()` and returns all product rows; no additional backend endpoint was needed.
3. It validates each record and processes products independently. An embedding/index failure is recorded for that SKU and does not prevent later products from being processed.
4. Each valid product is idempotently upserted using its SKU. Unchanged content hashes are skipped without recomputing an embedding.
5. Once the full source list has been fetched and validated, records whose SKUs are absent from the catalog are deleted. Deletion pruning is skipped if malformed catalog rows make the authoritative SKU set uncertain.
6. Status becomes `ready` only if the full catalog has no indexing failures; otherwise it is `partial`. A source-wide failure gives `failed`. Semantic lookup is disabled unless status is `ready`.
7. A later startup repeats reconciliation. Operators can retry with `POST /products/index/sync` or re-embed the entire catalog and reconcile stale records with `POST /products/index/sync?rebuild=true`.

`GET /products/index` reports status, discovered/indexed/updated/failed/deleted/pending counts, unindexed and failed product IDs, timestamps, and the last error type. These are local development endpoints and currently have no authentication. The index status is process-local; after restart, it reports `not_started` while the new background reconciliation runs, even though persistent Chroma data exists.

Product update/deletion synchronization is startup- and operator-triggered because Spring has no product CRUD/event mechanism in the current application. It is not a periodic background poll. The same `sync_from_source` code path serves initial backfill, retry, and rebuild.

## 7. Retrieval and order resolution

Configuration defaults:

| Setting | Default | Meaning |
|---|---:|---|
| `PRODUCT_MATCH_MIN_SCORE` | `0.55` | Minimum cosine similarity for a retained product candidate. |
| `PRODUCT_MATCH_SCORE_MARGIN` | `0.08` | If multiple retained catalog products are within this score of the best product, ask which product the customer means. |
| `PRODUCT_SEARCH_LIMIT` | `5` | Maximum Chroma candidates to retrieve. |

These values are initial, explainable heuristics, not calibrated model-quality claims. They need evaluation against real paraphrases and near-neighbor catalog items before being treated as stable.

Outcomes:

- **MATCHED:** The top sufficiently relevant product is present in recent backend orders and has exactly one matching order. Python uses that backend order number for subsequent reads.
- **AMBIGUOUS_PRODUCTS:** Multiple catalog products are too close in score. No order is selected, even if only one candidate happens to appear in recent orders; the customer is asked to clarify the product.
- **AMBIGUOUS_ORDERS:** One product is supported, but multiple recent orders reference its SKU. Those verified order candidates are returned for clarification.
- **NOT_FOUND:** No product passes the threshold, or the top product is not present in the recent-order result. The system does not fall down the ranking and substitute a lower-scored purchased product.

Product ownership is not inferred from embedding similarity. The order must contain the candidate SKU. If it is missing from Spring's ten recent orders, the response explicitly limits its claim to that window and does not say the customer never purchased it. A future complete customer-order query would be required to remove this limitation.

## 8. Consistency

Spring is the only source of product/order truth. Chroma is a local derived read index rebuilt from the full product list. SKU identity plus content hashes provide idempotency and update detection; full-catalog reconciliation removes deletions. No cross-system transaction exists, so the index can lag between product mutations and the next synchronization. A failed/partial sync disables product search instead of querying a known incomplete index. Other agent routes remain available during sync.

## 9. Latency and observability

Langfuse observations separate:

1. `product-query-embedding`: embedding call duration and vector dimension.
2. `product-chroma-query`: Chroma query duration, raw candidate count, and similarity scores.
3. `product-candidate-retrieval`: threshold-filter duration, retained count, threshold, and retained scores.
4. `semantic-order-resolution`: time to intersect candidates with recent Spring orders and determine the result.
5. `semantic-resolution-total`: elapsed time from product search start through order resolution, with outcome and candidate counts.
6. `product-catalog-backfill`: discovered, indexed, updated, failed, and deleted counts plus total duration.

These spans do not record customer text, product names, SKUs, order numbers, or order payloads. The separate `get_recent_orders` tool span shows backend request time. Langfuse outages do not interrupt indexing or customer requests.

Automated tests use fake embeddings and local temporary Chroma directories. They establish correctness and idempotency behavior but are not representative latency measurements. No live baseline or post-implementation Ollama/Spring timing was captured during this implementation run; the actual timings should be recorded from a live acceptance trace before making a performance claim.

### Follow-up trace review — 2026-12-26

The customer asked for “my shirt that I ordered recently” and return eligibility. The trace returned Daily Moisturizer, with one planner call and successful `get_recent_orders`, `get_order`, and eligibility calls.

Confirmed from the trace: it took the recent-order resolution path and did not execute product semantic search. There are no `product-query-embedding`, `product-chroma-query`, or `semantic-order-resolution` observations. The trace's planner diagnostics did not yet include the normalized reference kind, so the exact planner enum is unavailable. Given the recent-order lookup and resulting selection, the planner treated the request as an order-position reference; “latest” is the likely interpretation of “recently,” but that exact value cannot be confirmed from this trace.

This explains the wrong product: the system selected an order from the recent-order list rather than resolving “shirt” to a catalog SKU. The root took about 5.63 seconds; planning took about 5.51 seconds, while the three backend tool operations together took only a few dozen milliseconds. The Ollama call generated 80 tokens and reported about 3.87 seconds of model-load time. This trace does not show semantic-index latency because semantic retrieval was skipped.

After reviewing the trace, planner schema descriptions and instructions now explicitly distinguish a product with a recency modifier (“the shirt I ordered recently”) from a request for the latest order. Planner diagnostics now record only the normalized reference kind, initial resolution status, and whether it is a product reference; they do not include the extracted product text. Deterministic tests cover this wording and confirm that a product reference takes the semantic path despite saved selection context. A live rerun is still required to confirm Qwen classifies the wording correctly and that the actual Chroma-backed flow returns the appropriate order.

## 10. Failure handling

- **Ollama unavailable or embedding failure:** Individual backfill items are marked failed and later products continue. Product search exceptions become `product_index_unavailable`; no order lookup is made from an untrusted candidate. Retry sync after restoring Ollama.
- **Chroma unavailable:** Sync is `failed`/`partial` or search fails closed. Other explicit/positional agent paths do not depend on product Chroma.
- **Initial sync incomplete:** Product references ask the customer to retry; startup and other request paths continue.
- **Spring catalog API unavailable:** Sync status becomes `failed`; product matching remains disabled. Use sync endpoint after Spring is available.
- **Stale index:** Full hash reconciliation is run at startup or explicit sync. Without product events, changes between syncs can be stale; trigger sync after changes.
- **Recent-orders API unavailable:** The graph marks resolution as a source error and does not use candidate IDs as proof of an order.
- **Product absent from recent-order window:** State that no matching order appears in the ten returned orders, without asserting no lifetime purchase.
- **Invalid/partial catalog data:** Invalid rows are listed, the collection is not declared ready, and stale record deletion is skipped when the authoritative SKU set is uncertain.
- **Langfuse unavailable:** Safe observation helpers catch telemetry failures; agent behavior proceeds.

## 11. Evaluation strategy

Deterministic tests cover “T-shirt” and “tee” fixture references, no relevant catalog candidate, close semantic products, multiple orders for one SKU, explicit order behavior, saved-selection behavior, API/index failures, idempotent backfill, updates, deletions, partial retry, and full startup backfill. The current tests inject deterministic fake embeddings, not Ollama's embedding model.

For live threshold tuning, build a small labeled set with exact names, common aliases, paraphrases, misspellings, unrelated products, and semantically close non-equivalent products. Record top scores and rank order; choose the threshold/margin using both false-match and clarification rates. Verify a product candidate against order ownership separately. Do not tune using only the Cotton T-Shirt example.

## 12. Trade-offs

- **Chroma:** Already used for local policy RAG, persistent, supports cosine search and explicit stable IDs, and requires no new infrastructure. It is suitable for the current small catalog. A relational exact-name/alias lookup may be simpler for a tiny fixed catalog; vector search better demonstrates semantic retrieval and handles unseen phrasing. For a larger multi-user product corpus, evaluate a managed/vector-enabled database, metadata filters, batch embedding, and stronger operational recovery.
- **No order embeddings:** Avoids indexing customer transaction data and duplicate/stale order vectors. The backend remains authoritative, at the cost of fetching and scanning up to ten recent orders.
- **No event bus:** Local-first startup/explicit full sync fits the current API, which has no update events. It trades immediate consistency for simple recovery and no added dependency.
- **Threshold plus margin:** Easy to inspect and test, but model/catalog-specific and not probabilistically calibrated.
- **Ten-order verification window:** Uses the existing bounded endpoint. It cannot establish whether a customer has ever purchased a product outside that window.
- **No second LLM/reranker:** Keeps resolution explainable and avoids more inference latency; difficult product catalogs may later justify richer aliases/descriptions or a measured reranker.

## 13. Implementation details

- `customer-support/agent/src/customer_support_agent/product_catalog.py`: Chroma collection, product sync/backfill, status, query embedding, score filtering, and deterministic SKU-to-order matching.
- `customer-support/agent/src/customer_support_agent/request_planning.py`: product-description reference type and semantic-resolution statuses; normal order resolver no longer does exact product-name matching.
- `customer-support/agent/src/customer_support_agent/graph.py`: product search route, order verification, ambiguity/no-match states, selected-order provenance, and Langfuse resolution timings.
- `customer-support/agent/src/customer_support_agent/tools.py`: complete product-list client and ten-order recent lookup default.
- `customer-support/agent/src/customer_support_agent/api.py`: automatic lifespan backfill, index status/retry/rebuild routes.
- `customer-support/agent/src/customer_support_agent/settings.py` and `policy_rag.py`: embedding/index paths, threshold/margin/search limit, model, and embedding timeout configuration.
- `customer-support/agent/src/customer_support_agent/responses.py`: safe customer explanations for product no-match, ambiguity, unavailable index, and ten-order-window miss.
- `customer-support/agent/tests/test_product_catalog.py`, `test_product_catalog_startup.py`, and `test_graph_planned_workflow.py`: indexing, workflow, and lifecycle verification.
- `customer-support/agent/.env.example` and `customer-support/agent/README.md`: configuration and operational procedure.
- Spring backend unchanged: current `GET /api/products` already returns the full catalog with stable SKU; `GET /api/orders/recent` already supports up to ten rows and includes product SKU.

## 14. Verification and acceptance

Automated command:

```sh
cd customer-support/agent
uv run pytest
```

Latest implementation result: **138 Python tests passed, 1 skipped**, and **16 backend tests passed**. The skipped Python case depends on the live local Ollama embedding runtime. The automatic-startup test runs the FastAPI lifespan with a fake full catalog and verifies all products appear in a temporary Chroma collection without manual indexing. A Spring MVC test verifies `/api/products` returns every repository product with its stable SKU. Backend seed tests verify the separate Cotton T-Shirt repeat order is created once and skipped on subsequent startup runs.

Manual live acceptance remains required:

1. Confirm `/products/index` reaches `ready` and its indexed count matches `GET /api/products`.
2. Ask for “my T-shirt order” and “my tee order” with a test customer order for the catalog SKU; verify the returned order matches that SKU.
3. Use an unrelated product phrase; verify no unrelated order details appear.
4. Temporarily create close catalog matches and repeat; verify the system requests product clarification.
5. Create two orders for one SKU; verify order clarification.
6. Verify explicit order number and saved selection work without semantic query spans.
7. Stop Ollama or Chroma during a product lookup; verify a safe unavailable response.
8. Repeat index sync and verify unchanged products do not produce duplicate records; update/delete catalog records and verify next sync reconciles them.
9. Capture live embedding, Chroma, order-resolution, total-resolution, and backfill durations. Compare only like-for-like requests; do not infer a speedup from the deterministic test suite.

## 15. Future considerations

- Add Spring product lifecycle events or a scheduled incremental sync if the catalog grows or updates need faster propagation.
- Add product description/aliases to the authoritative catalog API if available; preserve source ownership.
- Replace recent-ten verification with a bounded customer-order lookup that can search full order history without exposing another customer's orders.
- Add a labeled retrieval evaluation set and recalibrate thresholds for the selected embedding model/catalog.
- For a larger catalog, consider batch embeddings, retry backoff, index generations/atomic collection swap, health readiness, and a process-safe single-writer strategy.
- The later SRE agent should instrument model, vector-store, and source API stages independently and retain the same separation between retrieved candidates and authoritative entity resolution.

## 16. Follow-up implementation: multiple-order resolution and collections

This section records the later implementation that extends the single-order behavior above. It distinguishes a request that must resolve one order from a request whose intent is to retrieve a set of orders.

### Single-order product resolution

For one product reference, Chroma returns product IDs and similarity scores. Python retains close product candidates, then intersects those IDs with the actual product SKUs in the Spring recent-order response. It deduplicates matching records by `orderNumber` while retaining each order's own product and status fields.

- No matching customer order in the returned window produces `product_order_not_found`; another product or order is never substituted.
- One matching order produces `MATCHED` and the graph retrieves fresh order details, plus eligibility when requested.
- Multiple orders for one accepted product produce `AMBIGUOUS_ORDERS`. The full Spring order records are persisted as pending candidates and returned to the client for clarification.
- Close product candidates remain `AMBIGUOUS_PRODUCTS`. Python checks the associated order records before returning this result and traces both product-candidate and matching-order counts; the customer must clarify the product before an order is selected.
- On a clarification turn, a supplied order number or an ordinal such as “the second one” is resolved only against the original pending candidate list. The API rejects a number outside that set. Product reference, matched product IDs, requested tasks, and candidate order numbers are retained as selection provenance; the original request's order tasks resume against the chosen candidate.

Current-message explicit order numbers and positional references are prioritized over product-description references during plan normalization. Conflicting explicit/positional references remain unresolved and require clarification. A saved selection remains fallback context and cannot override a current product or positional reference.

### Collection retrieval

The planner now has a distinct `order_collection` intent and a required `collection_quantity` from 1 through 10. It does not encode “latest three orders” as a singular `order_details` request with one selected order.

For a general recent-order collection, Python requests the requested quantity from Spring's ordered recent-orders API, removes duplicate order numbers, and preserves the returned order records together. The deterministic response formats each record independently with its own order number, product name, quantity, and status. If fewer records are returned, it states how many were available. It does not populate the singular selected-order state or call `get_order` once per item because the recent-order records already contain the detail fields used for the collection response.

The Spring API currently permits up to ten recent orders. A collection is therefore bounded at ten, and results reflect the order window returned by that endpoint. This is different from the single-order product path, which searches up to ten recent orders to verify product ownership and then resolves one record or asks for clarification.

### Implementation and verification additions

- `request_planning.py`: adds the typed `order_collection` planner intent, quantity validation, collection planning fields, and explicit/positional-over-product reference precedence.
- `graph.py`: fetches the collection using its requested quantity, preserves verified candidate-set context across product clarification, and avoids assigning one selected order to a collection.
- `product_catalog.py`: intersects all plausible product IDs with customer orders and retains the associated order records for ambiguity handling.
- `responses.py`: renders each collection record with its own order identity/product/status and reports fewer-than-requested results.
- `api.py`: resolves natural-language candidate positions only within the persisted candidate list, validates order-number selections against that same list, and carries product provenance into the resumed request.
- Acceptance tests cover one product/order match, multiple orders for one product, no owned order for a catalog match, latest three orders, fewer than three available, explicit order lookup, and contextual selection after an order was selected. Tests use deterministic planner and backend fixtures; they do not assert live model or API latency.
- `SampleDataConfiguration.java`: seeds `ORD-DEMO-0002` for the existing `APP-001` Cotton T-Shirt product if that order number is absent. This creates a second order for the same stable product rather than duplicating the product. Ran the backend startup workflow against the configured PostgreSQL 18.7 database; a temporary database smoke test verified `ORD-DEMO-0002` is linked to SKU `APP-001`, product `Cotton T-Shirt`, category `APPAREL`. A subsequent startup logged that the order already exists, confirming idempotency. The temporary live-database smoke test was removed; repeatable unit tests cover create-if-missing and restart behavior.

## 17. Multi-product requests

Multi-product requests allow one customer message to ask about several products while preserving each phrase's independent retrieval and order-resolution outcome. This is separate from the `order_collection` intent: “my moisturizer and cleanser” describes multiple product references, while “my latest three orders” requests a bounded collection of orders.

### Planner representation and duplicate intents

The planner emits one order-related intent with a `product_references` array containing two through ten distinct customer phrases. It retains the customer's wording and does not produce product SKUs or order numbers. Python validates this schema and performs each semantic search independently. The schema rejects duplicate intent kinds, so the planner should not emit two `order_details` intent objects to represent two products; it should emit one `order_details` intent with both phrases in `product_references`. This avoids treating repeated intent records as separate work items or losing their association during normalization.

An explicit order number or positional reference in the current message takes precedence over product phrases, consistent with the single-product path. The workflow does not silently combine a singular explicit/positional selection with product searches.

### Per-reference resolution

For each phrase, Python asks Chroma for product candidates, then independently intersects candidate product IDs with the customer's actual records from Spring's recent-orders API. Each result retains the original phrase, candidate products, matched product IDs, order records, and outcome. No order is embedded in Chroma. An order number shared by multiple product phrases is fetched from Spring once and associated back with each phrase.

Each phrase may resolve independently to:

| Outcome | Customer handling |
| --- | --- |
| `MATCHED` | Include verified order details for the unique matching order. |
| `AMBIGUOUS_ORDERS` | Keep the matching order records and ask which order number the customer means. Any other uniquely resolved product results remain in the same response. |
| `AMBIGUOUS_PRODUCTS` | Ask which catalog product the phrase refers to; do not choose by order recency. |
| `PRODUCT_NOT_FOUND` | State that no sufficiently close catalog product was found for this phrase. |
| `ORDER_NOT_FOUND` | State that no matching order was found in the ten most recent orders available; this does not prove no historical purchase exists. |
| `PRODUCT_INDEX_UNAVAILABLE` or `SOURCE_ERROR` | Report the affected lookup as unavailable and preserve supported results from other phrases. |

When order clarification is pending, the candidate set and a mapping from candidate order number to the product-reference indexes it could resolve are persisted. A later selection is accepted only if it belongs to that original candidate set. The chosen order is applied only to the relevant product reference(s); successful results for the other references remain intact. A selection outside the candidate set does not authorize any backend lookup.

### Collection requests remain distinct

An `order_collection` intent preserves the requested count and returns multiple recent order records directly. It does not run one semantic search per product, choose one selected order, or turn each returned order into a separate product reference. Conversely, a multi-product request resolves each named product against owned orders and can return partial results or ask for product/order clarification independently.

### Implementation and verification additions

- `request_planning.py`: validates `product_references` and records them as a multi-product plan while preserving current-message explicit/positional precedence.
- `graph.py`: performs one Chroma search per phrase, resolves each against recent Spring orders, fetches each unique unambiguous order once, associates eligibility evidence with its order, and retains original clarification candidate provenance.
- `api.py`: carries reference indexes through pending-order selection and rejects any choice outside the persisted candidate list.
- `responses.py`: renders each phrase's supported result, not-found result, or clarification independently so one ambiguous/missing product does not erase other results.
- Acceptance coverage includes two unique matches, a unique match plus a missing product, one ambiguous order set alongside a successful product, overlapping references that map to the same order, and three product references. Tests use deterministic planner/catalog/API doubles and do not claim live model behavior or retrieval latency.
