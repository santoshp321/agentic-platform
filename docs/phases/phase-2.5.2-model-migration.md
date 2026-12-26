# Phase 2.5.2 — Customer Support Agent Model Migration

**Status:** Implementation and deterministic tests are complete. Live verification of the application against the Windows Ollama runtime, planner scenario matrix, response-generation scenarios, UI flow, and Langfuse trace is pending. **Do not mark this phase complete yet.**

## Purpose and scope

Migrate the Customer Support Agent's single shared Ollama model from `deepseek-r1:8b` to `qwen3.5:9b`, with non-thinking mode explicitly configured for both request planning and response generation. Keep the existing LangGraph workflow, structured Pydantic planner, evidence and tool safeguards, and one-model architecture.

The model tag remains configurable through `OLLAMA_CHAT_MODEL`; setting it to `deepseek-r1:8b` rolls back the model selection without a code change. Planner and response thinking modes are independent settings so future SRE or other workloads can opt into thinking without coupling the two Customer Support operations.

## A. Why this migration was necessary

The planner performs bounded intent classification and entity/reference extraction, then Python validates the plan and authorizes fixed read-only tools. Most Customer Support response calls are also constrained by retrieved business or policy evidence. Extended chain-of-thought is unnecessary for these operations; the model must return a valid plan or a concise grounded response.

DeepSeek-R1 8B was a poor fit for the planner in the tested Windows Ollama environment because it spent substantial time producing a separate thinking channel before emitting usable content. In the observed failures, it sometimes reached the planner's generation cap without returning any visible plan. Simply raising the cap would let it think longer and increase latency without guaranteeing a usable result.

This is a workload-specific model choice. It does not mean reasoning models are unsuitable for other work. The SRE Agent may benefit from deliberate reasoning and remains a separate future model-selection decision.

## B. Experimental evidence

### Historical DeepSeek-R1 planner observations

Langfuse traces and Ollama diagnostics recorded in [Phase 2.5.1 Gap Analysis](phase-2.5.1-gap-analysis.md) showed:

| Scenario | Observed result |
| --- | --- |
| Short ordinal-order requests | **3,167–3,758 generated tokens**, about **14 tokens/s**, with **228–272 seconds** spent generating in slow traces |
| Third-latest request | **3,646 generated tokens**, followed by structured-output parse failure |
| Bat-and-ball question | **1,891 generated tokens**, with extensive content reported in the separate thinking channel |
| New bounded planner attempt | `done_reason=length`, `generated_tokens=512`, `planner_num_predict=512`, and zero parser-visible characters; about **32.2 seconds** of generation |

The 512-token case was confirmed as token-cap exhaustion. It differed from a preceding 307-token response that ended with `done_reason=stop` and failed Pydantic validation on an order reference.

### DeepSeek-R1 thinking-control experiments

The user tested Windows Ollama **0.40.26** and `deepseek-r1:8b` with native `/api/chat` requests:

1. `think=false` with JSON Schema.
2. `think=false` without JSON Schema.
3. `think=false` plus `/no_think` in the prompt.
4. Re-pulled the model and inspected the Modelfile/template.

All three direct generation probes still returned a separate non-empty `thinking` field and no normal content before the cap. Exact safe summaries supplied were:

```text
Structured JSON Schema request:
{'done_reason': 'length', 'eval_count': 128,
 'message_keys': ['content', 'role', 'thinking'],
 'content_chars': 0, 'thinking_chars': 590}

Plain-text request, no JSON Schema:
{'done_reason': 'length', 'eval_count': 128,
 'message_keys': ['content', 'role', 'thinking'],
 'content_chars': 0, 'thinking_chars': 627}

Plain-text request with /no_think:
{'done_reason': 'length', 'eval_count': 128,
 'message_keys': ['content', 'role', 'thinking'],
 'content_chars': 0, 'thinking_chars': 493}
```

