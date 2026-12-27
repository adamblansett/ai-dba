from dataclasses import dataclass
from typing import Any

from celery import Celery
from celery.schedules import crontab

from app.core.config import Settings, get_settings


@dataclass(frozen=True)
class BeatScheduleSpec:
    """Metadata and Celery Beat configuration for a periodic DBA sweep."""

    task_key: str
    task_name: str
    cron_expression: str
    interval_seconds: int
    description: str
    queue: str
    schedule: Any


BEAT_SCHEDULE_SPECS: tuple[BeatScheduleSpec, ...] = (
    BeatScheduleSpec(
        task_key="slow_query_explain_sweep",
        task_name="ai_dba.workers.slow_query_explain_sweep",
        cron_expression="*/15 * * * *",
        interval_seconds=900,
        description=(
            "Scans profiled slow queries for EXPLAIN Seq Scan regressions and "
            "missing CONCURRENT index recommendations."
        ),
        queue="dba.sweeps",
        schedule=crontab(minute="*/15"),
    ),
    BeatScheduleSpec(
        task_key="lock_pool_health_check",
        task_name="ai_dba.workers.lock_pool_health_check",
        cron_expression="*/5 * * * *",
        interval_seconds=300,
        description=(
            "Evaluates active blocking lock trees, idle-in-transaction holders, "
            "and connection-pool saturation risk."
        ),
        queue="dba.sweeps",
        schedule=crontab(minute="*/5"),
    ),
    BeatScheduleSpec(
        task_key="wal_bloat_reliability_sweep",
        task_name="ai_dba.workers.wal_bloat_reliability_sweep",
        cron_expression="*/30 * * * *",
        interval_seconds=1800,
        description=(
            "Checks WAL replication lag against RPO targets, restore-drill health, "
            "and table/index bloat forecasts."
        ),
        queue="dba.sweeps",
        schedule=crontab(minute="*/30"),
    ),
    BeatScheduleSpec(
        task_key="audit_chain_integrity_verify",
        task_name="ai_dba.workers.audit_chain_integrity_verify",
        cron_expression="*/10 * * * *",
        interval_seconds=600,
        description=(
            "Recomputes SHA-256 hash links across the entire DBA audit ledger "
            "and updates live tamper-detection metrics."
        ),
        queue="dba.audit",
        schedule=crontab(minute="*/10"),
    ),
)

BEAT_SCHEDULE_BY_KEY: dict[str, BeatScheduleSpec] = {
    spec.task_key: spec for spec in BEAT_SCHEDULE_SPECS
}


def build_beat_schedule() -> dict[str, dict[str, Any]]:
    """Build Celery Beat schedule dictionary from canonical schedule specs."""
    return {
        spec.task_key: {
            "task": spec.task_name,
            "schedule": spec.schedule,
            "options": {"queue": spec.queue},
        }
        for spec in BEAT_SCHEDULE_SPECS
    }


def create_celery_app(settings_override: Settings | None = None) -> Celery:
    """Create and configure the Celery application for AI DBA periodic sweeps."""
    cfg = settings_override or get_settings()
    eager = cfg.celery_task_always_eager or cfg.app_env.strip().lower() == "test"

    app = Celery(
        "ai_dba",
        broker=cfg.resolved_celery_broker_url,
        backend=cfg.resolved_celery_result_backend,
        include=["app.workers.tasks"],
    )
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_always_eager=eager,
        task_eager_propagates=True,
        task_default_queue="dba.sweeps",
        beat_schedule=build_beat_schedule(),
    )
    return app


celery_app = create_celery_app()
