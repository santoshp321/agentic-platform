# Phase 2.5.1 Proposals: Planner Latency and Intent Reliability

**Status:** Approved; planner controls and additive write handling are implemented. Live validation against the user's Windows Ollama server remains pending. Existing Phase 2.5.1 safeguards remain required.

## Decision context

The current evidence is sufficient to plan a targeted fix. Traces D and E show that the structured planner is the source of the multi-minute latency for short ordinal-order questions. More raw traces are not needed before starting a controlled implementation. One compatibility point—the effect of Ollama's `think` setting on the installed Ollama 0.40.26 server and this DeepSeek-R1 tag—must be verified as the first implementation checkpoint.

The source evidence is recorded in [Phase 2.5.1 Gap Analysis](../phases/phase-2.5.1-gap-analysis.md), with trace exports at [Trace A](../testing/trace-A.json), [Trace B](../testing/trace-B.json), [Trace C](../testing/trace-C.json), [Trace D](../testing/trace-D.json), and [Trace E](../testing/trace-E.json).

## Observed issues

### Planner generates far more tokens than the plan needs

For short ordinal-order messages, successful planner calls generated **3,167 tokens** in Trace D and **3,758 tokens** in Trace E. The prompts contained 292 and 342 tokens, respectively. Both generations ran at roughly **14 tokens/second** and consumed 228.5 and 271.9 seconds. Trace E's Ollama timing components account for essentially the entire 278.4-second inference: 6.2 seconds loading, 0.3 seconds evaluating the prompt, and 271.9 seconds generating.

Trace C generated 3,646 tokens over 262 seconds and then failed structured parsing. Its parser took about 5 ms. Traces D and E parsed successfully, so excess generation affects valid plans too. The trace exports do not contain raw completions; reasoning text is a strong possibility given the model and template, but is not confirmed.

### No explicit planner output budget or reasoning override

The app constructs `ChatOllama` with `temperature=0`. It does not set `num_predict`, `num_ctx`, stop sequences, or a reasoning override. Ollama 0.40.26's supplied Modelfile has conditional `Think`/`Thinking` template sections, default `temperature=0.6`, `top_p=0.95`, and four role/token stop parameters, but no `num_predict` or `num_ctx`. The app's temperature overrides the Modelfile value. The installed structured-output integration sends JSON Schema and validates the returned message after generation; schema validation does not cap generated tokens or disable model-default reasoning.

### A mixed request was refused as a write

Trace A asked for second-latest order details and return eligibility. It got a deterministic write refusal and no tools ran. The planner prompt classifies requests to write or change returns as `unsupported_write`; the wording “I want to return it” may have been interpreted as an instruction to initiate a return. The raw plan is unavailable, so that exact interpretation is not proven. The application must preserve safe read intents even when the same message also contains an unsupported write intent.

### Timing instrumentation has one unresolved outlier

Traces D and E show planner wall time matching Langfuse spans within milliseconds. Their monotonic timer values are about 1.7–1.8% higher than wall time. Trace A instead had a roughly 211-second gap between its Langfuse wall duration and app/Ollama durations. The user ruled out Windows/WSL sleep. That single outlier remains unexplained and should be tracked separately from the now-confirmed generation latency.

## Proposed changes

### 1. Bound planner generation independently

Keep the same configured DeepSeek-R1 model deployment and the existing JSON Schema. Build a planner-specific call configuration that first requests `reasoning=False` (Ollama `think=false`) and applies an explicit `num_predict` ceiling. Leave response generation settings independent and unchanged during this experiment.

Before choosing the cap, evaluate candidate budgets such as **256, 512, and 768 tokens** against the planner regression matrix. Choose the smallest limit that produces complete, parseable plans with sufficient headroom for the largest supported additive plan. A truncated or malformed plan must continue to fail closed without calling business tools. Do not add automatic planner retries; they could multiply the worst-case latency.

The first implementation checkpoint must confirm that Ollama 0.40.26 accepts the `think` setting and that `think=false` changes the raw/output-shape diagnostics as expected. If this server/model combination ignores the setting, keep the token ceiling as the hard bound and investigate a supported prompt/model option before relying on reasoning control.

