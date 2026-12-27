from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings, validate_production_security
from app.core.database import create_engine_and_sessionmaker, get_db, init_db
from app.core.llm import LLMRouter
from app.core.middleware import RateLimitMiddleware, SecurityHeadersMiddleware
from app.core.seed import seed_demo_data
from app.core.telemetry import (
    PROMETHEUS_CONTENT_TYPE,
    RequestTelemetryMiddleware,
    refresh_live_metrics,
    render_prometheus_metrics,
)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application."""
    cfg = settings_override or get_settings()
    validate_production_security(cfg)

    engine, session_factory = create_engine_and_sessionmaker(cfg.database_url)
    llm_router = LLMRouter(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await init_db(engine)
        if cfg.auto_seed_demo_data and cfg.app_env.strip().lower() != "production":
            await seed_demo_data(session_factory, cfg)
        try:
            yield
        finally:
            await engine.dispose()

    application = FastAPI(
        title=cfg.app_name,
        version="1.2.0",
        description=(
            "Open-source, self-hosted AI database administration platform for slow-query and "
            "index tuning, schema migration risk checks, lock and connection diagnostics, "
            "replication and backup verification, and storage bloat forecasting."
        ),
        lifespan=lifespan,
    )
    application.state.settings = cfg
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.llm_router = llm_router

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_middleware(RateLimitMiddleware, settings=cfg)
    application.add_middleware(SecurityHeadersMiddleware, settings=cfg)
    application.add_middleware(RequestTelemetryMiddleware)
    application.include_router(api_v1_router, prefix=cfg.api_v1_prefix)

    @application.get("/metrics", include_in_schema=False)
    async def prometheus_metrics(db: AsyncSession = Depends(get_db)) -> Response:
        """Expose rate-limit-exempt Prometheus 0.0.4 telemetry and live audit-chain health."""
        await refresh_live_metrics(db)
        return Response(
            content=render_prometheus_metrics(),
            media_type=PROMETHEUS_CONTENT_TYPE,
        )

    if cfg.static_dir:
        static_root = Path(cfg.static_dir).resolve()
        if static_root.is_dir():
            assets_dir = static_root / "assets"
            if assets_dir.is_dir():
                application.mount(
                    "/assets",
                    StaticFiles(directory=str(assets_dir)),
                    name="static-assets",
                )

            index_file = static_root / "index.html"

            @application.get("/", include_in_schema=False)
            async def serve_spa_root() -> FileResponse:
                return FileResponse(index_file)

            @application.get("/{full_path:path}", include_in_schema=False)
            async def serve_spa_fallback(full_path: str) -> FileResponse:
                if full_path == "api" or full_path.startswith("api/"):
                    raise HTTPException(status_code=404, detail="Not Found")
                candidate = (static_root / full_path).resolve()
                if candidate.is_file() and candidate.is_relative_to(static_root):
                    return FileResponse(candidate)
                return FileResponse(index_file)

    return application


app = create_app()
