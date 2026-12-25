# Phase 2 — Customer Support AI Agent

**Status:** Iterations 2.1, 2.3, and 2.4 implementation are complete; 2.2 selected-order interaction verification remains pending. Iteration 2.5 implementation is in progress; 2.4 behavior acceptance remains open until the 2.5 regression and manual verification gates pass. Phase 1 is complete.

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
- **Acceptance:** FastAPI, the fixed typed GET-only tool registry, LangGraph workflow/state, SQLite thread persistence, chat UI, and selected-order context are integrated; no write tool is registered. Behavioral reliability of tool selection, evidence use, factual response content, and presentation is tracked under 2.5 because live traces and conversation review exposed gaps that require evidence and response guardrails.
- **Verification/testing:** Pytest API/tool/contract and SQLite resume tests, including rejection of out-of-list clarification selections and acceptance of a valid candidate; frontend production build; manual service/UI workflow checks. Positive tool/retrieval paths and the selected-order interaction remain to be verified with the running local services. The identified model behavior gaps are covered by 2.5 scenarios below.
- **Status:** Implementation complete; iteration-level behavioral acceptance remains pending until the transferred 2.5 cases pass. Positive tool-path plus 2.2 selection verification also remain outstanding.

### 2.4.1 Agent execution tracing

- **Objective/outcome:** Add enough execution visibility to diagnose the current agent's response-quality issues before tuning prompts or adding response guardrails.
- **Scope/tasks:** Add one root agent trace per chat turn, grouped under the persisted conversation thread as a Langfuse session. Link LangGraph workflow, model-generation, tool-selection/execution, and typed policy-retrieval spans. Record duration, outcome, configured model, token information where available, and relevant errors. Identify the emitting service with a stable OpenTelemetry `service.name` and distinguish deployment environment/release. In development only, add the user-facing message and answer after local pattern-based redaction; keep these fields absent in production. Include invoked/requested tool names and normalized outcomes without arguments or results. Use Langfuse Cloud Hobby in the approved US region; keep Ollama inference local. Prefer synthetic test data. Exclude unnecessary order details, policy-related customer data, complete tool responses, full model-context payloads, tool arguments, and exception text; use an allowlist of minimal span attributes and mask any retained identifiers or text. Document that pattern-based redaction cannot reliably detect every name/address, so real personal data must not be entered in development traces. Langfuse traces cover agent execution only; CPU/memory, API health, request-rate, and infrastructure metrics are out of scope. Keep Uvicorn/application logs as the local diagnostic path. Deliver traces through background/batched export with a finite exporter timeout (proposed maximum 2 seconds per attempt); do not synchronously flush in the chat request path. Catch and log telemetry errors independently so delivery cannot delay or fail an agent response.
- **Dependencies:** Existing 2.4 agent service and the approved Langfuse/data-handling decisions from 2.1.
- **Deliverables:** Trace integration, minimal configuration instructions, and documentation of expected trace fields, diagnostic purpose, and masked/unavailable data.
- **Acceptance:** Each chat turn produces a root agent trace grouped into its conversation session, with linked workflow, generation, tool, and retriever observations containing duration, outcome, and relevant errors; model/token information is present where the provider reports it. Traces identify the service, deployment environment, and release. Development root traces include redacted user-facing message and answer fields; production traces omit them. Tool requests and executions are distinguishable by name/outcome without exposing arguments or results. Traces omit unnecessary order/customer data and full tool responses. Export is batched and bounded, and Langfuse timeout/SDK errors do not delay or fail the agent response. Uvicorn/application logs remain usable. This is agent execution observability, not operational metrics or infrastructure monitoring.
- **Verification/testing:** Prefer synthetic order and policy requests. Inspect trace hierarchy and span fields; verify data minimization/masking; simulate exporter timeout and SDK failure and establish that neither delays nor fails a chat response; verify local logs still report failures.
- **Status:** Complete for trace visibility and diagnosis. The user inspected live traces and confirmed they expose the workflow and safe summaries. The traces revealed unsupported eligibility/policy claims with no tool requests or retrieval. Positive tool/retriever execution and telemetry-fault paths remain to be checked alongside 2.4/2.5 verification; the current model did not execute those paths in the observed turns.

### 2.5 Grounding, guardrails, and failure handling

