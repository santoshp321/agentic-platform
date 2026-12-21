# Domain Model and Lifecycles (Proposed)

## Entities and relationships

- **Product:** product type and attributes required by the return policy, including condition-related classification where needed.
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

Valid transitions are those shown. Cancellation is allowed only from ORDERED or IN_PROGRESS, before shipment. DELIVERED and CANCELLED are terminal. No order failure state is used. SHIPPED and DELIVERED must stay synchronized with shipment transitions; transition to DELIVERED is performed with the shipment update in one transaction.

## Shipment lifecycle

```mermaid
stateDiagram-v2
    [*] --> IN_PROGRESS
    IN_PROGRESS --> SHIPPED
    SHIPPED --> DELIVERED
```

DELIVERED is terminal. On SHIPPED → DELIVERED, record the UTC delivery timestamp and transition the corresponding Order from SHIPPED to DELIVERED atomically. No delivery-failure or retry state is in scope.

## Return and refund lifecycles

```mermaid
stateDiagram-v2
    state Return {
        [*] --> REQUESTED
        REQUESTED --> APPROVED
        REQUESTED --> REJECTED
    }
    state Refund {
        [*] --> REFUND_PENDING
        REFUND_PENDING --> REFUND_SUCCESS
        REFUND_PENDING --> REFUND_FAILED
    }
```

Create a Refund in REFUND_PENDING only when a Return is approved. REJECTED, REFUND_SUCCESS, and REFUND_FAILED are terminal. Refund failure is terminal; retries and multiple attempts are out of scope. Approval/rejection is a simulated subsequent status change, not an automated eligibility result or a human approval subsystem.

## Eligibility and transition conditions

Eligibility is evaluated deterministically by backend rules against the policy, product type/condition, reason and available description, and the authoritative Shipment delivered timestamp. A request is accepted only after delivery, only once per order, and only when the eligibility rules pass. Selecting DAMAGED does not automatically qualify or approve a request; a damaged exception is subject to verification as part of the subsequent decision.

Use calendar days in UTC. Delivery date is day zero and the final eligible day is inclusive: for a 30-day window, delivery December 1 permits a request through December 31. Define the date as the UTC calendar date derived from the shipment delivery timestamp. Product-specific conditions and damaged-exception details must be stated in the approved policy before implementation.

Invalid transitions are rejected and do not alter current state or history. Each valid transition updates current state and appends its history record transactionally. Initial records have absent previous status. All timestamps are UTC; API representation should be UTC.

## Return policy document structure

Maintain `customer-support/docs/return-policy.docx` with explicit sections: general policy; return windows by product type; condition requirements; non-returnable products; damaged/defective/wrong-item exceptions and verification; refund processing timelines; refund failure handling. Use stable headings and direct, testable statements with explicit durations and inclusive boundary examples. The document is a policy knowledge source for later RAG learning; Phase 1 backend rules still require deterministic, approved rule definitions. Do not implement ingestion or RAG in Phase 1.

