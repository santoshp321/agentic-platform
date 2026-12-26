# Phase 2 — Customer Support AI Agent Design (Proposed)

**Status:** Approved design. Iterations 2.1, 2.3, and 2.4 implementation are complete; 2.2 selected-order interaction verification remains pending; 2.4.1 tracing is complete. Earlier 2.5 checkpoints 1–4 are implemented. Phase 2.5.3 semantic product resolution is implemented with automatic catalog backfill, a product-only Chroma collection, deterministic SKU-to-order verification, and safe clarification. The latest Python suite reports 121 passed, 1 skipped; backend tests report 14 passed. A follow-up trace exposed confusion between “ordered recently” and “latest order”; planner instructions and safe plan-classification diagnostics have been tightened, with live confirmation pending. Explicit-ID and prior product-name status checks passed locally. Live semantic retrieval/latency acceptance and positive policy/citation UI checks also remain pending because this run did not verify the local Ollama/Spring services. The overall Phase 2 review remains incomplete.

This design uses the Phase 1 repository, APIs, domain model, lifecycle rules, and policy as the source of truth. Phase 2 adds an advisory agent; it does not change Phase 1 business rules or grant the agent authority to perform business writes.

## 1. Goals and use cases

The agent should demonstrate natural-language intent understanding, dynamic selection of read-only tools and policy retrieval, multi-step orchestration, RAG, conversation context, guardrails, and evaluation/observability.

Supported use cases:

- Look up an order by order number and explain order, shipment, return, and refund information.
- Find the three most recent orders in the single-customer demo application and ask which one the customer means when needed.
- Answer general return-policy questions without an order lookup.
- Assess return eligibility by combining the authoritative deterministic Spring eligibility result with policy evidence when explanation is useful.
- Identify missing information, policy gaps, conflicts, and tool failures; recommend human support when a reliable conclusion cannot be made.

This is an advisory system. It never submits a return, approves or rejects a return, initiates or changes a refund, changes order/shipment state, or makes another business decision.

## 2. Existing Phase 1 capabilities and gaps

Spring Boot currently exposes:

- `GET /api/products`
- `POST /api/orders` (write; not an agent tool)
- `GET /api/orders/{orderNumber}`
- `PATCH /api/orders/{orderNumber}/status` (write; not an agent tool)
- `GET /api/orders/{orderNumber}/return-eligibility`
- `POST /api/orders/{orderNumber}/returns` (write; not an agent tool)
- `PATCH /api/returns/{returnId}/status` (write; not an agent tool)
- `PATCH /api/refunds/{refundId}/status` (write; not an agent tool)

The order read response already contains product details, optional shipment/return/refund details, and status histories. The eligibility response includes a boolean, deadline, reason code, and explanation. The return policy is `docs/policies/return-policy.docx`.

There is no customer field, customer-management system, or authentication. All orders implicitly belong to the one simulated customer in this demo. Iteration 2.2 adds the recent-orders endpoint and UI selection/context; the agent conversation UI/API is still planned for iteration 2.4.

## 3. Proposed high-level architecture

```mermaid
flowchart LR
    UI[React support UI<br/>recent orders + order context + chat]
    Agent[FastAPI agent API]
    Graph[LangGraph workflow]
    Model[Ollama chat model]
    ReadTools[Typed read-only tools]
    Spring[Spring Boot APIs]
    Retriever[Policy retriever]
    Policy[return-policy.docx]
    Chroma[Local persistent Chroma index]
    LF[Langfuse traces / experiments]

    UI --> Agent
    UI --> Spring
    Agent --> Graph
    Graph <--> Model
    Graph --> ReadTools
    ReadTools --> Spring
    Graph --> Retriever
    Policy --> Retriever
    Retriever --> Chroma
    Graph -. trace/evaluation .-> LF
```

The React app calls Spring for the recent-order list and FastAPI for agent conversation. The FastAPI agent calls Spring through a fixed typed read-only client. The agent has no PostgreSQL credentials. Policy ingestion and retrieval run in Python against a local Chroma directory; embeddings and chat inference use Ollama and remain local. Langfuse Cloud Hobby in the US region receives only trace and evaluation data. Prefer synthetic data; otherwise use appropriately masked, minimized data. Langfuse covers agent execution traces, not CPU/memory usage, API health, request rates, or infrastructure metrics. Its failures must not block or fail agent execution; Uvicorn/application logs remain the local diagnostic path.

