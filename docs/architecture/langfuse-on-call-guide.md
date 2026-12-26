# Langfuse on-call trace guide

Project: [Customer Support Agent](https://us.cloud.langfuse.com/project/cmxzggb4z06eiad0jnb4gn4i1)

This guide maps Langfuse trace fields to the fields emitted by this repository's Customer Support Agent. Use the root observation first to identify the user request and workflow result, then inspect child observations to locate the slow or failed stage. The application redacts order numbers and personal data in development text fields; it omits message text in production.

## Trace and observation structure

| Field / keyword | Description | Possible values / shape | On-call meaning |
|---|---|---|---|
| `id` | Unique observation ID. | Langfuse-generated ID. | Identify a specific root, span, tool, or generation record. |
| `traceId` | ID shared by every observation in one trace. | Langfuse-generated ID. | Use this to group the whole customer turn. |
| `type` | Observation kind. | `AGENT`, `CHAIN`, `GENERATION`, `TOOL`, `RETRIEVER`, `SPAN`; Langfuse also supports `EVENT`, `EMBEDDING`, `EVALUATOR`, and `GUARDRAIL`. | `AGENT` is the chat root; `GENERATION` is a model call; `TOOL` is a backend or policy tool; `SPAN`/`CHAIN` marks workflow stages. |
| `name` | Application-assigned observation name. | Names in the tables below, plus LangChain runnable names such as `plan_request` or `RunnableSequence`. | Find the responsible component. Match a slow child observation to its parent stage. |
| `startTime`, `endTime` | Observation timestamps. | UTC timestamps. | Their difference is wall-clock duration. Child intervals show where the turn spent time. |
| `depth` | Position in the nested observation tree. | Integer; root is usually `0`. | A child is one level deeper than its parent. Use nesting to distinguish tool/model work from workflow wrappers. |
| `metadata` | Non-customer identifying context. | JSON object/string; root includes service, model, context, and thinking flags. | Confirm which service/model/configuration produced the observation. It does not prove a model call happened unless a `GENERATION` is present. |
| `input`, `output` | Observation-specific input and result. | JSON, text, or absent depending on observation. | Root values are summarized and privacy-filtered. Child I/O may contain retrieved policy text or backend tool payloads; treat it as customer data. |

The root metadata keys currently emitted by the application are:

| Metadata key | Description | Possible values | On-call meaning |
|---|---|---|---|
| `serviceName` | Configured OpenTelemetry service name. | Usually `customer-support-agent`. | Identifies which service emitted the turn. |
| `chatModel` | Shared chat model identifier. | Configured Ollama tag, currently `qwen3.5:9b` by default. | Confirms model identity; check deployed environment configuration when it differs. |
| `ollamaNumCtx` | Configured model context capacity. | Positive integer token count. | Context window size; not a generation cap. |
| `plannerThinking` | Planner reasoning option. | `true` / `false`. | Planner's configured Ollama thinking mode. |
| `responseThinking` | Response-generation reasoning option. | `true` / `false`. | Response model call's configured thinking mode. |
| `resourceAttributes.service.name` | OpenTelemetry service name copied onto observations. | Usually `customer-support-agent`. | Same service identity at the resource level. |
| `resourceAttributes.service.instance.id` | Runtime instance identifier. | UUID-like string. | Distinguishes process instances when multiple services emit traces. |
| `resourceAttributes.telemetry.sdk.*` | OpenTelemetry language, SDK name, and version. | For example Python / `opentelemetry` / a version string. | Helps identify instrumentation/runtime changes when trace shape differs. |
| `langfuse.environment` | Langfuse environment label. | Configured value, commonly `development` or `production`. | Separates environment traffic. Privacy behavior for root text fields also depends on this. |
| `langfuse.release` | Application release label. | Configured release string. | Compare traces across deployed releases. |
| `scope.name`, `scope.version` | Instrumentation scope and version. | For example `langfuse-sdk` and its version. | Identifies the instrumentation package that created the observation. |
| `scope.attributes.public_key` | Langfuse project public-key identifier. | Project public key; not the secret key. | Confirms the emitting Langfuse project. Do not expose credentials from environment/configuration. |

## Root observation: `process-customer-support-chat`

The root is emitted by `api.py` as an `AGENT`. Its input and output are intentionally summaries rather than raw tool arguments/results.

| Root input field | Description | Possible values | On-call meaning |
|---|---|---|---|
| `messageProvided` | Whether the submitted message has non-whitespace content. | `true` / `false`. | `false` suggests an empty/invalid request reached the trace boundary. |
| `messageLength` | Character count of the submitted message. | Non-negative integer. | Context for request size; it does not include previous conversation turns. |
| `selectedOrderContextProvided` | Whether a selected order number was supplied or already saved. | `true` / `false`. | Shows saved/UI context availability, not whether the current planner actually used it. |
| `selectedOrderSource` | Source of the selected-order context. | `UI`, `NATURAL_LANGUAGE`, or `null`. | `UI` is explicit interface selection; `NATURAL_LANGUAGE` is an earlier resolved reference. |
| `pendingClarification` | Whether the thread entered with unresolved candidate orders. | `true` / `false`. | If true, the turn may be answering a previous “which order?” question. |
| `redactedUserMessage` | User message with recognized sensitive values redacted. | Development only; otherwise absent. | Helpful for triage, but do not infer planner classification from the redacted text alone. |

| Root output field | Description | Possible values | On-call meaning |
|---|---|---|---|
| `answerProduced` | Whether the graph ended with an assistant message. | `true` / `false`. | False indicates an early/failed workflow or no final message. |
| `selectedOrderContextUsed` | Whether a selection is present at the end of the turn. | `true` / `false`. | Means a selection was retained; it does not by itself prove that the answer used it correctly. |
| `selectedOrderSource` | Final selection source. | `UI`, `NATURAL_LANGUAGE`, or `null`. | Use with planner reference diagnostics and tool names to check resolution path. |
| `workflowOutcome` | Normalized overall result. | `completed`, `completed_with_tool_error`, `completed_with_model_error`, `human_support_required`, `planner_output_rejected`, `internal_workflow_failure`. | Quick triage category; inspect `failureCategories` and child observations for cause. |
| `graphExecuted` | Whether the LangGraph workflow was invoked. | `true` / `false`. | False means failure happened before graph execution. |
| `modelCallCount` | Number of model invocations tracked for the turn. | Integer. | Typically planner call plus optional policy/conversation generation. A value of `1` usually means planner only. |
| `plannerDiagnostics` | Safe planner timing, token, parse, and routing summary. | Object described below. | Find planner latency, token generation, selected reference kind, or schema rejection. |
| `toolRequestCount`, `toolRequests` | Number and names of requested tools. | Count plus names from the registered tool list. | A request is not proof the tool completed; compare with `toolExecutions`. |
| `toolExecutionCount`, `toolExecutions` | Count and normalized outcome of executed tools. | `success`, `error`, or `unknown` per registered tool. | An `error` indicates the tool result reported a source error or execution failure. |
| `failureCategories` | De-duplicated normalized failure classes. | `planner_invalid_output`, `internal_workflow`, `model_connection`, `model_failure`, `spring_api`, `policy_retrieval`, `product_index_unavailable`, or empty list. | Directs investigation to planner validation, model connectivity, Spring, policy index, or product index. |
| `citationCount` | Number of policy section citations recovered from tool results. | Non-negative integer. | Zero is normal for requests that did not retrieve return policy. |
| `needsHumanSupport` | Whether the workflow marked this turn for human follow-up. | `true` / `false`. | True can mean a source failure or unresolved case; correlate with outcome and failure categories. |
| `errorType` | Safe error class set by the API-level workflow exception handler. | `InternalWorkflowError` or absent. | The graph raised before normal completion; inspect application logs at the same timestamp. |
| `redactedAssistantAnswer` | Assistant result with recognized sensitive values redacted. | Development only; otherwise absent. | Confirms the user-facing result without exposing the raw order ID. |

## Planner diagnostics

These fields appear under root output `plannerDiagnostics` and in structured planner log events such as `planner_inference_completed`, `planner_inference_slow`, `planner_structured_output_rejected`, and `planner_inference_failed`. Missing fields usually mean the model call failed before Ollama returned its response metadata.

| Keyword | Description | Possible values / units | On-call meaning |
|---|---|---|---|
| `planner_client_ms` | Total client-side planner invocation time. | Milliseconds. | Includes request/response handling around the model invocation. Compare with `ollama_total_duration_ms`. |
| `planner_wall_ms` | Wall-clock time between recorded UTC start/end. | Milliseconds. | Use for human-visible planner duration. |
| `planner_monotonic_ms` | Monotonic-clock planner elapsed time. | Milliseconds. | Reliable elapsed measure unaffected by wall-clock adjustments. |
| `planner_wall_start_utc`, `planner_wall_end_utc` | Planner call boundary timestamps. | UTC timestamps. | Correlate with Ollama/server logs and identify overlap or queueing. |
| `ollama_total_duration_ms` | Ollama-reported total inference duration. | Milliseconds. | Large values indicate work inside Ollama; a much smaller value than planner wall time suggests client/network/wrapper overhead. |
| `ollama_load_duration_ms` | Ollama-reported model loading time. | Milliseconds. | High value often means cold load or model reload. |
| `ollama_prompt_eval_duration_ms` | Ollama prompt evaluation duration. | Milliseconds. | High value points to large context/prompt processing or slow prompt evaluation. |
| `ollama_eval_duration_ms` | Ollama token generation duration. | Milliseconds. | High value combined with high generated token count points to lengthy generation. |
| `prompt_tokens` | Ollama prompt token count. | Non-negative integer. | Indicates size of the current planner prompt/context. |
| `generated_tokens` | Ollama generated token count. | Non-negative integer. | Large count means the planner emitted many tokens, including any separate reasoning channel counted by the runtime. |
| `generation_tokens_per_second` | `generated_tokens` divided by Ollama generation seconds. | Tokens/second or `null`. | Throughput helps distinguish slow hardware from excessive token count. |
| `done_reason` | Ollama generation stop reason. | Commonly `stop` or `length`; may be absent. | `length` means generation hit its token limit and output may be incomplete. `stop` indicates a configured/model stop condition, not schema validity. |
| `planner_num_predict` | Configured planner generation cap. | Integer. | If generated count equals this value and `done_reason=length`, the output was capped. |
| `planner_num_ctx` | Configured Ollama context window. | Integer tokens. | Context capacity; it is not the output token limit. |
| `planner_reasoning` | Planner reasoning mode passed through the client integration. | `true` / `false`. | Shows configured mode, not a guarantee that a model/runtime emitted no hidden reasoning. |
| `planner_failure_stage` | Stage that raised a planner failure. | `model_invoke`, `structured_output_parse`, `plan_validation`, `plan_normalization`. | Separates transport/inference problems from malformed output or application validation. |
| `planner_error_type`, `planner_error_status_code` | Exception category and optional HTTP status. | Exception class name; integer status or absent. | Helps classify connectivity, server, or client failures without logging exception content. |
| `planner_raw_message_type`, `planner_raw_content_type` | Runtime message and content container types. | For example `AIMessage`, `str`, `list`, or `NoneType`. | Distinguishes an empty response from an unexpected content representation. |
| `structured_parse_error` | Whether structured output was rejected after inference. | `true` / absent. | The model returned but the result could not be accepted. |
| `planner_parse_error_type`, `planner_parse_cause_type` | Parser wrapper and underlying cause. | For example `OutputParserException`, `ValidationError`, `JSONDecodeError`. | Validation errors mean JSON was parseable but did not satisfy the schema; JSON decode errors mean syntax/content failed first. |
| `planner_parse_error_reason`, `planner_parse_error_position` | Safe JSON parse failure summary. | Short message and character offset, when applicable. | Use to distinguish empty output, malformed JSON, and truncation symptoms. |
| `planner_schema_error_count`, `planner_schema_error_types`, `planner_schema_error_messages`, `planner_schema_error_locations` | Summarized Pydantic schema errors. | Count plus type/message/path lists, e.g. `[["intents",0,"order_reference"]]`. | Field path identifies which schema contract failed. |
| `planner_raw_content_chars`, `planner_visible_content_chars` | Character counts only; raw output text is not logged in these diagnostics. | Non-negative integers. | Zero visible content with `done_reason=length` can indicate output was emitted only to a separate reasoning field. |
| `planner_think_open_count`, `planner_think_close_count`, `planner_think_text_chars` | Counts/size of visible `<think>` markup, when present in content. | Non-negative integers. | Detect visible think tags; zero does not prove no reasoning tokens were generated in a separate channel. |
| `planner_visible_starts_with_object`, `planner_visible_ends_with_object`, `planner_visible_has_markdown_fence` | Shape checks on visible output. | Boolean. | Quick JSON-shape clues. A final `}` does not prove schema validity. |
| `planner_visible_json_syntax_valid`, `planner_visible_schema_valid` | Whether visible output parses as JSON and validates against the schema. | Boolean, usually on rejected output. | Syntax true/schema false points to field/type/constraint mismatch. |
| `planner_visible_json_error`, `planner_visible_json_error_position` | Short JSON syntax failure and character offset. | Message string and integer offset, when JSON syntax is invalid. | Indicates where visible JSON stopped parsing. |
| `planner_reasoning_channel_chars` | Character count of a separate reasoning field, if exposed by the adapter. | Non-negative integer or absent. | A nonzero value shows the model returned text in a separate reasoning channel; it is not copied into logs. |
| `planner_reference_kind` | Normalized reference resolution path. | `explicit`, `latest`, `ordinal`, `product`, `ui`, `context`, `unspecified`, `explanation`, or `none`. | Shows which resolver should run. `product` should produce product semantic search; `ordinal`/`latest` should use recent orders. |
| `planner_resolution_status` | Normalized state immediately after planning, before downstream product/order resolution. | `ready`, `needs_recent_orders`, `needs_explanation_recent_orders`, `awaiting_selection`, `needs_product_search`, or `none`. | Shows the next resolver step. Later resolver outcomes appear in child observations and the final answer, not this planner-only field. |
| `planner_product_reference` | Whether plan selected semantic product resolution. | `true` / `false`. | False for a product-language request suggests planner classification/routing should be investigated. |

## Workflow observations and names

| Observation name / type | Description | Expected use | On-call meaning |
|---|---|---|---|
| `langgraph-workflow` / `CHAIN` | Root graph invocation. | Present for a normal request that entered LangGraph. | Compare its duration with root and child work. A large gap not covered by children suggests uninstrumented graph/application waiting. |
| `plan_request` / `CHAIN` | Planner node wrapper. | Usually contains a `RunnableSequence`, `ChatOllama` `GENERATION`, parser, and routing children. | If slow, inspect the generation and planner diagnostic timings. |
| `ChatOllama` / `GENERATION` | LangChain Ollama model call. | Planner call; response model call exists only for policy/conversation generation. | A missing second generation means deterministic Python response assembly handled the answer. |
| `tools` / `CHAIN` | Tool-node wrapper. | One or more registered tool calls. | Compare with individual `TOOL` observations. |
| `get_recent_orders` / `TOOL` | Reads the recent order list from Spring Boot. | Latest/ordinal/unspecified order resolution and product-to-order verification. | Slow/error indicates backend or network issue; limit is capped at ten by the client. |
| `get_order` / `TOOL` | Reads authoritative details for one resolved order. | Explicit or resolved single-order details. | Confirms the order number was selected and then fetched. |
| `check_return_eligibility` / `TOOL` | Reads authoritative return eligibility for one order. | Eligibility intent. | No call means eligibility was not planned or no single order was resolved. |
| `retrieve_return_policy` / `TOOL` and `retrieve-return-policy` / `RETRIEVER` | Retrieves local policy passages. | Policy or next-step intent. | Tool wrapper may contain the retriever observation. Empty chunks means retrieval found no relevant policy text. |
| `search_product_reference` / `CHAIN` | Product lookup workflow node. | Product-description reference. | If absent for a product request, check planner reference kind and graph route. |
| `product-semantic-search` / `SPAN` | Full embedding/query/filter operation wrapper. | Product semantic search. | Its duration covers the product search operation; inspect children to find the slower sub-operation. |
| `product-query-embedding` / `SPAN` | Creates query vector using configured Ollama embedding model. | Product semantic search. | Slow duration points to embedding runtime/load/connectivity. |
| `product-chroma-query` / `SPAN` | Queries the persistent Chroma product collection. | Product semantic search. | Slow duration points to vector-store query/storage behavior. |
| `product-candidate-retrieval` / `SPAN` | Applies score threshold and retains candidates. | Product semantic search. | Check retained counts and scores; zero candidates is a relevance/threshold outcome, not necessarily a Chroma failure. |
| `semantic-order-resolution` / `SPAN` | Intersects product candidates with recent Spring orders. | After product query and successful recent-order fetch. | `matchingOrderCount` distinguishes no purchased match from multiple order ambiguity. |
| `semantic-resolution-total` / `SPAN` | Total product-to-order resolution elapsed time and outcome. | Semantic product flow. | Compare with embedding, Chroma, and `get_recent_orders` spans to locate latency. |
| `product-catalog-backfill` / `SPAN` | Startup or manual product index synchronization. | Background catalog indexing/rebuild. | Review discovered/indexed/updated/failed counts and status; this is separate from a customer request. |
| `capture_evidence`, `resolve_order`, `assemble_response` / `CHAIN` | Deterministic graph stages. | Present on relevant graph routes. | These stages use Python logic; their short durations are expected. Response assembly does not call an LLM by itself. |
| `route_planned_request`, `route_after_resolution` / `CHAIN` | Deterministic LangGraph routing decisions. | Present where the graph branches. | Near-zero duration is normal; use input plan status and next child to see the selected path. |
| `RunnableSequence`, `RunnableParallel<raw>`, `RunnableWithFallbacks`, `RunnableAssign`, `PydanticOutputParser`, `RunnableLambda` / `CHAIN` | LangChain runnable wrappers used to call and parse the planner. | Names may include generic type parameters such as `parsed` or `parsing_error`. | These are implementation wrappers, not additional independent model calls. The nested `ChatOllama` `GENERATION` marks actual inference. |

## Tool and semantic-resolution values

| Keyword | Description | Possible values | On-call meaning |
|---|---|---|---|
| Tool names | Registered tools recorded without model-generated arguments. | `get_order`, `get_recent_orders`, `check_return_eligibility`, `retrieve_return_policy`; unrecognized names normalize to `unregistered_tool`. | Shows requested/executed operation while avoiding tool argument leakage. |
| Tool `outcome` | Normalized result state. | `success`, `error`, `unknown`. | `success` is the wrapper result status; inspect source error payload indicators where available. |
| Product resolution `outcome` | Semantic resolver result. | `MATCHED`, `AMBIGUOUS_PRODUCTS`, `AMBIGUOUS_ORDERS`, `NOT_FOUND`, `COLLECTION_READY`, plus safe error outcomes. | One verified order can proceed; ambiguity asks for clarification; collection returns multiple records without selecting one order; not found must not select another product/order. |
| Semantic `durationMs` | Time spent in an embedding, retrieval, resolution, or backfill operation. | Milliseconds. | Compare sibling spans; `semantic-resolution-total` includes the downstream order intersection. |
| `productCandidateCount` | Count of candidate products entering or retained by resolution. | Non-negative integer. | Zero usually means no catalog candidate survived thresholding. |
| `recentOrderCount` | Number of backend recent-order rows considered. | Non-negative integer, at most ten. | A product absent here means no match in this returned window, not proof of no lifetime purchase. |
| `matchingOrderCount`, `orderCandidateCount` | Number of order records matching candidate product IDs. | Non-negative integer. | Zero is no order in the current window; greater than one requires customer clarification. |
| `matchedProductCount` | Number of product IDs considered as a match. | Non-negative integer. | Multiple close product IDs indicate product-level ambiguity. |
| Product similarity `score` | Similarity retained for candidate debugging. | Numeric score, normally cosine similarity from 0 to 1. | Compare with configured minimum and top-candidate margin; scores are not probabilities. |

## Fast triage sequence

1. Check root `workflowOutcome`, `failureCategories`, and `needsHumanSupport`.
2. For latency, compare root duration, `langgraph-workflow`, `plan_request`, `ChatOllama`, tool spans, and semantic-resolution spans. Do not infer an LLM response call from `assemble_response`; it is deterministic Python assembly unless a `ChatOllama` generation is present.
3. For a wrong order, inspect `planner_reference_kind`, `planner_resolution_status`, requested tool names, `get_recent_orders`, `semantic-order-resolution`, and the final selection source. Verify that current-message explicit/positional references did not inherit old selection context.
4. For planner failure, read `planner_failure_stage`, `done_reason`, token counts, visible JSON/schema flags, and schema error locations. `done_reason=length` with generated tokens equal to `planner_num_predict` means the output hit the generation cap; Pydantic validates after inference and cannot stop generation.
5. For product lookup, confirm all of `product-query-embedding`, `product-chroma-query`, `product-candidate-retrieval`, `get_recent_orders`, and `semantic-order-resolution` appear. Missing spans indicate that routing stopped before that stage.

## Privacy and interpretation notes

- Root text fields are omitted outside development; when present they are redacted summaries. Child tool observations can contain source payloads and policy text, so handle them as sensitive.
- Tool summaries deliberately include names/outcomes but omit tool arguments and returned payloads.
- `planner_reasoning=false` records the configured mode only. Check token counts and runtime response metadata/logs to establish whether the model emitted a separate reasoning channel.
- A trace is a record of instrumented work. Missing child spans can mean the path was not executed or the operation was not instrumented; it does not establish that no work occurred.
- This guide documents the application vocabulary in the current repository. New observation fields or workflow stages should be added here when instrumentation changes.
