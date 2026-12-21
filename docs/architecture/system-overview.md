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

`customer-support/docs/return-policy.docx` is a planned local policy source. The frontend is React/TypeScript/Vite; the backend is Java 21/Spring Boot with Spring Data JPA/Hibernate and Maven; PostgreSQL runs locally through Docker Compose. The backend and frontend run separately from the database. The local backend uses Hibernate `ddl-auto=update` for schema generation; no migration framework is planned for this learning project. The developer environment already provides Java 21.0.11-tem through SDKMAN. Python, FastAPI, LangGraph, Ollama, and Langfuse are reserved for later AI phases.

## Boundaries

The backend owns business rules, lifecycle transitions, UTC timestamps, and persistence. The frontend presents those workflows. PostgreSQL stores current state and transition history. Shipment movement and refund outcomes are simulated by application status changes; there are no external provider integrations. No authentication or customer account subsystem is in scope.

## Operational simplicity

Run PostgreSQL through Docker Compose and run application components locally during early learning iterations. Keep the initial database empty; sample data belongs to iteration 1.3. Use UTC for database timestamps and application date/time handling. Add only infrastructure needed for approved workflows. Detailed runtime and API designs belong in their relevant iteration documents once decisions are ready.

