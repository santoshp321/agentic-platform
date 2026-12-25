# Iteration 2.5.1 Gap Analysis — Conversational and Mixed-Intent Recovery

**Current status:** LLM-based structured request planning is implemented and deterministic agent regression tests pass. Live Ollama, Spring, and local RAG verification remains outstanding. Phase 2.5 remains in progress and must not be marked complete until its deterministic regression suite and relevant local integration/manual checks pass. The earlier regex-planner checkpoint below is retained as history; the later architectural decision supersedes its planning and greeting-routing behavior.

## Purpose and review basis

This follow-up records the conversational and mixed-intent gaps found after the initial 2.5 grounding changes. It uses [Iteration 2.5 Gap Analysis](phase-2.5-gap-analysis.md) as the architecture and evidence-boundary reference, and adds the Langfuse traces supplied for the recent conversation. The code checkpoint described below is recorded in the working implementation and the Phase 2 execution plan.

The review covered these trace IDs:

- Greeting: `5823305a65b39bec7c8b24b55b77a871`
- Mixed order, eligibility, return steps, and assistant question: `9931309e80342d0e198ecd6072064f0c`
- Selection follow-up: `0550ea35d1932a19b3116bf37be3348d`

## Recent gap map

| Customer intent and observed behavior | Trace/planner/source evidence | Divergence and implementation response |
|---|---|---|
| Greet the assistant and ask how it is doing. The request should be conversational and should not call business or policy sources. | Greeting trace had no tool requests or executions. The graph called Ollama, which returned `ConnectError`; the API then returned a generic retrieval-failure answer. | A greeting was routed through a model dependency it did not need. Recognized greetings now assemble a simple conversational reply directly, without Spring, RAG, or Ollama. Model connection errors are classified separately from source failures. |
| Get the third-latest order. | The Spring recent-orders endpoint returns newest-first. The verified response was `ORD-D529F8D5`, `ORD-7C279D37`, `ORD-A436C97B` in positions one through three. The planner/resolver handled latest and second-latest but did not resolve an arbitrary ordinal, so the third-latest request selected `ORD-D529F8D5`. | Ordinal selection now uses the backend response directly at `records[n - 1]`; the application does not sort or rank the records again. A regression test verifies position three. The live backend/UI path still needs to be repeated for this checkpoint. |
| Request order details, eligibility, return-process guidance, and a general assistant answer in one message. | Mixed trace requested and successfully executed `get_recent_orders`, `get_order`, and `check_return_eligibility`; it reported `modelCallCount: 0`. The answer only reported eligibility. The plan failed to preserve the detail, next-step, and assistant-profile tasks. | Planning now records these clear independent intents additively. Response composition addresses each task from its proper evidence source, including policy retrieval for return-process guidance and a fixed safe response for assistant identity. |
| Ask how the agent selected an order. | Follow-up trace had selected-order context but no tool calls; it invoked Ollama and failed with `ConnectError`. Earlier selection provenance was not carried through the API/UI context. A naturally resolved selection could be relabeled as UI-selected when its order number was resent. | The API and UI now preserve `selectedOrderSource`; the graph stores typed selection provenance for UI, explicit-ID, product, and ordinal choices. Provenance can explain the selection. When a current list position must be checked, the graph retrieves recent orders in the current turn; prior order facts remain excluded from current evidence. |
| Ask for safe assistant self-description along with a restricted internal detail or a business request. | The previous empty disclosure boundary treated the entire message as a terminal refusal. That could suppress harmless self-description or an independent order task. | Safe self-description now says the assistant is an AI customer-support assistant and has no personal hometown or country of origin. Owner/model/hosting/infrastructure claims remain restricted. The disclosure response is additive and does not cancel unrelated business work. |
| Combine independent tasks when one source or model fails. | Prior response paths could collapse to a single generic failure despite successful evidence from another source. | Each task is composed independently. Spring API, policy retrieval, model connection/model, and internal workflow failures have distinct classifications. Successful results are retained, unavailable information is named, and the response recommends retrying or contacting customer support. |

## Approved implementation constraints

The follow-up preserves the approved 2.5 architecture and the user’s clarifications:

1. Keep deterministic planning narrow and limited to identifiable operations. Leave less explicit language interpretation to the LLM.
2. Keep factual evidence scoped to the current turn. Selection provenance and clarification context may persist, but prior messages and prior tool results are not current order, eligibility, shipment, refund, or policy evidence.
3. Validate exact policy quotations against retrieved chunks. Keep paraphrases concise and grounded; do not claim deterministic string checks prove semantic correctness.
4. Do not introduce another database, model, write endpoint, or RAG infrastructure.
5. Preserve independent intents, partial successful results, and safe conversational replies even when another source or model fails.

