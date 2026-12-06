from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.diagnostics.models import ConnectionPoolMetric, LockSession

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])


class LockSessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    pid: int
    blocked_by_pid: int | None
    state: str
    lock_mode: str
    wait_seconds: float
    target_relation: str
    query_snippet: str
    recommendation: str
    status: str
    created_at: datetime


class ConnectionPoolMetricOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    pool_name: str
    active_conns: int
    idle_in_tx: int
    max_conns: int
    utilization_pct: float
    saturation_status: str
    created_at: datetime


@router.get("/locks", response_model=list[LockSessionOut])
async def list_lock_sessions(db: AsyncSession = Depends(get_db)) -> list[LockSessionOut]:
    """List lock blocking trees and idle-in-transaction alerts."""
    rows = (
        (await db.execute(select(LockSession).order_by(LockSession.wait_seconds.desc())))
        .scalars()
        .all()
    )
    return [LockSessionOut.model_validate(r) for r in rows]


@router.get("/pools", response_model=list[ConnectionPoolMetricOut])
async def list_pool_metrics(db: AsyncSession = Depends(get_db)) -> list[ConnectionPoolMetricOut]:
    """List PgBouncer and direct PostgreSQL connection pool saturation telemetry."""
    rows = (
        (
            await db.execute(
                select(ConnectionPoolMetric).order_by(ConnectionPoolMetric.utilization_pct.desc())
            )
        )
        .scalars()
        .all()
    )
    return [ConnectionPoolMetricOut.model_validate(r) for r in rows]
