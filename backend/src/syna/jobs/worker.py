"""The worker process: ``syna worker`` (``make worker`` in development).

It runs the jobs of every queue, the periodic tasks and the sweepers. Every
worker records a heartbeat in ``procrastinate_workers`` every few seconds; the
row is removed when it stops cleanly, and the jobs of a worker that stopped
sending heartbeats are put back in the queue by ``jobs.recover_stalled``.
Several workers can run at the same time, on one or more machines.
"""

import logging
import socket

from syna.config import get_settings
from syna.crypto import verify_secret_key
from syna.db import SessionLocal, engine, make_engine
from syna.extensions import load_extensions
from syna.jobs import app, load_tasks

logger = logging.getLogger("syna.worker")

# Seconds between heartbeats.
HEARTBEAT_INTERVAL = 10.0


async def run(*, concurrency: int = 4, queues: list[str] | None = None, wait: bool = True) -> None:
    """Run jobs until stopped (SIGINT, SIGTERM), or until the queues are empty when not ``wait``."""
    load_extensions()
    load_tasks()
    settings = get_settings()
    worker_engine = make_engine(settings.worker_db_pool_size, settings.worker_db_max_overflow)
    SessionLocal.configure(bind=worker_engine)
    try:
        async with SessionLocal() as session:
            await verify_secret_key(session)
            await session.commit()
        async with app.open_async():
            logger.info("Worker started with concurrency %d", concurrency)
            await app.run_worker_async(
                name=socket.gethostname(),
                concurrency=concurrency,
                queues=queues,
                wait=wait,
                # Finished jobs only clutter the table; failures stay for the status page.
                delete_jobs="successful",
                update_heartbeat_interval=HEARTBEAT_INTERVAL,
                install_signal_handlers=wait,
            )
    finally:
        SessionLocal.configure(bind=engine)
        await worker_engine.dispose()
