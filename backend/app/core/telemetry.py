import re
import time
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.audit import verify_audit_chain
from app.diagnostics.models import ConnectionPoolMetric, LockSession
from app.migrations.models import MigrationCheck
from app.query_tuning.models import SlowQueryRecord
from app.reliability.models import BackupDrill, MaintenanceAction

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

_UUID_SEGMENT_RE = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)"
)
_NUMERIC_SEGMENT_RE = re.compile(r"/\d+(?=/|$)")

METRICS_REGISTRY = CollectorRegistry()

HTTP_REQUESTS_TOTAL = Counter(
    "ai_dba_http_requests_total",
    "Total HTTP requests handled by the AI DBA API.",
    labelnames=("method", "path", "status"),
    registry=METRICS_REGISTRY,
)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "ai_dba_http_request_duration_seconds",
    "HTTP request latency in seconds for the AI DBA API.",
    labelnames=("method", "path"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    registry=METRICS_REGISTRY,
)

SLOW_QUERIES_TOTAL = Gauge(
    "ai_dba_slow_queries_total",
    "Current count of profiled slow query records.",
    registry=METRICS_REGISTRY,
)
SLOW_QUERIES_MAX_EXEC_MS = Gauge(
    "ai_dba_slow_queries_max_exec_ms",
    "Maximum mean execution time (ms) among profiled slow queries.",
    registry=METRICS_REGISTRY,
)
FLAGGED_MIGRATIONS_TOTAL = Gauge(
    "ai_dba_flagged_migrations_total",
    "Current count of flagged high-risk DDL migrations.",
    registry=METRICS_REGISTRY,
)
ACTIVE_LOCK_WAITS = Gauge(
    "ai_dba_active_lock_waits",
    "Current count of active or waiting lock sessions.",
    registry=METRICS_REGISTRY,
)
BLOCKING_LOCK_SESSIONS = Gauge(
    "ai_dba_blocking_lock_sessions",
    "Current count of blocking or idle-in-transaction lock holders.",
    registry=METRICS_REGISTRY,
)
LOCK_RISK_SCORE = Gauge(
    "ai_dba_lock_risk_score",
    "Composite lock contention and pool saturation risk score (0-100).",
    registry=METRICS_REGISTRY,
)
POOL_PEAK_UTILIZATION_PCT = Gauge(
    "ai_dba_pool_peak_utilization_pct",
    "Peak connection pool utilization percentage.",
    registry=METRICS_REGISTRY,
)
WAL_LAG_SECONDS = Gauge(
    "ai_dba_wal_lag_seconds",
    "Peak WAL replication lag in seconds across monitored clusters.",
    registry=METRICS_REGISTRY,
)
TABLE_BLOAT_PCT = Gauge(
    "ai_dba_table_bloat_pct",
    "Peak table/index bloat percentage across monitored clusters.",
    registry=METRICS_REGISTRY,
)
HITL_ACTIONS_PENDING = Gauge(
    "ai_dba_hitl_actions_pending",
    "Number of mutating maintenance actions awaiting HITL approval.",
    registry=METRICS_REGISTRY,
)

HITL_ACTIONS_APPROVED_TOTAL = Counter(
    "ai_dba_hitl_actions_approved_total",
    "Total DBA maintenance actions approved via HITL workflow.",
    labelnames=("action_type",),
    registry=METRICS_REGISTRY,
)
HITL_ACTIONS_EXECUTED_TOTAL = Counter(
    "ai_dba_hitl_actions_executed_total",
    "Total approved DBA maintenance actions executed.",
    labelnames=("action_type",),
    registry=METRICS_REGISTRY,
)
HITL_GATE_BLOCKED_TOTAL = Counter(
    "ai_dba_hitl_gate_blocked_total",
    "Total unapproved maintenance execution attempts blocked with HTTP 409.",
    labelnames=("action_type",),
    registry=METRICS_REGISTRY,
)