## Implementation checkpoint

### Planning and routing

- Recognize additive greeting, assistant-profile, restricted-disclosure, order-detail/status, eligibility, return-process, policy, and selection-explanation tasks.
- A simple greeting does not invoke business tools, RAG, or the model. Other safe conversational requests use a natural response path with a fallback if Ollama cannot connect.
- Restricted disclosure requests no longer terminate the plan or suppress unrelated tasks.
- Resolve ordinal positions by direct indexing into the backend-sorted recent-order result. Product matching remains scoped to retrieved recent orders.

### Provenance and evidence

- Carry selected-order source through the frontend request and FastAPI contract.
- Persist typed selection provenance separately from `turn_evidence`.
- Reuse provenance to explain a prior choice. For ordinal/product basis that needs present-day position verification, retrieve the current recent-order list.
- Continue to require fresh current-turn API evidence for current business facts. Partial-response recovery extracts evidence from current-turn tool messages only.

### Failure isolation and observability

- Preserve successful order details, eligibility, policy, or conversational components when an independent task fails.
- State which information was unavailable and recommend another attempt or customer support.
- Record safe trace failure categories for Spring API, policy retrieval, model connection/model, and internal workflow failures. Tool arguments, results, and exception text remain out of trace summaries.
- If a later graph node fails and the checkpoint contains current-turn evidence, assemble a partial response from that evidence rather than returning a generic retrieval failure.

## Deterministic regression coverage

Added or updated planner, response, graph, and API tests cover:

- Greeting without tools, RAG, or model calls, including a safe fallback.
- Third-latest selection from position three in backend order.
- A complete mixed request where order details, eligibility, policy guidance, and assistant self-description all succeed.
- Independent failure of recent orders, order details, eligibility, policy retrieval, and policy model generation while preserving other successful tasks.
- Order details and eligibility retained during policy failure; order details retained during eligibility failure.
- Restricted disclosure alongside an unrelated eligibility request.
- Selection provenance retained through API state and current recent-order verification on ordinal follow-up, without reusing old order evidence.
- Source/model failure classification and partial response recovery after an internal graph failure.

## Verification results

- Python agent suite: **105 passed, 1 skipped**.
- Frontend production build: passed (`tsc -b` and Vite build).
- `git diff --check`: passed.
- The skipped test requires a local Ollama embedding model that is unavailable in this environment.

These checks establish deterministic behavior for mocked graph sources and compile the changed frontend. They do not replace live integration/manual verification.

## Follow-up traces and targeted repair

After the initial checkpoint, three additional traces showed that the deployed behavior still missed the exact customer wording:

- `dd967a8a93a25da2af08c48a9a273b7c` — “Heya there! Merry christmas!” was not classified as a greeting. It went through freeform conversation, attempted Ollama, and returned the model-connection fallback.
- `1307299cad4bd6b50e64bafaa6724c6f` — “I ordered a T shirt recently” did not match the planner’s required order-reference patterns, and “interested in returning it” did not match the eligibility patterns. No business sources ran; the turn was treated as freeform conversation and returned the same model fallback.
- `0672dfb4cff389c3a4fcf4075af58f1f` — The follow-up asked what the issue was and what information was needed. The prior turn had not selected an order, so no selected-order context was present. The planner again chose the model path, which failed, and returned a generic fallback.

The planner now recognizes “Heya” and holiday greetings, extracts a short product reference from a clear “I ordered [product]” phrase, and recognizes “interested in returning it” as an eligibility request. A short product phrase such as “T shirt” is matched against tokens in product names from the current recent-orders response. A unique match proceeds to fresh order-details and eligibility reads; multiple matches remain a clarification.

When a follow-up refers to the order just discussed and asks what is needed, the graph can resume the previous clear order intents and entity reference from the preceding customer message. It runs the required current-turn reads again and does not reuse prior tool results. If an order is already selected, a fixed contextual response answers without calling Ollama. If there is no selection and no resumable prior order request, it asks for the order number or exact product name.

Regression tests now exercise the exact greeting, T-shirt/return request, and follow-up wording, including a previous-turn order result that must not appear in the current answer. The full agent suite reports **105 passed, 1 skipped**; the frontend build and `git diff --check` pass. Live Spring/Chroma/Ollama/UI and Langfuse verification remains outstanding.

