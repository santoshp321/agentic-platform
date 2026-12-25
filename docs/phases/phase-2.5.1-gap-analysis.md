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

### Follow-up latency trace

The Langfuse trace for `fbecda707084cfed6f03338f9303431f` contains populated `startTime` and `endTime` values on the root, graph, planner, `RunnableSequence`, `ChatOllama`, parser, and response-assembly observations. No timestamp instrumentation change was needed for this trace.

Measured from the supplied timestamps:

- Root agent: `2026-12-25T07:08:19.827Z` to `2026-12-25T07:10:18.034Z` = **118.207 seconds**.
- `plan_request`: `2026-12-25T07:08:19.852Z` to `2026-12-25T07:10:18.007Z` = **118.155 seconds**.
- `ChatOllama` generation: `2026-12-25T07:08:19.862Z` to `2026-12-25T07:10:18.005Z` = **118.143 seconds**.
- `PydanticOutputParser`: approximately **1 millisecond**. Response assembly is also approximately **1 millisecond**.

The turn contains one model call and zero business-tool calls, zero policy retrieval calls, and no failure categories. Thus this latency is inside the mandatory structured planner inference, not API/RAG/tool execution, parsing, response assembly, or Langfuse export. The recent architecture change made every message—including `Hello!`—invoke DeepSeek-R1 for planning; the earlier greeting path used deterministic phrase recognition and did not wait for an LLM call. This is the direct architectural source of added latency for greetings. The trace shows that the model call itself took 118 seconds.

Potential runtime contributors are DeepSeek-R1's reasoning/generation time, model cold start or slow execution after the earlier CUDA runner failure, and GPU/CPU fallback or contention on the Windows Ollama host. This trace does not include token counts or host runner logs, so it cannot distinguish among those causes. `ChatOllama` is currently configured with `temperature=0`, but no explicit inference timeout or generation-token cap is set. Keep the strict planner schema and intent requirements intact while diagnosing; do not infer that the CUDA issue is resolved just because this request eventually returned a valid plan.

Earlier changes in this iteration were: replacement of regex intent planning with a Pydantic structured LLM plan for every message; Python-side validation and fixed read-only tool dispatch; same configured Ollama instance for distinct planning and response-generation calls; deterministic backend-position order resolution; retention of evidence/provenance separation, additive intents, partial success, and disclosure boundaries; and separate model connection, model runtime, invalid planner output, and internal workflow classifications. The CUDA follow-up added `model_failure` handling for Ollama HTTP 500/runtime exceptions. The latest latency trace is a successful planner result, not a connectivity error.

Next runtime verification should compare a warm and cold direct `ollama run deepseek-r1:8b` invocation on Windows, inspect Ollama's server log around the 07:08Z request, and check whether the model ran on GPU or CPU (`ollama ps` after generation). Do not mark this local model path verified until the agent's structured planner latency is acceptable and repeatable. No request or response timestamp fields were added because Langfuse already emitted populated times in the supplied trace.

### Second latency trace and planner runtime diagnostics

The next trace, `4c381e22a97bb2198977731c9f89487e`, is consistent with the first latency trace and confirms the parser is not responsible:

- Root agent: `2026-12-25T07:25:31.942Z` to `2026-12-25T07:29:33.753Z` = **241.811 seconds**.
- `plan_request`: **241.413 seconds**.
- `ChatOllama`: `2026-12-25T07:25:31.961Z` to `2026-12-25T07:29:33.351Z` = **241.390 seconds**.
- `PydanticOutputParser`: approximately **3 milliseconds**.
- All tool work: approximately **0.354 seconds** across `get_recent_orders`, `get_order`, and `check_return_eligibility`.

This was one successful planner inference followed by fast, successful business reads. The trace contains populated timing fields, one model call, no failure categories, and no policy retrieval. It locates the four-minute delay inside Ollama inference. It does not expose generation token counts or Ollama runner load/evaluation timings, so it cannot say whether the dominant factor was model startup, reasoning-token generation, or low throughput on the Windows GPU/CPU path.

To make the next run diagnostic, the planner now requests LangChain's raw-plus-parsed structured result and copies only an allowlisted set of numeric/string diagnostics into root output field `plannerDiagnostics`: total client time, Ollama total/load/prompt-evaluation/evaluation durations, prompt/generated token counts, generation tokens per second, and done reason when available. Raw prompts, completions, response metadata, and customer data are not copied. Structured parsing errors still fail closed. No planner prompt, selected model, intent behavior, or tool routing was changed for this instrumentation.

