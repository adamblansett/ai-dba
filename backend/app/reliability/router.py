from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_event
from app.core.database import get_db
from app.core.telemetry import (
    record_hitl_approval,
    record_hitl_blocked,
    record_hitl_execution,
)
from app.reliability.models import BackupDrill, MaintenanceAction

router = APIRouter(prefix="/reliability", tags=["reliability"])


class BackupDrillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    cluster_name: str
    wal_lag_seconds: float
    rpo_target_seconds: int
    restore_drill_status: str
    bloat_pct: float
    projected_days_to_80pct: int
    notes: str
    verified_at: datetime


class MaintenanceActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    action_type: str
    target_object: str
    sql_command: str
    risk_summary: str
    status: str
    approved_by: str | None
    approved_at: datetime | None
    executed_at: datetime | None
    created_at: datetime


class ApproveActionIn(BaseModel):
    approved_by: str = Field(..., min_length=2, max_length=120)


@router.get("/drills", response_model=list[BackupDrillOut])
async def list_backup_drills(db: AsyncSession = Depends(get_db)) -> list[BackupDrillOut]:
    """List WAL replication lag, bloat projections, and backup restore drill records."""
    rows = (
        (await db.execute(select(BackupDrill).order_by(BackupDrill.verified_at.desc())))
        .scalars()
        .all()
    )
    return [BackupDrillOut.model_validate(r) for r in rows]


@router.get("/actions", response_model=list[MaintenanceActionOut])
async def list_maintenance_actions(
    db: AsyncSession = Depends(get_db),
) -> list[MaintenanceActionOut]:
    """List DBA maintenance actions and their HITL approval states."""
    rows = (
        (await db.execute(select(MaintenanceAction).order_by(MaintenanceAction.created_at.desc())))
        .scalars()
        .all()
    )
    return [MaintenanceActionOut.model_validate(r) for r in rows]


@router.post("/actions/{action_id}/approve", response_model=MaintenanceActionOut)
async def approve_maintenance_action(
    action_id: str,
    payload: ApproveActionIn,
    db: AsyncSession = Depends(get_db),
) -> MaintenanceActionOut:
    """Grant explicit DBA HITL sign-off for a mutating maintenance command."""
    action = (
        await db.execute(select(MaintenanceAction).where(MaintenanceAction.id == action_id))
    ).scalar_one_or_none()
    if action is None:
        raise HTTPException(status_code=404, detail="Maintenance action not found")
    action.status = "approved"
    action.approved_by = payload.approved_by.strip()
    action.approved_at = datetime.now(UTC)
    await record_audit_event(
        db,
        actor=action.approved_by,
        action="maintenance_action_approved",
        entity_type="maintenance_action",
        entity_id=action.id,
        summary=f"Approved {action.action_type} on {action.target_object}",
    )
    await db.commit()
    await db.refresh(action)
    record_hitl_approval(action.action_type)
    return MaintenanceActionOut.model_validate(action)


@router.post("/actions/{action_id}/execute", response_model=MaintenanceActionOut)
async def execute_maintenance_action(
    action_id: str,
    db: AsyncSession = Depends(get_db),
) -> MaintenanceActionOut:
    """Execute an approved maintenance action; enforces 409 HITL gate if unapproved."""
    action = (
        await db.execute(select(MaintenanceAction).where(MaintenanceAction.id == action_id))
    ).scalar_one_or_none()
    if action is None:
        raise HTTPException(status_code=404, detail="Maintenance action not found")
    if action.status != "approved" or not action.approved_by:
        record_hitl_blocked(action.action_type)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "HITL DBA approval required before executing mutating maintenance command "
                f"'{action.action_type}' on '{action.target_object}'."
            ),
        )
    action.status = "executed"
    action.executed_at = datetime.now(UTC)
    await record_audit_event(
        db,
        actor=action.approved_by,
        action="maintenance_action_executed",
        entity_type="maintenance_action",
        entity_id=action.id,
        summary=f"Executed {action.sql_command}",
    )
    await db.commit()
    await db.refresh(action)
    record_hitl_execution(action.action_type)
    return MaintenanceActionOut.model_validate(action)
