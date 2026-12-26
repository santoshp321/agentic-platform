# Customer Support Agent

Python project for the read-only customer support agent and local return-policy retrieval.

## Local setup

1. Install Ollama on Windows and pull the approved model from Windows PowerShell:

   ```powershell
   ollama pull nomic-embed-text:v1.5
   ```

2. In Windows user environment variables, set `OLLAMA_HOST` to `0.0.0.0:11434`. Quit Ollama from the taskbar and start it again so the setting takes effect. WSL2 NAT mode reaches Windows services through the Windows host IP. Binding to `0.0.0.0` exposes the listener on network interfaces, so keep the Windows firewall restricted to trusted/private access.
3. In WSL, set the Ollama client host to the Windows host address:

   ```sh
   export OLLAMA_HOST="http://$(ip route show default | awk '{print $3}'):11434"
   curl "$OLLAMA_HOST/api/tags"
   ```

   Keep ingestion/retrieval commands in this same WSL shell, because `export` applies to this shell and its child processes only. In a new terminal, repeat the export first. The Python application reads `OLLAMA_HOST`; if it is unset, the Ollama client SDK uses its standard local-server default.
4. From this directory, run `uv sync` to create the environment from the committed lockfile.
5. Build or refresh the local policy index:

   ```sh
   uv run python -m customer_support_agent ingest
   ```

6. Retrieve policy evidence for a question:

   ```sh
   uv run python -m customer_support_agent search "Does a damaged item get extra return days?"
   ```

## Run the agent API

Start PostgreSQL and the Spring Boot backend first. The Spring application must be available at `http://localhost:8080` from the agent process. In WSL, export the Windows Ollama host in the same terminal as the agent command, as shown above. The default chat model is `qwen3.5:9b`; pull it on Windows if needed:

```powershell
ollama pull qwen3.5:9b
```

Start FastAPI from this directory:

```sh
cp .env.example .env
# Edit .env and add the Langfuse project public and secret keys.
uv run --env-file .env uvicorn customer_support_agent.api:app --host 0.0.0.0 --port 8000
```

Create a Langfuse Cloud Hobby project in the US region, then copy `.env.example` to `.env` and add its project public and secret keys. Keep `.env` local and do not commit or share the secret key. Tracing is disabled when the keys are absent or incomplete. The approved US endpoint is the default; `LANGFUSE_BASE_URL` can override it.

Start the React application separately from `customer-support/frontend` using `npm run dev`. Vite proxies `/api` to Spring Boot on port 8080 and `/agent` to FastAPI on port 8000. The UI stores the current conversation identifier in browser session storage; the agent stores conversation checkpoints in `data/agent-checkpoints.sqlite`.