The no-schema comparison ruled out JSON Schema as the sole cause. The exact compatibility cause—server behavior, model template, or model behavior—was not isolated. The supplied model template contained conditional `Think`/`Thinking` handling, but the observed requests still produced thinking output. These experiments show that `think=false` and `/no_think` did not reliably suppress thinking for this DeepSeek-R1/runtime combination; they do not identify which component failed to honor the setting.

### Qwen3.5 9B selection experiments

The user evaluated `qwen3.5:9b` locally through Ollama.

CLI commands:

```sh
ollama run qwen3.5:9b --think=false "Summarize REST vs GraphQL in 3 bullets"
ollama run qwen3.5:9b --think=true "Debug why this SQL join duplicates rows"
```

Observed behavior: the non-thinking request returned a direct answer without a displayed thinking section. The thinking-enabled request displayed `Thinking...`, produced a reasoning section, and then answered. This demonstrated both operating modes through the Ollama CLI. The exact full CLI answer text was not included in the supplied experiment record.

The user also tested native `/api/chat` with `think=false`:

```powershell
$body = @{
  model = "qwen3.5:9b"
  messages = @(
    @{
      role = "user"
      content = "Reply with exactly the word OK."
    }
  )
  think = $false
  stream = $false
  options = @{
    temperature = 0
    num_predict = 128
  }
} | ConvertTo-Json -Depth 5

$res = Invoke-RestMethod `
  -Uri "http://localhost:11434/api/chat" `
  -Method Post `
  -ContentType "application/json" `
  -Body $body

[pscustomobject]@{
  thinking_chars = $res.message.thinking.Length
  content = $res.message.content
  eval_count = $res.eval_count
} | Format-List
```

Actual output supplied:

```text
thinking_chars : 0
content        : OK
eval_count     : 2
```

This is direct evidence that the user's Qwen3.5 9B Ollama runtime returned normal content, no thinking text, and only two generated tokens when `think=false`. It is the selection evidence for this migration, not evidence that the application planner or full agent has passed its regression matrix.

## C. Model selection rationale

`qwen3.5:9b` is selected because the user's local CLI and native API tests demonstrated that it can run both with thinking enabled and with thinking disabled, and that its native API honors `think=false` for a trivial request. Non-thinking mode matches the Customer Support Agent's short structured-planning and evidence-grounded response workloads.

The same configured Qwen3.5 model is used for planning and response generation to preserve the approved one-model architecture. Each operation has an independent thinking setting. No second planner model or additional model deployment is introduced.

## D. Implementation

### Model and operation settings

- `OLLAMA_CHAT_MODEL` now defaults to `qwen3.5:9b`; environment overrides remain supported, including rollback to `deepseek-r1:8b`.
- `OLLAMA_PLANNER_REASONING` defaults to `false` and controls only the structured planner call.
- `OLLAMA_RESPONSE_REASONING` defaults to `false` and controls policy and conversational response-generation calls independently.
- Both reasoning settings accept `false`, `true`, and `auto`; `auto` leaves the model's default behavior in effect for explicit future experiments.
- The planner retains `OLLAMA_PLANNER_NUM_PREDICT=512` as its bounded output setting. This migration does not raise the cap to compensate for DeepSeek's reasoning behavior.
- FastAPI's root Langfuse metadata records the configured model and both thinking modes. These settings are useful trace context; deterministic integration tests verify the actual outgoing request fields.

### ChatOllama integration

The installed versions are `langchain-ollama 1.2.0`, `ollama 0.6.5`, and `langchain-core 1.9.6`. The installed `ChatOllama` supports a per-invocation `reasoning` argument and maps it to Ollama's top-level `think` request field. The planner binds its own reasoning setting alongside JSON Schema and planner generation options. Response calls pass `OLLAMA_RESPONSE_REASONING` directly to `model.invoke`. No direct-HTTP application implementation or dependency change was needed.

