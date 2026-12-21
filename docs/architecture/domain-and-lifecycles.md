# Domain Model and Lifecycles (Proposed)

## Entities and relationships

- **Product:** product type, final-sale restriction, and policy-relevant attributes. Product condition is not tracked in Phase 1.
- **Order:** generated order number, one Product, fixed quantity of exactly one, current status, creation timestamp, and one Shipment. The quantity is an invariant, not a customer-editable field; it can be omitted from the initial model or represented as a fixed value with a database constraint if persistence clarity requires it.
- **Shipment:** belongs to exactly one Order; current status and delivered timestamp. Its delivery timestamp is authoritative for return-window calculations.
- **Return:** at most one per Order; includes `return_reason` (`DAMAGED`, `DEFECTIVE`, `WRONG_ITEM`, `CHANGED_MIND`, `OTHER`), customer issue description where supplied, current status, and request/decision timestamps. Reason does not itself confer eligibility or approval.
- **Refund:** one per approved Return in Phase 1; current status and processing timestamps. Refund is distinct from the return request/decision.
- **Status history:** OrderStatusHistory, ShipmentStatusHistory, ReturnStatusHistory, and RefundStatusHistory, each tied to its owning record and storing nullable previous status, new status, and UTC transition timestamp.

Use separate Return and Refund entities because a request can be rejected without a refund, and an approved request has a distinct refund outcome. Keep the relationships one-to-one as scoped. Each entity has its current status for straightforward reads; append a history row in the same transaction as each status change. Initial creation records absent previous status and the initial status. This consistent pattern is simpler than event sourcing and meets the history requirement.

## Order lifecycle

```mermaid
stateDiagram-v2
    [*] --> ORDERED
    ORDERED --> IN_PROGRESS
    IN_PROGRESS --> SHIPPED
    SHIPPED --> DELIVERED
    ORDERED --> CANCELLED
    IN_PROGRESS --> CANCELLED
```

Valid transitions are those shown. Cancellation is allowed only from ORDERED or IN_PROGRESS, before shipment. DELIVERED and CANCELLED are terminal. No order failure state is used. For both SHIPPED and DELIVERED transitions, the corresponding Order and Shipment status changes and their respective OrderStatusHistory and ShipmentStatusHistory entries must be committed atomically in the same database transaction. If either transition fails validation or persistence, all related changes must roll back.

## Shipment lifecycle

```mermaid
stateDiagram-v2
    [*] --> IN_PROGRESS
    IN_PROGRESS --> SHIPPED
    SHIPPED --> DELIVERED
```

DELIVERED is terminal. For both SHIPPED and DELIVERED transitions, the corresponding Shipment and Order status changes and their respective ShipmentStatusHistory and OrderStatusHistory entries must be committed atomically in the same database transaction. If either transition fails validation or persistence, all related changes must roll back. On SHIPPED → DELIVERED, record the UTC delivery timestamp. No delivery-failure or retry state is in scope.

## Return and refund lifecycles

```mermaid
stateDiagram-v2
    state Return {
        [*] --> REQUESTED
        REQUESTED --> APPROVED
        REQUESTED --> REJECTED
    }
    state Refund {
        [*] --> REFUND_INITIATED
        REFUND_INITIATED --> REFUND_SUCCESS
        REFUND_INITIATED --> REFUND_FAILED
    }
```

Create a Refund in REFUND_INITIATED only when a Return is approved. REJECTED, REFUND_SUCCESS, and REFUND_FAILED are terminal. Refund failure is terminal; retries and multiple attempts are out of scope. Approval/rejection is a simulated subsequent status change, not an automated eligibility result or a human approval subsystem. This status name follows the policy document.

## Eligibility and transition conditions

Eligibility is evaluated deterministically by backend rules against product type, final-sale restriction, and the authoritative Shipment delivered timestamp. A request is accepted only after delivery, only once per order, and only when the eligibility rules pass. The return reason and description are stored as request information and do not alter eligibility. In Phase 1, DAMAGED and DEFECTIVE do not extend the return window or qualify for an exception; no condition verification workflow is implemented. Personal-care opened/unopened condition is not tracked.

Use calendar days in UTC. Delivery date is day zero and the final eligible day is inclusive: for a 30-day window, delivery December 1 permits a request through December 31. Define the date as the UTC calendar date derived from the shipment delivery timestamp. ELECTRONICS and APPAREL have 30-day windows; PERSONAL_CARE has a 14-day window; FINAL SALE products are ineligible for standard returns. The policy's refund timeline is up to five business days after approval, but Phase 1 does not calculate business days or schedule refunds; outcomes are simulated status changes.

Invalid transitions are rejected and do not alter current state or history. Each valid transition updates current state and appends its history record transactionally. Initial records have absent previous status. All timestamps are UTC; API representation should be UTC.

## Return policy document structure

The authoritative policy document is `docs/policies/return-policy.docx`. It defines general rules, product windows, final-sale restriction, reasons, refund timeline, and statuses. The document is a policy knowledge source for later RAG learning; Phase 1 backend rules remain deterministic. Do not implement ingestion or RAG in Phase 1.