## 4. Components and responsibilities

| Component | Responsibility |
|---|---|
| React UI | Show recent orders, select an order, send customer messages/context, display answers, candidate orders, and policy citations |
| Spring Boot | Keep business data and deterministic operations authoritative; add a recent-order query for the single-customer demo |
| FastAPI | Validate conversation requests, establish a graph thread, invoke LangGraph, return answer and evidence |
| LangGraph | Route intents, coordinate read tools and retrieval, retain thread state, manage clarification and bounded execution |
| Read-only Spring client | Fixed GET-only calls with typed input/output and timeouts; no generic request surface |
| RAG pipeline | Extract, chunk, embed, store, retrieve, and cite policy content |
| Ollama | Local chat inference and embedding model runtime |
| Langfuse | Agent execution traces and evaluation results; no infrastructure metrics; telemetry failures do not interrupt agent execution |

## 5. Single-customer recent orders

Keep the current single-customer assumption: every order implicitly belongs to the one simulated customer. No identity or customer-management model is needed.

Implement the requested endpoint:

```text
GET /api/orders/recent?limit=3
```

Spring sorts newest first and applies the limit in the database/application query. Deterministic ordering is `createdAt DESC`, then order ID descending. The endpoint defaults to 3 and caps the requested limit at 10. The frontend requests 3 for its visible list. The agent uses 10 for ordinal positions and semantic product verification, and retains the default of 3 for unspecified recent-order requests.

The recent-order response should be a compact array of summaries:

```json
[
  {
    "orderNumber": "ORD-DEMO-0001",
    "createdAt": "2026-12-21T18:00:00Z",
    "status": "ORDERED",
    "product": { "sku": "ELEC-001", "name": "Wireless Headphones", "type": "ELECTRONICS", "finalSale": false },
    "shipment": null,
    "returnStatus": null,
    "refundStatus": null
  }
]
```

The endpoint has no customer parameter because the demo has one implicit customer and no authentication. This is a learning-project assumption, not an access-control boundary.

The UI's recent-order list and agent conversation share explicit selected-order context. When a customer selects an order, the next agent request includes its `orderNumber` as structured context; the agent does not need to infer selection from chat history. A selected order can also be identified from natural language. Both paths populate the same LangGraph `selected_order_number` state. Explicit UI selection takes precedence when supplied; otherwise, a clear order number identified in the message can populate the state. Keep provenance (UI or natural language) alongside the value for routing and evaluation. When the graph is resolving an existing pending candidate-selection clarification, accept the supplied order only if its number is in the persisted candidate list. An out-of-list order must not silently resolve the clarification; retain the pending choices and ask the customer to select one of them.

## 6. Read-only tool contracts

Tool schemas are interface contracts, separate from model instructions. Only the tools listed here may be registered with the model.

### `get_order`

- **Purpose/use:** Read a specific order when a customer provides or selects its order number.
- **Endpoint:** `GET /api/orders/{orderNumber}`.
- **Arguments:** `{ "orderNumber": "string" }`.
- **Response:** Existing `OrderView`: `orderNumber:string`, `status:string`, `quantity:integer`, `createdAt:UTC datetime`, `product:{sku:string,name:string,type:string,finalSale:boolean}`, nullable `shipment:{id:integer,status:string,deliveredAt:UTC datetime|null,history:History[]}`, nullable `returnRequest:{id:integer,reason:string,description:string|null,status:string,requestedAt:UTC datetime,history:History[],refund:Refund|null}`, and `history:History[]`. `Refund` contains `id`, `status`, `initiatedAt`, nullable `processedAt`, and `history`. A history item contains nullable `previousStatus`, `newStatus`, and `changedAt`.
- **Errors:** 404 unknown order; network/5xx tool failure.
- **Read-only:** Yes.
- **Limitations:** The demo assumes all orders belong to its one simulated customer.

### `get_recent_orders`

- **Purpose/use:** Resolve “my recent orders,” or offer candidates when order intent is clear but no order is selected.
- **Endpoint:** `GET /api/orders/recent?limit=3` (implemented in iteration 2.2).
- **Arguments:** No customer/model-provided argument. The agent requests 10 for product/ordinal resolution and 3 otherwise; Spring caps the response at 10.
- **Response:** Array of the compact summaries above, newest first; empty array is valid.
- **Errors:** 400 invalid limit; 5xx/network failure.
- **Read-only:** Yes.
- **Limitations:** User must select an order if multiple candidates could match; the model must not guess.

