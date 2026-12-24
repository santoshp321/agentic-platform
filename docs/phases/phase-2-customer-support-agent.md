# Phase 2 — Customer Support AI Agent

**Status:** Iterations 2.1 and 2.3 are complete; 2.2 selected-order interaction verification remains pending; iteration 2.4 implementation is in progress. Phase 1 is complete.

## Objective

Build a local-first, recommendation-only AI agent that can understand customer requests, choose read-only tools and policy retrieval, orchestrate multi-step order/eligibility explanations, manage conversation context, and be evaluated and traced. The agent does not make business decisions or perform writes.

## Scope constraints

- Agent application: Python and FastAPI.
- Orchestration/state: LangGraph.
- Local inference and embeddings: Ollama.
- Policy RAG: existing `docs/policies/return-policy.docx`.
- Agent accesses business data only through read-only Spring APIs; never connect directly to PostgreSQL.
- Keep the existing single-customer flow: every order implicitly belongs to the one simulated customer. Do not add authentication or customer management.
- No agent write tools or state-changing actions.
- Recent-orders API defaults to 3, caps at 10; UI and agent request 3. The selected order is shared as structured UI context on the next agent turn.
- Langfuse Cloud Hobby in the US region is approved for trace and evaluation data only; Ollama inference stays local, synthetic or appropriately masked data is used, and Langfuse failures must not interrupt agent execution.
- SQLite is approved for persisted LangGraph conversation state, separate from PostgreSQL. `uv` with a committed lockfile is approved for Python dependencies.

## Proposed iterations

### 2.1 Phase 2 design and contracts

- **Objective/outcome:** Document the approved Phase 2 architecture, the single-customer assumption, API/tool contracts, state, RAG, guardrails, evaluation, and implementation sequencing.
- **Scope/tasks:** Review [Phase 2 agent design](../architecture/phase-2-agent-design.md); record approved decisions and update the execution plan.
- **Dependencies:** Phase 1 complete.
- **Deliverables:** Approved design, decisions, detailed Phase 2 roadmap.
- **Acceptance:** Read-only boundary and tool schemas are explicit; new Spring/UI requirements and all five architecture decisions are recorded, including the Langfuse data boundary and fail-open behavior.
- **Verification/testing:** Architecture and contract consistency review only.
- **Status:** Approved; documentation update completed.

### 2.2 Recent-orders API and UI context

- **Objective/outcome:** Provide recent-order data under the single-customer assumption and let the user select an order for agent context.
- **Scope/tasks:** Add `GET /api/orders/recent?limit=3` (default 3, maximum 10); implement server-side sorting and limiting; add recent-order panel and selection/context plumbing in the UI. Define a shared selected-order contract: an explicit UI selection and an order number identified from natural language both populate the same LangGraph selected-order state; explicit UI selection takes precedence. The UI contract can be implemented and verified here; graph behavior is implemented in 2.4.
- **Dependencies:** 2.1 approved.
- **Deliverables:** Spring endpoint, React recent-order UI/context contract, tests.
- **Acceptance:** The endpoint returns a deterministic, server-limited result (default 3, maximum 10); the UI requests 3 and stores its selected order as structured context; the shared graph-state contract defines how natural-language identification populates the same state in 2.4 and how an explicit UI selection takes precedence.
- **Verification/testing:** Spring ordering/default/max-limit tests and UI/API checks for selection context.
- **Status:** Backend tests and frontend production build passed; recent-order display was manually verified. Manual selected-order interaction check remains.

### 2.3 Return-policy RAG foundation

