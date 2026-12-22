"""Run durable thermodynamic-profile refreshes outside the upload worker."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import cast
from uuid import UUID

from sqlalchemy.orm import Session as SASession
from sqlmodel import Session

from tricycle_reaction_db.application.services.thermodynamic_profile_recovery import (
    ProfileDependencyAudit,
    recover_profile_refresh_dependencies,
)
from tricycle_reaction_db.application.services.thermodynamic_profile_refresh import (
    refresh_pending_mapped_reaction_profiles,
)
from tricycle_reaction_db.core.config import get_settings
from tricycle_reaction_db.core.worker_health import record_progress
from tricycle_reaction_db.db.session import dispose_engine, session_factory

logger = logging.getLogger(__name__)


class ThermodynamicProfileRefreshWorker:
    """Consume the coalesced profile queue in a maintenance process.

    This process intentionally owns no MolOP pool and no upload leases.  The
    profile calculation uses synchronous ORM work internally, so keeping it in
    this separate service prevents a large refresh from blocking parsing,
    persistence, or upload-queue heartbeats.
    """

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        settings = get_settings().ingestion
        loop = asyncio.get_running_loop()
        next_audit = 0.0
        cursor: UUID | None = None
        scanned_in_cycle = 0
        try:
            while stop_event is None or not stop_event.is_set():
                audit_ok = True
                if loop.time() >= next_audit:
                    try:
                        async with session_factory() as session:
                            audit_cursor = cursor

                            def audit_page(
                                sync_session: SASession,
                                after_id: UUID | None = audit_cursor,
                            ) -> ProfileDependencyAudit:
                                return recover_profile_refresh_dependencies(
                                    cast(Session, sync_session),
                                    after_id=after_id,
                                    batch_size=settings.profile_refresh_worker_audit_batch_size,
                                )

                            audit = await session.run_sync(audit_page)
                            await session.commit()
                        cursor = audit.next_cursor
                        scanned_in_cycle += audit.scanned
                        if audit.enqueued:
                            logger.info(
                                "profile dependency audit recovered jobs=%d topology_references=%d",
                                audit.enqueued,
                                audit.topology_replacements,
                            )
                        if cursor is None:
                            logger.info(
                                "profile dependency audit cycle scanned=%d", scanned_in_cycle
                            )
                            scanned_in_cycle = 0
                            next_audit = (
                                loop.time() + settings.profile_refresh_worker_audit_pause_seconds
                            )
                    except Exception:
                        audit_ok = False
                        # Keep the cursor unchanged and retry this page. A transient
                        # audit failure must not prevent already queued work running.
                        logger.exception("profile audit failed, retaining cursor for retry")
                refreshed = await refresh_pending_mapped_reaction_profiles(
                    # Bound queue draining so continuous imports cannot starve
                    # the next dependency-audit page or worker shutdown.
                    limit=settings.upload_worker_profile_refresh_batch_size * 4,
                    allow_while_busy=False,
                    reason="profile-refresh-worker",
                )
                if not refreshed:
                    logger.warning("profile refresh pass failed; retrying after poll interval")
                elif audit_ok:
                    record_progress(
                        "idle",
                        poll_seconds=settings.profile_refresh_worker_poll_interval_seconds,
                    )
                if stop_event is None:
                    await asyncio.sleep(settings.profile_refresh_worker_poll_interval_seconds)
                else:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(
                            stop_event.wait(),
                            timeout=settings.profile_refresh_worker_poll_interval_seconds,
                        )
        finally:
            await dispose_engine()


async def _run_worker() -> None:
    await ThermodynamicProfileRefreshWorker().run()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
    try:
        asyncio.run(_run_worker())
    except KeyboardInterrupt:
        logger.info("profile refresh worker stopped")


__all__ = ["ThermodynamicProfileRefreshWorker", "main"]
