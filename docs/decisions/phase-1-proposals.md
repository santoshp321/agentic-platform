# Phase 1 Architecture Proposals

These proposals reflect the current requirements and are pending review.

## Separate Return and Refund

**Context:** A return is a customer request and decision; a refund is the financial outcome after approval.  
**Proposal:** Model separate Return and Refund entities, one Refund per approved Return in Phase 1.  
**Trade-off:** A few more records and a clear lifecycle boundary; rejected returns do not need artificial refund state.

## Current status plus transition history

**Context:** Current status must be directly available and all transitions for Order, Shipment, Return, and Refund must be preserved.  
**Proposal:** Store current status on each entity and append a corresponding history row in the same transaction for every initial state and transition. History has nullable previous status, new status, and UTC timestamp.  
**Trade-off:** Duplicated status information must be updated transactionally; reads stay simple and audit history is explicit. This is not event sourcing.

## Delivery timestamp authority

**Context:** Order and Shipment both expose delivery lifecycle status.  
**Proposal:** Shipment delivered timestamp is the source for return eligibility. A shipment delivery transition updates Shipment and Order to DELIVERED in one transaction.  
**Trade-off:** The write workflow spans two records, but avoids conflicting delivery dates and status drift.

## Fixed order quantity

**Context:** Every order contains exactly one product and exactly one unit.  
**Proposal:** Treat quantity one as a domain invariant, not an editable field. The initial model may omit quantity; if persisted for clarity, constrain it to one.  
**Trade-off:** Omitting the field avoids meaningless data; persisting a fixed value makes the invariant visible in storage. No multi-unit or multi-line extension is implied.

## UTC date-window calculation

**Context:** Policy windows use calendar days and delivery date is day zero.  
**Proposal:** Derive delivery date from the authoritative timestamp in UTC and allow through delivery date plus the configured number of calendar days, inclusive.  
**Trade-off:** Simple, deterministic rules; policy must make inclusive windows explicit. A 30-day window from December 1 ends December 31.

## Generated order number lookup

**Context:** This is a local single-user app without authentication.  
**Proposal:** Use generated order number as the lookup key.  
**Trade-off:** Simple UX and no account subsystem; it is not a privacy boundary, accepted for this scope.

## Simplified lifecycles

**Context:** There is no inventory, payment, shipping-provider, delivery-failure, or refund-retry process.  
**Proposal:** Omit Order FAILED, Shipment DELIVERY_FAILED, and refund retries. REFUND_FAILED is terminal.  
**Trade-off:** Models only supported behavior and keeps later extension possible if learning goals require it.

