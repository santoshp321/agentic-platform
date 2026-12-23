# REST API Proposal for Phase 1.4

Status: Phase 1.4 endpoints are implemented; this document records their API contracts. The Phase 2.2 recent-orders addition is implemented and listed separately below.

## Conventions

- Base path: `/api`
- Identify orders by generated `orderNumber`; no authentication.
- Use JSON and UTC ISO-8601 timestamps.
- Controllers delegate to the Phase 1.3 application/workflow service. Clients cannot directly set arbitrary statuses.
- Return `400` for malformed or invalid request data, `404` for missing resources, and `409` for rejected business transitions or ineligible/duplicate return requests.
- Successful reads return `200`; successful creates return `201`; successful status transitions return `200`.

## Proposed endpoints

| Method and path | Purpose | Request | Success |
|---|---|---|---|
| `GET /api/products` | List products available to select when creating an order | — | `200` product list |
| `POST /api/orders` | Create an order containing one selected product and quantity one | `{ "productSku": "ELEC-001" }` | `201` order view |
| `GET /api/orders/{orderNumber}` | Retrieve order, product, shipment, return and refund summary when present | — | `200` order view |
| `PATCH /api/orders/{orderNumber}/status` | Request an order lifecycle transition. The backend coordinates related shipment changes when required. | `{ "status": "IN_PROGRESS" }`, `SHIPPED`, `DELIVERED`, or `CANCELLED` | `200` updated order/shipment view |
| `GET /api/orders/{orderNumber}/return-eligibility` | Check current deterministic policy eligibility | — | `200` with `eligible`, deadline when known, and reason code/message |
| `POST /api/orders/{orderNumber}/returns` | Request a return | `{ "reason": "CHANGED_MIND", "description": "..." }` | `201` return view |
| `PATCH /api/returns/{returnId}/status` | Simulate the subsequent return decision. Approval creates an initiated refund. | `{ "status": "APPROVED" }` or `{ "status": "REJECTED" }` | `200` return/refund view |
| `PATCH /api/refunds/{refundId}/status` | Simulate terminal refund outcome | `{ "status": "REFUND_SUCCESS" }` or `{ "status": "REFUND_FAILED" }` | `200` refund view |

## Phase 2.2 addition: recent orders

| Method and path | Purpose | Request | Success |
|---|---|---|---|
| `GET /api/orders/recent?limit=3` | Return the newest orders in the single-customer demo, sorted by `createdAt DESC` then ID descending. `limit` defaults to 3 and is capped at 10; values below 1 return `400`. | Optional query parameter `limit` | `200` array of recent order summaries, including order number, creation time, status, product, nullable shipment summary, nullable return status, and nullable refund status |

## Domain lifecycle references

The authoritative entity lifecycles, valid transitions, and transition conditions are defined in `docs/architecture/domain-and-lifecycles.md`.

The API layer must enforce those existing rules and must not introduce alternative lifecycle definitions.

The `PATCH /api/orders/{orderNumber}/status` endpoint is the single client-facing entry point for order progression. It delegates to the application/workflow service, which coordinates the relevant Order and Shipment domain operations when a transition affects both entities.

Order and Shipment retain responsibility for validating their respective state transitions. Related state changes and their history records must be persisted atomically.

Clients cannot independently update shipment status.

## Response and validation details

The order view includes current statuses, creation and delivery timestamps, product summary, return/refund details if present, and ordered status-history entries.

Eligibility responses include a stable machine-readable reason code and a customer-readable explanation. Example reason codes include `NOT_DELIVERED`, `FINAL_SALE`, and `WINDOW_EXPIRED`.

Status endpoints accept only the target status for the relevant operation. The backend validates transitions against the lifecycle and returns a business conflict for invalid transitions.

The return request endpoint independently evaluates eligibility before creating a return. The eligibility GET endpoint is informational and does not guarantee that a subsequent return request will succeed.

## Decisions for review

1. Approve the consolidated status route and remaining route shapes/HTTP conventions.
2. Confirm `description` is optional for every return reason. The policy asks for a description in the DAMAGED/DEFECTIVE case but does not explicitly state it is mandatory; this proposal treats it as optional stored context.
3. Confirm eligibility responses should include a stable reason code as well as a customer-readable explanation.
4. Confirm 404/409 split: missing order/resource is `404`; invalid transition, duplicate request, or ineligible return is `409`.