The agent suite after this instrumentation reports **99 passed, 1 skipped**; the skip still requires local Ollama embedding model `nomic-embed-text:v1.5`. `git diff --check` passes. Restart the Python agent so it loads this instrumentation, repeat the same request, and inspect `plannerDiagnostics` on the root Langfuse observation. High `ollama_load_duration_ms` would indicate runner/model loading; high `generated_tokens` with low `generation_tokens_per_second` would indicate slow generation; a large client duration relative to `ollama_total_duration_ms` would point to client/structured-output overhead. This determines the next step without conflating it with the 3 ms parser span.

### Diagnostic addendum: planner generation latency and invalid output

This addendum records a read-only review of `docs/testing/trace-A.json`, `trace-B.json`, and `trace-C.json`, the planner prompt and graph code, the request schema, the locked package versions, and the installed `langchain-ollama` / Ollama Python client source. No application code, prompt, model configuration, dependency, or architecture was changed for this diagnosis. The existing decisions and checkpoints above remain in force.

#### Confirmed findings

| Trace | Observed durations and generation | What the export establishes |
|---|---|---|
| A — second-latest order plus eligibility | Root **242.866 s**; Langfuse `plan_request` **242.853 s** and `ChatOllama` **242.845 s**. Root `plannerDiagnostics` reports client **31.821 s**, Ollama total **31.816 s**, load **10.718 s**, prompt evaluation **0.295 s**, generation evaluation **20.790 s**, and **324** generated tokens at **15.58 tokens/s**. | The Langfuse wall-clock span exceeds both local and Ollama durations by about **211.0 s**. The trace has no tool calls and no other long child operation; the parser is effectively zero milliseconds. The final answer is a deterministic write-refusal response. |
| B — explicit order number | Root **71.521 s**; planner/Ollama **51.198/51.192 s**, **780** generated tokens at **15.33 tokens/s**, model load **2.6 ms**. Tools take about **1.203 s**; the separate response-generation model call takes **19.091 s**. | Planner, source calls, and response generation account for the root duration. The parse step is negligible. This trace does not show a hidden 20-second wait. |
| C — third-latest order | Root **262.556 s**; planner/Ollama spans **262.524/262.493 s**. Ollama reports **3,646** generated tokens at **13.9 tokens/s**, load **6.2 ms**, prompt evaluation **157.9 ms**, and generation evaluation **262.339 s**. `done_reason` is `stop`; parsing fails in about **5 ms**. | Nearly all of this request was model generation. There was one model call and no tool calls or retry spans. The parser rejected the completed model output after generation. |

The exported child observations have no raw `input` or `output` fields. The root output contains safe timing/token counters and the final redacted answer, not the planner completion. Consequently, these files do **not** show whether the C completion contained `<think>` tags, prose before or after JSON, repeated text, malformed JSON, or another schema error. The 3,646 count is confirmed as generated tokens reported by Ollama, not parser work or multiple recorded model attempts. `done_reason: stop` records normal stopping in the response metadata; it does not reveal the content that led to the parse error.

The current planner system prompt begins: “Plan this customer-support message. Identify every independent intent and return only the required structured plan.” It instructs the model not to make business decisions or choose tools, to extract order references, preserve additive intents, and classify safe conversation, restricted disclosures, and unsupported writes. It does **not** ask the model to think step by step, explain its reasoning, list alternatives, or produce a narrative. The prompt is instruction-heavy, but the observed Ollama prompt counts are only 343–350 tokens. The trace evidence points to generated output length and/or runtime, rather than a large prompt or parser cost, as the main measured contributor in B and C.

The Trace A refusal is consistent with the prompt instruction to mark requests to “write, cancel, approve, reject, or change orders/returns/refunds” as `unsupported_write`; the Python planner returns a terminal refusal if that intent is present. The user's wording “I want to return it” may have been interpreted as a request to initiate a return instead of asking about return eligibility. The raw structured plan is missing, so this is a plausible explanation, not a confirmed view of the model's plan.

#### Model and structured-output configuration inspected

