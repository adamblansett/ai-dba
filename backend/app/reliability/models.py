import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class BackupDrill(Base):
    """Replication lag, WAL health, and restore-drill verification status."""

    __tablename__ = "backup_drills"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    cluster_name: Mapped[str] = mapped_column(String(80), index=True)
    wal_lag_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    rpo_target_seconds: Mapped[int] = mapped_column(Integer, default=30)
    restore_drill_status: Mapped[str] = mapped_column(String(24), index=True)
    bloat_pct: Mapped[float] = mapped_column(Float, default=0.0)
    projected_days_to_80pct: Mapped[int] = mapped_column(Integer, default=90)
    notes: Mapped[str] = mapped_column(Text)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class MaintenanceAction(Base):
    """Mutating DBA maintenance operation gated by Human-in-the-Loop approval."""

    __tablename__ = "maintenance_actions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    action_type: Mapped[str] = mapped_column(String(48), index=True)
    target_object: Mapped[str] = mapped_column(String(80))
    sql_command: Mapped[str] = mapped_column(Text)
    risk_summary: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="pending_approval", index=True)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