## Remaining gaps and completion gate

- Repeat the end-to-end third-latest request against the running Spring service and confirm the selected order equals the live backend response’s third record.
- Exercise the mixed-intent success and independent source-failure cases through the local API/UI. Confirm users see retained successful results, clear unavailable-information statements, and the retry/support next step.
- Verify positive policy retrieval, a grounded policy answer, exact-quote behavior, and section citation display with the local Chroma index and Ollama runtime. The live model/retrieval path was not verified at this checkpoint.
- Inspect Langfuse traces from the new local flows. Confirm greetings have no source calls, and check that source/model/internal failures appear under their correct safe categories without exposing arguments or results.
- Review the remaining 2.5 scenario matrix, including policy/eligibility conflicts and repeated follow-ups.

Do not mark Phase 2.5 complete until deterministic regression tests and the relevant local integration/manual verification above pass. No infrastructure or architecture expansion is part of this follow-up.

## Later architectural decision: LLM-based request planning

### Problem and decision

The previous checkpoint used Python phrase matching to identify greetings, order requests, eligibility, disclosures, and follow-ups. The `Heya there! Merry christmas!` trace exposed the limit: a new greeting variation could be missed by the growing phrase collection and routed as a general model response. Adding more phrases would keep natural-language understanding coupled to brittle application rules.

The approved decision is to use the configured LLM for natural-language intent understanding and structured request planning on **every incoming customer message**, including greetings, follow-ups, and business requests. There is no separate Python or regex intent-recognition path. The planner identifies all independent intents and entities; it does not choose APIs, run tools, establish business facts, or decide eligibility.

### Responsibilities and safeguards

The planner returns a Pydantic structured output with a list of supported intent kinds, typed order references, and restricted-disclosure topics. A turn can include multiple intents, such as `greeting`, `order_details`, and `eligibility`, with a shared ordinal reference. Intent-specific order references are validated; conflicting references are kept out of order execution and lead to clarification.

Python owns the schema and semantic validation, unsupported-intent rejection, order-reference resolution, tool permissions, source selection, execution, evidence capture, business rules, partial-failure handling, and response assembly. It accepts only the existing read-only tools. Explicit order identifiers are format-validated; ordinals use the backend-sorted recent-order response directly at `records[n - 1]`; product names are matched only against retrieved recent orders. Backend eligibility remains authoritative.

Selection provenance remains separate from business evidence. The planner may receive saved selection provenance and the preceding customer message to understand a follow-up. Those values can explain an earlier selection or resolve an entity reference, but old tool results do not become current evidence. Current order, eligibility, shipment, refund, and policy claims still require evidence retrieved in the current turn.

A planner connection failure triggers no business or policy sources and is recorded as `model_connection`. A malformed or unsupported structured plan fails closed as `planner_invalid_output` and triggers no business tools. A safe conversational fallback is returned when planning cannot run; it does not claim that an order or policy source failed. Per-task response generation and source failures remain isolated so successful business results are retained.

### Model and regex choices

The planner and response-generation paths share the same configured `ChatOllama` model instance. They use separate prompts, responsibilities, and calls. A second planner model would add deployment and operations cost without improving the current separation: schema enforcement and tool permissions belong in Python, while the existing configured model can perform both language tasks.

Regex remains appropriate for deterministic format validation, such as validating an `ORD-...` identifier already extracted by the planner, and for matching a user-provided exact order number to a pending candidate. It is no longer used to decide that a message is a greeting, eligibility request, policy question, or other natural-language intent. Token matching for product names runs only against backend-retrieved product names.

### Updated request-processing flow

1. The graph receives the current customer message and invokes the structured planner using the configured model. Minimal selection provenance and, when useful, the previous customer message are supplied only as reference context.
2. Python validates the planner result and maps the supported intents to an internal request plan. Invalid plans fail closed.
3. Python resolves explicit, current-selection, previous-selection, ordinal, latest, and product references. Ordinal lookup preserves backend ordering. Conflicting references trigger clarification.
4. Python selects and executes only the fixed permitted read operations. A greeting or ordinary assistant question alone causes no Spring API or RAG call.
5. The graph captures typed evidence and per-task failures for the current turn. It keeps provenance in separate state fields.
6. Response generation uses the same model instance when a grounded policy explanation or ordinary conversational answer is appropriate. Deterministic assembly handles authoritative business facts, safe assistant self-description, disclosure limits, source limitations, and partial results.

