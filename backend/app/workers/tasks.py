import asyncio
import concurrent.futures
import time
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event, verify_audit_chain
from app.core.config import get_settings
from app.core.database import create_engine_and_sessionmaker, init_db
from app.core.telemetry import (
    compute_lock_risk_score,
    record_worker_run,
    update_audit_chain_gauges,
    update_lock_pool_gauges,
    update_reliability_gauges,
    update_slow_query_gauges,
)
from app.diagnostics.models import ConnectionPoolMetric, LockSession
from app.query_tuning.models import SlowQueryRecord
from app.query_tuning.router import _infer_index_recommendation
from app.reliability.models import BackupDrill, MaintenanceAction
from app.workers.celery_app import celery_app


def _run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    """Execute an async coroutine safely from either sync workers or an active event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


async def _run_with_session(
    database_url: str | None,
    runner: Callable[[AsyncSession], Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    """Open a scoped async SQLAlchemy session against the configured database URL."""
    resolved_url = database_url or get_settings().database_url
    engine, session_factory = create_engine_and_sessionmaker(resolved_url)
    try:
        await init_db(engine)
        async with session_factory() as session:
            return await runner(session)
    finally:
        await engine.dispose()


async def run_slow_query_explain_sweep(
    db: AsyncSession,
    *,
    actor: str = "celery-beat:slow_query_explain_sweep",
    regression_threshold_ms: float = 250.0,
) -> dict[str, Any]:
    """Scan profiled slow queries for EXPLAIN Seq Scan regressions and missing indexes."""
    started = time.perf_counter()
    try:
        rows = (
            (
                await db.execute(
                    select(SlowQueryRecord).order_by(SlowQueryRecord.mean_exec_ms.desc())
                )
            )
            .scalars()
            .all()
        )
        regressions: list[str] = []
        missing_indexes = 0
        refreshed_recommendations = 0

        for row in rows:
            is_seq_scan = "seq scan" in row.explain_plan.lower() or row.scan_type == "Seq Scan"
            if row.mean_exec_ms >= regression_threshold_ms and is_seq_scan:
                regressions.append(row.fingerprint)
            if row.status != "accepted":
                missing_indexes += 1
            if not row.recommended_index_sql.strip():
                scan_type, rec_sql, speedup = _infer_index_recommendation(
                    row.table_name, row.sql_text, row.explain_plan
                )
                row.scan_type = scan_type
                row.recommended_index_sql = rec_sql
                row.estimated_speedup_pct = speedup
                refreshed_recommendations += 1

        max_exec_ms = max((r.mean_exec_ms for r in rows), default=0.0)
        update_slow_query_gauges(total=len(rows), max_exec_ms=max_exec_ms)

        result = {
            "task_key": "slow_query_explain_sweep",
            "status": "ok",
            "total_queries": len(rows),
            "regression_count": len(regressions),
            "missing_index_count": missing_indexes,
            "refreshed_recommendations": refreshed_recommendations,
            "max_mean_exec_ms": round(max_exec_ms, 2),
            "checked_at": datetime.now(UTC).isoformat(),
        }
        await record_audit_event(
            db,
            actor=actor,
            action="worker_slow_query_explain_sweep",
            entity_type="worker_sweep",
            entity_id="slow_query_explain_sweep",
            summary=(
                f"Scanned {len(rows)} queries: {len(regressions)} EXPLAIN regressions, "
                f"{missing_indexes} pending index recommendations."
            ),
            metadata=result,
        )
        await db.commit()
        record_worker_run("slow_query_explain_sweep", "success", time.perf_counter() - started)
        return result
    except Exception:
        record_worker_run("slow_query_explain_sweep", "error", time.perf_counter() - started)
        raise


async def run_lock_pool_health_check(
    db: AsyncSession,
    *,
    actor: str = "celery-beat:lock_pool_health_check",
) -> dict[str, Any]:
    """Evaluate active blocking locks, idle-in-transaction holders, and pool saturation."""
    started = time.perf_counter()
    try:
        locks = (await db.execute(select(LockSession))).scalars().all()
        pools = (await db.execute(select(ConnectionPoolMetric))).scalars().all()

        blocking_sessions = sum(
            1
            for lock in locks
            if lock.status == "blocking" or "idle in transaction" in lock.state.lower()
        )
        max_wait_seconds = max((lock.wait_seconds for lock in locks), default=0.0)

        saturated_pools = 0
        for pool in pools:
            if pool.utilization_pct >= 90.0:
                pool.saturation_status = "critical"
                saturated_pools += 1
            elif pool.utilization_pct >= 80.0:
                pool.saturation_status = "warning"
                saturated_pools += 1
            else:
                pool.saturation_status = "healthy"

        peak_pool = max((p.utilization_pct for p in pools), default=0.0)
        lock_risk_score = compute_lock_risk_score(
            active_locks=len(locks),
            blocking_sessions=blocking_sessions,
            max_wait_seconds=max_wait_seconds,
            peak_pool_utilization_pct=peak_pool,
        )
        risk_level = (
            "critical"
            if lock_risk_score >= 70.0
            else "warning"
            if lock_risk_score >= 35.0
            else "healthy"
        )

        update_lock_pool_gauges(
            active_locks=len(locks),
            blocking_sessions=blocking_sessions,
            peak_pool_utilization_pct=peak_pool,
            lock_risk_score=lock_risk_score,
        )

        result = {
            "task_key": "lock_pool_health_check",
            "status": "ok",
            "active_locks": len(locks),
            "blocking_sessions": blocking_sessions,
            "max_wait_seconds": round(max_wait_seconds, 2),
            "saturated_pools": saturated_pools,
            "peak_pool_utilization_pct": round(peak_pool, 2),
            "lock_risk_score": lock_risk_score,
            "lock_risk_level": risk_level,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        await record_audit_event(
            db,
            actor=actor,
            action="worker_lock_pool_health_check",
            entity_type="worker_sweep",
            entity_id="lock_pool_health_check",
            summary=(
                f"Checked {len(locks)} lock sessions ({blocking_sessions} blocking) and "
                f"{len(pools)} pools (peak {round(peak_pool, 1)}%, risk={risk_level})."
            ),
            metadata=result,
        )
        await db.commit()
        record_worker_run("lock_pool_health_check", "success", time.perf_counter() - started)
        return result
    except Exception:
        record_worker_run("lock_pool_health_check", "error", time.perf_counter() - started)
        raise


async def run_wal_bloat_reliability_sweep(
    db: AsyncSession,
    *,
    actor: str = "celery-beat:wal_bloat_reliability_sweep",
    bloat_warning_pct: float = 30.0,
) -> dict[str, Any]:
    """Sweep WAL replication lag, restore-drill posture, and table-bloat forecasts."""
    started = time.perf_counter()
    try:
        drills = (await db.execute(select(BackupDrill))).scalars().all()
        pending_hitl = (
            await db.execute(
                select(func.count())
                .select_from(MaintenanceAction)
                .where(MaintenanceAction.status == "pending_approval")
            )
        ).scalar_one()

        rpo_breaches = sum(1 for d in drills if d.wal_lag_seconds > float(d.rpo_target_seconds))
        failed_drills = sum(1 for d in drills if d.restore_drill_status.lower() != "passed")
        high_bloat_clusters = sum(
            1
            for d in drills
            if d.bloat_pct >= bloat_warning_pct or d.projected_days_to_80pct <= 30
        )
        max_wal_lag = max((d.wal_lag_seconds for d in drills), default=0.0)
        max_bloat = max((d.bloat_pct for d in drills), default=0.0)

        update_reliability_gauges(
            wal_lag_seconds=max_wal_lag,
            bloat_pct=max_bloat,
            pending_hitl=pending_hitl,
        )

        result = {
            "task_key": "wal_bloat_reliability_sweep",
            "status": "ok",
            "clusters_checked": len(drills),
            "rpo_breaches": rpo_breaches,
            "failed_drills": failed_drills,
            "high_bloat_clusters": high_bloat_clusters,
            "max_wal_lag_seconds": round(max_wal_lag, 2),
            "max_bloat_pct": round(max_bloat, 2),
            "pending_hitl_actions": pending_hitl,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        await record_audit_event(
            db,
            actor=actor,
            action="worker_wal_bloat_reliability_sweep",
            entity_type="worker_sweep",
            entity_id="wal_bloat_reliability_sweep",
            summary=(
                f"Checked {len(drills)} clusters: max WAL lag {round(max_wal_lag, 2)}s, "
                f"max bloat {round(max_bloat, 1)}%, {rpo_breaches} RPO breaches."
            ),
            metadata=result,
        )
        await db.commit()
        record_worker_run("wal_bloat_reliability_sweep", "success", time.perf_counter() - started)
        return result
    except Exception:
        record_worker_run("wal_bloat_reliability_sweep", "error", time.perf_counter() - started)
        raise


async def run_audit_chain_integrity_verify(
    db: AsyncSession,
    *,
    actor: str = "celery-beat:audit_chain_integrity_verify",
) -> dict[str, Any]:
    """Verify end-to-end SHA-256 audit hash-chain integrity and update live gauge."""
    started = time.perf_counter()
    try:
        verification = await verify_audit_chain(db)
        is_valid = bool(verification["valid"])
        total_entries = int(verification["total_entries"])
        update_audit_chain_gauges(valid=is_valid, total_entries=total_entries)

        result = {
            "task_key": "audit_chain_integrity_verify",
            "status": "ok" if is_valid else "tampered",
            "valid": is_valid,
            "total_entries": total_entries,
            "latest_hash": verification["latest_hash"],
            "broken_at_sequence": verification["broken_at_sequence"],
            "verified_by": actor,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        record_worker_run(
            "audit_chain_integrity_verify",
            "success" if is_valid else "tampered",
            time.perf_counter() - started,
        )
        return result
    except Exception:
        record_worker_run("audit_chain_integrity_verify", "error", time.perf_counter() - started)
        raise


@celery_app.task(name="ai_dba.workers.slow_query_explain_sweep")
def slow_query_explain_sweep(
    database_url: str | None = None,
    actor: str = "celery-beat:slow_query_explain_sweep",
) -> dict[str, Any]:
    """Celery task: slow-query EXPLAIN regression and missing-index sweep."""
    return _run_async(
        _run_with_session(
            database_url,
            lambda db: run_slow_query_explain_sweep(db, actor=actor),
        )
    )


@celery_app.task(name="ai_dba.workers.lock_pool_health_check")
def lock_pool_health_check(
    database_url: str | None = None,
    actor: str = "celery-beat:lock_pool_health_check",
) -> dict[str, Any]:
    """Celery task: blocking-lock and connection-pool saturation health check."""
    return _run_async(
        _run_with_session(
            database_url,
            lambda db: run_lock_pool_health_check(db, actor=actor),
        )
    )


@celery_app.task(name="ai_dba.workers.wal_bloat_reliability_sweep")
def wal_bloat_reliability_sweep(
    database_url: str | None = None,
    actor: str = "celery-beat:wal_bloat_reliability_sweep",
) -> dict[str, Any]:
    """Celery task: WAL replication lag, restore-drill, and table-bloat reliability sweep."""
    return _run_async(
        _run_with_session(
            database_url,
            lambda db: run_wal_bloat_reliability_sweep(db, actor=actor),
        )
    )


@celery_app.task(name="ai_dba.workers.audit_chain_integrity_verify")
def audit_chain_integrity_verify(
    database_url: str | None = None,
    actor: str = "celery-beat:audit_chain_integrity_verify",
) -> dict[str, Any]:
    """Celery task: SHA-256 audit-chain integrity verification."""
    return _run_async(
        _run_with_session(
            database_url,
            lambda db: run_audit_chain_integrity_verify(db, actor=actor),
        )
    )


@dataclass(frozen=True)
class RegisteredWorkerTask:
    """Binding between a schedule key, its Celery task, and its inline async runner."""

    task_key: str
    celery_task: Any
    inline_runner: Callable[..., Awaitable[dict[str, Any]]]


TASK_REGISTRY: dict[str, RegisteredWorkerTask] = {
    "slow_query_explain_sweep": RegisteredWorkerTask(
        task_key="slow_query_explain_sweep",
        celery_task=slow_query_explain_sweep,
        inline_runner=run_slow_query_explain_sweep,
    ),
    "lock_pool_health_check": RegisteredWorkerTask(
        task_key="lock_pool_health_check",
        celery_task=lock_pool_health_check,
        inline_runner=run_lock_pool_health_check,
    ),
    "wal_bloat_reliability_sweep": RegisteredWorkerTask(
        task_key="wal_bloat_reliability_sweep",
        celery_task=wal_bloat_reliability_sweep,
        inline_runner=run_wal_bloat_reliability_sweep,
    ),
    "audit_chain_integrity_verify": RegisteredWorkerTask(
        task_key="audit_chain_integrity_verify",
        celery_task=audit_chain_integrity_verify,
        inline_runner=run_audit_chain_integrity_verify,
    ),
}
