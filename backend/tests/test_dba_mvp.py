from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.pii import redact_pii
from app.main import create_app


@asynccontextmanager
async def _client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    db_file = tmp_path / "ai_dba_test.db"
    cfg = Settings(
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        auto_seed_demo_data=True,
    )
    app = create_app(cfg)
    transport = ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield client


async def test_dba_seeded_dashboard_and_query_tuning(tmp_path: Path) -> None:
    async with _client(tmp_path) as client:
        summary = await client.get("/api/v1/dashboard/summary")
        assert summary.status_code == 200
        data = summary.json()
        assert data["slow_queries_count"] == 2
        assert data["flagged_migrations"] == 1
        assert data["pending_hitl_actions"] == 2

        res = await client.post(
            "/api/v1/query-tuning/analyze",
            json={
                "table_name": "payments",
                "sql_text": (
                    "SELECT id FROM payments WHERE account_id = $1 AND status = 'settled';"
                ),
                "explain_plan": "Seq Scan on payments (cost=0.00..8200.00 rows=42000)",
                "mean_exec_ms": 490.5,
                "calls": 950,
            },
        )
        assert res.status_code == 201
        created = res.json()
        assert "CREATE INDEX CONCURRENTLY" in created["recommended_index_sql"]
        assert "account_id" in created["recommended_index_sql"]

        acc = await client.post(f"/api/v1/query-tuning/{created['id']}/accept")
        assert acc.status_code == 200
        assert acc.json()["status"] == "accepted"


async def test_dba_ddl_linter_hitl_gate_and_audit_chain(tmp_path: Path) -> None:
    async with _client(tmp_path) as client:
        lint = await client.post(
            "/api/v1/migrations/lint",
            json={
                "migration_name": "20261206_add_idx.sql",
                "ddl_sql": "CREATE INDEX idx_users_org ON users (org_id);",
            },
        )
        assert lint.status_code == 201
        lint_data = lint.json()
        assert lint_data["risk_level"] == "high"
        assert "CONCURRENTLY" in lint_data["safe_rewrite"]

        actions = (await client.get("/api/v1/reliability/actions")).json()
        pending_id = actions[0]["id"]

        blocked = await client.post(f"/api/v1/reliability/actions/{pending_id}/execute")
        assert blocked.status_code == 409

        approved = await client.post(
            f"/api/v1/reliability/actions/{pending_id}/approve",
            json={"approved_by": "Lead DBA"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"

        executed = await client.post(f"/api/v1/reliability/actions/{pending_id}/execute")
        assert executed.status_code == 200
        assert executed.json()["status"] == "executed"

        verify = (await client.get("/api/v1/audit/verify")).json()
        assert verify["valid"] is True
        assert verify["total_entries"] >= 4


def test_dba_pii_and_dsn_redaction() -> None:
    sample = (
        "postgres://admin:SuperSecret99@prod-db.internal:5432/app "
        "owner=alice@example.com phone=555-234-5678 ssn=123-45-6789"
    )
    res = redact_pii(sample)
    assert res.redactions_count == 4
    assert "SuperSecret99" not in res.redacted_text
    assert "[REDACTED_DSN]" in res.redacted_text
    assert "[REDACTED_EMAIL]" in res.redacted_text
    assert "[REDACTED_SSN]" in res.redacted_text


async def test_dba_v11_pg_stat_import_dedup_and_readonly_probe(tmp_path: Path) -> None:
    async with _client(tmp_path) as client:
        entries = [
            {
                "query": (
                    "SELECT id FROM subscriptions WHERE customer_id = $1 AND active = true;"
                ),
                "table_name": "subscriptions",
                "mean_exec_ms": 385.2,
                "calls": 420,
            }
        ]
        first = await client.post(
            "/api/v1/query-tuning/pg-stat-statements/import",
            json={"entries": entries},
        )
        assert first.status_code == 201
        assert first.json()["imported"] == 1
        assert first.json()["skipped_duplicates"] == 0
        assert "CREATE INDEX CONCURRENTLY" in first.json()["records"][0]["recommended_index_sql"]

        dup = await client.post(
            "/api/v1/query-tuning/pg-stat-statements/import",
            json={"entries": entries},
        )
        assert dup.status_code == 201
        assert dup.json()["imported"] == 0
        assert dup.json()["skipped_duplicates"] == 1

        unsafe = await client.post(
            "/api/v1/query-tuning/pg-stat-statements/probe",
            json={
                "dsn": "postgresql://readonly@localhost:5432/app",
                "dry_run": True,
                "query_sql": "DROP TABLE invoices;",
            },
        )
        assert unsafe.status_code == 400
        assert "Only SELECT" in unsafe.json()["detail"]

        probe = await client.post(
            "/api/v1/query-tuning/pg-stat-statements/probe",
            json={"dsn": "postgresql://readonly@localhost:5432/app", "dry_run": True},
        )
        assert probe.status_code == 200
        assert probe.json()["mode"] == "dry_run"
        assert probe.json()["imported"] == 2