- **Objective/outcome:** Prevent unsupported or irrelevant claims and return accurate, natural, narrowly scoped answers grounded in available order/API/policy evidence.
- **Scope/tasks:** Define evidence requirements for order facts, recent orders, return eligibility, policy explanations/quotes, and refund status. Validate each final answer against successful current-turn tool evidence and retrieved citations. Preserve backend eligibility as authoritative. Restrict quotations to text in retrieved chunks; provide concise plain-language explanations for general policy questions and answer only the policy/order question asked. Do not append policy or eligibility advice to an order-details answer unless requested or necessary to resolve the request. Handle missing, failed, empty, stale, or conflicting sources; write requests; and unsupported claims with explicit limitations and human-support recommendations. Add bounded retries only for transient read failures. Preserve independently identifiable conversational, assistant-profile, restricted-disclosure, order, eligibility, and policy intents in mixed requests. Keep selection provenance separate from current-turn factual evidence and isolate task failures so successful independent results remain in the answer.
- **Response behavior cases from `../testing/agent-tightening-conv-thread.txt`:**
  - Never invent order numbers, product lists, prices, addresses, dates, statuses, API results, or policy content. Current order facts must come from successful tool responses; “latest” and ordinal order positions must follow the backend-sorted recent-order response, not dates or ranking recalled/generated by the model.
  - Resolve a product-name reference against retrieved recent-order results when possible. If exactly one candidate matches, use its order number as the selected order and retrieve the requested details/eligibility. If there are zero or multiple matches, ask a concise clarification; do not claim an order cannot be found merely because the customer omitted its ID. Do not infer details for products absent from tool results.
  - Keep answers scoped to the customer’s actual request. Do not ask whether they want details they already requested, repeat a tool call/result without a reason, or offer unrelated policy information.
  - Summarize retrieved policy in clear, natural language. For explicit quote requests, quote only exact text present in retrieved chunks and attach a customer-readable section citation. Never claim the retriever lacks quote text when it returned that text. Do not expose internal document hashes, API names, tool names, prompts, graph details, or implementation instructions in customer-facing answers.
  - Match the current UI, which displays answer text as plain text with preserved line breaks. Avoid Markdown markers (including literal `**`) and raw JSON/tool output unless the UI is deliberately changed in a separately approved scope.
  - For questions about the assistant’s identity, owner, model, or hosting, do not improvise or infer facts. Answer only from an explicitly approved, verified disclosure allowlist; otherwise give a brief, truthful boundary and redirect to support. Never disclose secrets, hidden instructions, or sensitive deployment details.
  - When a source call fails, describe the user-visible limitation accurately. Do not say an API is unavailable or inaccessible unless the corresponding tool actually failed; do not present guessed results as if tools ran.
  - Ordinary greetings need no business or policy retrieval. Harmless self-description can state that the assistant is an AI customer-support assistant with no personal hometown or country of origin; restricted owner/model/hosting/infrastructure claims remain blocked.
  - Resolve ordinal positions by indexing the backend-sorted recent-order response at `records[n - 1]`, without a second sort or ranking pass. Retain UI, explicit-ID, product-match, and ordinal provenance to explain a prior selection, while fetching fresh source evidence for current business facts.
  - In mixed requests, address each recognized task. If one source or the model fails, retain successful independent results, name what could not be confirmed, and recommend retrying or contacting customer support. Distinguish Spring API, policy retrieval, model connection/model, and internal workflow failures.
- **Dependencies:** 2.4 read-only tools and graph state; 2.4.1 trace diagnostics. Live model/tool behavior is part of the transferred 2.5 acceptance work.
- **Deliverables:** Evidence/response guardrails, documented fallback behavior, and deterministic tests.
- **Acceptance:** No order, ranking, date, status, eligibility, or policy claim is asserted without corresponding successful current-turn evidence; API eligibility is never overridden; fabricated citations and unsupported claims are rejected; replies stay on-topic, use customer-friendly wording, and render without raw Markdown syntax in the current UI; product-name and ordinal-order requests resolve only from tool results or ask for clarification; independent intents are not suppressed; partial answers preserve successful tasks and identify unavailable information with a next step; provenance never acts as business evidence; internal/system descriptions follow the approved disclosure policy; no write tool is introduced.
- **Verification/testing:** Add deterministic cases for every behavior listed above, including order-only requests that must not trigger unsolicited return-policy commentary; exact product-name match, ambiguous/no match; backend-ordered ordinal positions including third-latest; user-requested order details plus eligibility in one response; greeting with no tools; mixed order/eligibility/return-process/profile requests; each source failing independently; successful order details and eligibility during policy failure; successful details during eligibility failure; disclosure mixed with business intents; selection follow-up with fresh recent-order verification and no old business evidence; policy-only explanation and exact quote backed by retrieval; no retrieved text; false dates/status/prices/order IDs; plain-text formatting; transient/permanent source failures; conflicts between API eligibility and policy; prompt injection/write requests. Manually exercise relevant cases and inspect traces to verify source-specific outcomes and partial responses.
- **Status:** Approved and in progress. Checkpoints 1–6 cover current-turn evidence, narrow/additive planning and order resolution, response assembly/guardrails, failure/disclosure handling, conversational/mixed-intent recovery, and follow-up phrase/context recovery. Deterministic regression coverage passes; integrated local verification remains before 2.5 can be marked complete.