### 2. Preserve additive read intents when rejecting writes

Clarify the planning instructions and Python plan handling so a customer asking *whether* a return is eligible or *how* to return an item remains a read/guidance request. Mark `unsupported_write` only when the customer asks the assistant to initiate, submit, approve, cancel, or change a return/order/refund.

When a message contains both a disallowed write and safe reads, refuse only the write task and continue permitted reads such as order details and eligibility. Keep tool permissions read-only and backend eligibility authoritative. Add explicit regression coverage for “I want to return it; tell me if it is eligible” and for a direct “start the return” request.

### 3. Retain timing and safe diagnostics

Keep the paired wall/monotonic measurements and safe parser/output-shape diagnostics. Keep slow successful planner calls at WARNING level so slow runs are visible in the app terminal. Do not log raw prompts, customer messages, completions, or reasoning text. Use Ollama counters (`load_duration`, `eval_duration`, generated tokens, and tokens/second) to distinguish load delay from generation delay.

For any remaining load spikes, collect `ollama ps` placement and repeat cold/warm measurements. Consider a longer model `keep_alive` only if repeated traces show material load time; it trades memory residency for fewer reloads. Check GPU versus CPU placement because the earlier Windows CUDA runner failure may affect throughput. Do not treat hardware tuning as a substitute for bounding planner output.

### 4. Investigate Trace A's clock outlier separately

Compare Python wall/monotonic measurements with the Langfuse planner span and Ollama's server timing across several new runs. If a large gap recurs, record process-level wall and monotonic start/end values and compare them with the trace SDK timestamps. Do not attribute the gap to queueing, retries, or system sleep without evidence. This is an observability follow-up; it should not block the planner token-budget experiment.

## Why these changes should fix the issues

| Change | Expected effect | Guardrail/trade-off |
|---|---|---|
| Planner-only `reasoning=False` | If Ollama honors `think=false`, it should avoid spending hundreds of seconds generating default reasoning before the small plan. | Must verify on Ollama 0.40.26 and DeepSeek-R1. Less deliberation could reduce intent recall, so mixed-intent regression coverage is required. |
| Explicit planner `num_predict` ceiling | Hard-bounds worst-case generated tokens and therefore the time spent decoding them. At the observed ~14 tokens/s, a 512-token ceiling limits decode time to roughly 37 seconds, before load/prompt overhead; normal concise plans should finish sooner. | A cap that is too small can truncate valid structured output. Select it from tests that include the largest supported additive plan; fail closed if truncated. |
| Separate planner call options on the same model deployment | Applies latency controls to planning without changing policy/conversation response generation and without introducing a second model. | Verify the LangChain binding sends options to the underlying ChatOllama call; keep one configured model/deployment. |
| Write/read intent separation | Stops an unsupported write request from suppressing independent order detail and eligibility reads. | No write-capable tool is added; Python still enforces the read-only boundary. |
| Keep-alive/GPU checks when measurements justify them | Reduces reload cost when the model is repeatedly unloaded and identifies slow CPU fallback or CUDA problems. | Keep-alive consumes memory. GPU changes depend on the host runtime and should follow measured placement data. |
| Paired clock diagnostics | Separates real model latency from trace-clock/timer discrepancies and prevents the Trace A outlier from being mistaken for token generation. | Does not itself reduce model inference time. |

## Implementation and verification plan

