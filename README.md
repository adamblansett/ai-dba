# AI Database Administrator

> Open-source, self-hosted AI database administration platform for slow-query and index tuning, schema migration risk checks, lock and connection diagnostics, replication and backup verification, and storage bloat forecasting.

**Roadmap Stage:** Phase 3 — Engineering, Security, Customer & Operational Specialists · **Status:** MVP Workbench Released (`v1.1.0`)
**Live Interactive Demo:** [https://ai-dba-demo-1005743011736.us-central1.run.app](https://ai-dba-demo-1005743011736.us-central1.run.app) *(seeded PostgreSQL tuning, DDL linting, and HTTP 409 HITL demo in offline `mock` mode)*

## Core Capabilities

- **Slow-Query & Index Tuning (`/api/v1/query-tuning`):** Profiles `pg_stat_statements` and `EXPLAIN ANALYZE` plans to generate non-destructive `CREATE INDEX CONCURRENTLY` recommendations with estimated speedup and acceptance workflow.
- **Static DDL Migration Linter (`/api/v1/migrations`):** Detects missing `CONCURRENTLY`, `DROP` hazards, `ADD COLUMN ... NOT NULL` table rewrites, and `ALTER COLUMN TYPE` locks, generating expand-contract rewrites.
- **Lock & Connection Diagnostics (`/api/v1/diagnostics`):** Surfaces blocking trees, idle-in-transaction holders, and connection-pool saturation alerts.
- **Replication, Bloat & HITL Gate (`/api/v1/reliability`):** Tracks WAL lag, restore drills, and table bloat projections, enforcing an explicit HTTP `409 Conflict` Human-in-the-Loop (HITL) approval gate before executing mutating maintenance commands (`pg_terminate_backend`, `REINDEX CONCURRENTLY`).
- **Cryptographic Audit Trail & Local-First Privacy (`/api/v1/audit`):** SHA-256 hash-chained audit ledger with chain verification plus deterministic DSN/PII scrubbing (`redact_pii`) prior to cloud fallback.

## Architecture & Engineering Standards

- **Backend (`backend/`):** Python 3.12+, FastAPI, SQLAlchemy async ORM (`aiosqlite` / PostgreSQL), Pydantic v2, security-header middleware, and versioned `/api/v1/*` endpoints.
- **Frontend (`frontend/`):** React 18, TypeScript, Vite, Tailwind CSS multi-tab operational workbench with Vitest + Testing Library unit tests.
- **Privacy & AI Guardrails:** Offline deterministic `mock` mode, local-first Ollama support, and cloud Gemini fallback with PII/DSN redaction enabled by default.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the domain module plan.

## Quickstart

### Backend (Local Dev & Tests)

```bash
cd backend
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

Verify lint, types, and tests:

```bash
ruff check app tests
mypy app
pytest -v
```

### Frontend (Local Dev & Tests)

```bash
cd frontend
npm ci
npm run dev
```

Verify typecheck, unit tests, and production bundle:

```bash
npx tsc --noEmit
npm run test
npm run build
```

### Docker Compose

```bash
docker compose up --build
```

- Frontend UI: `http://localhost:3000`
- Backend API & OpenAPI Docs: `http://localhost:8000/docs`

---

## License

Licensed under the [MIT License](LICENSE).