- **Objective/outcome:** Build a repeatable local ingestion and retrieval pipeline for the Word policy.
- **Scope/tasks:** Establish the Python project with `uv` and a committed lockfile; extract paragraphs/headings/tables from the existing policy; chunk by sections and product rules; embed through local Ollama with the approved `nomic-embed-text:v1.5` model; store in local Chroma; implement idempotent re-index, citation metadata, and source document hash/version propagation; evaluate retrieval with actual policy questions and expected relevant sections.
- **Dependencies:** 2.1 technology decision; policy document available.
- **Deliverables:** Python project and lockfile, ingestion command, local index, retrieval module, tests and source metadata contract.
- **Acceptance:** Re-ingestion is repeatable; product/table rules remain intact; retrieved evidence identifies its source document version; actual policy questions retrieve expected relevant sections; no Spring/database dependency.
- **Verification/testing:** Extraction, idempotency, source-hash propagation, citation, and question-based retrieval tests against expected policy sections. Questions cover the December 1 inclusive deadline example (section 10), the Personal Care window and Final Sale exclusion (section 2), damaged/defective reason limitations (section 3), and refund processing/failure rules (section 6).
- **Status:** Complete and verified in WSL2 with Windows-hosted Ollama. User-reported `uv sync --locked` succeeded; `uv run pytest -q` passed all 12 tests, including actual-model retrieval against expected policy sections. Coverage includes idempotent re-ingestion, current document hash/source metadata, DOCX table extraction, stale-index detection, and the inclusive deadline, product-type, Final Sale, damaged/defective, and refund policy questions. A real search retrieved the expected damaged/defective section with its document hash.

### 2.4 Read-only LangGraph agent and conversation UI

- **Objective/outcome:** Add a conversational agent with dynamic routing and multi-step read-only workflows.
- **Scope/tasks:** Add proposed `POST /agent/chat` FastAPI contract; use FastAPI, Uvicorn, LangGraph, `langgraph-checkpoint-sqlite`, `langchain-ollama`, and `httpx`; implement fixed typed Spring GET tools; build LangGraph nodes/state/thread persistence using SQLite; integrate the proposed local `deepseek-r1:8b` chat model through `OLLAMA_CHAT_MODEL`; add chat UI and selected-order context. Persist conversation messages, selected order number/source, pending clarification, and workflow progress/checkpoint. Make explicit UI selection take precedence over an order identified from natural language, with both paths populating the same state; resume explicit selections deterministically.
- **Dependencies:** 2.2, 2.3, approved tool contracts.
- **Deliverables:** FastAPI chat service, fixed GET-only Spring client and policy retrieval tool, LangGraph workflow, SQLite checkpoint persistence, browser chat UI with selected-order context.
- **Acceptance:** Order lookup, natural-language recent-order discovery, policy-only Q&A, and multi-step eligibility explanation work; ambiguous orders are clarified; no write tool is available. The selected chat model reliably chooses the correct read-only tools, supplies valid arguments, and completes multi-step workflows in tests; if it fails, evaluate another local model without weakening tool contracts or business rules.
- **Verification/testing:** Pytest API/tool/contract and SQLite resume tests, including rejection of out-of-list clarification selections and acceptance of a valid candidate; frontend production build; verify actual tool choice, argument generation, and multi-step behavior with the selected local model; manually exercise order, policy, eligibility, and UI selection flows. Local model and UI checks remain pending until exercised with the user's Ollama and running services.
- **Status:** In progress; conversation contract and `deepseek-r1:8b` approved.

### 2.4.1 Agent execution tracing

