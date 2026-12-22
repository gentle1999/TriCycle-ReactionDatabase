"""Continuously reconcile unused topology records outside upload and query processes."""

import asyncio
import logging
from contextlib import suppress
from functools import partial
from uuid import UUID

from tricycle_reaction_db.application.services.topology_retirement import (
    reconcile_topology_retirement,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.core.worker_health import record_progress
from tricycle_reaction_db.db.session import dispose_engine, session_factory

logger = logging.getLogger(__name__)


class TopologyRetirementWorker:
    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        settings = get_settings().ingestion
        stop = stop_event or asyncio.Event()
        cursor: UUID | None = None
        scanned = 0
        try:
            while not stop.is_set():
                try:
                    async with session_factory() as session:
                        audit = await session.run_sync(
                            partial(
                                reconcile_topology_retirement,
                                after_id=cursor,
                                batch_size=settings.topology_retirement_worker_batch_size,
                                grace_seconds=settings.topology_retirement_grace_seconds,
                            )
                        )
                        await session.commit()
                    cursor = audit.next_cursor
                    scanned += audit.scanned
                    record_progress(
                        "busy" if audit.retired or audit.restored else "idle",
                        poll_seconds=settings.topology_retirement_worker_poll_interval_seconds,
                    )
                    if audit.retired or audit.restored:
                        logger.info(
                            "topology audit retired=%d restored=%d", audit.retired, audit.restored
                        )
                    if cursor is None:
                        logger.info("topology audit cycle scanned=%d", scanned)
                        scanned = 0
                except Exception:
                    logger.exception("topology audit failed; retaining cursor for retry")
                with suppress(TimeoutError):
                    await asyncio.wait_for(
                        stop.wait(),
                        timeout=settings.topology_retirement_worker_poll_interval_seconds,
                    )
        finally:
            await dispose_engine()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
    try:
        asyncio.run(TopologyRetirementWorker().run())
    except KeyboardInterrupt:
        logger.info("topology retirement worker stopped")