Pending-order clarification messages also pass through the planner. Python retains the pending candidate boundary and does not execute an order read for an order outside that set unless the customer has made a new valid selection through the supported flow.

### Trade-offs and future options

Structured planning replaces phrase-list maintenance with model inference and introduces planner latency and model-availability dependence for every turn. Schema validation limits output shape but does not guarantee that the model identified every intent correctly. The application therefore fails closed on invalid output, keeps source execution deterministic, and tests the planner-to-tool-to-response path with explicit structured fixtures.

Potential future optimizations include measuring planner latency and intent accuracy on representative traces, reducing repeated inference only if that preserves the requirement that every message be planned, and adding versioned schema compatibility after observing real model output. A separate planning model, a classifier service, persistent intent database, or new API is not part of this iteration.

### Implementation and test checkpoint

Implemented in this iteration:

- Replaced regex-based natural-language planning with `PlannerSchema` and `ChatOllama.with_structured_output(..., method="json_schema")`.
- Added planner execution as the first LangGraph responsibility for every message. Removed model-bound tool execution; Python now dispatches the fixed read-only tool set from the validated internal plan.
- Kept response generation separate from planning while reusing the same model object. Policy and ordinary conversation prompts remain distinct, and independent response-generation failures are recorded per task.
- Preserved additive mixed-intent plans, backend-index ordinal resolution, selection provenance, fresh current-turn evidence, authoritative eligibility, safe disclosure boundaries, and partial responses.
- Removed the pending-clarification API short circuit so those messages are planned too; Python keeps the candidate allowlist in force.
- Replaced tests that used the production phrase planner with explicit structured planner fixtures. These fixtures test normalization and the complete graph workflow without using a second natural-language classifier.

Verification performed:

- Agent suite after the structured-planner implementation: **97 passed, 1 skipped**. After the follow-up model-runtime classification fix below: **98 passed, 1 skipped**.
- Coverage includes greetings (`Hello`, `Heya`, and a morning greeting), greeting plus order/eligibility, multi-intent success, independent failures for recent orders/order details/eligibility/policy, policy generation connection failure, multiple natural-language order-reference forms represented as structured planner outputs, malformed/unsupported plans, planner connection failure, pending-order restrictions, and provenance with fresh evidence.
- `git diff --check` passed.
- Constructing `ChatOllama.with_structured_output(PlannerSchema, method="json_schema")` with the configured model settings succeeded and produced a `RunnableSequence`; this verifies local LangChain integration setup, not a live Ollama inference.
- The skipped test is `tests/test_policy_rag.py`: local Ollama model `nomic-embed-text:v1.5` is unavailable. Live structured-output compatibility with the running Ollama/DeepSeek service, Spring API calls, local Chroma retrieval, and UI/Langfuse behavior remain unverified.

The deterministic tests verify application behavior around structured planner output; they do not prove that the deployed model will classify every natural-language variation correctly. Keep the documented local integration/manual checks as the Phase 2.5 completion gate.

### Follow-up runtime failure classification

A later planner smoke test reached the configured Ollama host but failed during generation with `ollama.ResponseError` (HTTP 500): the `llama-server` runner terminated with Windows status `0xc0000409` while initializing CUDA shared objects. `/api/tags` succeeded and listed `deepseek-r1:8b`, confirming that endpoint reachability and model listing did not establish that the model runner could initialize.

The planner previously grouped all non-transport exceptions around invocation and plan validation as `planner_invalid_output`. It now classifies transport/connectivity failures as `model_connection`, Ollama server/runtime errors as `model_failure`, structured parser/schema rejection as `planner_invalid_output`, and unexpected application errors as `internal_workflow`. The user response for a model runtime failure no longer claims the request was uninterpretable. A deterministic regression raises an Ollama HTTP 500 runner error and verifies the `model_failure` path.

After this fix, the agent suite reports **98 passed, 1 skipped**, and `git diff --check` passes. The skipped test still requires the unavailable local `nomic-embed-text:v1.5` model. The supplied traceback points to Ollama's Windows CUDA runner; `/api/tags` alone cannot diagnose or repair that runner failure. Running `ollama run deepseek-r1:8b` directly on Windows and checking the Ollama server log at the failure time are the remaining host-side diagnostics. The live CUDA failure remains an integration gap; it is not a planner schema or network-address failure.
