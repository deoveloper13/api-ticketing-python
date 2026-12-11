"""Test validasi skema OpenAPI 3.1, integrasi Swagger UI, dan isolasi endpoint dev di produksi."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.main import create_app


def test_openapi_schema_contains_all_mvp_paths_and_security_schemes() -> None:
    """Memastikan seluruh endpoint Fase 1 MVP dan securitySchemes muncul di OpenAPI JSON."""
    app = create_app()
    schema = app.openapi()

    assert schema["info"]["title"] == settings.app_name
    security_schemes = schema["components"]["securitySchemes"]
    assert "cookieAuth" in security_schemes
    assert security_schemes["cookieAuth"]["in"] == "cookie"
    assert security_schemes["cookieAuth"]["name"] == "access_token"
    assert "webhookSignature" in security_schemes
    assert security_schemes["webhookSignature"]["name"] == "X-PG-Signature"

    expected_paths = {
        "/",
        "/api/v1/health",
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/refresh",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/events",
        "/api/v1/events/{slug}",
        "/api/v1/orders/preview",
        "/api/v1/orders",
        "/api/v1/orders/{order_code}",
        "/api/v1/orders/{order_code}/cancel",
        "/api/v1/tickets",
        "/api/v1/tickets/{ticket_id}",
        "/api/v1/webhooks/payment",
        "/api/v1/check-in",
        "/api/v1/eo/profile",
        "/api/v1/eo/events",
        "/api/v1/eo/events/{event_id}",
        "/api/v1/eo/events/{event_id}/submit",
        "/api/v1/eo/events/{event_id}/tiers",
        "/api/v1/eo/events/{event_id}/tiers/{tier_id}",
        "/api/v1/eo/events/{event_id}/summary",
        "/api/v1/eo/events/{event_id}/attendees",
        "/api/v1/eo/events/{event_id}/payout-eligibility",
        "/api/v1/eo/payouts",
        "/api/v1/admin/organizers",
        "/api/v1/admin/organizers/{organizer_id}/review",
        "/api/v1/admin/events",
        "/api/v1/admin/events/{event_id}/moderate",
        "/api/v1/admin/late-payments",
        "/api/v1/admin/late-payments/{late_payment_id}/resolve",
        "/api/v1/admin/payouts",
        "/api/v1/admin/payouts/{payout_id}/process",
        "/api/v1/admin/settings",
        "/api/v1/admin/settings/{key}",
        "/api/v1/admin/audit-logs",
    }

    registered_paths = set(schema["paths"].keys())
    missing = expected_paths - registered_paths
    assert not missing, f"Endpoint berikut hilang dari OpenAPI schema: {sorted(missing)}"

    # Di mode development, Mock PG simulator harus terdaftar
    if settings.is_development:
        assert "/api/v1/mock-pg/simulate" in registered_paths


@pytest.mark.asyncio
async def test_root_endpoint_returns_api_name_and_version() -> None:
    """Memastikan GET / mengembalikan nama dan versi API dengan envelope standar."""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.get("/")

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "success"
    assert body["data"] == {
        "name": settings.app_name,
        "version": settings.app_version,
    }


@pytest.mark.asyncio
async def test_swagger_ui_and_openapi_endpoints_served_in_dev() -> None:
    """Memastikan Swagger UI (/docs), ReDoc (/redoc), dan /openapi.json aktif di mode dev."""
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        docs_res = await client.get("/docs")
        redoc_res = await client.get("/redoc")
        spec_res = await client.get("/openapi.json")

    assert docs_res.status_code == 200
    assert "Swagger UI" in docs_res.text
    assert redoc_res.status_code == 200
    assert spec_res.status_code == 200
    assert "paths" in spec_res.json()


def test_production_mode_hides_swagger_and_mock_pg(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guardrail security.md: di mode production, /docs dan /mock-pg/simulate tidak boleh terdaftar."""
    monkeypatch.setattr(settings, "app_env", "production")
    prod_app = create_app()

    assert prod_app.docs_url is None
    assert prod_app.redoc_url is None
    assert prod_app.openapi_url is None

    route_paths = {getattr(route, "path", "") for route in prod_app.routes}
    assert "/api/v1/mock-pg/simulate" not in route_paths
