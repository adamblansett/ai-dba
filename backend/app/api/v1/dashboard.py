from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.diagnostics.models import ConnectionPoolMetric, LockSession
from app.migrations.models import MigrationCheck
from app.query_tuning.models import SlowQueryRecord
from app.reliability.models import BackupDrill, MaintenanceAction

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class DashboardSummary(BaseModel):
    slow_queries_count: int
    flagged_migrations: int
    active_lock_waits: int
    peak_pool_utilization_pct: float
    wal_lag_seconds: float
    table_bloat_pct: float
    pending_hitl_actions: int
    executed_actions: int


@router.get("/summary", response_model=DashboardSummary)
async def get_dashboard_summary(db: AsyncSession = Depends(get_db)) -> DashboardSummary:
    """Return high-level operational metrics for the AI DBA workbench."""
    slow_queries = (
        await db.execute(select(func.count()).select_from(SlowQueryRecord))
    ).scalar_one()
    flagged_migs = (
        await db.execute(
            select(func.count())
            .select_from(MigrationCheck)
            .where(MigrationCheck.status == "flagged")
        )
    ).scalar_one()
    active_locks = (
        await db.execute(select(func.count()).select_from(LockSession))
    ).scalar_one()
    pools = (await db.execute(select(ConnectionPoolMetric))).scalars().all()
    peak_pool = max((p.utilization_pct for p in pools), default=0.0)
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
    executed = (
        await db.execute(
            select(func.count())
            .select_from(MaintenanceAction)
            .where(MaintenanceAction.status == "executed")
        )
    ).scalar_one()

    return DashboardSummary(
        slow_queries_count=slow_queries,
        flagged_migrations=flagged_migs,
        active_lock_waits=active_locks,
        peak_pool_utilization_pct=round(peak_pool, 1),
        wal_lag_seconds=round(wal_lag, 2),
        table_bloat_pct=round(bloat, 1),
        pending_hitl_actions=pending_hitl,
        executed_actions=executed,
    )