### `check_return_eligibility`

- **Purpose/use:** Assess a specific known order when eligibility is asked or needed for a return explanation.
- **Endpoint:** `GET /api/orders/{orderNumber}/return-eligibility`.
- **Arguments:** `{ "orderNumber":"string" }`.
- **Response:** `{ "eligible":boolean, "deadline":"YYYY-MM-DD"|null, "reasonCode":string|null, "message":string }`.
- **Errors:** 404 unknown order; 5xx/network failure.
- **Read-only:** Yes.
- **Limitations:** This is authoritative only for deterministic Phase 1 rules; it does not perform approval or cover future exceptions.

### `retrieve_return_policy`

- **Purpose/use:** Answer policy questions or retrieve explanation for a deterministic eligibility result.
- **Endpoint:** Internal local RAG service; no Spring endpoint.
- **Arguments:** `{ "query":"string", "productType":string|null }`.
- **Response:** `{ "chunks":[{ "chunkId":string, "sectionTitle":string, "text":string, "sourcePath":string, "documentHash":string, "score":number|null }] }`.
- **Errors:** Empty `chunks` means no evidence found. Index unavailable/stale is a retrieval error, not evidence that a policy rule does not exist.
- **Read-only:** Yes.
- **Limitations:** Only the indexed policy document is covered; retrieval is not itself an eligibility decision.

### Read-only enforcement

Do not give the agent a generic HTTP tool, a shell, browser, direct database connection, or Spring write client. Bind only fixed typed GET functions as graph tools and test the registry for its allowed tool names/methods. User requests to perform a write are refused with a recommendation to use the normal support UI/human process. Model instructions reinforce this boundary but are not the sole control.

The current local unauthenticated Spring app exposes write routes on the same port. A typed client/tool registry constrains what the model can invoke, but is not a network security boundary against compromised agent application code. A proxy or facade could provide a stronger boundary, but is intentionally out of scope for this learning project.

### Semantic product references (Phase 2.5.3)

The request planner extracts product words as text. Python embeds the text with Ollama `nomic-embed-text:v1.5`, searches the separate persistent Chroma `product_catalog` collection, applies a minimum-similarity threshold and a top-candidate margin, then intersects stable catalog SKUs with up to ten fresh Spring recent-order records. Only a verified order number can proceed to `get_order`. Orders are not vectorized. An explicit order number bypasses product search, and current explicit/product/positional references take precedence over saved context.

The index is a derived cache of the unpaginated Spring `GET /api/products` source. FastAPI starts full synchronization in a background worker at startup and exposes status/retry/rebuild routes. Because Spring does not emit product update/deletion events, the index is reconciled at startup or explicit sync. Product resolution is disabled while sync is incomplete or partial. Similar product candidates and repeated orders produce clarification. Absence in the ten-order response is described as a recent-history window limitation, not proof of no lifetime purchase. Implementation and live-verification status are maintained in [Phase 2.5.3](../phases/phase-2.5.3-semantic-product-resolution.md).

## 7. Hybrid eligibility reasoning

1. Resolve a specific order from explicit selection or a `get_order` lookup. If ambiguous, call recent orders and ask the customer to choose.
2. Call `check_return_eligibility` for that order. The backend result controls the eligible/ineligible conclusion.
3. Call `retrieve_return_policy` when explanation or policy evidence is needed; a policy-only question may use retrieval without any order API.
4. Explain the API result in plain language, citing retrieved section titles/source metadata where used.
5. If API and retrieved policy disagree, do not override the backend or invent an exception. Explain the discrepancy/gap and recommend human support.
6. If the eligibility API is unavailable, do not derive a final eligibility verdict from the LLM or RAG alone. State the service limitation and recommend human support.

## 8. RAG pipeline

