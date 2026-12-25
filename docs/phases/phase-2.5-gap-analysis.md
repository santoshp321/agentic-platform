# Iteration 2.5 Gap Analysis — Grounding, Guardrails, and Failure Handling

**Status:** Approved for implementation. Checkpoints 1–4 are implemented and covered by deterministic tests. 2.5 remains incomplete pending full scenario-matrix review and local integration/manual verification.

## Review basis

Reviewed the approved Phase 2 architecture and iteration plan, `../testing/agent-tightening-conv-thread.txt`, the FastAPI route, LangGraph state and graph, fixed Spring GET tools, policy retrieval/index, SQLite checkpoint integration, frontend chat rendering, Langfuse tracing, and existing Python tests. The user-provided Langfuse traces are the available live trace evidence: the model returned eligibility/policy claims while the root observation showed one model call, zero tool requests, zero tool executions, and zero citations.

## Gap map

| Observed behavior or requirement | Current responsible component and evidence | Gap / proposed owner |
|---|---|---|
| Model asserts order facts, eligibility, or policy without tools | `graph.py` binds tools to the model and ends whenever the model returns no tool calls. There is no pre-answer evidence requirement or final answer validator. User traces show zero tools/citations alongside claims. | Required-source planning and a final evidence gate in the orchestration/response layer. Structured order, eligibility, and refund facts should be rendered from API data, not generated from model memory. |
| Latest/second-latest ranking is wrong | `get_recent_orders` always requests three records, but no application code resolves ordinals. The model currently interprets “latest” and may invent dates/rankings. | Resolve ordinal position by list index from the backend response; never sort or rank from generated dates. |
| Product-name reference asks for an order number | Available tools accept order number, or return the three recent orders. `natural_order_candidate` only matches order numbers against a pending clarification; there is no product-name matcher. | Retrieve recent orders, normalize and match the returned product names deterministically, then resolve one/many/no matches. |
| Order-only question includes return advice; combined request answers only one part | Graph behavior is governed by one broad system prompt and unconstrained response generation. There is no per-turn task plan or completeness check. | Build a per-turn task plan and require evidence for every requested task. Compose only requested answer sections; ask a clarification when a needed reference is ambiguous. |
| Repeated or incomplete answers | The API returns the last model message without checking whether all requested tasks were covered or whether a repeated tool call was necessary. | Use the task plan and evidence already collected for the turn/thread to avoid unnecessary duplicate calls; deterministic completion checks ensure requested parts are included. |
| Fabricated policy text or refusal to quote retrieved text | `retrieve_return_policy` returns chunk text, but the model is trusted to use it. No response check verifies a quote is an exact substring or a policy answer has retrieved evidence. Retrieval does already reject an unindexed or stale document hash. | Require retrieval for policy claims; validate exact quotations against returned text; cite readable section titles. For empty/stale results, return a limitation rather than a model-generated policy. |
| Internal hashes, API/tool terminology, or invented owner/model/hosting facts | `SYSTEM_PROMPT` currently instructs the model to cite document hashes. No disclosure allowlist or output guard exists. The frontend also displays `documentHash` in its citation label. | Remove hash disclosure from customer responses and citations; add an explicit verified disclosure allowlist (empty for owner/model/hosting unless approved facts are supplied); reject internal terminology and untrusted prompt-injection instructions. |
| Raw `**` and other Markdown syntax | `App.tsx` inserts `answer` as a text paragraph with `white-space: pre-wrap`; it has no Markdown renderer. | Keep the existing UI contract and enforce plain-text customer responses. No Markdown dependency or UI redesign is needed. |
| Downstream failure may still yield a plausible answer | Spring client uses an eight-second timeout but no retry. `ToolNode(handle_tool_errors=True)` handles errors, while the model can continue and answer without a deterministic source status. | Add bounded retries for transient read failures only; carry typed source outcomes to a deterministic fallback. Never infer eligibility from policy when its API fails. |
| Empty policy retrieval may be treated as evidence | `PolicyIndex.search` can return an empty list; the tool returns `{"chunks": []}`. There is no minimum evidence check before the final answer. | Treat no relevant chunks as unavailable evidence. Do not generate a policy answer from an empty result. |
| UI selection and pending clarification are only partly validated | The API rejects a pending clarification selection outside its saved candidate set. Otherwise, a submitted selected order number is passed to the model without an order lookup/validation. Candidate persistence is inferred from answer phrases. | Validate explicit selection through trusted backend evidence; make pending clarification a structured result rather than inferring it from response wording. Preserve UI-selection precedence and existing candidate-list checks. |
| Refund status or lifecycle state may be inferred | `get_order` is the available source for nested return/refund data, but no response check enforces its use. | Require successful order response containing refund data before stating refund status; do not infer it from return approval. |
| Tests do not exercise real orchestration behavior | Current tests cover API request/context mechanics, tool route contracts, RAG extraction/retrieval, SQLite persistence, and trace masking. API chat tests mostly inject a `FakeGraph`; there are no deterministic graph tests for required calls, product matching, claims, or response validation. | Add mocked workflow tests that assert planned tools, available evidence, final response, and prevented claims. Keep tests independent of model wording. |
| Traces diagnose missing evidence but do not prove answer correctness | Root trace safely records tool names/outcomes and citation count; Langfuse payload masking is already in place. The user-provided trace exposed the zero-tool/zero-citation path. | Retain masking/non-blocking behavior. Exercise positive and negative flows and inspect safe path summaries; correctness remains in deterministic tests. |

