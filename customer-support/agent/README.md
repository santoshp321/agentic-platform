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

Start PostgreSQL and the Spring Boot backend first. The Spring application must be available at `http://localhost:8080` from the agent process. In WSL, export the Windows Ollama host in the same terminal as the agent command, as shown above. The default chat model is `deepseek-r1:8b`; pull it on Windows if needed:

```powershell
ollama pull deepseek-r1:8b
```

Start FastAPI from this directory:

```sh
cp .env.example .env
# Edit .env and add the Langfuse project public and secret keys.
uv run --env-file .env uvicorn customer_support_agent.api:app --host 0.0.0.0 --port 8000
```

Create a Langfuse Cloud Hobby project in the US region, then copy `.env.example` to `.env` and add its project public and secret keys. Keep `.env` local and do not commit or share the secret key. Tracing is disabled when the keys are absent or incomplete. The approved US endpoint is the default; `LANGFUSE_BASE_URL` can override it.

Start the React application separately from `customer-support/frontend` using `npm run dev`. Vite proxies `/api` to Spring Boot on port 8080 and `/agent` to FastAPI on port 8000. The UI stores the current conversation identifier in browser session storage; the agent stores conversation checkpoints in `data/agent-checkpoints.sqlite`.

The Langfuse integration uses background batched export with a two-second exporter timeout. Span masking removes prompt/input/output and exception text before export, so traces retain operation names and timing but do not contain full model/tool payloads. This is agent execution tracing; it does not collect host CPU/memory, API health, request rates, or infrastructure metrics. Uvicorn logs remain the local path for full exception details.

Configuration can be overridden with environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_HOST` | Ollama SDK local default | Ollama endpoint for chat and embedding models; set to the Windows host IP from WSL |
| `OLLAMA_CHAT_MODEL` | `deepseek-r1:8b` | Local chat model |
| `LANGFUSE_PUBLIC_KEY` | Unset; tracing disabled | Langfuse project public key |
| `LANGFUSE_SECRET_KEY` | Unset; tracing disabled | Langfuse project secret key; keep local and private |
| `LANGFUSE_BASE_URL` | `https://us.cloud.langfuse.com` | Approved Langfuse Cloud US endpoint |
| `SUPPORT_API_BASE_URL` | `http://localhost:8080/api` | Spring read API base URL |
| `SUPPORT_API_TIMEOUT_SECONDS` | `8` | Timeout for a Spring read call |
| `AGENT_CHECKPOINT_PATH` | `data/agent-checkpoints.sqlite` | SQLite LangGraph checkpoint file |
| `POLICY_INDEX_PATH` | `data/chroma` | Local Chroma index |
| `POLICY_DOCUMENT_PATH` | repository `docs/policies/return-policy.docx` | Policy source used for stale-index checks |

The agent exposes `GET /health` and `POST /agent/chat`. `/health` confirms that FastAPI is running; it does not check Ollama, Spring Boot, or Chroma availability. Unexpected graph failures are logged with a traceback in the Uvicorn terminal while the API returns a safe support message to the UI. It has no authentication and is intended for local development only. Its registered business tools use fixed Spring GET routes; they do not provide a security boundary against compromised Python application code.

The local Chroma database is created under `data/chroma/` and is not committed. Ingestion is explicit; starting a future service will not silently re-index the document. Retrieval checks the current DOCX hash and asks for re-ingestion if the policy changed.

## Tests

Run deterministic tests with:

```sh
uv run pytest
```

The optional real-Ollama retrieval tests run when the local Ollama API is reachable and the approved embedding model is installed. Otherwise, those tests are skipped; deterministic pipeline, API contract, read-only tool registry, and policy-question tests still run. Live chat-model tool-selection and multi-step workflow acceptance must also be checked against the configured Ollama model; unit tests do not establish model reliability.
