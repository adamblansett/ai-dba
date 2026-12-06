import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class MigrationCheck(Base):
    """Static DDL migration risk analysis record."""

    __tablename__ = "migration_checks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    migration_name: Mapped[str] = mapped_column(String(120), index=True)
    ddl_sql: Mapped[str] = mapped_column(Text)
    risk_level: Mapped[str] = mapped_column(String(24), index=True)
    lock_impact: Mapped[str] = mapped_column(String(64))
    findings: Mapped[str] = mapped_column(Text)
    safe_rewrite: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="flagged", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
