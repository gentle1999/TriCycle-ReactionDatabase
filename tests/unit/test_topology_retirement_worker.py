import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from tricycle_reaction_db.application.services.topology_retirement import TopologyRetirementAudit
from tricycle_reaction_db.dev import topology_retirement_worker as worker


@pytest.mark.asyncio
async def test_worker_retries_uncommitted_page_and_wraps_cursor(monkeypatch):
    cursor = uuid4()
    stop = asyncio.Event()
    seen = []

    def audit(session, *, after_id, batch_size, grace_seconds):
        assert (batch_size, grace_seconds) == (12, 30)
        seen.append(after_id)
        if len(seen) == 4:
            stop.set()
        return TopologyRetirementAudit(12, 0, 0, cursor if after_id is None else None)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def run_sync(self, callback):
            return callback(self)

        async def commit(self):
            if len(seen) == 2:
                raise RuntimeError("commit failed")

    settings = SimpleNamespace(
        topology_retirement_worker_batch_size=12,
        topology_retirement_grace_seconds=30,
        topology_retirement_worker_poll_interval_seconds=0.001,
    )
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(ingestion=settings))
    monkeypatch.setattr(worker, "session_factory", Session)
    monkeypatch.setattr(worker, "reconcile_topology_retirement", audit)
    monkeypatch.setattr(worker, "dispose_engine", AsyncMock())
    await asyncio.wait_for(worker.TopologyRetirementWorker().run(stop), timeout=2)
    assert seen == [None, cursor, cursor, None]
    worker.dispose_engine.assert_awaited_once()
