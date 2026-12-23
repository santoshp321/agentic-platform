# Agent Platform

A local-first learning project for exploring agentic AI. The Customer Support application is the first project phase. See [the execution plan](docs/EXECUTION_PLAN.md) and [Phase 1 plan](docs/phases/phase-1-customer-support.md) for project status and scope.

## Start the local application

Run PostgreSQL, Spring Boot, the agent API, and the React frontend as separate processes. The commands below assume WSL2 with Ollama running on Windows; the agent terminal must have the Windows Ollama address exported before Uvicorn starts.

### 1. PostgreSQL

Start the local database from the repository root:

```sh
docker compose -f infrastructure/docker/compose.yaml up -d
```

Connect to the database from an application or database client such as DBeaver with:

| Setting | Value |
|---|---|
| JDBC URL | `jdbc:postgresql://localhost:5432/customer_support` |
| Host | `localhost` |
| Port | `5432` |
| Database | `customer_support` |
| Username | `customer_support` |
| Password | `customer_support` |

These credentials are for local development only.

### 2. Spring Boot backend

With Java 21 and Maven installed, use a separate terminal from the repository root:

```sh
cd customer-support/backend
mvn spring-boot:run
```

The backend listens on `http://localhost:8080`.

### 3. Ollama and agent API

Start Ollama on Windows and make sure `deepseek-r1:8b` and `nomic-embed-text:v1.5` are available. In a WSL terminal, set the host address and verify connectivity:

```sh
export OLLAMA_HOST="http://$(ip route show default | awk '{print $3}'):11434"
curl "$OLLAMA_HOST/api/tags"
```

From that same terminal, prepare the Python environment and start the agent:

```sh
cd customer-support/agent
uv sync --locked
uv run python -m customer_support_agent ingest
cp .env.example .env
# Edit .env and add the Langfuse project keys; keep the secret key local.
uv run --env-file .env uvicorn customer_support_agent.api:app --host 0.0.0.0 --port 8000
```

Run ingestion the first time and again after the return-policy document changes. Keep Uvicorn running. The agent listens on `http://localhost:8000`; check it with `curl http://localhost:8000/health`.
Create a Langfuse Cloud Hobby project in the US region and copy its public and secret keys into `customer-support/agent/.env`. Tracing is disabled if either key is missing. Langfuse traces agent execution only; Uvicorn logs remain the local diagnostic path.

### 4. React frontend

With Node.js and npm installed, use a separate terminal:

```sh
cd customer-support/frontend
npm ci
npm run dev
```

Open the local URL printed by Vite (normally `http://localhost:5173`). Vite proxies `/api` requests to Spring Boot on port 8080 and `/agent` requests to FastAPI on port 8000.

If agent messages fail, first run `curl "$OLLAMA_HOST/api/tags"` in the same WSL terminal used to start Uvicorn. The Ollama address is read when the agent starts, so restart Uvicorn after changing `OLLAMA_HOST`. Unexpected agent errors are logged in the Uvicorn terminal.

To stop the database, run this from the repository root:

```sh
docker compose -f infrastructure/docker/compose.yaml down
```

See the [agent README](customer-support/agent/README.md) for configuration and testing details.

