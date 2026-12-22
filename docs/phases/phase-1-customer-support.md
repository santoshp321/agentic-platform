# Phase 1 — Customer Support

## Objective

Build a small local fictional e-commerce customer-support application supporting order lookup by generated order number, order and shipment status retrieval, cancellation before shipment, return eligibility and requests, and simulated refund status.

Constraints: one product and exactly one unit per order; no login/customer management, payment integration, external shipping provider, real refund processing, or AI/RAG implementation. Proposed stack: Java 21, Spring Boot, Spring Data JPA/Hibernate, PostgreSQL, Docker Compose for local database execution, React, TypeScript, and Vite.

## Iterations

### 1.1 Project foundation and domain design

- **Objective/outcome:** Agree the repository foundation, domain model, lifecycle rules, and execution documents.
- **Scope/tasks:** Inspect repository; record system overview, domain relationships, state machines, key decisions, and Phase 1 roadmap. Settle open rules before implementation.
- **Technical decisions/dependencies:** This iteration precedes all implementation. Keep Return and Refund separate; use explicit current status plus transition history; generated order number is the local lookup key.
- **Deliverables:** `docs/EXECUTION_PLAN.md`; this plan; architecture overview, domain/lifecycle document, and decision records; proposed directory structure.
- **Acceptance:** Requirements are represented consistently; transitions, terminal states, eligibility boundary, synchronization, quantity-one rule, and history semantics are explicit; user review approves the documentation.
- **Verification/testing:** Review diagrams against written rules; check links and consistency across documents. No application tests apply.
- **Status:** Complete; approved by user.

### 1.2 Backend and database foundation

- **Objective/outcome:** Establish a runnable backend and local PostgreSQL persistence foundation.
- **Scope/tasks:** Create a Java 21 / Spring Boot Maven backend skeleton; add local PostgreSQL-only Docker Compose configuration; configure a straightforward local datasource, Hibernate `ddl-auto=update`, and UTC handling. Use the existing SDKMAN Java `21.0.11-tem` installation. Keep the database initially empty.
- **Technical decisions/dependencies:** Depends on approved 1.1. No Flyway or versioned SQL migrations. Choose a current stable PostgreSQL image compatible with the selected Spring Boot/JDBC setup and Docker. Run backend separately via IDE or command line; frontend is also separate when introduced. Do not add business workflows, REST APIs, seed data, or unnecessary infrastructure/dependencies.
- **Deliverables:** Backend Maven project skeleton and local configuration; PostgreSQL Compose file; concise local run/configuration documentation; decision record for schema generation and local startup.
- **Acceptance:** Backend builds and starts on Java 21; PostgreSQL starts through Compose; backend connects to it; Hibernate can create/update the initial empty schema; timestamp configuration uses UTC consistently; no workflow/API or sample data is introduced.
- **Verification/testing:** Verify Maven build, PostgreSQL startup, backend startup and database connection, and Hibernate schema generation. No broad test suite or business tests in this foundation iteration.
- **Status:** Complete. User verified `mvn clean install`; startup logs confirm PostgreSQL 18.7 connection, JPA initialization, and clean application startup/shutdown. No entities exist yet, so Hibernate had no tables to create/update. This is expected for the empty foundation; entity/schema generation will be exercised when the domain model is implemented.

### 1.3 Business logic and state transitions

- **Objective/outcome:** Enforce lifecycle and return-policy rules in backend domain workflows.
- **Scope/tasks:** Implement order/shipment transitions, atomic delivery synchronization, cancellation, deterministic return eligibility, return decision changes, and simulated refund outcomes with histories. Add six sample products: two per product type. For ELECTRONICS and APPAREL, include one standard and one FINAL SALE product; for PERSONAL_CARE, include two standard products (opened/unopened condition is not tracked). Add only the workflow data needed to exercise the domain behavior.
- **Technical decisions/dependencies:** Depends on 1.2 and the policy in `docs/policies/return-policy.docx`. Standard windows are 30 calendar days for ELECTRONICS and APPAREL, and 14 calendar days for PERSONAL_CARE. Delivery date is UTC day zero and the final day is inclusive. FINAL SALE products are ineligible for standard returns. Product condition is not tracked; personal-care items are eligible within the window regardless of opened/unopened condition. DAMAGED and DEFECTIVE are request reasons only and do not change the window or eligibility. Each eligible delivered order can have one return. Approval/rejection is a subsequent simulated status change. An approved return creates one refund with initial status `REFUND_INITIATED`; it then transitions to `REFUND_SUCCESS` or terminal `REFUND_FAILED`. The policy's five-business-day refund period is explanatory; Phase 1 does not calculate business days or schedule processing. No return/reason-based exception or verification workflow is implemented.
- **Deliverables:** Domain entities and repositories; status transition/business services; sample data for local workflows; focused business-rule tests; updated architecture/policy mapping.
- **Acceptance:** Valid and invalid transitions behave as documented; return eligibility matches policy boundaries; one-return-per-order is enforced; every Order, Shipment, Return, and Refund state creation/change has UTC history; shipment delivery atomically updates the order; refund is created only following return approval.
- **Verification/testing:** Focused tests for transition guards, product/final-sale rules, UTC inclusive date boundaries, one-return constraint, status histories, and transactional delivery synchronization. Verify sample data supports an end-to-end domain workflow.
- **Status:** Complete. User verified `mvn clean test` passes with seven focused tests. Coverage includes return-window boundaries, final-sale exclusion, invalid order transitions, delivery synchronization/history, refund creation after approval, and terminal refund failure.