1. Record a baseline for a short ordinal prompt and a maximum-size mixed-intent fixture using the current model/server. Record wall time, monotonic time, Ollama load/prompt/evaluation durations, token count, and parse result.
2. Run a direct compatibility probe for `think=False` with the installed Ollama server and structured schema. Confirm it returns the same `PlannerSchema` contract and compare generated-token counts. Do not expose raw reasoning in Langfuse.
3. Add planner-only reasoning and token-budget controls, initially behind explicit settings with conservative defaults. Test candidate token budgets against the full planner fixture matrix and choose the smallest budget with complete valid plans and headroom.
4. Refine unsupported-write versus eligibility/process intent handling and preserve successful read results alongside a write refusal.
5. Run deterministic tests for greetings, ordinal references, mixed intents, unsupported writes with independent reads, malformed/truncated planner output, and connection/runtime failures. Then run live Ollama checks for a simple ordinal request, a mixed order/eligibility request, and the largest additive plan.
6. Compare at least several warm and cold live runs. Proposed initial acceptance targets are **warm planner p95 at or below 15 seconds** for short ordinal requests and **cold p95 at or below 25 seconds**, with all structured plans valid and no loss of independent intents. If these targets cannot be met without correctness regressions, report the measured model/runtime limit and revisit the generation strategy before changing deployments.
7. Confirm the slow warning log appears, wall/monotonic measurements remain interpretable, and a repeated Trace A-like request no longer turns the eligibility question into a whole-turn write refusal.

## Expected architectural impact

This proposal keeps LangGraph, the single configured Ollama model deployment, structured planning, JSON Schema, deterministic Python validation, read-only tool permissions, evidence requirements, and response assembly. It adds per-call planner controls and may refine prompt/plan normalization so safe read work is not discarded with an unsupported write. No second model, new service, new API, or new business tool is proposed.

The main trade-off is bounded planning capacity: a hard generation limit reduces worst-case latency but can reject a plan if set too low. The evaluation matrix and fail-closed behavior make that trade-off visible before enabling the limit broadly. Model-default reasoning control may improve typical latency, but its support and effect must be measured against the actual Windows Ollama runtime.

## Open validation points

- Verify `think=False` behavior with Ollama 0.40.26 and the active `deepseek-r1:8b` tag; traces do not record whether the earlier completions contained `<think>` content.
- Determine whether the Windows Ollama runner is using GPU or CPU during the slow generations and whether model loading is cold or warm.
- Investigate why Trace A's wall span differed by about 211 seconds when the user reports no sleep; D and E have no comparable discrepancy.
- Confirm the target latency is achievable without reducing additive intent coverage or increasing invalid-plan rates.

No additional information is required from the user to begin the controlled implementation plan. The first implementation step should validate the runtime behavior of `think=False` and token-budget options before selecting production values.

## Implementation and verification update

The approved first implementation step is complete:

- The planner uses the same `ChatOllama` instance and configured model as response generation. A separate planner binding applies JSON Schema, `temperature=0`, planner-only `num_predict=512`, and `reasoning=False` by default. `OLLAMA_PLANNER_NUM_PREDICT` and `OLLAMA_PLANNER_REASONING` can override the planner controls; response-generation calls are unchanged.
- The planner still returns raw output plus Pydantic validation diagnostics. A local mocked-provider invocation through the real LangChain/ChatOllama call path confirmed that the resulting Ollama request contains `think=false`, `options.temperature=0`, `options.num_predict=512`, and the JSON Schema `format`; LangChain's tracing-only structured-output metadata was removed before the provider request. The same invocation parsed a valid plan. This verifies client-side option binding, not acceptance or behavioral effect on the user's Windows Ollama server.
- Planner instructions now distinguish eligibility and return-process questions from requests to perform a return. `unsupported_write` is retained as an additive task: the response refuses the prohibited action while still returning successful permitted reads. A write-only request still receives a refusal without business tools.
- `customer-support/agent/README.md` documents both planner-only settings.

The full deterministic agent suite completed with **103 passed and 1 skipped**. Coverage includes the Trace A-style eligibility wording, mixed unsupported-write plus order reads, and write-only refusal. The test run did not contact Ollama.

The default 512-token budget and `think=false` behavior are not yet validated against the user's Windows Ollama 0.40.26 server. The current development environment cannot connect to that server, so actual latency reduction, DeepSeek-R1 schema completion under the cap, and any server-side handling of `think=false` remain unverified. The cap is a conservative initial bound, not an experimentally selected optimum. After restarting the Python agent, run a short ordinal request and a mixed order/eligibility request; inspect planner log fields for the configured budget/reasoning mode, generated token count, elapsed time, and structured parse outcome. If these runs truncate or reject plans, adjust the cap using the largest supported additive-plan regression fixture before considering the change complete.