## Proposed implementation sequence

1. **Define per-turn plan and evidence types.** Represent requested tasks, resolved order reference, source outcomes, and evidence identifiers explicitly in graph/API state. Keep business facts in typed evidence returned by fixed read tools. Reset or scope evidence by turn so old conversation messages cannot silently support current order facts.
2. **Add deterministic source and order resolution.** Recognize explicit order number, latest/second-latest, current UI selection, and product-name references. Call recent orders when needed; resolve ordinals from response order and match names only within returned candidates. Persist an explicit clarification for ambiguous/no match and validate candidate selection before proceeding. A minimal intent/source gate requires API or RAG evidence for the factual task; the LLM remains responsible for interpreting less explicit language and communicating the supported result.
3. **Add evidence-backed response assembly and checks.** Render order, eligibility, and refund facts from structured backend fields. Use retrieved policy chunks for policy explanations; verify requested quotations exactly against chunk text and cite section titles. Require each source-dependent response section to have its corresponding successful evidence; suppress or replace unsupported sections with a truthful limitation. Keep the current plain-text UI contract and remove hashes/internal metadata from customer-facing citations.
4. **Add explicit failure/disclosure handling.** Distinguish unavailable, empty, stale, invalid, conflicting, and transient source outcomes. Retry only transient read failures with a small fixed bound. Preserve Spring eligibility as authoritative. Add the approved disclosure allowlist and a fixed response for unapproved internal/system questions and write requests.
5. **Add deterministic regression tests.** Mock Spring and policy retrieval results. Assert tool calls, call counts, evidence, response fields, citations, escalation, and absence of unsupported claims for every required scenario. Test graph/state behavior without depending on exact LLM wording; use a fake model only for the remaining language-generation boundary.
6. **Run local integration and manual scenarios after code review.** Verify positive and negative user paths against running Spring, Ollama, Chroma, and the UI; inspect Langfuse traces for actual tool/retrieval execution and safe summaries. Record any environment-dependent limitation instead of treating a plausible answer as success.

## Architectural changes proposed

