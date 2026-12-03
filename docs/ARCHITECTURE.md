# AI Database Administrator — Architecture Blueprint

## Overview

Open-source, self-hosted AI database administration platform for slow-query and index tuning, schema migration risk checks, lock and connection diagnostics, replication and backup verification, and storage bloat forecasting.

This starter repository establishes the production baseline (typed configuration, security headers, health endpoints, CI checks, and Docker Compose topology) so domain features can be implemented cleanly without re-scaffolding infrastructure.

## Planned Domain Modules (`backend/app/`)

- `query_tuning/` — Query plan analyzer, hot-query aggregator, and index advisor
- `migrations/` — DDL safety scanner, lock-risk classifier, and rollout check gates
- `diagnostics/` — Lock graph inspector, connection-pool monitor, and vacuum health checks
- `reliability/` — Replication lag verifier, backup restore-test tracker, and storage forecaster

## Security & Operational Invariants

1. **Fail-Fast Production Validation:** `validate_production_security()` refuses startup in `APP_ENV=production` if default dev secrets or wildcard CORS origins remain active.
2. **Cloud PII Redaction:** Outbound cloud LLM adapters run PII scrubbing when `LLM_REDACT_PII_FOR_CLOUD=true`.
3. **Human-in-the-Loop Approvals:** High-impact external writes (emails, accounting entries, identity changes, record merges) require explicit review states and immutable audit trails.
4. **Non-Root Containers:** Both the FastAPI API image and Nginx frontend image run as non-root users with `/api/v1/health/live` and `/api/v1/health/ready` probes.