1. **Ingest explicitly:** A Python command reads `docs/policies/return-policy.docx`; no service-startup re-indexing.
2. **Extract:** Use `python-docx` and preserve heading hierarchy, paragraphs, and tables. Turn each product rule table row into readable text with its column labels.
3. **Chunk:** Prefer section-based chunks; make each product-rule table row a chunk. Preserve heading in chunk text/metadata. The document is small, so begin without complex semantic splitting; use modest overlap only if a section must be split.
4. **Embed:** Use Ollama's local embedding API with the approved `nomic-embed-text:v1.5` tag and record it in index metadata. [Ollama embedding model](https://ollama.com/library/nomic-embed-text)
5. **Store:** Local persistent Chroma; no direct use of Spring's PostgreSQL.
6. **Retrieve:** Query top relevant chunks, optionally filtering product type, and pass a small bounded evidence set to synthesis.
7. **Ground/cite:** Return chunk ID, section title, source path, document hash; only cite retrieved sections.
8. **Update/version:** Compute and store the source document hash with each indexed chunk and retrieval result; record embedding model/index version. This identifies which policy version produced evidence. Make ingestion idempotent, replace changed chunks, and delete obsolete chunk IDs. Surface stale index state.

The Phase 2.3 implementation lives in `customer-support/agent`. It uses `uv`, `python-docx`, persistent local Chroma, and the approved `nomic-embed-text:v1.5` Ollama embedding model. Its explicit CLI supports ingestion and policy-question retrieval; retrieval returns source path and document hash and rejects an unindexed or changed policy. The Ollama Python client honors `OLLAMA_HOST`, allowing a WSL agent process to connect to Ollama running on Windows without installing a second Ollama server in WSL.

Use RAG for general policy questions and policy explanation. Do not use RAG for current order status, latest orders, or deterministic eligibility when the backend API exists.

## 9. LangGraph workflow and state

```mermaid
flowchart TD
    A[Validate turn and context] --> B[Intent / source planner]
    B -->|Policy question| R[Retrieve policy]
    B -->|Specific order| O[Read order]
    B -->|Recent orders or missing target| L[Read recent orders]
    B -->|Eligibility| O
    O --> E[Call authoritative eligibility]
    O --> S[Synthesize]
    E -->|Need policy explanation| R
    E --> S
    R --> S
    L -->|Ambiguous| C[Ask customer to choose]
    L -->|Resolved| S
    C --> A
    S --> G[Validate claims/citations/limitations]
    G --> H[Return message and evidence]
```

Proposed nodes: input/context validation, intent and source planning, tool dispatch, order resolution, policy retrieval, eligibility call, answer synthesis, and output checks. Conditional routing allows multi-step order + eligibility + retrieval paths. Use a bounded number of model/tool iterations, explicit timeouts, and no generic tools. LangGraph is useful because it represents state and branching paths explicitly and combines deterministic nodes with model-driven routing; a simple linear LLM/API handler would make clarification, state, and evaluation of branch behavior less visible. LangGraph is an orchestration runtime, not itself a policy/guardrail system. [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview)

State should include: conversation messages; `thread_id`; selected order number and source; intent/source plan; normalized order/recent/eligibility results; retrieved chunks/citations; pending clarification and candidate orders; workflow progress/checkpoint; human-support flags and reasons; final answer. Persist conversation messages, selected order number, pending clarification, and workflow progress/checkpoint through the local SQLite LangGraph checkpointer. Keep it separate from business PostgreSQL and avoid storing business data beyond what is needed to resume the current conversation.

When recent orders return several candidates, present order numbers/product/date/status and ask which is meant. Do not silently pick one. Persist the pending clarification in graph state. On the next turn, process an explicit UI selection deterministically from structured context and resume the graph without asking the LLM to infer which order was selected, but only when that order number is one of the persisted candidates. For an out-of-list selection, keep the clarification pending and ask the customer to choose one of the offered candidates. If the customer replies in free text without selecting an order, the graph may route that response through the model to resolve or ask again.

### FastAPI conversation contract (iteration 2.4 proposal)

Expose `POST /agent/chat` on the FastAPI service. In local development, the React app calls `/agent/chat` through a Vite proxy to the agent on port 8000; Spring continues to use the existing `/api` proxy on port 8080.

Request JSON:

```json
{
  "threadId": null,
  "message": "Can I return this order?",
  "selectedOrderNumber": "ORD-DEMO-0001",
  "selectedOrderSource": "UI"
}
```