- Add a small deterministic request-planning/evidence layer between the chat API and final response. This is needed because the current graph terminates on a model answer even when the user request requires authoritative sources.
- Add typed per-turn evidence and source outcomes to graph state, plus a structured pending-clarification outcome. This makes response validation and resumption testable without parsing prose.
- Add deterministic response assembly for business facts and evidence validation around policy-generated text. This prevents the model from becoming the source of order, eligibility, or refund truth. The existing Spring APIs, RAG index, model runtime, SQLite checkpointer, and read-only tool boundary remain.
- Make a small frontend citation presentation change to show the policy section title without the internal document hash. Chat answer rendering remains plain text.

## Disclosure allowlist proposal

No owner, model, hosting provider, infrastructure, internal API/tool, document hash, prompt, graph, or service architecture facts are currently approved for customer-facing disclosure. The safe response should say that verified information is not available to the assistant and return to the customer-support task. If a specific non-secret fact is later approved, add that exact fact to a small code/config allowlist and test it; never let the model infer entries.

## Limitations and verification boundaries

- Exact policy quotations can be verified deterministically against retrieved chunks. General paraphrase entailment cannot be proven by ordinary string checks; the implementation should minimize this risk by restricting policy summaries to retrieved evidence, returning concise supported passages, and testing expected policy questions. It must not claim formal semantic proof.
- Model-internal reasoning is not a correctness mechanism. Deterministic source planning, evidence association, output construction, and regression assertions provide the guardrails.
- The existing `get_recent_orders` tool returns three orders. That supports latest/second-latest and the requested product-name search in the available recent set; a product outside that set cannot be found by name without a new API, which is out of this scope. In that case the response should ask for an order number or customer selection without claiming the order does not exist.
- No new Langfuse project, database, write endpoint, model, or RAG infrastructure is proposed.

## Approval and implementation clarifications

The user approved the proposed architecture and six-step implementation sequence with these constraints:

1. Keep deterministic request planning narrow: explicit order IDs, ordinal order references, product matching against retrieved recent orders, UI selection, and other clearly identifiable operations. The LLM remains responsible for interpreting less explicit language; do not build an extensive rule-based natural-language interpretation engine.
2. Scope factual evidence to the current turn. Conversation state may retain entity references and clarification context, but earlier messages must not silently support current order, eligibility, shipment, or refund facts.
3. Validate exact policy quotations against retrieved chunks. Keep paraphrases concise and grounded in retrieved evidence. Do not claim deterministic string checks formally prove semantic correctness.

Preserve the existing architecture and infrastructure. Do not add a database, model, write endpoint, or RAG infrastructure. Implementation proceeds in reviewable checkpoints. Do not mark 2.5 complete until deterministic regression tests and relevant local integration/manual verification pass.

## Checkpoint 1 — Per-turn state and evidence boundary

Implemented in the Python agent:

- FastAPI starts each invocation with an explicit `turn_start_index`, an empty `turn_evidence` list, and an unset `request_plan`; checkpointed messages and selected-order/clarification state remain available.
- The LangGraph model node sends only messages from the current turn to the LLM. Earlier conversation remains in SQLite for continuity but is not included as factual evidence in the model context.
- A graph node records current-turn tool results as typed source/outcome/payload evidence after each tool execution. Older tool messages are excluded.
- The system instruction now states that earlier turns can clarify references but cannot establish order, eligibility, shipment, refund, or policy facts.

This checkpoint established state boundaries only. At that point, deterministic request planning, evidence-required execution, response assembly/validation, and broader regression scenarios remained. Checkpoints 2–4 have since implemented those code paths. The targeted API/state tests passed (15 passed), and the full Python agent suite at that checkpoint passed (38 passed, 1 skipped); `git diff --check` passed. The skipped test requires a local Ollama embedding model that is not available in this environment. Current local verification is recorded below.

## Checkpoint 2 — Narrow planning and order resolution

Implemented in `request_planning.py` and the LangGraph workflow:

