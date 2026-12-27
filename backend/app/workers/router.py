import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel

from app.core.config import Settings
from app.core.database import get_app_settings
from app.workers.celery_app import BEAT_SCHEDULE_BY_KEY, BEAT_SCHEDULE_SPECS, celery_app
from app.workers.tasks import TASK_REGISTRY

router = APIRouter(prefix="/workers", tags=["workers"])


class WorkerScheduleOut(BaseModel):
    task_key: str
    task_name: str
    cron_expression: str
    interval_seconds: int
    queue: str
    description: str
    eager_mode: bool


class WorkerRunIn(BaseModel):
    inline: bool = False


class WorkerRunOut(BaseModel):
    task_key: str
    task_name: str
    task_id: str
    dispatch_mode: str
    status: str
    triggered_by: str
    result: dict[str, Any] | None = None


class WorkerOperator(BaseModel):
    role: str
    actor: str


def require_worker_operator(
    settings: Settings = Depends(get_app_settings),
    x_user_role: str | None = Header(default=None, alias="X-User-Role"),
    x_actor: str | None = Header(default=None, alias="X-Actor"),
) -> WorkerOperator:
    """Enforce RBAC role checks for manual Celery worker task execution."""
    if not x_user_role or not x_user_role.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: provide X-User-Role header to trigger worker sweeps.",
        )
    normalized_role = x_user_role.strip().lower()
    allowed_roles = settings.worker_allowed_role_set
    if normalized_role not in allowed_roles:
        allowed_display = ", ".join(sorted(allowed_roles))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Role '{normalized_role}' is not permitted to trigger worker tasks. "
                f"Allowed roles: {allowed_display}."
            ),
        )
    actor = (x_actor.strip() if x_actor and x_actor.strip() else f"rbac:{normalized_role}")[:120]
    return WorkerOperator(role=normalized_role, actor=actor)


@router.get("/schedules", response_model=list[WorkerScheduleOut])
async def list_worker_schedules(
    settings: Settings = Depends(get_app_settings),
) -> list[WorkerScheduleOut]:
    """Return configured Celery Beat periodic DBA sweep schedules."""
    eager_mode = bool(
        settings.celery_task_always_eager
        or settings.app_env.strip().lower() == "test"
        or celery_app.conf.task_always_eager
    )
    return [
        WorkerScheduleOut(
            task_key=spec.task_key,
            task_name=spec.task_name,
            cron_expression=spec.cron_expression,
            interval_seconds=spec.interval_seconds,
            queue=spec.queue,
            description=spec.description,
            eager_mode=eager_mode,
        )
        for spec in BEAT_SCHEDULE_SPECS
    ]


@router.post("/tasks/{task_key}/run", response_model=WorkerRunOut)
async def trigger_worker_task(
    task_key: str,
    request: Request,
    payload: WorkerRunIn | None = None,
    operator: WorkerOperator = Depends(require_worker_operator),
    settings: Settings = Depends(get_app_settings),
) -> WorkerRunOut:
    """Trigger a scheduled DBA worker sweep on demand (RBAC-protected)."""
    spec = BEAT_SCHEDULE_BY_KEY.get(task_key)
    registered = TASK_REGISTRY.get(task_key)
    if spec is None or registered is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown worker task key '{task_key}'.",
        )

    inline_requested = bool(payload.inline) if payload is not None else False
    use_eager = bool(
        settings.celery_task_always_eager
        or settings.app_env.strip().lower() == "test"
        or celery_app.conf.task_always_eager
    )

    if inline_requested or (use_eager and ":memory:" in settings.database_url):
        session_factory = request.app.state.session_factory
        async with session_factory() as db:
            result = await registered.inline_runner(db, actor=operator.actor)
        return WorkerRunOut(
            task_key=spec.task_key,
            task_name=spec.task_name,
            task_id=f"inline-{uuid.uuid4()}",
            dispatch_mode="inline",
            status="completed",
            triggered_by=operator.actor,
            result=result,
        )

    if use_eager:
        async_result = registered.celery_task.apply(
            kwargs={"database_url": settings.database_url, "actor": operator.actor}
        )
        result_payload = async_result.get()
        normalized_result = (
            result_payload if isinstance(result_payload, dict) else {"value": result_payload}
        )
        return WorkerRunOut(
            task_key=spec.task_key,
            task_name=spec.task_name,
            task_id=str(async_result.id),
            dispatch_mode="eager",
            status="completed",
            triggered_by=operator.actor,
            result=normalized_result,
        )

    async_result = registered.celery_task.delay(
        database_url=settings.database_url,
        actor=operator.actor,
    )
    return WorkerRunOut(
        task_key=spec.task_key,
        task_name=spec.task_name,
        task_id=str(async_result.id),
        dispatch_mode="queued",
        status="queued",
        triggered_by=operator.actor,
        result=None,
    )