`threadId` is optional on the first turn; FastAPI creates a UUID and returns it. Later turns send that ID so LangGraph resumes the SQLite checkpoint. `message` must contain non-whitespace text. `selectedOrderNumber` is optional: a supplied order number is an explicit UI selection and takes precedence over natural-language order identification; `null` explicitly clears the UI selection; omission leaves order resolution to graph state and the message. `selectedOrderSource` preserves whether carried order context came from the UI or a prior natural-language resolution. The graph also persists typed selection provenance (explicit ID, product match, ordinal, or UI) separately from current-turn tool evidence. Provenance can explain a previous selection but does not support current order facts; those still require fresh API evidence. While resolving a pending candidate-selection clarification, the order number must match a saved candidate; otherwise, retain the clarification and ask the customer to choose from the listed candidates.

Response JSON:

```json
{
  "threadId": "generated-or-existing-uuid",
  "answer": "The order was delivered ...",
  "selectedOrderNumber": "ORD-DEMO-0001",
  "selectedOrderSource": "UI",
  "pendingOrderSelection": null,
  "citations": [
    {
      "chunkId": "...",
      "sectionTitle": "1. General return rules",
      "sourcePath": "docs/policies/return-policy.docx",
      "documentHash": "..."
    }
  ],
  "needsHumanSupport": false
}
```

`pendingOrderSelection` is either `null` or a list of recent-order summaries when the customer must choose. A pending clarification is saved in the graph checkpoint. FastAPI returns `422` for invalid request fields. Backend, model, or retrieval outages are handled as an inconclusive answer with `needsHumanSupport: true`; they must not create a business write. The browser stores the returned `threadId` for the current tab and sends it on subsequent turns. This API has no authentication and assumes one local user. `threadId` is only a conversation/checkpoint identifier; it is not authentication or authorization. Do not expose this service beyond local development without adding an appropriate access-control boundary.

