"""Integration test end-to-end Fase 1 MVP (dijalankan dengan RUN_INTEGRATION_TESTS=1 pytest).

Prasyarat sebelum menjalankan test ini:
1. PostgreSQL & Redis berjalan (`docker compose up -d`).
2. Migrasi Alembic telah diterapkan (`alembic upgrade head`).
3. Jalankan: `RUN_INTEGRATION_TESTS=1 pytest tests/test_e2e_flow.py -v`
"""

import secrets
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.core.database import async_session_factory
from app.models.enums import UserRole
from app.models.user import User


async def _promote_user_to_admin(email: str) -> None:
    """Helper khusus integration test untuk mempromosikan akun uji menjadi admin di DB."""
    async with async_session_factory() as db:
        async with db.begin():
            await db.execute(
                update(User).where(User.email == email).values(role=UserRole.ADMIN)
            )


@pytest.mark.asyncio
async def test_full_marketplace_lifecycle_e2e(live_api_client: AsyncClient) -> None:
    """
    Menguji alur lengkap Fase 1 MVP:
    1. Health check API + DB + Redis.
    2. Register Admin, EO, dan Buyer via HttpOnly Cookie.
    3. EO ajukan KYC -> Admin approve KYC.
    4. EO buat event & tier -> submit -> Admin approve -> tampil di katalog publik.
    5. Buyer preview & checkout (Idempotency-Key + Ticket Locking 15m).
    6. Mock PG bayar ('paid') & kirim ulang ('duplicate_paid' -> 'already_paid' idempoten).
    7. Buyer lihat e-ticket -> EO scan QR atomik (200 OK lalu 409 ALREADY_CHECKED_IN).
    8. EO lihat summary & ekspor CSV peserta.
    9. Simulasi late_payment -> masuk antrean Admin /admin/late-payments.
    """
    suffix = secrets.token_hex(4)
    admin_email = f"admin-{suffix}@example.com"
    eo_email = f"eo-{suffix}@example.com"
    buyer_email = f"buyer-{suffix}@example.com"
    password = "PasswordUji123!"

    # 1. Health Check
    health_res = await live_api_client.get("/api/v1/health")
    assert health_res.status_code == 200
    health_data = health_res.json()["data"]
    assert health_data["database"] == "ok"
    assert health_data["redis"] == "ok"

    # 2. Register Admin & promosikan perannya
    res = await live_api_client.post(
        "/api/v1/auth/register",
        json={"name": "Admin Platform", "email": admin_email, "password": password},
    )
    assert res.status_code == 201
    await _promote_user_to_admin(admin_email)
    await live_api_client.post("/api/v1/auth/logout")

    # 3. Register EO & ajukan profil KYC
    res = await live_api_client.post(
        "/api/v1/auth/register",
        json={"name": "Panitia EO", "email": eo_email, "password": password},
    )
    assert res.status_code == 201

    eo_profile_res = await live_api_client.post(
        "/api/v1/eo/profile",
        json={
            "organization_name": f"Nusantara Live {suffix}",
            "bank_name": "BCA",
            "bank_account_number": "1234567890",
            "bank_account_holder": "PT Nusantara Live",
        },
    )
    assert eo_profile_res.status_code == 201
    organizer_id = eo_profile_res.json()["data"]["id"]
    await live_api_client.post("/api/v1/auth/logout")

    # 4. Admin login & setujui KYC EO
    res = await live_api_client.post(
        "/api/v1/auth/login", json={"email": admin_email, "password": password}
    )
    assert res.status_code == 200

    kyc_approve = await live_api_client.post(
        f"/api/v1/admin/organizers/{organizer_id}/review",
        json={"action": "approve", "kyc_note": "KYC terverifikasi"},
    )
    assert kyc_approve.status_code == 200
    assert kyc_approve.json()["data"]["kyc_status"] == "verified"
    await live_api_client.post("/api/v1/auth/logout")

    # 5. EO login, buat event + tier, lalu submit moderasi
    await live_api_client.post("/api/v1/auth/login", json={"email": eo_email, "password": password})
    now = datetime.now(UTC)

    event_res = await live_api_client.post(
        "/api/v1/eo/events",
        json={
            "title": f"Konser Uji E2E {suffix}",
            "description": "Acara pengujian end-to-end sistem tiket marketplace.",
            "category": "music",
            "city": "Jakarta",
            "venue_name": "GBK Madya",
            "start_time": (now + timedelta(days=7)).isoformat(),
            "end_time": (now + timedelta(days=7, hours=4)).isoformat(),
            "fee_model": "buyer_pays",
        },
    )
    assert event_res.status_code == 201
    event_data = event_res.json()["data"]
    event_id = event_data["id"]
    event_slug = event_data["slug"]

    tier_res = await live_api_client.post(
        f"/api/v1/eo/events/{event_id}/tiers",
        json={
            "name": "Early Bird",
            "price": 100_000,
            "quota_total": 10,
            "sales_start": (now - timedelta(hours=1)).isoformat(),
            "sales_end": (now + timedelta(days=6)).isoformat(),
        },
    )
    assert tier_res.status_code == 201
    tier_id = tier_res.json()["data"]["id"]

    submit_res = await live_api_client.post(f"/api/v1/eo/events/{event_id}/submit")
    assert submit_res.status_code == 200
    assert submit_res.json()["data"]["status"] == "pending_review"
    await live_api_client.post("/api/v1/auth/logout")

    # 6. Admin setujui penayangan event
    await live_api_client.post(
        "/api/v1/auth/login", json={"email": admin_email, "password": password}
    )
    approve_event_res = await live_api_client.post(
        f"/api/v1/admin/events/{event_id}/moderate",
        json={"action": "approve", "moderation_note": "Siap tayang"},
    )
    assert approve_event_res.status_code == 200
    assert approve_event_res.json()["data"]["status"] == "published"
    await live_api_client.post("/api/v1/auth/logout")

    # 7. Cek katalog publik & register Buyer
    catalog_res = await live_api_client.get(f"/api/v1/events/{event_slug}")
    assert catalog_res.status_code == 200
    assert catalog_res.json()["data"]["ticket_tiers"][0]["quota_available"] == 10

    await live_api_client.post(
        "/api/v1/auth/register",
        json={"name": "Pembeli Uji", "email": buyer_email, "password": password},
    )

    # 8. Buyer preview & checkout dengan Idempotency-Key
    idem_key = f"idem-{suffix}"
    order_payload = {
        "event_id": event_id,
        "payment_method": "qris",
        "items": [
            {
                "ticket_tier_id": tier_id,
                "quantity": 1,
                "attendees": [{"name": "Pembeli Uji", "email": buyer_email}],
            }
        ],
    }
    order_res_1 = await live_api_client.post(
        "/api/v1/orders",
        json=order_payload,
        headers={"Idempotency-Key": idem_key},
    )
    assert order_res_1.status_code == 201
    order_code = order_res_1.json()["data"]["order_code"]

    # Kirim ulang dengan Idempotency-Key yang sama -> wajib mengembalikan order_code yang sama
    order_res_2 = await live_api_client.post(
        "/api/v1/orders",
        json=order_payload,
        headers={"Idempotency-Key": idem_key},
    )
    assert order_res_2.status_code == 201
    assert order_res_2.json()["data"]["order_code"] == order_code

    # 9. Mock PG bayar + duplicate webhook (idempoten)
    sim_res = await live_api_client.post(
        "/api/v1/mock-pg/simulate",
        json={"order_code": order_code, "scenario": "duplicate_paid"},
    )
    assert sim_res.status_code == 200
    assert sim_res.json()["data"]["outcome"] == "already_paid"

    # 10. Ambil e-ticket pembeli (wajib hanya 1 lembar tiket, bukan 2)
    tickets_res = await live_api_client.get("/api/v1/tickets")
    assert tickets_res.status_code == 200
    buyer_tickets = tickets_res.json()["data"]
    assert len(buyer_tickets) == 1
    qr_token = buyer_tickets[0]["qr_token"]

    # 11. Simulasi skenario late_payment pada pesanan kedua
    late_order_res = await live_api_client.post("/api/v1/orders", json=order_payload)
    assert late_order_res.status_code == 201
    late_order_code = late_order_res.json()["data"]["order_code"]

    late_sim_res = await live_api_client.post(
        "/api/v1/mock-pg/simulate",
        json={"order_code": late_order_code, "scenario": "late_payment"},
    )
    assert late_sim_res.status_code == 200
    assert late_sim_res.json()["data"]["outcome"] == "late_payment_recorded"
    await live_api_client.post("/api/v1/auth/logout")

    # 12. EO login -> Check-In atomik (scan ke-1 = 200, scan ke-2 = 409 ALREADY_CHECKED_IN)
    await live_api_client.post("/api/v1/auth/login", json={"email": eo_email, "password": password})

    checkin_1 = await live_api_client.post(
        "/api/v1/check-in",
        json={"event_id": event_id, "qr_token": qr_token},
    )
    assert checkin_1.status_code == 200

    checkin_2 = await live_api_client.post(
        "/api/v1/check-in",
        json={"event_id": event_id, "qr_token": qr_token},
    )
    assert checkin_2.status_code == 409
    assert checkin_2.json()["code"] == "ALREADY_CHECKED_IN"

    # 13. EO cek summary & ekspor CSV
    summary_res = await live_api_client.get(f"/api/v1/eo/events/{event_id}/summary")
    assert summary_res.status_code == 200
    assert summary_res.json()["data"]["total_sold"] == 1
    assert summary_res.json()["data"]["total_checked_in"] == 1

    csv_res = await live_api_client.get(f"/api/v1/eo/events/{event_id}/attendees?format=csv")
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert buyer_email in csv_res.text