Trace A's earlier root-versus-planner timing outlier also remains unexplained. Traces D and E localize their multi-minute delays to Ollama generation, but they do not establish the cause of Trace A's separate clock discrepancy. Continue to compare app wall/monotonic times with Langfuse and Ollama timing on live reruns.

### Live check: Trace F order-reference validation

Trace F (`5cfdb4f754c89ff860cf94e115e664f4`) used **307 of the 512 configured planner tokens**, ended with `done_reason: stop`, and returned a complete, syntactically valid JSON object. The failure was Pydantic validation at `intents[0].order_reference`, not token-limit truncation. The trace does not include the specific Pydantic message, so the exact malformed reference remains unknown.

The model-facing JSON Schema currently marks only `kind` as required and leaves `value` and `ordinal_position` nullable/optional; Python's Pydantic validator adds conditional cross-field rules that are not encoded in that schema. The planner prompt and schema field descriptions now spell out those rules. Safe diagnostics now include short validator messages produced with `include_input=False`, which should identify the violated invariant on a rerun without logging raw model output. The full suite passes with **104 passed and 1 skipped**. The updated live prompt behavior still needs confirmation against Windows Ollama 0.40.26.

The following attempt ended with `done_reason: length` at exactly **512** generated tokens and **0** visible completion characters. This proves the planner token cap can stop generation before a JSON plan is returned; the 512-token default is not sufficient for that particular attempt. The preceding 307-token `done_reason: stop` failure was a different, semantic validation failure. Do not simply increase the cap without checking whether the Windows server honors `think=false`, since allowing the current generation path to continue may increase latency substantially. The Langfuse trace is not needed to confirm token-cap exhaustion; it may help only if it includes safe information about separate output channels.

The installed ChatOllama implementation constructs visible `AIMessage.content` from Ollama's `message.content` and only copies a separate `message.thinking` field into `reasoning_content` when `reasoning` is truthy. Since this planner uses `reasoning=False`, a separate thinking channel would not be reflected in the logged visible-content length. Hidden reasoning is therefore a plausible explanation for the 512 generated tokens and empty content, but remains unconfirmed. The next diagnostic should summarize the raw server response's message keys and `content`/`thinking` character counts for the same JSON Schema request with `think=false`, without recording text. Do not raise the cap until this distinguishes ignored reasoning control from another empty-output behavior.

That safe direct API probe has now returned `done_reason=length`, `eval_count=128`, message keys `content`, `role`, and `thinking`, `content_chars=0`, and `thinking_chars=590`, despite `think=false`. This confirms that the structured request generated a separate thinking channel and no visible answer before the cap. It does not yet separate an ignored/unsupported `think=false` setting from an interaction between DeepSeek-R1 reasoning and JSON Schema mode. The next check is the same short request without the `format` schema; compare only channel names and character counts. Raising the cap would permit more of this reasoning and extend latency, so it is not the next corrective action.

The plain-text comparison without `format` returned `done_reason=length`, `eval_count=128`, `content_chars=0`, and `thinking_chars=627` with `think=false`. Thinking therefore persists without JSON Schema; the issue is specific to the runtime/model behavior of this setting, not the schema constraint. The exact compatibility cause remains unknown. Do not raise the cap. Investigate server/model-template support for `think=false`; if DeepSeek-R1 on this runtime cannot suppress reasoning, any switch to a shared non-reasoning model is a separate architectural decision under the existing one-model constraint.

A further plain-text probe prefixed the user prompt with `/no_think`; it still reached `eval_count=128`, returned no visible content, and returned **493 thinking-channel characters**. This directive is ineffective for the current DeepSeek-R1 tag as well. The next fix should target the Ollama runtime/model template. If that cannot disable thinking, changing the single shared model is a distinct decision; adding a second planner model is not part of this proposal.