ChatOllama obtains user-facing `AIMessage.content` from the server's `message.content`. With reasoning disabled, it does not copy a separate `message.thinking` channel into response content. A deterministic test patches the transport stream and verifies both that the outgoing planner and response requests contain `think=false` and that a synthetic thinking field is not surfaced as customer-facing content.

### Changed components

- `customer-support/agent/src/customer_support_agent/settings.py`: model default and independent planner/response settings.
- `customer-support/agent/src/customer_support_agent/graph.py`: per-call reasoning settings for planner, policy, and conversational generations.
- `customer-support/agent/src/customer_support_agent/api.py`: safe root trace metadata for model and both modes.
- `customer-support/agent/.env.example` and `customer-support/agent/README.md`: defaults, rollback configuration, and runtime setup.
- Agent tests: actual ChatOllama request construction, reasoning-channel isolation, and graph-level response mode assertions.
- `docs/phases/phase-2-customer-support-agent.md`: Phase 2.5.2 execution-plan entry.

## E. Verification results

### Automated tests

The full deterministic agent suite passes: **107 passed, 1 skipped**. The skipped test requires a local Ollama embedding model. The new request-construction test exercises the installed ChatOllama code with a mocked stream; it does not contact an Ollama server. Existing planner, order-resolution, evidence, policy, failure, and partial-response tests remain in the suite.

### Live runtime and application checks

- The direct Qwen3.5 CLI and native API results above were supplied by the user and are observed runtime evidence.
- A direct Qwen3.5 `/api/chat` test from this workspace failed with `ConnectError`; this environment cannot reach the configured Ollama host. No result is claimed for that attempted request.
- The following required checks remain pending on the user's reachable Ollama environment: planner cases for greetings, explicit/latest/third-latest references, multi-intent eligibility and return wording, unsupported writes, ambiguity, and the largest supported additive plan; response cases for order details, eligibility/policy, missing information, partial source failures, and write refusal; and end-to-end UI execution.
- A live Qwen planner latency/token result is now available in [Trace H](../testing/trace-H.json); its context and GPU-placement comparison is documented in section H below. This is one before/after observation, not a repeated controlled benchmark, and it does not complete the planner scenario matrix.
- Trace H successfully planned and fetched order details, but interpreted “help me return it” as a request to perform a return. It did not call the eligibility or policy tools, so it does not verify the requested return-help behavior. Application response-generation scenarios and end-to-end UI execution remain unverified.
- Langfuse now contains an inspected Qwen application trace. It records `qwen3.5:9b`, non-thinking mode, planner timing/token diagnostics, and successful tools. The inspected Trace H has only one model generation (the planner); it does not verify response-generation latency. The new application-owned `OLLAMA_NUM_CTX` setting and trace metadata are implemented, but their values have not yet been checked in a live application run against `ollama ps`.

### Local configuration action

The repository `.env.example` has the new defaults. The user's existing `.env` is intentionally not overwritten. Before running the migrated application, set:

```dotenv
OLLAMA_CHAT_MODEL=qwen3.5:9b
OLLAMA_NUM_CTX=8192
OLLAMA_PLANNER_REASONING=false
OLLAMA_RESPONSE_REASONING=false
```

The model default can be rolled back without code changes by setting `OLLAMA_CHAT_MODEL=deepseek-r1:8b`. Keep both reasoning settings explicit during rollback or model comparisons.

## F. Trade-offs and future considerations

- Non-thinking mode should avoid the unnecessary reasoning-token generation observed in the planner experiments, but application latency and correctness must be measured on representative requests before claiming improvement.
- A simpler/faster model behavior may make different intent-classification errors. The full required planner matrix and end-to-end grounding checks remain necessary; Python validation and source/evidence gates are unchanged.
- The 512-token planner cap still bounds worst-case generation and may reject a plan if a valid output exceeds it. Do not silently increase it; evaluate structured-plan completion and latency together.
- One shared model keeps planning and response generation configuration straightforward while avoiding a second deployment. Separate mode settings preserve per-operation flexibility without currently using different models.
- The SRE Agent may need reasoning-enabled behavior and is not part of this migration. Its model and thinking configuration require a separate decision based on SRE workload evaluation.

