# Agent Platform Execution Plan

## Vision and objectives

Build a local-first learning platform for exploring agentic AI architecture and development. The Customer Support application is the first business application and will provide realistic workflows for later AI-agent learning. A future AI-assisted SRE platform will monitor and investigate incidents affecting these applications.

The project favors understandable, incremental learning over production-scale infrastructure. Phase 1 is a basic fictional e-commerce support application. Later phases introduce AI capabilities; they are not part of Phase 1.

## Roadmap

| Phase | Objective | High-level deliverables | Dependencies | Status |
|---|---|---|---|---|
| 1. Customer Support | Establish a minimal application with order, shipment, return, and refund workflows | Approved architecture and policy; local backend/database; business rules and APIs; minimal frontend; verified workflows | Project foundation | Complete; iterations 1.1–1.6 complete |
| 2. AI Customer Support Agent | Add an AI agent that can assist with support workflows and use the return policy as a knowledge source | Agent service, RAG, tracing, and evaluation learning deliverables | Phase 1 stable workflows; policy document | In progress; 2.1, 2.3, and 2.4 implementation complete; 2.2 selected-order verification pending; 2.4.1 tracing complete; 2.5 checkpoints 1–4 implemented and deterministic tests pass; explicit-ID and product-name status checks pass locally; positive policy/citation UI checks remain blocked by unavailable Ollama |
| 3. AI-assisted SRE | Explore monitoring and agent-assisted investigation for the applications | SRE learning application and incident investigation workflows | Applications and observable workflows from earlier phases | Not started |

Future phase details will be refined when their prerequisites and learning goals are clearer.

## Current position

Current phase: **Phase 2 — AI Customer Support Agent**  
Current iteration: **2.5 — Grounding, guardrails, and failure handling (implementation)**
Status: **Phase 1 complete; Phase 2.1, 2.3, and 2.4 implementation complete; 2.2 selected-order verification pending; 2.4.1 agent tracing complete; 2.5 checkpoints 1–4 are implemented and the latest Python suite reports 76 passed, 1 skipped. Explicit-ID and product-name status checks pass in the browser, with Langfuse confirming the product path used two successful read calls and zero model calls. Positive policy retrieval, exact-quote/citation display, and full scenario-matrix review remain blocked by the unavailable local Ollama runtime. 2.5 is not complete.**

Iteration completion is based on its documented acceptance criteria and review, not merely on producing files or code. Update this plan when an iteration is reviewed and accepted.

