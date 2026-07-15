# Recollo

Recollo is a modular monolith knowledge context engine. Sprint 0 contains only the engineering foundation: backend health check, frontend shell, MCP server shell, PostgreSQL migration setup, Docker Compose draft, and CI.

## Sprint 0 Local Startup

1. Copy `.env.example` to `.env` if you want local overrides.
2. Start PostgreSQL:

```bash
docker compose -f docker/docker-compose.yml up -d postgres
```

3. Run backend migrations:

```bash
cd backend
alembic upgrade head
```

4. Start the backend:

```bash
cd backend
uvicorn app.main:app --reload
```

5. Start the frontend:

```bash
cd frontend
npm run dev
```

Backend health check:

```text
http://localhost:8000/api/v1/status/health
```

Frontend shell:

```text
http://localhost:5173
```

## Scope

Sprint 0 intentionally does not implement authentication, file upload, parsing, retrieval, LLM calls, or MCP tools.

