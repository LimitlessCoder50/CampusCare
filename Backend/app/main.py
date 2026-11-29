"""CampusCare V1 FastAPI Application Factory."""

import logging
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.routers.admin import router as admin_router
from app.routers.auth import router as auth_router
from app.routers.budget import router as budget_router
from app.routers.categories import router as categories_router
from app.routers.logs import router as logs_router
from app.routers.maintenance import router as maintenance_router
from app.routers.supply import router as supply_router
from app.routers.tickets import router as tickets_router
from app.schemas.common import HealthResponse, PublicConfigResponse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Web-Based Campus Asset Reporting and Ticketing System with SMS Integration for EVSU-OC.",
    )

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
    app.include_router(tickets_router, prefix="/api/v1")
    app.include_router(maintenance_router, prefix="/api/v1")
    app.include_router(supply_router, prefix="/api/v1")
    app.include_router(budget_router, prefix="/api/v1")
    app.include_router(admin_router, prefix="/api/v1")
    app.include_router(logs_router, prefix="/api/v1")

    return app


app = create_app()

