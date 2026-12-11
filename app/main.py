"""Entrypoint utama aplikasi FastAPI (Modular Monolith)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.database import engine
from app.core.exceptions import register_exception_handlers
from app.core.openapi import (
    API_DESCRIPTION,
    COMMON_ERROR_RESPONSES,
    OPENAPI_TAGS,
    SWAGGER_UI_PARAMETERS,
    configure_openapi_schema,
)
from app.core.redis import close_redis, init_redis
from app.routers.admin import router as admin_router
from app.routers.auth import router as auth_router
from app.routers.catalog import router as catalog_router
from app.routers.checkin import router as checkin_router
from app.routers.eo import router as eo_router
from app.routers.health import root_router
from app.routers.health import router as health_router
from app.routers.mock_pg import router as mock_pg_router
from app.routers.orders import router as orders_router
from app.routers.tickets import router as tickets_router
from app.routers.webhooks import router as webhooks_router

MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_EXEMPT_PATHS = {f"{settings.api_v1_prefix}/webhooks/payment"}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Mengelola koneksi Redis & pool database saat aplikasi mulai dan berhenti."""
    await init_redis()
    try:
        yield
    finally:
        await close_redis()
        await engine.dispose()


def create_app() -> FastAPI:
    """Factory untuk membuat dan mengonfigurasi instance FastAPI."""
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=API_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        responses=COMMON_ERROR_RESPONSES,
        # Dokumentasi interaktif Swagger & ReDoc hanya diekspos di mode development
        openapi_url="/openapi.json" if settings.is_development else None,
        docs_url="/docs" if settings.is_development else None,
        redoc_url="/redoc" if settings.is_development else None,
        swagger_ui_parameters=SWAGGER_UI_PARAMETERS,
        lifespan=lifespan,
    )

    # 1. CORS (mengizinkan credentials untuk HttpOnly Cookie dari origin terdaftar)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-PG-Signature"],
    )

    # 2. CSRF Origin/Referer Guard untuk mutasi dari browser yang membawa cookie sesi
    @app.middleware("http")
    async def csrf_origin_guard(request: Request, call_next):
        if (
            request.method in MUTATING_METHODS
            and request.url.path not in CSRF_EXEMPT_PATHS
            and request.cookies
        ):
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            source = origin
            if not source and referer:
                parsed = urlparse(referer)
                source = f"{parsed.scheme}://{parsed.netloc}"

            if source and source not in settings.allowed_origins_list:
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={
                        "detail": "Origin permintaan tidak diizinkan.",
                        "code": "FORBIDDEN",
                        "errors": [],
                    },
                )
        return await call_next(request)

    # 3. Handler exception global seragam
    register_exception_handlers(app)

    # 4. Registrasi router root & API v1
    app.include_router(root_router)
    app.include_router(health_router, prefix=settings.api_v1_prefix)
    app.include_router(auth_router, prefix=settings.api_v1_prefix)
    app.include_router(catalog_router, prefix=settings.api_v1_prefix)
    app.include_router(orders_router, prefix=settings.api_v1_prefix)
    app.include_router(tickets_router, prefix=settings.api_v1_prefix)
    app.include_router(webhooks_router, prefix=settings.api_v1_prefix)
    app.include_router(checkin_router, prefix=settings.api_v1_prefix)
    app.include_router(eo_router, prefix=settings.api_v1_prefix)
    app.include_router(admin_router, prefix=settings.api_v1_prefix)

    # Isolasi Mock PG Simulator: WAJIB tidak terdaftar di produksi
    if settings.is_development:
        app.include_router(mock_pg_router, prefix=settings.api_v1_prefix)

    # 5. Perkaya dokumen OpenAPI 3.1 dengan securitySchemes (cookieAuth & webhookSignature)
    configure_openapi_schema(app)

    return app


app = create_app()