- The application creates one `ChatOllama(model=OLLAMA_CHAT_MODEL, base_url=OLLAMA_BASE_URL, temperature=0)` instance. The planner and response generation reuse it with separate prompts and calls. The configured model name defaults to `deepseek-r1:8b`; the endpoint is taken from `OLLAMA_HOST`.
- The application does not explicitly set `num_predict`, `num_ctx`, stop sequences, or `reasoning`. The installed `ChatOllama` fields for these are unset (`None`); its request builder omits unset sampling options. Therefore the app has no explicit planner token cap or stop sequence. The effective Ollama/Modelfile defaults are not present in these traces. The SDK source's `num_predict` docstring describes a default, but the request builder omits the option when the field is unset; do not infer the actual server-side cap from the docstring alone. Trace C's reported 3,646 generated tokens makes verification of the active server/model defaults especially important.
- The locked integration versions are `langchain-ollama` **1.2.0** and Ollama Python client **0.6.5**. In this `langchain-ollama` version, `reasoning` defaults to `None`, and the request builder maps it to Ollama's `think` parameter. The package documentation says `None` leaves the supported model's default reasoning behavior in effect and that default reasoning can appear as `<think>...</think>` in main response content. This makes reasoning-token generation a strong candidate for inspection, but it is not proof that these particular completions contained `<think>` sections. The user-provided `/api/tags` output identifies `deepseek-r1:8b` as a thinking-capable tag with a 131,072-token context and digest `6995872b...`. The exact tag digest/server version for these three requests is not recorded in the trace exports, so that tag listing is contextual evidence rather than a per-request runtime attestation. No project Modelfile or local `ollama` executable was available for a direct host-runtime configuration query during this review.
- `with_structured_output(PlannerSchema, method="json_schema", include_raw=True)` is used. The installed integration converts the Pydantic schema to JSON Schema and binds it as Ollama's `format` value. The Ollama Python client accepts JSON or a JSON Schema value for this field. The integration also runs `PydanticOutputParser` on the completed message and, with `include_raw=True`, returns the raw message together with the parsed result or a parsing error.
- This is schema-guided generation through the Ollama API, but Pydantic validation is post-generation. It cannot cap tokens, stop a long reasoning phase, or guarantee that a completion will parse. Trace C demonstrates that a completion can consume thousands of tokens and still be rejected. Trace A and B reached the application plan, while C did not. The available traces establish that the current integration can complete calls and sometimes yield a usable plan, but do not establish reliable schema adherence for this exact model/server combination. The server version and raw completion are needed to determine whether the schema was enforced and what C violated. JSON mode is also supported by this integration (`format="json"`), but it requests JSON syntax without supplying the Pydantic schema and would provide a weaker constraint than the current `json_schema` method.

The planner and response generator currently share both the same model object and its base settings, including `temperature=0`. The installed LangChain/Ollama interface supports per-call options such as reasoning behavior and Ollama generation options; separate bound call configurations can therefore be explored for planning and response generation without deploying a second model. That tuning has not been applied or live-verified here.

#### Trace A timing discrepancy

Trace A has no long tool, retrieval, checkpoint, or parser span to account for the difference. The root, graph, planner, runnable, and model spans all use wall-clock timestamps and last about 243 seconds. In contrast, the app's `time.perf_counter()` measurement around `planner.invoke()` is 31.821 seconds, and Ollama's reported total and component durations independently sum to about 31.8 seconds. The export does not locate the remaining 211 seconds as application work.

The leading hypothesis is a host/VM pause or sleep during the request, or another difference between wall-clock timestamps and monotonic duration clocks. Such a pause could be included in Langfuse start/end timestamps while being excluded from elapsed durations reported by the app and Ollama. A span-timestamp/callback anomaly or wall-clock adjustment is another possibility. No trace evidence confirms which occurred. There are no retry observations, repeated model spans, or long downstream nodes that support attributing this gap to retries, queueing, checkpointing, or parsing.

#### Root causes and hypotheses

**Confirmed:** the long B and C latency is primarily inside Ollama generation; C generated 3,646 tokens before parse failure; parser time is milliseconds; the planner prompt does not request an explanation or chain-of-thought; and the application sets no explicit generation limit or reasoning override. Trace B's additional time is explained by its separate 19.1-second response-generation call and about 1.2 seconds of tools. Trace A has an unresolved wall-clock/monotonic-duration mismatch.

**Hypotheses needing raw output or host evidence:** DeepSeek-R1's default reasoning may account for much of C's output; verbose/repeated content or schema escape behavior may also contribute. The Trace A 211-second difference may reflect system sleep, VM pause, or clock/span instrumentation behavior. The Trace A refusal may be caused by `unsupported_write` misclassification of “I want to return it.” None of these completion-content or clock explanations can be proven from the supplied exports alone.

#### Corrective approaches for a later decision

