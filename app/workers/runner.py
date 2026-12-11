"""Entrypoint Background Workers (Expiration Worker + Notification & QR Worker).

Cara menjalankan di lokal:
    cd api && python -m app.workers.runner
"""

import asyncio
import logging
import signal

from app.core.database import engine
from app.core.redis import close_redis, init_redis
from app.workers.expiration_worker import run_expiration_loop
from app.workers.notification_worker import run_notification_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def main() -> None:
    """Menjalankan kedua worker secara paralel dengan graceful shutdown."""
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await init_redis()
    logger.info("Memulai Background Workers (Expiration + Notification/QR)...")

    try:
        await asyncio.gather(
            run_expiration_loop(stop_event, interval_seconds=60),
            run_notification_loop(stop_event),
        )
    finally:
        await close_redis()
        await engine.dispose()
        logger.info("Seluruh Background Workers telah dimatikan dengan aman")


if __name__ == "__main__":
    asyncio.run(main())