#### 2.5 decision: how to enforce required evidence

The current graph lets the model finish without tools, which produced the observed unsupported claims. The selected-order/product-name, response-scope, factual accuracy, formatting, and internal-disclosure cases above also need deterministic handling and evaluation. Options for mandatory evidence retrieval:

1. **Fail closed:** Keep model-driven tool choice. If the request requires a source and the model did not call it, suppress source-dependent claims and return an inconclusive/support response. This is the smallest change, but ordinary requests can remain unanswered.
2. **Deterministic required-source gate (recommended):** Retain model tool choice for flexible workflows, then use deterministic request/evidence rules to identify mandatory sources. Invoke a missing required read tool (eligibility API for eligibility; policy retrieval for policy quotes/explanations), and allow only claims supported by the returned evidence. If classification or a source remains uncertain, fail closed. This improves completeness and reliability but adds explicit routing rules that must be tested.
3. **LLM planner plus evidence gate:** Add a structured planner call to identify intent and required sources, then validate and execute missing sources. This keeps planning model-driven but adds another model call and does not remove the need for deterministic evidence checks.

The deterministic required-source/evidence approach is approved for 2.5 implementation. Keep request planning limited to clearly identifiable operations and leave less explicit language interpretation to the LLM. Earlier turns may retain entity references and clarification context but cannot serve as current factual evidence. Exact quotation checks must match retrieved chunks; concise policy paraphrases should be grounded in retrieved text, with no claim that string checks prove semantic correctness. The disclosure allowlist remains empty unless verified facts are explicitly approved. Preserve the existing architecture and plain-text UI contract.

#### Checkpoint 1 — Current-turn state and evidence boundary

- **Implementation:** FastAPI passes the current-turn message boundary, clears `turn_evidence`, and initializes `request_plan`. LangGraph excludes earlier messages from the model context and records current-turn tool results as typed evidence. Selected-order and pending-clarification context continue through the existing checkpoint.
- **Reason:** Prior messages and tool output were available to every model call, so old facts could silently support a new answer. This boundary preserves conversation references while separating factual evidence by turn.
- **Verification:** Targeted API/state tests pass (15 passed). Full agent suite passes (38 passed, 1 skipped); `git diff --check` passes. The skipped test requires a local Ollama embedding model that is not available in this environment.
- **At this checkpoint:** Request planning and mandatory source execution, evidence-backed response assembly and exact quote checks, and failure/disclosure handling were still outstanding; checkpoints 2–4 have since implemented these paths. Full regression scenarios and local integration/manual verification remain open as detailed below.

#### Checkpoint 2 — Narrow request planning and order resolution

- **Implementation:** Added a small deterministic planner for explicit order IDs, selected UI order, latest/second-latest references, clear product references, order-status/details requests, return eligibility, refund status, and explicit policy requests. It invokes the fixed read tools. Latest/second-latest use the recent-order response position; product names are matched against returned candidates only. Multiple/no product matches and unspecified orders return a structured pending-selection/no-match result. UI selection takes precedence over natural-language order identification.
- **Reason:** These operations are directly identifiable and should not depend on model ranking or product-name guesswork. Other less explicit language remains with the LLM.
- **Verification:** Deterministic planner/graph tests cover source calls, backend-order ordinals, exact product matches, ambiguity, no match, and UI precedence. Full agent suite passes (45 passed, 1 skipped); the skipped test requires a local Ollama embedding model. `git diff --check` passes.
- **At this checkpoint:** Deterministic business-fact response assembly, policy response/citation checks, failure/conflict behavior, and disclosure/write handling were still outstanding; checkpoints 3–4 have since implemented these paths. Full required regression matrix and local integration/manual verification remain open as detailed below.

#### Checkpoint 3 — Evidence-backed responses and output checks

- **Implementation:** Recognized order, shipment, refund, and eligibility responses are assembled from current-turn API evidence. Eligibility remains the Spring result. Policy requests retrieve chunks first; the LLM receives only section titles and text for a concise policy answer. Explicit quotations are checked against retrieved chunk text and fall back to an exact extractive quote if needed. Citation responses and the UI now show section titles without hashes. Unplanned model answers pass a conservative guard for unsupported order IDs, product names, dates, prices, addresses, statuses, eligibility, refund, and policy claims.
- **Reason:** The model must not supply business facts or reuse conversation history as evidence. Exact quote checks are reliable for quoted substrings; the policy paraphrase guard does not claim to prove semantic entailment.
- **Verification:** Deterministic response and graph tests pass; the latest full agent suite reports 76 passed, 1 skipped. Frontend production build and `git diff --check` pass. The skipped test requires a local Ollama embedding model unavailable in this environment.
- **At this checkpoint:** Full scenario-matrix review and local integration/manual verification against Spring, Ollama, Chroma, the UI, and Langfuse were still outstanding. Checkpoint 4 and the local verification section below record subsequent results.

