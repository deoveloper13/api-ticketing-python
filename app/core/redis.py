"""Klien Redis async untuk antrean e-ticket/QR, rate limiting, dan token revocation."""

import json
from typing import Any

from redis.asyncio import Redis

from app.core.config import settings

NOTIFICATION_QUEUE_KEY = "queue:notification_qr"

_redis_client: Redis | None = None


async def init_redis() -> Redis:
    """Inisialisasi koneksi Redis saat aplikasi FastAPI mulai berjalan."""
    global _redis_client
    if _redis_client is None:
        _redis_client = Redis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
        )
    return _redis_client


async def close_redis() -> None:
    """Menutup koneksi Redis dengan rapi saat aplikasi berhenti."""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None


def get_redis() -> Redis:
    """Mengambil instance klien Redis yang sudah diinisialisasi."""
    if _redis_client is None:
        raise RuntimeError("Klien Redis belum diinisialisasi. Pastikan lifespan app berjalan.")
    return _redis_client


async def check_redis_health() -> bool:
    """Memeriksa apakah Redis merespons PING."""
    try:
        client = await init_redis()
        return bool(await client.ping())
    except Exception:
        return False


async def enqueue_notification_job(payload: dict[str, Any]) -> None:
    """Memasukkan tugas pengiriman e-ticket & QR Code ke antrean Redis."""
    client = get_redis()
    await client.rpush(NOTIFICATION_QUEUE_KEY, json.dumps(payload))


async def check_rate_limit(key: str, max_requests: int, window_seconds: int) -> bool:
    """
    Pembatas laju sederhana (fixed-window) berbasis Redis.
    Mengembalikan True jika request masih diizinkan, False jika melebihi batas.
    """
    client = get_redis()
    current_count = await client.incr(key)
    if current_count == 1:
        await client.expire(key, window_seconds)
    return current_count <= max_requests
