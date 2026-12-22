# Customer Support Frontend

## Run locally

Prerequisites: Node.js and npm.

Start PostgreSQL and the Spring Boot backend separately, then run:

```sh
npm install
npm run dev
```

Open the local URL printed by Vite. Vite proxies `/api` requests to `http://localhost:8080`. The sample order is `ORD-DEMO-0001`.

Create a production bundle with `npm run build`.

