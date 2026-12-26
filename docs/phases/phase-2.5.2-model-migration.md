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
- No Qwen planner token/latency result has yet been measured. Historical DeepSeek latency is not a controlled benchmark against Qwen, and no performance improvement is claimed yet.
- Langfuse traces from an application run using Qwen3.5 have not yet been inspected. The application metadata now records configured model and modes; the generation observations should also be checked for model name, token counts, and duration.

### Local configuration action

The repository `.env.example` has the new defaults. The user's existing `.env` is intentionally not overwritten. Before running the migrated application, set:

```dotenv
OLLAMA_CHAT_MODEL=qwen3.5:9b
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

The model default, independent non-thinking settings, request mapping, trace metadata, environment example, README, regression tests, and phase documentation are implemented. Automated tests pass. The phase remains **in progress** because this environment cannot reach the Windows Ollama server and the required live planner, response-generation, UI, and Langfuse checks have not been completed. Mark the phase complete only after those checks pass and measured Qwen token/latency results are recorded.