- Recognizes only clear order details/status, return eligibility, refund status, policy/quote requests, explicit IDs, latest/second-latest references, and explicit UI context.
- Calls the existing fixed GET tools deterministically for recognized requests. Explicit UI selection takes precedence over order references in message text.
- Resolves latest and second-latest by the backend response's position without sorting. Matches product names only against returned recent-order product names.
- Stores ambiguous candidates explicitly and returns a clarification; a product named in the request that matches none of the returned candidates receives a bounded no-match response.
- Leaves unrecognized/less explicit language to the existing LLM workflow.

The deterministic planner and graph tests passed as part of the full Python agent suite at this checkpoint (45 passed, 1 skipped). The skip is the local-Ollama embedding test because its model is not available in this environment. `git diff --check` passed. At the end of checkpoint 2, business-fact response assembly and failure/disclosure/write handling were still outstanding; checkpoints 3–4 have since implemented them. Full regression-matrix and manual local verification are tracked below.

## Checkpoint 3 — Evidence-backed responses and output checks

- Structured order, shipment, refund, and return-eligibility responses are assembled from successful current-turn API evidence. Eligibility is taken from Spring. Order-only responses do not add policy commentary.
- Policy requests trigger retrieval. Policy synthesis receives only retrieved section titles/text; exact quoted spans must occur verbatim in retrieved chunks. When the quote check fails, the response uses an exact extractive passage. This does not prove that free-form paraphrases are semantically entailed.
- Final citations expose readable section titles only. The frontend no longer renders document hashes.
- Unplanned LLM responses have deterministic checks for unsupported IDs, product claims, dates, prices, addresses, statuses, eligibility, refund status, policy claims, Markdown/JSON, and internal metadata.
- Verification: the latest full Python agent suite reports 76 passed, 1 skipped; frontend production build passed; `git diff --check` passed. The skipped test requires a local Ollama embedding model unavailable in this environment.

## Checkpoint 4 — Failure, disclosure, write, and retry behavior

- Existing Spring GET requests retry one transport/5xx failure. 4xx responses do not retry. No new endpoint or write tool was added.
- Tool results carry normalized error kinds without exception text. The final response distinguishes 404 order lookup, unavailable sources, empty retrieval, and stale/unindexed policy in customer-safe language; missing fields are qualified rather than filled in.
- The approved disclosure allowlist remains empty. Clear owner/model/hosting/internal-detail requests receive a fixed boundary response. Clear write requests are refused before any model or tool execution.
- A detectable conflict between an explicit policy statement and the Spring eligibility result retains the Spring result and recommends human review. The implementation does not claim to prove general policy paraphrase entailment.
- Verification: covered by the same full Python suite (76 passed, 1 skipped), frontend production build, and `git diff --check`.

## Local integration and manual verification status

- The existing local frontend, FastAPI agent, and Spring service were available. Previously exercised local API scenarios passed for latest-order lookup, UI selection precedence, eligibility, ambiguous and no-match products, write refusal, the empty disclosure boundary, and policy-source failure.
- The browser product-status scenario passed after adding deterministic planning for “status of [product]” and restarting FastAPI to load the change. It returned the status for the matching recent order without calling the model.
- The explicit order-ID status scenario also passed in the browser and returned the backend status. The app loaded and displayed both responses in plain text.
- Successful policy retrieval, an exact-quote answer, and the rendered citation section title could not be checked. The default local Ollama endpoint refused connections, and the Ollama executable is not installed in this environment.
- A read-only Langfuse review showed the product-status turn completed with two successful executions (`get_recent_orders`, then `get_order`), matching request/execution counts (2 each), `modelCallCount` 0, and no human-support escalation. Other recent summaries showed successful `get_order` and `check_return_eligibility` calls plus a `retrieve_return_policy` error recorded with human support required.

2.5 is not complete. Remaining gates are positive policy retrieval and exact-quote/citation verification through the UI, verification of free-form LLM paths with the local model runtime, and review of the full required scenario matrix.
