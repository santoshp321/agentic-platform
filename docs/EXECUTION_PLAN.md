# Agent Platform Execution Plan

## Vision and objectives

Build a local-first learning platform for exploring agentic AI architecture and development. The Customer Support application is the first business application and will provide realistic workflows for later AI-agent learning. A future AI-assisted SRE platform will monitor and investigate incidents affecting these applications.

The project favors understandable, incremental learning over production-scale infrastructure. Phase 1 is a basic fictional e-commerce support application. Later phases introduce AI capabilities; they are not part of Phase 1.

## Roadmap

| Phase | Objective | High-level deliverables | Dependencies | Status |
|---|---|---|---|---|
| 1. Customer Support | Establish a minimal application with order, shipment, return, and refund workflows | Approved architecture and policy; local backend/database; business rules and APIs; minimal frontend; verified workflows | Project foundation | Complete; iterations 1.1–1.6 complete |
| 2. AI Customer Support Agent | Add an AI agent that can assist with support workflows and use the return policy as a knowledge source | Agent service, RAG, tracing, and evaluation learning deliverables | Phase 1 stable workflows; policy document | In progress; 2.1, 2.3, and 2.4 implementation complete; 2.2 selected-order verification pending; 2.4.1 tracing complete; 2.5 checkpoints 1–4 implemented and deterministic tests pass; explicit-ID and product-name status checks pass locally; positive policy/citation UI checks remain blocked by unavailable Ollama |
| 2.5.3 Semantic Product Resolution | Resolve natural-language product references to verified customer orders using a derived product vector index | Automatic catalog backfill/reconciliation, Chroma product collection, Ollama embeddings, single- and multi-product resolution, latest-N order collections, clarification, Langfuse timing, and evaluation | Existing Spring product and recent-order APIs; Ollama embeddings | Implementation and deterministic verification complete; latest agent suite: 138 passed, 1 skipped; backend suite: 16 passed. A live database smoke test verified the separate Cotton T-Shirt repeat order. Spring/Ollama semantic acceptance and real latency capture remain pending. See [Phase 2.5.3](phases/phase-2.5.3-semantic-product-resolution.md) |
| 3. AI-assisted SRE | Explore monitoring and agent-assisted investigation for the applications | SRE learning application and incident investigation workflows | Applications and observable workflows from earlier phases | Not started |

Future phase details will be refined when their prerequisites and learning goals are clearer.

## Current position

Current phase: **Phase 2 — AI Customer Support Agent**  
Current iteration: **2.5.3 — Semantic Product Resolution (implementation complete; live acceptance pending)**
Status: **Phase 1 complete. Phase 2.5.3 implementation and deterministic verification are complete; the latest Python suite reports 138 passed, 1 skipped, and the backend suite reports 16 passed. Automatic catalog backfill, product-only Chroma retrieval, deterministic SKU/order verification, multi-product partial results and clarification, latest-N collections, and safe failure handling are covered by tests. A live database smoke test verified the separate Cotton T-Shirt order. Live Spring/Ollama semantic acceptance, threshold calibration, and semantic-resolution latency measurements remain pending. A follow-up trace exposed a product-versus-recency planner classification error; planner guidance and safe classification diagnostics have been tightened, and a live rerun is pending. Earlier Phase 2 verification items and the overall Phase 2 review also remain open.**

Iteration completion is based on its documented acceptance criteria and review, not merely on producing files or code. Update this plan when an iteration is reviewed and accepted.

