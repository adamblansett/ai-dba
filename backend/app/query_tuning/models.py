import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SlowQueryRecord(Base):
    """Persisted slow query telemetry and non-destructive index recommendation."""

    __tablename__ = "slow_query_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    table_name: Mapped[str] = mapped_column(String(80), index=True)
    sql_text: Mapped[str] = mapped_column(Text)
    explain_plan: Mapped[str] = mapped_column(Text)
    mean_exec_ms: Mapped[float] = mapped_column(Float)
    calls: Mapped[int] = mapped_column(Integer, default=1)
    scan_type: Mapped[str] = mapped_column(String(48), default="Seq Scan")
    recommended_index_sql: Mapped[str] = mapped_column(Text)
    estimated_speedup_pct: Mapped[float] = mapped_column(Float, default=0.0)
    safety_rating: Mapped[str] = mapped_column(String(24), default="non_destructive")
    rationale: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="recommended", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
