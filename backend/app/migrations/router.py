import re
from datetime import datetime

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.migrations.models import MigrationCheck

router = APIRouter(prefix="/migrations", tags=["migrations"])


class MigrationLintIn(BaseModel):
    migration_name: str = Field(..., min_length=2, max_length=120)
    ddl_sql: str = Field(..., min_length=6)


class MigrationCheckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    migration_name: str
    ddl_sql: str
    risk_level: str
    lock_impact: str
    findings: str
    safe_rewrite: str
    status: str
    created_at: datetime


def lint_ddl(ddl_sql: str) -> tuple[str, str, list[str], str]:
    """Perform deterministic static DDL risk analysis on SQL migration statements."""
    upper = ddl_sql.upper()
    findings: list[str] = []
    rewrites: list[str] = []
    risk_level = "low"
    lock_impact = "SHARE UPDATE EXCLUSIVE"

    if "CREATE INDEX" in upper and "CONCURRENTLY" not in upper:
        findings.append("CREATE INDEX without CONCURRENTLY blocks writes for duration of build.")
        rewrites.append(
            re.sub(
                r"CREATE\s+(UNIQUE\s+)?INDEX",
                r"CREATE \1INDEX CONCURRENTLY",
                ddl_sql,
                flags=re.IGNORECASE,
            )
        )
        risk_level = "high"
        lock_impact = "SHARE (blocks INSERT/UPDATE/DELETE)"

    if "DROP TABLE" in upper or "DROP COLUMN" in upper:
        findings.append("Destructive DROP detected; requires dual-read/expand-contract rollout.")
        rewrites.append(
            "-- Phase 1: Stop reading/writing target object in application code.\n"
            "-- Phase 2: Archive snapshot before executing DROP in off-peak window."
        )
        risk_level = "critical"
        lock_impact = "ACCESS EXCLUSIVE"

    if "ADD COLUMN" in upper and "NOT NULL" in upper and "DEFAULT" not in upper:
        findings.append(
            "ADD COLUMN ... NOT NULL without DEFAULT rewrites table under ACCESS EXCLUSIVE."
        )
        rewrites.append(
            "SET lock_timeout = '2s';\n"
            "-- Add nullable column, backfill batches, then add NOT VALID CHECK constraint."
        )
        if risk_level not in ("critical", "high"):
            risk_level = "high"
        lock_impact = "ACCESS EXCLUSIVE"

    if "ALTER TABLE" in upper and "TYPE" in upper:
        findings.append(
            "ALTER COLUMN TYPE triggers full table rewrite under ACCESS EXCLUSIVE lock."
        )
        rewrites.append("-- Create shadow column, dual-write trigger, backfill, then atomic swap.")
        risk_level = "critical"
        lock_impact = "ACCESS EXCLUSIVE"

    if not findings:
        findings.append("No blocking DDL anti-patterns detected; verify lock_timeout is set.")
        rewrites.append(f"SET lock_timeout = '2s';\n{ddl_sql.strip()}")

    return risk_level, lock_impact, findings, "\n".join(rewrites)


@router.get("", response_model=list[MigrationCheckOut])
async def list_migrations(db: AsyncSession = Depends(get_db)) -> list[MigrationCheckOut]:
    """List analyzed DDL migrations ordered newest first."""
    rows = (
        (await db.execute(select(MigrationCheck).order_by(MigrationCheck.created_at.desc())))
        .scalars()
        .all()
    )
    return [MigrationCheckOut.model_validate(r) for r in rows]


@router.post("/lint", response_model=MigrationCheckOut, status_code=status.HTTP_201_CREATED)
async def lint_migration(
    payload: MigrationLintIn, db: AsyncSession = Depends(get_db)
) -> MigrationCheckOut:
    """Run static DDL lock-safety analysis and generate non-blocking rewrite guidance."""
    risk_level, lock_impact, findings, safe_rewrite = lint_ddl(payload.ddl_sql)
    check = MigrationCheck(
        migration_name=payload.migration_name.strip(),
        ddl_sql=payload.ddl_sql.strip(),
        risk_level=risk_level,
        lock_impact=lock_impact,
        findings=" | ".join(findings),
        safe_rewrite=safe_rewrite,
        status="flagged" if risk_level in ("high", "critical") else "passed",
    )
    db.add(check)
    await db.flush()
    await record_audit_event(
        db,
        actor="ai-dba-linter",
        action="migration_linted",
        entity_type="migration_check",
        entity_id=check.id,
        summary=f"Linted {check.migration_name}: risk={risk_level}, lock={lock_impact}",
        metadata={"risk_level": risk_level, "lock_impact": lock_impact},
    )
    await db.commit()
    await db.refresh(check)
    return MigrationCheckOut.model_validate(check)