- **Objective/outcome:** Add enough execution visibility to diagnose the current agent's response-quality issues before tuning prompts or adding response guardrails.
- **Scope/tasks:** Add one root agent trace per chat turn, grouped under the persisted conversation thread as a Langfuse session. Link LangGraph workflow, model-generation, tool-selection/execution, and typed policy-retrieval spans. Record duration, outcome, configured model, token information where available, and relevant errors. Identify the emitting service with a stable OpenTelemetry `service.name` and distinguish deployment environment/release. In development only, add the user-facing message and answer after local pattern-based redaction; keep these fields absent in production. Include invoked/requested tool names and normalized outcomes without arguments or results. Use Langfuse Cloud Hobby in the approved US region; keep Ollama inference local. Prefer synthetic test data. Exclude unnecessary order details, policy-related customer data, complete tool responses, full model-context payloads, tool arguments, and exception text; use an allowlist of minimal span attributes and mask any retained identifiers or text. Document that pattern-based redaction cannot reliably detect every name/address, so real personal data must not be entered in development traces. Langfuse traces cover agent execution only; CPU/memory, API health, request-rate, and infrastructure metrics are out of scope. Keep Uvicorn/application logs as the local diagnostic path. Deliver traces through background/batched export with a finite exporter timeout (proposed maximum 2 seconds per attempt); do not synchronously flush in the chat request path. Catch and log telemetry errors independently so delivery cannot delay or fail an agent response.
- **Dependencies:** Existing 2.4 agent service and the approved Langfuse/data-handling decisions from 2.1.
- **Deliverables:** Trace integration, minimal configuration instructions, and documentation of expected trace fields, diagnostic purpose, and masked/unavailable data.
- **Acceptance:** Each chat turn produces a root agent trace grouped into its conversation session, with linked workflow, generation, tool, and retriever observations containing duration, outcome, and relevant errors; model/token information is present where the provider reports it. Traces identify the service, deployment environment, and release. Development root traces include redacted user-facing message and answer fields; production traces omit them. Tool requests and executions are distinguishable by name/outcome without exposing arguments or results. Traces omit unnecessary order/customer data and full tool responses. Export is batched and bounded, and Langfuse timeout/SDK errors do not delay or fail the agent response. Uvicorn/application logs remain usable. This is agent execution observability, not operational metrics or infrastructure monitoring.
- **Verification/testing:** Prefer synthetic order and policy requests. Inspect trace hierarchy and span fields; verify data minimization/masking; simulate exporter timeout and SDK failure and establish that neither delays nor fails a chat response; verify local logs still report failures.
- **Status:** In progress; sequencing and scope approved. This iteration provides visibility; response correctness and grounding remain the work of 2.5.

### 2.5 Grounding, guardrails, and failure handling

- **Objective/outcome:** Make answers evidence-based and safe under missing, conflicting, and failing information.
- **Scope/tasks:** Validate claims/citations; enforce backend eligibility precedence; add bounded retries/timeouts; handle policy gaps, unknown orders, write requests, and tool errors with clear human-support recommendations.
- **Dependencies:** 2.4.
- **Deliverables:** Guardrail behavior and deterministic tests.
- **Acceptance:** Agent never overrides deterministic eligibility or performs writes; uncertainty/gaps/errors are disclosed; citations refer to retrieved evidence only.
- **Verification/testing:** Prompt injection/write refusal, conflicting-source, missing-info, and tool failure cases.
- **Status:** Not started.

### 2.6 Evaluation

- **Objective/outcome:** Establish repeatable evaluation of agent correctness independently of execution tracing.
- **Scope/tasks:** Create evaluation datasets with expected outcomes; add deterministic scoring for tool choice/arguments, order selection, evidence/citations, eligibility interpretation, escalation, and refusal. Store and inspect evaluation results in Langfuse Cloud Hobby in the US region using synthetic or appropriately masked data; compare model/prompt/retrieval/graph changes.
- **Dependencies:** 2.4, 2.4.1, and 2.5; Langfuse deployment and data-handling decisions from 2.1.
- **Deliverables:** Evaluation dataset, deterministic evaluator suite, and experiment instructions.
- **Acceptance:** Local expected outcomes and deterministic evaluators establish correctness. Langfuse stores and helps inspect evaluation results but is not the source of truth for correctness.
- **Verification/testing:** Run deterministic evaluators and representative Langfuse experiments; verify scoring against expected outcomes and keep subjective LLM-as-a-Judge scores separate from deterministic correctness.
- **Status:** Not started.

## Documentation workflow

For each iteration, review the execution plan and relevant architecture docs; agree scope and unresolved decisions; update Markdown documentation and obtain approval; implement only the approved scope; verify its acceptance criteria; update completion status and deviations. Do not mark an iteration complete solely because code was generated.

