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
- **Status:** Proposed scope awaiting review; 1.1 approved.

### 1.3 Business logic and state transitions

- **Objective/outcome:** Enforce lifecycle and return-policy rules in backend domain workflows.
- **Scope/tasks:** Implement order/shipment transitions, atomic delivery synchronization, cancellation, deterministic eligibility, return decision changes, and simulated refund outcomes with histories.
- **Technical decisions/dependencies:** Depends on 1.2 and an approved detailed policy document. Policy boundary and condition rules must be explicit.
- **Deliverables:** Business workflows and focused tests for important rules and transitions.
- **Acceptance:** Invalid transitions and ineligible requests are rejected; valid transitions and history are recorded; delivery updates shipment and order atomically.
- **Verification/testing:** Focused tests for transition guards, date-window boundaries, uniqueness, and transactional delivery synchronization.
- **Status:** Not started.

### 1.4 REST APIs

- **Objective/outcome:** Expose approved support workflows through a small REST API.
- **Scope/tasks:** Define and implement endpoints and request/response validation for lookup, statuses, cancellation, returns, and refund status.
- **Technical decisions/dependencies:** Depends on 1.3. Agree API shapes and error conventions before coding this iteration.
- **Deliverables:** API implementation and concise API usage documentation.
- **Acceptance:** Required workflows can be performed through the API; validation and business errors are understandable and consistent.
- **Verification/testing:** Focused API tests for representative success, validation, and rejected-transition cases.
- **Status:** Not started.

### 1.5 React frontend

- **Objective/outcome:** Provide a minimal functional interface for the agreed support workflows.
- **Scope/tasks:** Build the Vite React/TypeScript app with order-number lookup, status display, cancellation, eligibility/request flow, and refund status display.
- **Technical decisions/dependencies:** Depends on the API contract from 1.4. No images or elaborate styling.
- **Deliverables:** Frontend app integrated with the backend API.
- **Acceptance:** A user can complete the supported flows locally with clear status and error feedback.
- **Verification/testing:** Focused component or workflow checks appropriate to the chosen implementation; manually verify the local user flows.
- **Status:** Not started.

### 1.6 Integration and workflow verification

- **Objective/outcome:** Confirm the whole local application works as a coherent learning project.
- **Scope/tasks:** Run database, backend, and frontend together; walk through order lookup, cancellation, shipment progression, return eligibility/request/decision, and refund outcomes; resolve integration defects and document operation.
- **Technical decisions/dependencies:** Depends on 1.2–1.5 being implemented and individually reviewed.
- **Deliverables:** Verified local workflow, concise run instructions, updated documentation and status.
- **Acceptance:** Agreed end-to-end workflows work; docs match actual behavior; known limitations and deviations are recorded.
- **Verification/testing:** Manual end-to-end workflow verification plus focused automated checks already established in earlier iterations.
- **Status:** Not started.

## Documentation workflow

At each iteration: review this plan and relevant architecture documents; agree scope and unresolved decisions; update documentation and obtain approval; implement only the approved scope; verify acceptance criteria; then update status, deviations, and the next iteration. A generated implementation alone does not complete an iteration.