1. Capture the raw planner completion and parse error locally for a controlled reproduction of Trace C, along with any `reasoning_content`, while keeping raw customer content out of Langfuse. This distinguishes reasoning text from malformed/repeated structured output; it carries local log-handling and privacy risk.
2. If the raw output confirms excessive reasoning and the active Ollama version/model honors `think`, evaluate a planner-only reasoning override while retaining the same model deployment. This may reduce latency, but could reduce planning quality and must be regression-tested against additive/mixed intents.
3. Evaluate a planner-specific `num_predict` limit after measuring valid plan lengths. It directly bounds generation, but a low cap can truncate a valid multi-intent plan and increase safe planner failures. A per-call/bound configuration can be separated from response settings without a second model deployment.
4. Only after seeing the completion, consider shortening planner instructions or reducing schema/context payload. This may reduce tokens or improve focus, but the measured input is small and the current prompt does not request hidden reasoning, so prompt reduction alone is not yet an evidence-based fix.
5. For Trace A, collect paired wall-clock and monotonic timestamps around invocation and compare them with OS suspend/resume history and Ollama server logs. This can distinguish a host pause from a tracing-clock/callback issue; the current export cannot.

#### Recommended next step and remaining limits

First reproduce the third-latest request with a local-only diagnostic that captures the exact raw planner message, parse error, `reasoning_content` if exposed, request format/think/options, and Ollama model/server identity. Keep that capture out of Langfuse and redact it before sharing. In the same diagnostic session, add paired wall and monotonic timing and inspect host suspend/resume and Ollama logs for a Trace A-like call. Then decide whether a planner-specific reasoning setting, token cap, prompt adjustment, or runtime repair is justified. Do not switch models or add a planner deployment based on these three exports.

This diagnosis cannot establish the text of the malformed C output, whether `<think>` was present, the exact server-side model defaults/version used by each trace, or the cause of Trace A's 211-second timestamp gap. No fix is implemented in this addendum. The Phase 2.5.1 status and live-verification completion gate above remain unchanged.

### Runtime configuration follow-up and planner diagnostics

The user confirmed that Windows and WSL did not sleep or pause during Trace A. This rules out the leading sleep/pause hypothesis for that request. The approximately 211-second difference between Langfuse wall timestamps and the matching 31.8-second app/Ollama duration remains unresolved; investigate a wall-clock adjustment or Langfuse span/callback timing issue using paired measurements on the next run.

The user supplied the Windows Ollama runtime information: Ollama **0.40.26**. Its `deepseek-r1:8b` Modelfile has stop parameters for the model's begin-sentence, end-sentence, user, and assistant markers; `temperature 0.6`; and `top_p 0.95`. The shown Modelfile has no `num_predict` or `num_ctx` parameter. The application explicitly sends `temperature=0`, overriding the Modelfile temperature; it leaves `top_p`, stop parameters, context, and prediction count unset so their active Ollama/model defaults apply. The template contains conditional `Think`/`Thinking` sections. This supports checking reasoning behavior, but does not prove that the failed Trace C output contained a thinking section. The Modelfile blob identifier and `/api/tags` model digest are runtime identity details; neither trace export records the active server version or digest per request.

The previous implementation used `include_raw=True`, which catches a structured parser exception into the returned `parsing_error` field instead of raising it through the graph's exception logger. Before this follow-up, the application copied only a boolean `structured_parse_error` into safe trace diagnostics; it did not log the exception class, parser stage, or output shape. This explains why the user had no parser-error log even though Trace C was marked `planner_invalid_output`.

Planner diagnostics have now been expanded without changing the prompt, model parameters, model, tool behavior, or response behavior. Each planner invocation records paired UTC wall timestamps, wall elapsed milliseconds, and monotonic elapsed milliseconds, alongside the existing Ollama durations/token counts. The application logger emits a compact JSON diagnostic event for completed calls, caught inference failures, structured-output rejection, and plan validation/normalization failures. For a structured parse failure, safe fields include the exception class and cause when available; raw completion character count; `<think>` open/close counts and body length; reasoning-channel length when exposed; whether the visible text begins/ends as an object or contains a Markdown fence; JSON syntax error reason/position; and Pydantic schema error types/locations when the visible output is valid JSON. The full prompt, customer text, model completion, and reasoning text are not logged or copied to Langfuse.

These fields should distinguish a wall-clock versus monotonic timing mismatch and identify whether the next invalid planner result is malformed JSON, wrong schema, fenced/prose output, or output with explicit thinking markers. They intentionally do not expose completion text; if these safe diagnostics still do not identify the failure, a separately approved local-only raw-output capture may be needed. No tests were run for this diagnostic instrumentation; `git diff --check` and a Python syntax parse were used, and a live rerun by the user is pending.