The proposed local chat model is the already-installed `deepseek-r1:8b`, selected through `OLLAMA_CHAT_MODEL` with this value as the default. The user's Ollama model listing reports tool capability for this tag. LangChain's `ChatOllama` supports binding tools when the selected Ollama model supports tool calling; the graph still registers only the fixed GET-only business tools. Iteration 2.4 acceptance requires tests to verify correct tool selection, valid arguments, and complete multi-step workflows with this model. If it fails these checks, evaluate another local model; do not weaken the read-only tool contracts or business rules to accommodate it. [ChatOllama tool binding](https://reference.langchain.com/python/langchain-ollama/chat_models/ChatOllama/bind_tools)

Use the synchronous FastAPI route, synchronous `httpx` read client, `ChatOllama`, and SQLite `SqliteSaver` for the initial local implementation. This keeps the single-user learning flow straightforward and avoids introducing asynchronous orchestration complexity. LangGraph persistence is thread-scoped and supports resuming graph state when the same `threadId` is sent again. [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)

## 10. Failure handling

- 4xx business errors are not retried; explain the relevant limitation.
- Retry a transient network/5xx read once with a short timeout; if still unavailable, respond as inconclusive.
- Empty recent orders: state that none were found in the demo application.
- Empty policy retrieval: do not fabricate a rule; recommend human support if material.
- Policy/eligibility mismatch: backend controls deterministic result; flag mismatch and hand off.
- Unknown order: ask the customer to check the order number or choose from recent orders.
- Excessive tool loops/model timeout: stop, provide a brief partial/inconclusive response, and recommend support.
- Refuse requests for writes. There is no agent human-approval node because the agent is recommendation-only; human support is an external next step, not an in-graph business approval.

## 11. Evaluation and observability

Use pytest for deterministic tests and Langfuse Cloud Hobby in the US region for agent execution traces, evaluation results, datasets, and experiment comparisons. Ollama inference remains local; only trace and evaluation data is sent to Langfuse. Prefer synthetic data; otherwise minimize and mask it. A request root trace should link workflow steps, model calls, tool selection/execution, and retrieval spans; include duration, outcome, configured model, token use where available, and relevant errors. Identify the emitting application with a stable OpenTelemetry `service.name`, and label the Langfuse environment and release. Root summaries may include request/context flags, tool names and normalized outcomes, citation counts, and escalation outcomes, but never prompts, order identifiers, tool arguments, complete tool responses, or exception messages. Policy retrieval may retain only allowlisted chunk counts, section titles, and document hashes. Use background/batched trace export with a finite exporter timeout (proposed maximum 2 seconds per attempt), never synchronously flush in the chat request path, and handle telemetry exceptions separately. Langfuse failures must not delay or fail agent responses. This is execution observability, not operational monitoring for CPU/memory, API health, request rates, or infrastructure metrics; Uvicorn/application logs remain the local diagnostic path. Deterministic tests and expected outcomes establish correctness. Langfuse only stores and helps inspect traces and evaluator results; Langfuse scores, including LLM-as-a-Judge scores, do not determine whether the agent is correct. Current Python SDK generations and Langfuse server versions have compatibility requirements, so pin compatible versions during implementation. [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets), [Langfuse SDK compatibility](https://langfuse.com/docs/observability/sdk/overview)
Use pytest for deterministic tests and Langfuse Cloud Hobby in the US region for agent execution traces, evaluation results, datasets, and experiment comparisons. Ollama inference remains local; only trace and evaluation data is sent to Langfuse. Prefer synthetic data; otherwise minimize and mask it. A request root trace should link workflow steps, model calls, tool selection/execution, and retrieval spans; include duration, outcome, configured model, token use where available, and relevant errors. Identify the emitting application with a stable OpenTelemetry `service.name`, and label the Langfuse environment and release. Root summaries may include request/context flags, tool request names, normalized tool execution outcomes, citation counts, and escalation outcomes. When the Langfuse environment is `development`, root input/output may additionally include the user-facing message and answer after local pattern-based redaction; these fields are omitted in production. Full generation context, tool arguments, complete tool responses, and exception messages are masked in all environments. Pattern-based redaction is not comprehensive, so development traces should use synthetic data. Policy retrieval may retain only allowlisted chunk counts, section titles, and document hashes. Use background/batched trace export with a finite exporter timeout (proposed maximum 2 seconds per attempt), never synchronously flush in the chat request path, and handle telemetry exceptions separately. Langfuse failures must not delay or fail agent responses. This is execution observability, not operational monitoring for CPU/memory, API health, request rates, or infrastructure metrics; Uvicorn/application logs remain the local diagnostic path. Deterministic tests and expected outcomes establish correctness. Langfuse only stores and helps inspect traces and evaluator results; Langfuse scores, including LLM-as-a-Judge scores, do not determine whether the agent is correct. Current Python SDK generations and Langfuse server versions have compatibility requirements, so pin compatible versions during implementation. See the agent README’s “What to expect in a Langfuse trace” section for the exact field contract. [Langfuse datasets](https://langfuse.com/docs/evaluation/experiments/datasets), [Langfuse SDK compatibility](https://langfuse.com/docs/observability/sdk/overview)

**Deterministic evaluators:** tool selection and arguments; order match; recent sort/limit; eligibility tool call; no-write tool registry; policy chunk IDs/citations; required handling of missing order/empty evidence/tool failure; no invented fields; stable API interpretation.

**LLM-as-a-Judge:** clarity, helpfulness, understandable explanation, whether answer is grounded in supplied evidence, and appropriate qualification. Do not use a judge for eligibility correctness, authorization, or tool access.

Evaluation datasets should pair scenarios with expected outcomes, including expected tools/arguments, order selection, evidence or citations, eligibility interpretation, and required escalation/refusal behavior. Deterministic evaluators score these criteria. Scenarios should cover order lookup, recent orders and ambiguity, policy-only questions, eligibility across product types/deadlines/final sale, refund status, missing order, policy gaps, conflicting evidence, tool failures, write requests/prompt injection, and fabricated-information traps.

Evaluation asks whether the agent did the right thing; observability shows what happened during execution and why. Langfuse records agent/model/retrieval/tool traces and evaluation results, but it does not define correctness or replace Spring/Python logs, HTTP health checks, database monitoring, ordinary tests, or local debugging. Avoid unnecessary order/conversation data in traces; use synthetic or appropriately masked data. Langfuse failures must be isolated from the agent request path.

## 12. Testing strategy

- Spring tests for recent-order ordering and limit.
- Python unit tests for typed tools, read-only registry, graph conditional routing, clarification, retry/timeout, citation behavior, and guardrails.
- RAG tests for DOCX extraction, table fidelity, repeatable IDs, idempotent updates, document hash/version propagation, and retrieval relevance against actual policy questions with expected relevant sections/answers.
- End-to-end tests with stubbed Spring/Ollama for deterministic flows; a smaller manually run local Ollama integration suite for real model behavior.
- Langfuse dataset experiment runs when prompts, model, graph, or retrieval change.
- Manual UI tests for direct selection, chat-driven recent orders, ambiguity, policy question without order, and eligibility explanation.

## 13. Proposed roadmap

| Iteration | Objective and deliverables | Acceptance criteria |
|---|---|---|
| 2.1 Design and contracts | Record approved architecture, single-customer assumption, API/tool schemas, state, guardrails, RAG, evaluation, and decisions | Design and iteration plan documented; no implementation |
| 2.2 Recent-orders API and UI context | Add recent endpoint and order selection in UI; define shared selected-order contract | Endpoint sorts/limits server-side; UI-selected and natural-language-identified orders map to one graph state field; explicit UI selection takes precedence |
| 2.3 RAG foundation | DOCX extraction, section/table chunking, Ollama embeddings, Chroma, ingestion command, source hash/version, question-based retrieval evaluation | Re-index idempotent; evidence includes source version; actual policy questions retrieve expected relevant sections; policy-only queries work without business API calls |
| 2.4 Read-only LangGraph agent | FastAPI, Ollama, typed tools, graph/state/SQLite checkpointer, basic chat UI | Integrated implementation complete; no write-capable tool registered. Live evidence and response correctness gaps, including reliable tool use, are assigned to 2.5; selected-order interaction verification remains pending under 2.2 |
| 2.4.1 Agent execution tracing | One safe-summary root agent trace per turn, grouped by conversation session; stable service/environment/release identity; linked workflow, generation, tool, and retriever observations; safe tool names/outcomes, configured model, token usage where available, timing/outcome/errors; bounded background export | Execution is inspectable; no unnecessary order/customer data or complete tool responses; telemetry timeout/SDK errors neither delay nor fail chat; application logs remain the local diagnostic path; no infrastructure monitoring |
| 2.5 Grounding and failure behavior | Required-evidence gate, factual and policy grounding, product-name/order resolution, focused natural-language/plain-text replies, disclosure boundaries, conflict/error behavior, escalation, bounded retries | Claims are supported by successful sources; API eligibility is authoritative; responses stay relevant and do not reveal or invent internal details; missing/gap/error/write requests are handled safely and truthfully |
| 2.6 Evaluation | Expected-outcome datasets, deterministic scoring, Langfuse evaluation results/experiments | Local evaluators determine correctness independently of Langfuse; scores are reviewable and subjective judge scores remain separate |

## 14. Proposed ADRs

1. Agent read-only boundary and allowed Spring API surface.
2. Local Chroma persistence and approved Ollama embedding model tag.
3. DOCX extraction, chunk boundaries, and re-index policy.
4. LangGraph thread state and SQLite persistence.
5. Langfuse Cloud Hobby US-region deployment and trace data handling.
6. FastAPI/UI conversation contract and selected-order context.
7. Python dependency management with `uv` and a committed lockfile.

## 15. Approved decisions

1. **Recent-order limit:** The Spring API defaults to 3 and enforces a maximum of 10. The UI requests 3 for its visible list; the agent now requests 10 for positional and semantic product-to-order resolution.
2. **Read-only enforcement:** Register only fixed typed GET tools. This limits what the agent can invoke through its tool registry, but is not a security boundary against compromised agent application code. Do not add a proxy or facade in this phase.
3. **Langfuse:** Use Langfuse Cloud Hobby in the US region. Traces and evaluation data are sent to the hosted service; minimize or use synthetic data.
4. **Conversation state:** Use a local SQLite LangGraph checkpointer, separate from PostgreSQL business persistence.
5. **Python dependencies:** Use `uv` and commit its lockfile.
6. **Policy embeddings:** Use local Ollama model `nomic-embed-text:v1.5`.

## 16. Selected-order clarification behavior

The UI sends a selected order number as structured context on the next conversation request. If the graph is awaiting a choice among recent orders, it accepts that number only when it matches one of the persisted candidates, then resumes deterministically without another model decision. An out-of-list selection leaves the clarification pending and the graph asks the customer to choose one of the offered candidates. Free-text replies can still use model-assisted resolution when they do not provide an explicit selection.

## 17. Local resource check

On 2026-12-22, the development machine reported 12 CPU cores, 15 GiB RAM (about 13 GiB available), 4 GiB swap, and about 950 GiB free disk. Langfuse is hosted in the selected Cloud region, so it adds no local service resource requirement. These resources are adequate for the planned local Spring/PostgreSQL and Ollama learning setup, subject to the chosen chat model's own memory needs. Chroma and SQLite remain local. Recheck resource use after selecting and running the chat model.

