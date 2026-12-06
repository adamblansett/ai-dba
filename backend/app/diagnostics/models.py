import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class LockSession(Base):
    """Blocked or idle-in-transaction database session telemetry."""

    __tablename__ = "lock_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    pid: Mapped[int] = mapped_column(Integer, index=True)
    blocked_by_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(String(48), index=True)
    lock_mode: Mapped[str] = mapped_column(String(48))
    wait_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    target_relation: Mapped[str] = mapped_column(String(80))
    query_snippet: Mapped[str] = mapped_column(Text)
    recommendation: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class ConnectionPoolMetric(Base):
    """Connection pool saturation telemetry per database role/cluster."""

    __tablename__ = "connection_pool_metrics"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    pool_name: Mapped[str] = mapped_column(String(80), index=True)
    active_conns: Mapped[int] = mapped_column(Integer)
    idle_in_tx: Mapped[int] = mapped_column(Integer)
    max_conns: Mapped[int] = mapped_column(Integer)
    utilization_pct: Mapped[float] = mapped_column(Float)
    saturation_status: Mapped[str] = mapped_column(String(24), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
