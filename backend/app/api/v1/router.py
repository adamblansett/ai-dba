from fastapi import APIRouter

from app.api.v1.audit import router as audit_router
from app.api.v1.dashboard import router as dashboard_router
from app.api.v1.health import router as health_router
from app.diagnostics.router import router as diagnostics_router
from app.migrations.router import router as migrations_router
from app.query_tuning.router import router as query_tuning_router
from app.reliability.router import router as reliability_router
from app.workers.router import router as workers_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(query_tuning_router)
api_v1_router.include_router(migrations_router)
api_v1_router.include_router(diagnostics_router)
api_v1_router.include_router(reliability_router)
api_v1_router.include_router(audit_router)
api_v1_router.include_router(workers_router)
