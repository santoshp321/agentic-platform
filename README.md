# Agent Platform

A local-first learning project for exploring agentic AI. The Customer Support application is the first project phase. See [the execution plan](docs/EXECUTION_PLAN.md) and [Phase 1 plan](docs/phases/phase-1-customer-support.md) for project status and scope.

## Local development

### PostgreSQL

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

### Backend

With Java 21 and Maven installed, run from `customer-support/backend`:

```sh
mvn spring-boot:run
```

### Frontend

With Node.js and npm installed, run from `customer-support/frontend`:

```sh
npm install
npm run dev
```

Vite proxies `/api` requests to the backend at `http://localhost:8080`.

