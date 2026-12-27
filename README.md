# AI Database Administrator

> Open-source, self-hosted AI database administration platform for slow-query and index tuning, schema migration risk checks, lock and connection diagnostics, replication and backup verification, and storage bloat forecasting.

**Roadmap Stage:** Phase 3 — Engineering, Security, Customer & Operational Specialists · **Status:** Production Hardened (`v1.2.0`)

## Core Capabilities

- **Slow-Query & Index Tuning (`/api/v1/query-tuning`):** Profiles `pg_stat_statements` and `EXPLAIN ANALYZE` plans to generate non-destructive `CREATE INDEX CONCURRENTLY` recommendations with estimated speedup and acceptance workflow.
- **Static DDL Migration Linter (`/api/v1/migrations`):** Detects missing `CONCURRENTLY`, `DROP` hazards, `ADD COLUMN ... NOT NULL` table rewrites, and `ALTER COLUMN TYPE` locks, generating expand-contract rewrites.
- **Lock & Connection Diagnostics (`/api/v1/diagnostics`):** Surfaces blocking trees, idle-in-transaction holders, and connection-pool saturation alerts.
- **Replication, Bloat & HITL Gate (`/api/v1/reliability`):** Tracks WAL lag, restore drills, and table bloat projections, enforcing an explicit HTTP `409 Conflict` Human-in-the-Loop (HITL) approval gate before executing mutating maintenance commands (`pg_terminate_backend`, `REINDEX CONCURRENTLY`).
- **Celery Beat Scheduled Sweeps (`/api/v1/workers`):** Automated periodic sweeps for slow-query `EXPLAIN` regressions, blocking-lock & pool saturation health checks, WAL / table-bloat reliability checks, and SHA-256 audit-chain integrity verification, with RBAC-protected on-demand execution (`POST /api/v1/workers/tasks/{task_key}/run`) and offline eager mode.
- **Prometheus Telemetry (`/metrics`):** Rate-limit-exempt Prometheus 0.0.4 exposition endpoint exposing HTTP request latency/counts, slow-query & lock-risk gauges, HITL approval/409-block counters, worker run counters, and a live SHA-256 audit-chain tamper-detection gauge.
- **Cryptographic Audit Trail & Local-First Privacy (`/api/v1/audit`):** SHA-256 hash-chained audit ledger with chain verification plus deterministic DSN/PII scrubbing (`redact_pii`) prior to cloud fallback.

## Architecture & Engineering Standards

- **Backend (`backend/`):** Python 3.12+, FastAPI, SQLAlchemy async ORM (`aiosqlite` / PostgreSQL), Celery Beat + Redis workers, Prometheus telemetry, Pydantic v2, security-header & rate-limit middleware, and versioned `/api/v1/*` endpoints.
- **Frontend (`frontend/`):** React 18, TypeScript, Vite, Tailwind CSS multi-tab operational workbench with Vitest + Testing Library unit tests and Chromium Playwright E2E tests.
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

Verify typecheck, unit tests, production bundle, and Playwright E2E suite:

```bash
npx tsc --noEmit
npm run test
npm run build
npx playwright install chromium
npm run test:e2e
```

### Docker Compose

```bash
docker compose up --build
```

- Frontend UI: `http://localhost:3000`
- Backend API & OpenAPI Docs: `http://localhost:8000/docs`
- Prometheus Metrics: `http://localhost:8000/metrics`
- Background Workers: `celery-worker` & `celery-beat` (Redis broker)

---

## License

Licensed under the [MIT License](LICENSE).
