"""CampusCare V1 FastAPI Application Factory."""

from contextlib import asynccontextmanager
import logging
import time
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.supabase import close_shared_clients, warmup_shared_client
from app.routers.admin import router as admin_router
from app.routers.auth import router as auth_router
from app.routers.budget import router as budget_router
from app.routers.categories import locations_router, router as categories_router
from app.routers.logs import router as logs_router
from app.routers.maintenance import router as maintenance_router
from app.routers.supply import router as supply_router
from app.routers.tickets import router as tickets_router
from app.schemas.common import HealthResponse, PublicConfigResponse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


_perf_logger = logging.getLogger("campuscare.perf")


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        warmup_shared_client(settings.supabase_url)
        try:
            yield
        finally:
            await close_shared_clients()

    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Web-Based Campus Asset Reporting and Ticketing System with SMS Integration for EVSU-OC.",
        debug=False,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def timing_middleware(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
        response.headers["Server-Timing"] = f"app;dur={elapsed_ms:.1f}"
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        path = request.url.path
        if path.startswith("/api/v1/supply") or path.startswith("/api/v1/budget"):
            _perf_logger.info(
                "%s %s -> %d (%.1f ms)",
                request.method,
                path,
                response.status_code,
                elapsed_ms,
            )
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    @app.get("/api/v1/health", response_model=HealthResponse, tags=["System"])
    async def health(cfg: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
        return HealthResponse(
            status="ok",
            service=cfg.app_name,
            environment=cfg.app_env,
        )

    @app.get("/api/v1/config/public", response_model=PublicConfigResponse, tags=["System"])
    async def public_config(cfg: Annotated[Settings, Depends(get_settings)]) -> PublicConfigResponse:
        return PublicConfigResponse(
            supabase_url=cfg.supabase_url,
            supabase_anon_key=cfg.supabase_anon_key,
            allowed_email_domain=cfg.allowed_email_domain,
        )

    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(categories_router, prefix="/api/v1")
    app.include_router(locations_router, prefix="/api/v1")
    app.include_router(locations_router, prefix="/api")
    app.include_router(tickets_router, prefix="/api/v1")
    app.include_router(maintenance_router, prefix="/api/v1")
    app.include_router(supply_router, prefix="/api/v1")
    app.include_router(budget_router, prefix="/api/v1")
    app.include_router(admin_router, prefix="/api/v1")
    app.include_router(logs_router, prefix="/api/v1")

    return app


app = create_app()