## G. Completion status and remaining work

The model default, independent non-thinking settings, request mapping, trace metadata, environment example, README, regression tests, and phase documentation are implemented. Automated tests pass. Trace H adds one live Qwen planner/tool execution and useful performance evidence, but its plan did not run the requested eligibility check. The phase remains **in progress** because the planner scenario matrix, response-generation scenarios, UI flow, and broader live correctness checks remain outstanding. Mark the phase complete only after those checks pass and representative Qwen token/latency results are recorded.

## H. Local inference performance and context-window gap analysis

### H.1 Observed runtime configuration

After migrating to Qwen3.5 9B, the user measured the Customer Support Agent on an NVIDIA RTX 5070 with approximately 12 GB VRAM and 32 GB system RAM. The model remained `qwen3.5:9b` at Q4_K_M quantization throughout this comparison.

| Runtime observation | Before context reduction | After context reduction |
| --- | ---: | ---: |
| Ollama configured context | 262,144 tokens | 8,192 tokens |
| Ollama reported placement | 56% GPU / 44% CPU | 100% GPU / 0% CPU |
| Model size reported in memory | Not supplied for this observation | Approximately 5.9 GB |
| Planner latency | 5,817.3 ms (Trace G) | 1,314.9 ms (Trace H) |
| Generation rate | 18.03 tokens/s (Trace G) | 87.45 tokens/s (Trace H) |

The before/after runtime settings and placement figures are user-observed measurements. Trace G and Trace H provide the corresponding Langfuse timings and token counts. The model and quantization were not changed; the runtime context setting was reduced and the observed placement changed to full GPU.

`ollama show qwen3.5:9b` reports the model's supported context length. That is a model capability limit, not proof that an active model instance uses that length. `ollama ps` reports the context configured for the loaded instance, along with its memory placement. The runtime setting can therefore be much smaller than the model's maximum supported context.

### H.2 Langfuse performance comparison

Trace G is the earlier Qwen application observation. Trace H is the subsequent observation after reducing the Ollama context configuration. The table preserves the timings and counts recorded in those traces.

| Metric | Before: Trace G | After: Trace H |
| --- | ---: | ---: |
| Planner latency | 5,817.3 ms | 1,314.9 ms |
| Ollama total duration | 5,598.1 ms | 1,264.8 ms |
| Prompt evaluation | 267.7 ms | 169.9 ms |
| Token generation | 5,323.1 ms | 1,086.3 ms |
| Generated tokens | 96 | 95 |
| Generation speed | 18.03 tokens/s | 87.45 tokens/s |

Across these two observations, planner latency fell by approximately **77.4%** (about **4.42×** faster), while token generation speed rose by approximately **385.0%** (about **4.85×** the earlier rate). The generated-token counts were similar, which makes reduced output length an unlikely explanation for most of this difference. This is a measured before/after comparison, not a repeated controlled benchmark; request content, runtime state, and other conditions were not held constant across multiple trials.

Trace H's user request was “can you tell me about my 3rd order and help me return it?” The planner retrieved recent orders and order details, then classified the return wording as an unsupported write. It did not call `check_return_eligibility` or retrieve policy. Therefore Trace H supports the latency measurements, but it is not a correctness pass for eligibility or return-process assistance.

### H.3 Why context size and placement affect inference

The model's weights occupy memory, and inference also maintains a key/value (KV) cache for tokens in the active context. The cache stores attention keys and values across model layers; its memory requirement generally grows with the configured context length, model dimensions, number of layers, and cache representation. A large context configuration can therefore consume substantial runtime memory even when a particular prompt is short.

