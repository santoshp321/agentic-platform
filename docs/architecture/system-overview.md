# System Overview (Proposed)

## Purpose and scope

The monorepo will first contain a local Customer Support application. It models a fictional store and supports lookup by generated order number, order and shipment status, pre-shipment cancellation, returns, and simulated refunds. The project is a learning environment for later agentic AI work.

## Proposed repository layout

```text
agent-platform/
├── customer-support/
│   ├── frontend/
│   ├── backend/
│   └── docs/
├── infrastructure/
│   └── docker/
├── docs/
│   ├── architecture/
│   ├── decisions/
│   └── phases/
├── .gitignore
└── README.md
```

`customer-support/docs/return-policy.docx` is a planned local policy source. The frontend is React/TypeScript/Vite; the backend is Java 21/Spring Boot with Spring Data JPA/Hibernate; PostgreSQL runs locally through Docker Compose. These are the agreed proposed technologies. Python, FastAPI, LangGraph, Ollama, and Langfuse are reserved for later AI phases.

## Boundaries

The backend owns business rules, lifecycle transitions, UTC timestamps, and persistence. The frontend presents those workflows. PostgreSQL stores current state and transition history. Shipment movement and refund outcomes are simulated by application status changes; there are no external provider integrations. No authentication or customer account subsystem is in scope.

## Operational simplicity

Run the database locally and run the application components locally during early learning iterations. Add only the infrastructure needed for the approved workflows. Detailed runtime and API designs belong in their relevant iteration documents once decisions are ready.