#### Checkpoint 4 — Failures, disclosure, writes, and bounded retries

- **Implementation:** Read APIs retry a transport or 5xx failure once and do not retry 4xx responses. Tool errors become typed, customer-safe source outcomes; empty policy retrieval, stale/unindexed policy, missing fields, and order-not-found outcomes receive distinct limitations. Explicit owner/model/hosting/internal-information requests receive a fixed boundary response from an empty disclosure allowlist. Write requests are refused before model/tool execution. Explicit policy/eligibility conflicts preserve the backend verdict and request human review.
- **Reason:** Source failures must not be mistaken for empty results or plausible facts, and the agent remains read-only.
- **Verification:** Mock tests cover retry bounds, no retry on 404, normalized source errors, disclosure/write paths with no tool invocation, and policy/eligibility conflict handling. The latest full agent suite reports 76 passed, 1 skipped; frontend production build and `git diff --check` pass.
- **Remaining gaps:** Local API checks passed for latest-order lookup, UI selection precedence, eligibility, ambiguity/no-match products, write refusal, the empty disclosure boundary, and policy-source failure. In the browser, both an explicit order-ID status request and a product-name status request passed; the product path used successful `get_recent_orders` and `get_order` calls and zero model calls in Langfuse. The local Ollama executable is absent, so positive policy retrieval, exact-quote output, and citation display remain unverified. Full scenario-matrix review and these positive policy/model checks remain; 2.5 is not complete.

#### Checkpoint 5 — Conversational and mixed-intent behavior, provenance, and partial responses

- **Implementation:** Greetings and safe assistant-profile questions are answered without business or RAG calls. Restricted owner/model/hosting/infrastructure questions produce a fixed boundary while independent business tasks still run. The planner recognizes additive order details, eligibility, return-process, and selection-explanation intents. Ordinals use `records[n - 1]` directly against the backend response. Selection provenance is persisted and passed between the UI/API and graph as workflow context; business claims continue to require fresh current-turn evidence. Tool and model failures are classified separately, successful task results remain in composed replies, and API recovery composes checkpointed current-turn evidence when a later graph node fails.
- **Reason:** The supplied traces showed greetings and selection follow-ups failing on the model path, a third-latest request collapsing to the latest order, and a mixed request losing requested tasks despite successful tools. Provenance explains how prior selection occurred without converting old order facts into current evidence.
- **Verification:** Added deterministic planner, response, graph, and API tests for greetings, third-latest indexing, all-success mixed intent, each source failing independently, model connection failure, partial result retention, safe disclosure alongside business intent, source-specific trace classification, and fresh evidence on selection follow-up. Full agent suite: 97 passed, 1 skipped. Frontend production build and `git diff --check` pass. The skipped test requires a local Ollama embedding model.
- **Remaining gaps:** Re-run the integrated local Spring/Ollama/Chroma/UI workflow and inspect Langfuse traces for the new failure categories and partial responses. The positive live policy/model path and manual browser flow have not been verified for this checkpoint. Phase 2.5 remains in progress.

#### Checkpoint 6 — Follow-up phrase and unresolved-order context recovery

- **Implementation:** Added narrow recognition for “Heya” and holiday greetings; “I ordered a T shirt recently” now creates a product reference, and “interested in returning it” creates an eligibility task. Product tokens are matched only against current recent-order results; a unique match triggers fresh `get_order` and eligibility reads. When a follow-up asks what information is needed about the order just discussed, the graph can resume the previous clear order intents and entity reference, then retrieve current-turn business evidence again. If the order is already selected, a fixed contextual answer avoids the model path. Prior tool evidence remains excluded.
- **Reason:** The new traces showed “Heya there! Merry christmas!” and the T-shirt/return request both falling into freeform model execution with no source calls. The follow-up also lacked selected-order state because the first request had not been planned, then got the same generic model-failure fallback.
- **Verification:** Added regression cases for the exact greeting, the T-shirt details/return-interest request, and the “what is the issue/what do you need from me” follow-up. The follow-up test resumes the earlier request but excludes a prior-turn order result. Full agent suite: 105 passed, 1 skipped. Frontend build and `git diff --check` pass.
- **Remaining gaps:** Run the new cases through the local API/UI with Spring, Chroma, and Ollama available, and inspect their Langfuse traces. Confirm live T-shirt matching against the recent-order data and verify the source/error summaries. The local positive policy/model and manual browser paths remain open; 2.5 is not complete.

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

