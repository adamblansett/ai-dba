from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.core.config import Settings
from app.main import create_app
from app.workers.celery_app import BEAT_SCHEDULE_SPECS, celery_app
from app.workers.tasks import (
    audit_chain_integrity_verify,
    lock_pool_health_check,
    slow_query_explain_sweep,
    wal_bloat_reliability_sweep,
)


@asynccontextmanager
async def _app_client(
    tmp_path: Path,
    *,
    db_name: str = "ai_dba_v12.db",
    rate_limit_requests_per_minute: int = 120,
) -> AsyncIterator[tuple[FastAPI, AsyncClient, str]]:
    db_file = tmp_path / db_name
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    cfg = Settings(
        app_env="test",
        database_url=db_url,
        auto_seed_demo_data=True,
        celery_task_always_eager=True,
        rate_limit_enabled=True,
        rate_limit_requests_per_minute=rate_limit_requests_per_minute,
    )
    app = create_app(cfg)
    transport = ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield app, client, db_url


async def test_all_four_celery_tasks_offline_eager_dispatch(tmp_path: Path) -> None:
    prev_eager = celery_app.conf.task_always_eager
    celery_app.conf.task_always_eager = True
    try:
        async with _app_client(tmp_path, db_name="celery_eager.db") as (_app, _client, db_url):
            assert len(BEAT_SCHEDULE_SPECS) == 4
            assert set(celery_app.conf.beat_schedule.keys()) == {
                "slow_query_explain_sweep",
                "lock_pool_health_check",
                "wal_bloat_reliability_sweep",
                "audit_chain_integrity_verify",
            }

            sq_res = slow_query_explain_sweep.apply(kwargs={"database_url": db_url}).get()
            assert sq_res["task_key"] == "slow_query_explain_sweep"
            assert sq_res["status"] == "ok"
            assert sq_res["total_queries"] == 2
            assert sq_res["regression_count"] == 2
            assert sq_res["missing_index_count"] == 2
            assert sq_res["max_mean_exec_ms"] >= 800.0

            lock_res = lock_pool_health_check.apply(kwargs={"database_url": db_url}).get()
            assert lock_res["task_key"] == "lock_pool_health_check"
            assert lock_res["status"] == "ok"
            assert lock_res["active_locks"] == 2
            assert lock_res["blocking_sessions"] >= 1
            assert lock_res["saturated_pools"] == 1
            assert lock_res["peak_pool_utilization_pct"] == 88.0
            assert lock_res["lock_risk_score"] > 0

            wal_res = wal_bloat_reliability_sweep.apply(kwargs={"database_url": db_url}).get()
            assert wal_res["task_key"] == "wal_bloat_reliability_sweep"
            assert wal_res["status"] == "ok"
            assert wal_res["clusters_checked"] == 1
            assert wal_res["rpo_breaches"] == 0
            assert wal_res["high_bloat_clusters"] == 1
            assert wal_res["pending_hitl_actions"] == 2

            audit_res = audit_chain_integrity_verify.apply(kwargs={"database_url": db_url}).get()
            assert audit_res["task_key"] == "audit_chain_integrity_verify"
            assert audit_res["status"] == "ok"
            assert audit_res["valid"] is True
            assert audit_res["total_entries"] >= 4
            assert audit_res["broken_at_sequence"] is None
    finally:
        celery_app.conf.task_always_eager = prev_eager


async def test_worker_api_schedules_rbac_and_eager_inline_runs(tmp_path: Path) -> None:
    async with _app_client(tmp_path, db_name="worker_api.db") as (_app, client, _db_url):
        schedules_res = await client.get("/api/v1/workers/schedules")
        assert schedules_res.status_code == 200
        schedules = schedules_res.json()
        assert len(schedules) == 4
        keys = {item["task_key"] for item in schedules}
        assert keys == {
            "slow_query_explain_sweep",
            "lock_pool_health_check",
            "wal_bloat_reliability_sweep",
            "audit_chain_integrity_verify",
        }
        assert all(item["eager_mode"] is True for item in schedules)

        # Missing role header -> 401
        no_auth = await client.post("/api/v1/workers/tasks/slow_query_explain_sweep/run")
        assert no_auth.status_code == 401

        # Insufficient role -> 403
        viewer = await client.post(
            "/api/v1/workers/tasks/slow_query_explain_sweep/run",
            headers={"X-User-Role": "viewer"},
        )
        assert viewer.status_code == 403

        # Unknown task key -> 404
        unknown = await client.post(
            "/api/v1/workers/tasks/nonexistent_sweep/run",
            headers={"X-User-Role": "dba"},
        )
        assert unknown.status_code == 404

        # Authorized eager run -> 200
        eager_run = await client.post(
            "/api/v1/workers/tasks/lock_pool_health_check/run",
            headers={"X-User-Role": "dba", "X-Actor": "oncall-dba"},
        )
        assert eager_run.status_code == 200
        eager_data = eager_run.json()
        assert eager_data["task_key"] == "lock_pool_health_check"
        assert eager_data["dispatch_mode"] == "eager"
        assert eager_data["status"] == "completed"
        assert eager_data["triggered_by"] == "oncall-dba"
        assert eager_data["result"]["blocking_sessions"] >= 1

        # Authorized inline run -> 200
        inline_run = await client.post(
            "/api/v1/workers/tasks/wal_bloat_reliability_sweep/run",
            headers={"X-User-Role": "admin"},
            json={"inline": True},
        )
        assert inline_run.status_code == 200
        inline_data = inline_run.json()
        assert inline_data["dispatch_mode"] == "inline"
        assert inline_data["status"] == "completed"
        assert inline_data["result"]["clusters_checked"] == 1