### 1.4 REST APIs

- **Objective/outcome:** Expose approved support and simulation workflows through a small REST API.
- **Scope/tasks:** Agree endpoint paths, payloads, responses, and errors; implement product listing and one-unit order creation, order lookup/status retrieval, cancellation, simulated order/shipment progression, return eligibility/request/decision, and refund status/outcome. Controllers call the 1.3 business service.
- **Technical decisions/dependencies:** Depends on 1.3. No authentication. Lookup by generated order number. API timestamps use UTC ISO-8601. Endpoint and error contract must be approved before implementation.
- **Deliverables:** REST controllers, request/response types, validation/error mapping, and concise API usage documentation.
- **Acceptance:** Agreed flows are callable over HTTP; invalid inputs and business transitions return consistent understandable errors; API does not bypass domain rules.
- **Verification/testing:** Focused API tests for success, missing order, invalid payload, ineligible return, and rejected transition; verify app starts as a web application.
- **Status:** Complete. User verified `mvn clean test` passes after adding focused HTTP tests for invalid input (`400`), missing resources (`404`), and rejected business transitions (`409`).

### 1.5 React frontend

- **Objective/outcome:** Provide a minimal functional interface for the approved support and simulated workflow API.
- **Scope/tasks:** Create the React/TypeScript/Vite app. Support product selection and one-unit order creation, order-number lookup; show order, shipment, product, return, refund, and status history; show return eligibility/deadline/reason; request a return; simulate order progression, return approval/rejection, and refund success/failure through status endpoints. Display validation and business errors clearly.
- **Technical decisions/dependencies:** Depends on the 1.4 API contract. Proposed local setup uses npm and Vite's development proxy to forward `/api` to the Spring Boot backend, avoiding a separate CORS setup. Keep styling minimal; no images, authentication, or unrelated frontend libraries.
- **Deliverables:** Frontend project, API client and workflow UI, concise frontend run instructions.
- **Acceptance:** User can find the seeded order by number and operate the supported local workflows through the UI; loading, empty, success, and error states are understandable; frontend uses only the approved API contract.
- **Verification/testing:** Build the frontend and manually verify lookup, valid/invalid status transitions, eligibility and return request, return decision, and refund outcomes against a running backend. Add focused automated UI tests only if useful without introducing disproportionate test infrastructure.
- **Status:** Complete. User confirmed the frontend and backend workflows work as expected; frontend production build passed.

### 1.6 Integration and workflow verification

- **Objective/outcome:** Confirm the whole local application works as a coherent learning project.
- **Scope/tasks:** Run database, backend, and frontend together; walk through order lookup, cancellation, shipment progression, return eligibility/request/decision, and refund outcomes; resolve integration defects and document operation.
- **Technical decisions/dependencies:** Depends on 1.2–1.5 being implemented and individually reviewed.
- **Deliverables:** Verified local workflow, concise run instructions, updated documentation and status.
- **Acceptance:** Agreed end-to-end workflows work; docs match actual behavior; known limitations and deviations are recorded.
- **Verification/testing:** Manual end-to-end workflow verification plus focused automated checks already established in earlier iterations.
- **Status:** Complete. User confirmed the integrated local workflows work as expected.

## Documentation workflow

At each iteration: review this plan and relevant architecture documents; agree scope and unresolved decisions; update documentation and obtain approval; implement only the approved scope; verify acceptance criteria; then update status, deviations, and the next iteration. A generated implementation alone does not complete an iteration.