The Langfuse integration uses background batched export with a two-second exporter timeout. See [What to expect in a Langfuse trace](#what-to-expect-in-a-langfuse-trace) for the fields and their diagnostic purpose. In development only, the root observation includes redacted user-message and assistant-answer text. Raw generation context, order identifiers, tool arguments/results, and exception messages remain masked in every environment. This is agent execution tracing; it does not collect host CPU/memory, API health, request rates, or infrastructure metrics. Uvicorn logs remain the local path for detailed exception diagnosis.

At API startup, a background task reads the complete Spring `GET /api/products` catalog and synchronizes the product-only Chroma collection. Startup does not wait for embeddings. Until the initial sync completes successfully, product-description lookups fail safely and ask the customer to retry; explicit order-number, positional, and saved-selection requests remain available. Check progress at `GET /products/index`. Retry a failed or partial sync with `POST /products/index/sync`; use `POST /products/index/sync?rebuild=true` to re-embed the full catalog and reconcile deletions. The backend catalog is authoritative; run a sync after catalog changes because Spring currently emits no product change events. The sync status lists products still unindexed or whose indexing failed.

Semantic product resolution uses the planner only to extract the customer's product words. Python embeds those words, queries the `product_catalog` collection, applies a similarity threshold and top-candidate margin, then intersects candidate SKUs with the ten most recent orders returned by Spring. It never indexes orders and never accepts an LLM-generated SKU/order number. If no matching order appears in that ten-order window, the answer says so without claiming the customer has never purchased the product. If multiple products remain plausible, it asks which product the customer meant; multiple matching orders are returned as verified choices for clarification.

`OTEL_SERVICE_NAME` identifies the emitting application in OpenTelemetry resource metadata; use a stable value such as `customer-support-agent` and separate deployment environments with `LANGFUSE_ENVIRONMENT` (for example `development`, `staging`, or `production`). `LANGFUSE_RELEASE` can identify the deployed application revision.

Configuration can be overridden with environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_HOST` | Ollama SDK local default | Ollama endpoint for chat and embedding models; set to the Windows host IP from WSL |
| `OLLAMA_CHAT_MODEL` | `qwen3.5:9b` | Shared local model for request planning and response generation; set `deepseek-r1:8b` to roll back |
| `OLLAMA_NUM_CTX` | `8192` | Context length for Customer Support planner and response calls; sent as Ollama `options.num_ctx`, must be a positive integer |
| `OLLAMA_PLANNER_NUM_PREDICT` | `512` | Maximum tokens for the planner call only; must be a positive integer |
| `OLLAMA_PLANNER_REASONING` | `false` | Planner thinking mode: `false`, `true`, or `auto` (use the model default) |
| `OLLAMA_RESPONSE_REASONING` | `false` | Response-generation thinking mode, configured independently: `false`, `true`, or `auto` |
| `LANGFUSE_PUBLIC_KEY` | Unset; tracing disabled | Langfuse project public key |
| `LANGFUSE_SECRET_KEY` | Unset; tracing disabled | Langfuse project secret key; keep local and private |
| `LANGFUSE_BASE_URL` | `https://us.cloud.langfuse.com` | Approved Langfuse Cloud US endpoint |
| `OTEL_SERVICE_NAME` | `customer-support-agent` | Stable application/service identity on trace resource metadata |
| `LANGFUSE_ENVIRONMENT` | `development` | Langfuse environment used to separate deployments |
| `LANGFUSE_RELEASE` | `0.1.0` | Application revision label; set to the deployed commit/tag in production |
| `SUPPORT_API_BASE_URL` | `http://localhost:8080/api` | Spring read API base URL |
| `SUPPORT_API_TIMEOUT_SECONDS` | `8` | Timeout for a Spring read call |
| `AGENT_CHECKPOINT_PATH` | `data/agent-checkpoints.sqlite` | SQLite LangGraph checkpoint file |
| `POLICY_INDEX_PATH` | `data/chroma` | Local Chroma index |
| `POLICY_DOCUMENT_PATH` | repository `docs/policies/return-policy.docx` | Policy source used for stale-index checks |
| `OLLAMA_EMBEDDING_MODEL` | `nomic-embed-text:v1.5` | Embedding model used by policy retrieval and product catalog indexing/search |
| `OLLAMA_EMBEDDING_TIMEOUT_SECONDS` | `30` | Per-request timeout for embedding calls |
| `PRODUCT_INDEX_PATH` | `data/chroma` | Chroma persistence directory for the separate `product_catalog` collection |
| `PRODUCT_MATCH_MIN_SCORE` | `0.55` | Minimum cosine similarity required to retain a product candidate; initial heuristic to evaluate with live data |
| `PRODUCT_MATCH_SCORE_MARGIN` | `0.08` | If owned top product candidates are within this score gap, request clarification |
| `PRODUCT_SEARCH_LIMIT` | `5` | Maximum product candidates returned by Chroma |

## What to expect in a Langfuse trace

Each chat turn that reaches the chat handler creates a root **AGENT** observation named `process-customer-support-chat`. The Langfuse trace name is `customer-support-chat`; its session ID is the conversation thread ID. This groups turns from the same conversation. The name is defined as `CHAT_TRACE_NAME` in `src/customer_support_agent/api.py`.

| Trace field or observation | What it contains | Why it helps |
| --- | --- | --- |
| `metadata.resourceAttributes.service.name` | `customer-support-agent` by default (`OTEL_SERVICE_NAME` overrides it) | Identifies which application emitted the trace when several services share a Langfuse project. |
| Trace `environment` and `release` | `development` and `0.1.0` by default; configurable with `LANGFUSE_ENVIRONMENT` and `LANGFUSE_RELEASE` | Separates local, staging, and production runs and identifies the deployed revision. |
| Root `input` | `messageProvided`, `messageLength`, `selectedOrderContextProvided`, `selectedOrderSource`, `pendingClarification`; in development, `redactedUserMessage` | Shows structured context in all environments and the redacted user question in development. |
| Root `metadata` | `serviceName`, configured `chatModel`, `plannerThinking`, `responseThinking` | Makes the emitting service, shared model, and independently configured thinking modes visible on the request root. These record application configuration; the outgoing-request integration test verifies the actual Ollama `think` fields. |
| Root `output` | `answerProduced`, `selectedOrderContextUsed`, `selectedOrderSource`, `workflowOutcome`, `graphExecuted`, `modelCallCount`, `toolRequestCount`, `toolRequests`, `toolExecutionCount`, `toolExecutions`, `failureCategories`, `citationCount`, `needsHumanSupport`; in development, `redactedAssistantAnswer` | Shows the path taken and whether a tool was requested, executed, or returned an error. Failure categories distinguish Spring API, policy retrieval, model connection/model, and internal workflow failures. Tool entries contain only registered names and normalized outcomes. The redacted user-facing answer is included only in development. |
| `ChatOllama` **GENERATION** observation | Configured model name and token usage when Ollama reports it; prompt and response are masked | Shows model/token activity and generation duration without sending full messages. |
| `assistant`, `route`, `langgraph-workflow` observations | Step names and duration; payloads are masked | Shows whether time was spent in the model/assistant path and the overall graph. Tool names requested/executed are summarized on the root. |
| `retrieve-return-policy` **RETRIEVER** observation | Chunk count, section titles, document hashes | Shows whether policy evidence was retrieved and which policy version/sections were used, without recording the query or passage text. |
| `product-query-embedding`, `product-chroma-query`, `product-candidate-retrieval` spans | Stage durations, candidate counts, safe similarity scores, configured threshold | Separates embedding latency from Chroma search and score filtering without recording product text or IDs. |
| `semantic-order-resolution`, `semantic-resolution-total`, `product-catalog-backfill` spans | Order-resolution outcome/counts and total semantic timing; backfill discovered/indexed/updated/failed/deleted counts | Shows how semantic candidates were verified against Spring data and whether the derived index is ready. |

`workflowOutcome` can report completion, tool/model errors, human support, or an internal workflow failure. If one independent task fails, the agent keeps successful results from other tasks and states what it could not confirm with a retry/support next step. On graph exceptions, the root records an internal-workflow category; the exception message stays in local Uvicorn logs. Empty `toolRequests` and `toolExecutions` mean the current turn did not request or execute a tool. They do not establish that the answer was correct; deterministic evaluation covers correctness.

In development, root user/assistant text is transformed before export by local pattern-based redaction for order numbers, email addresses, phone/card-like numbers, street-address patterns, and labelled names. This catches common direct identifiers but cannot reliably detect arbitrary names, unusual address formats, or every sensitive detail. Use synthetic data and do not enter real personal data. In production, these two text fields are omitted.

Full model-generation context and output remain masked in every environment. Tool arguments and results remain masked too; only root tool names/outcomes and the safe policy-retrieval summary are retained. For example, a recent-order question should show `get_recent_orders` in `toolRequests` if the model selected it and in `toolExecutions` with its outcome if it ran. If both arrays are empty, the trace shows that no tool was selected/executed for that turn. In development, the redacted root question and answer help inspect the user-facing exchange, while the full internal prompt—including system instructions and tool/policy context—stays out of Langfuse.

Requests rejected before the chat handler (such as invalid request JSON) and failures that occur before the root observation starts are not represented in Langfuse. Use application/Uvicorn logs for those cases and for detailed exception messages. Langfuse is not host, API-health, request-rate, or infrastructure monitoring.

The agent exposes `GET /health`, `GET /products/index`, `POST /products/index/sync`, and `POST /agent/chat`. `/health` confirms that FastAPI is running; it does not check Ollama, Spring Boot, or Chroma availability. The product-index status route reports whether the background backfill is pending, running, ready, partial, or failed, including discovered/indexed/failed/deleted counts and unindexed/failed SKUs. Unexpected graph failures are logged with a traceback in the Uvicorn terminal. If checkpointed current-turn evidence is available, the API returns a composed partial response and identifies that the workflow stopped; otherwise it returns an internal-workflow limitation. It has no authentication and is intended for local development only. Its registered business tools use fixed Spring GET routes; they do not provide a security boundary against compromised Python application code.

The local Chroma database is created under `data/chroma/` and is not committed. Policy ingestion remains explicit; product catalog backfill runs automatically at agent startup and can be retried/rebuilt through the product-index endpoints. Policy retrieval checks the current DOCX hash and asks for re-ingestion if the policy changed. The product catalog is reconciled on startup or explicit sync; with no backend change events, a product update or deletion is reflected after the next sync.

## Tests

Run deterministic tests with:

```sh
uv run pytest
```

The optional real-Ollama retrieval tests run when the local Ollama API is reachable and the approved embedding model is installed. Otherwise, those tests are skipped; deterministic pipeline, API contract, read-only tool registry, and policy-question tests still run. Live chat-model tool-selection and multi-step workflow acceptance must also be checked against the configured Ollama model; unit tests do not establish model reliability.
