# Phase 1.2 Decisions

These decisions were provided for Phase 1.2 and are recorded for review with its proposed implementation scope.

## Local schema generation

**Decision:** Use Hibernate `ddl-auto=update` for the initial local development setup. Do not introduce Flyway or versioned SQL migrations.  
**Rationale:** The project is a local learning application and the initial setup should remain direct. This prioritizes ease of iteration over explicit, reviewable schema evolution.

## Backend build and Java

**Decision:** Use Maven, Java 21, and Spring Boot. Use the developer's existing SDKMAN Java `21.0.11-tem` installation.  
**Rationale:** This matches the agreed stack and existing environment without adding another Java version manager or extra tool.

## Local service startup

**Decision:** Docker Compose starts PostgreSQL only. Run the backend separately through the IDE or command line; run the frontend separately when introduced.  
**Rationale:** Keeps the local setup small and makes each application component easy to inspect while learning.

## PostgreSQL version

**Decision:** Select a current stable PostgreSQL image compatible with the selected Spring Boot and Docker setup during implementation.  
**Rationale:** Avoid premature version constraints while using a supported stable release.

## Initial data and 1.2 boundary

**Decision:** Start with an empty database. Introduce sample products and workflow data in iteration 1.3. Iteration 1.2 provides backend/database foundation only, without business workflows or REST APIs.  
**Rationale:** Keeps the foundation independently reviewable and places data needed for workflow learning alongside those workflows.

## UTC handling

**Decision:** Configure database timestamps and application date/time handling consistently for UTC in the local setup.  
**Rationale:** Keeps persisted and calculated policy times unambiguous across the application.

## Return policy rules for Phase 1

**Decision:** Use the policy at `docs/policies/return-policy.docx` as the source for deterministic backend rules: ELECTRONICS and APPAREL have 30 calendar days; PERSONAL_CARE has 14 calendar days; FINAL SALE is ineligible for standard returns. Delivery date is UTC day zero and the deadline is inclusive. Product condition is not tracked. DAMAGED and DEFECTIVE are reasons only and do not create an exception or extend eligibility in Phase 1.
**Rationale:** This matches the documented policy and keeps exception verification outside the initial workflow.

## Refund lifecycle naming and timing

**Decision:** Create a refund with `REFUND_INITIATED` after return approval, then simulate `REFUND_SUCCESS` or terminal `REFUND_FAILED`. The policy's up-to-five-business-day period is explanatory; Phase 1 does not calculate business days or schedule refund transitions.
**Rationale:** Keeps the statuses aligned with the policy while respecting the no-payment-integration and no-retry scope.