WORKER_RUNS_TOTAL = Counter(
    "ai_dba_worker_runs_total",
    "Total scheduled or manual Celery worker sweep executions.",
    labelnames=("task_key", "status"),
    registry=METRICS_REGISTRY,
)
WORKER_RUN_DURATION_SECONDS = Histogram(
    "ai_dba_worker_run_duration_seconds",
    "Execution duration in seconds of Celery DBA worker sweeps.",
    labelnames=("task_key",),
    buckets=(0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0),
    registry=METRICS_REGISTRY,
)

AUDIT_CHAIN_VALID = Gauge(
    "ai_dba_audit_chain_valid",
    "Live SHA-256 audit hash-chain integrity indicator (1=valid, 0=tampered).",
    registry=METRICS_REGISTRY,
)
AUDIT_CHAIN_ENTRIES_TOTAL = Gauge(
    "ai_dba_audit_chain_entries_total",
    "Total immutable records currently present in the SHA-256 audit chain.",
    registry=METRICS_REGISTRY,
)


def normalize_metric_path(path: str) -> str:
    """Collapse high-cardinality UUID and numeric path segments for Prometheus labels."""
    normalized = _UUID_SEGMENT_RE.sub("/{id}", path)
    normalized = _NUMERIC_SEGMENT_RE.sub("/{id}", normalized)
    return normalized or "/"


def record_http_request(method: str, path: str, status_code: int, duration_seconds: float) -> None:
    """Record HTTP request count and latency observation."""
    label_path = normalize_metric_path(path)
    upper_method = method.upper()
    HTTP_REQUESTS_TOTAL.labels(
        method=upper_method,
        path=label_path,
        status=str(status_code),
    ).inc()
    HTTP_REQUEST_DURATION_SECONDS.labels(
        method=upper_method,
        path=label_path,
    ).observe(max(duration_seconds, 0.0))


def record_hitl_approval(action_type: str) -> None:
    """Increment the HITL maintenance action approval counter."""
    HITL_ACTIONS_APPROVED_TOTAL.labels(action_type=action_type).inc()


def record_hitl_execution(action_type: str) -> None:
    """Increment the HITL maintenance action execution counter."""
    HITL_ACTIONS_EXECUTED_TOTAL.labels(action_type=action_type).inc()


def record_hitl_blocked(action_type: str) -> None:
    """Increment the counter for unapproved maintenance attempts blocked by HTTP 409."""
    HITL_GATE_BLOCKED_TOTAL.labels(action_type=action_type).inc()


def record_worker_run(task_key: str, status: str, duration_seconds: float) -> None:
    """Increment worker execution counter and observe run duration."""
    WORKER_RUNS_TOTAL.labels(task_key=task_key, status=status).inc()
    WORKER_RUN_DURATION_SECONDS.labels(task_key=task_key).observe(max(duration_seconds, 0.0))


def compute_lock_risk_score(
    *,
    active_locks: int,
    blocking_sessions: int,
    max_wait_seconds: float,
    peak_pool_utilization_pct: float,
) -> float:
    """Compute a deterministic 0-100 lock contention and pool saturation risk score."""
    lock_component = min(active_locks * 8.0 + blocking_sessions * 18.0, 45.0)
    wait_component = min(max_wait_seconds * 0.2, 25.0)
    pool_component = max(peak_pool_utilization_pct - 60.0, 0.0) * 0.75
    return round(min(lock_component + wait_component + pool_component, 100.0), 2)


def update_slow_query_gauges(*, total: int, max_exec_ms: float) -> None:
    """Update slow-query Prometheus gauges."""
    SLOW_QUERIES_TOTAL.set(float(total))
    SLOW_QUERIES_MAX_EXEC_MS.set(round(max_exec_ms, 2))


def update_lock_pool_gauges(
    *,
    active_locks: int,
    blocking_sessions: int,
    peak_pool_utilization_pct: float,
    lock_risk_score: float,
) -> None:
    """Update lock contention and connection-pool Prometheus gauges."""
    ACTIVE_LOCK_WAITS.set(float(active_locks))
    BLOCKING_LOCK_SESSIONS.set(float(blocking_sessions))
    POOL_PEAK_UTILIZATION_PCT.set(round(peak_pool_utilization_pct, 2))
    LOCK_RISK_SCORE.set(round(lock_risk_score, 2))