async def test_prometheus_metrics_hitl_counters_and_live_tamper_gauge(tmp_path: Path) -> None:
    async with _app_client(tmp_path, db_name="metrics_tamper.db") as (app, client, db_url):
        # Trigger HTTP traffic, HITL 409 block, approval, execution, and worker run
        actions = (await client.get("/api/v1/reliability/actions")).json()
        action_id = actions[0]["id"]

        blocked = await client.post(f"/api/v1/reliability/actions/{action_id}/execute")
        assert blocked.status_code == 409

        approved = await client.post(
            f"/api/v1/reliability/actions/{action_id}/approve",
            json={"approved_by": "Principal DBA"},
        )
        assert approved.status_code == 200

        executed = await client.post(f"/api/v1/reliability/actions/{action_id}/execute")
        assert executed.status_code == 200

        worker_res = await client.post(
            "/api/v1/workers/tasks/slow_query_explain_sweep/run",
            headers={"X-User-Role": "dba"},
        )
        assert worker_res.status_code == 200

        metrics_res = await client.get("/metrics")
        assert metrics_res.status_code == 200
        assert metrics_res.headers["content-type"].startswith("text/plain; version=0.0.4")
        body = metrics_res.text

        assert "ai_dba_http_requests_total" in body
        assert "ai_dba_http_request_duration_seconds_bucket" in body
        assert "ai_dba_slow_queries_total 2.0" in body
        assert "ai_dba_lock_risk_score" in body
        assert "ai_dba_hitl_gate_blocked_total" in body
        assert "ai_dba_hitl_actions_approved_total" in body
        assert "ai_dba_hitl_actions_executed_total" in body
        assert 'ai_dba_worker_runs_total{status="success",task_key="slow_query_explain_sweep"}' in (
            body
        )
        assert "ai_dba_audit_chain_valid 1.0" in body

        # Simulate out-of-band DB tampering on the audit ledger
        async with app.state.session_factory() as session:
            await session.execute(
                text(
                    "UPDATE audit_logs SET summary = 'TAMPERED RECORD' WHERE sequence_num = 1"
                )
            )
            await session.commit()

        # Live /metrics scrape must immediately flip audit-chain gauge to 0.0
        tampered_metrics = await client.get("/metrics")
        assert tampered_metrics.status_code == 200
        assert "ai_dba_audit_chain_valid 0.0" in tampered_metrics.text

        # Celery audit integrity task must also detect the exact broken sequence
        verify_task = audit_chain_integrity_verify.apply(kwargs={"database_url": db_url}).get()
        assert verify_task["valid"] is False
        assert verify_task["status"] == "tampered"
        assert verify_task["broken_at_sequence"] == 1


async def test_metrics_endpoint_is_exempt_from_rate_limiting(tmp_path: Path) -> None:
    async with _app_client(
        tmp_path,
        db_name="rate_limit_exempt.db",
        rate_limit_requests_per_minute=2,
    ) as (_app, client, _db_url):
        first = await client.get("/api/v1/dashboard/summary")
        second = await client.get("/api/v1/dashboard/summary")
        third = await client.get("/api/v1/dashboard/summary")
        assert first.status_code == 200
        assert second.status_code == 200
        assert third.status_code == 429
        assert "Rate limit exceeded" in third.json()["detail"]

        # /metrics remains exempt even while API rate limit bucket is saturated
        for _ in range(4):
            metrics_res = await client.get("/metrics")
            assert metrics_res.status_code == 200
            assert "ai_dba_audit_chain_valid" in metrics_res.text