The observed initial context setting increased runtime memory requirements enough that Ollama did not place all model layers on the GPU. It reported 56% GPU and 44% CPU placement. When layers are split across CPU and GPU, autoregressive generation can incur CPU computation and transfers of intermediate activations between devices as each token is generated. That is a plausible contributor to the lower observed token rate. The measurements do not establish CPU offloading as the only possible latency contributor; they show that context reduction coincided with full GPU placement and a large speed increase while model and quantization stayed the same.

### H.4 Configuration ownership and deployment implications

Before this implementation, context length was controlled in Ollama's global application configuration rather than explicitly owned by each agent's inference configuration. This is manageable for one workload but creates coordination problems as agents have different prompt sizes and latency needs. Customer Support currently works with an 8K context; SRE may need more room for logs, traces, investigation history, and incident context. Section H.5 records the application-level setting now added for Customer Support.

Keep three concepts separate:

- **Model identity and weights:** the selected model tag and its shared downloaded parameters.
- **Agent inference configuration:** settings such as context length, thinking mode, and output-token limits for a particular operation or agent.
- **Shared compute resources:** available GPU memory, CPU/RAM, model residency, and concurrent inference capacity.

Using the same model does not inherently require the same context length or thinking mode. These can be agent-specific inference settings if the serving API and client integration pass them correctly. The hardware and serving process remain shared constraints: a larger context or concurrent requests can compete for memory, affect model loading, or change latency.

The application creates a shared LangChain `ChatOllama` model instance for planner and response calls. It now initializes that instance with the application-owned context setting; the planner binds its structured JSON Schema, planner output limit, and reasoning setting, while response calls use the same instance and independent response reasoning setting. The runtime observations in sections H.1 and H.2 predate this code-level setting and came from manually changing Ollama's global configuration. Live confirmation that the app setting controls the loaded context remains pending as described in H.6.

Multiple agents can share one model-serving deployment when their inference settings, memory footprint, concurrency, and latency needs fit. Separate deployments or model routing may be preferable if workload isolation, independent scaling, or latency guarantees become important; they are options, not requirements for this stage.

### H.5 Application-level context configuration (implemented; live verification pending)

Customer Support now owns its chat context length through `OLLAMA_NUM_CTX`, which defaults to `8192` and rejects values below 1. `create_graph` passes that value as `num_ctx` to its shared `ChatOllama` instance. The planner's existing option builder reads the model's `num_ctx` and includes it in the planner request's `options`; response-generation calls use the same shared model instance and its configured `num_ctx`. This removes the requirement to manually tune Ollama's global context setting for the application's intended chat context.

The installed ChatOllama implementation was inspected: its chat request builder places the configured `num_ctx` in the Ollama request's `options` object; planner calls use the same options field. This is the Ollama chat integration used by the application. The application root trace metadata now records `ollamaNumCtx`, and planner diagnostics record `planner_num_ctx`, both as configured values. No live request has yet confirmed the setting on the user's Ollama server or compared it with the context reported by `ollama ps`.

The setting is agent-deployment-specific: a separately configured SRE agent can use its own value. This change does not implement per-operation context overrides within Customer Support. Existing model identity and planner/response thinking settings remain independently configurable; the planner output cap remains `OLLAMA_PLANNER_NUM_PREDICT`. Response output-token limits and shared-server concurrency/model-residency policy are outside this context-length implementation and remain future configuration work.

### H.6 Runtime verification still pending

The manual UI comparison from 262,144 to 8,192 tokens is the completed observation recorded in sections H.1 and H.2. The remaining experiment is to confirm that the application-owned setting controls the active model context, independently of the global UI value, and that both planner and response requests use it. For each run, record:

- The active context reported by `ollama ps`.
- GPU/CPU placement and VRAM use.
- Planner latency and generated-token speed from the application log or Langfuse trace.
- The configured context shown as `ollamaNumCtx` in the root Langfuse observation and `planner_num_ctx` in planner diagnostics.

Run a response-generation request as well as a planner request, since Trace H only contains the planner generation. A repeatable same-flow comparison and live confirmation of the new setting remain pending; no outcome for those checks is claimed here.