def update_reliability_gauges(
    *, wal_lag_seconds: float, bloat_pct: float, pending_hitl: int
) -> None:
    """Update WAL lag, bloat, and pending HITL action gauges."""
    WAL_LAG_SECONDS.set(round(wal_lag_seconds, 2))
    TABLE_BLOAT_PCT.set(round(bloat_pct, 2))
    HITL_ACTIONS_PENDING.set(float(pending_hitl))


def update_audit_chain_gauges(*, valid: bool, total_entries: int) -> None:
    """Update live SHA-256 audit-chain integrity gauges."""
    AUDIT_CHAIN_VALID.set(1.0 if valid else 0.0)
    AUDIT_CHAIN_ENTRIES_TOTAL.set(float(total_entries))


async def refresh_live_metrics(db: AsyncSession) -> dict[str, Any]:
    """Query live operational state and SHA-256 audit integrity to refresh Prometheus gauges."""
    queries = (await db.execute(select(SlowQueryRecord))).scalars().all()
    max_exec_ms = max((q.mean_exec_ms for q in queries), default=0.0)
    update_slow_query_gauges(total=len(queries), max_exec_ms=max_exec_ms)

    flagged_migrations = (
        await db.execute(
            select(func.count())
            .select_from(MigrationCheck)
            .where(MigrationCheck.status == "flagged")
        )
    ).scalar_one()
    FLAGGED_MIGRATIONS_TOTAL.set(float(flagged_migrations))

    locks = (await db.execute(select(LockSession))).scalars().all()
    blocking_sessions = sum(
        1
        for lock in locks
        if lock.status == "blocking" or "idle in transaction" in lock.state.lower()
    )
    max_wait = max((lock.wait_seconds for lock in locks), default=0.0)

    pools = (await db.execute(select(ConnectionPoolMetric))).scalars().all()
    peak_pool = max((p.utilization_pct for p in pools), default=0.0)
    lock_risk = compute_lock_risk_score(
        active_locks=len(locks),
        blocking_sessions=blocking_sessions,
        max_wait_seconds=max_wait,
        peak_pool_utilization_pct=peak_pool,
    )
    update_lock_pool_gauges(
        active_locks=len(locks),
        blocking_sessions=blocking_sessions,
        peak_pool_utilization_pct=peak_pool,
        lock_risk_score=lock_risk,
    )

    drills = (await db.execute(select(BackupDrill))).scalars().all()
    wal_lag = max((d.wal_lag_seconds for d in drills), default=0.0)
    bloat = max((d.bloat_pct for d in drills), default=0.0)
    pending_hitl = (
        await db.execute(
            select(func.count())
            .select_from(MaintenanceAction)
            .where(MaintenanceAction.status == "pending_approval")
        )
    ).scalar_one()
    update_reliability_gauges(
        wal_lag_seconds=wal_lag,
        bloat_pct=bloat,
        pending_hitl=pending_hitl,
    )

    audit_status = await verify_audit_chain(db)
    update_audit_chain_gauges(
        valid=bool(audit_status["valid"]),
        total_entries=int(audit_status["total_entries"]),
    )

    return {
        "slow_queries_total": len(queries),
        "flagged_migrations_total": flagged_migrations,
        "lock_risk_score": lock_risk,
        "audit_chain_valid": bool(audit_status["valid"]),
        "audit_chain_entries_total": int(audit_status["total_entries"]),
    }


def render_prometheus_metrics() -> bytes:
    """Serialize all registered metrics in Prometheus 0.0.4 exposition format."""
    return bytes(generate_latest(METRICS_REGISTRY))


class RequestTelemetryMiddleware:
    """Pure ASGI middleware recording HTTP request counts and latency histograms."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET"))
        path = str(scope.get("path", "/"))
        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - start
            record_http_request(
                method=method,
                path=path,
                status_code=status_code,
                duration_seconds=elapsed,
            )
