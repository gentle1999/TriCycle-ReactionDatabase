import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from tests.config_helpers import application_settings, copied_application_settings
from tricycle_reaction_db.application.services.thermodynamic_profile_recovery import (
    ProfileDependencyAudit,
)
from tricycle_reaction_db.core.config import ApplicationSettings
from tricycle_reaction_db.dev import profile_refresh_worker as worker


def _settings(**domains: dict[str, object]) -> ApplicationSettings:
    return copied_application_settings(application_settings(_env_file=None), **domains)


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_first_audit", [False, True])
async def test_worker_audits_without_queue_and_bounds_draining(monkeypatch, fail_first_audit):
    stop = asyncio.Event()
    next_id = uuid4()
    seen_cursors = []
    limits = []
    commits = []

    def recover(session, *, after_id, batch_size):
        seen_cursors.append(after_id)
        assert batch_size == 256
        if fail_first_audit and len(seen_cursors) == 1:
            raise RuntimeError("temporary database failure")
        return ProfileDependencyAudit(256, 0, 0, next_id)

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def run_sync(self, callback):
            return callback(self)

        async def commit(self):
            commits.append(True)

    async def drain(**kwargs):
        limits.append(kwargs["limit"])
        if len(limits) == 2:
            stop.set()
        return True

    monkeypatch.setattr(worker, "session_factory", Session)
    monkeypatch.setattr(worker, "recover_profile_refresh_dependencies", recover)
    monkeypatch.setattr(worker, "refresh_pending_mapped_reaction_profiles", drain)
    monkeypatch.setattr(worker, "dispose_engine", AsyncMock())
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: _settings(
            ingestion={
                "profile_refresh_worker_audit_batch_size": 256,
                "upload_worker_profile_refresh_batch_size": 32,
                "profile_refresh_worker_poll_interval_seconds": 0.001,
            }
        ),
    )
    await worker.ThermodynamicProfileRefreshWorker().run(stop)
    assert seen_cursors == [None, None if fail_first_audit else next_id]
    assert limits == [128, 128]
    assert len(commits) == (1 if fail_first_audit else 2)
    worker.dispose_engine.assert_awaited_once()


@pytest.mark.asyncio
async def test_audit_pause_does_not_pause_job_consumption(monkeypatch):
    stop = asyncio.Event()
    session = AsyncMock()
    session.run_sync.return_value = ProfileDependencyAudit(2, 0, 0, None)
    context = AsyncMock()
    context.__aenter__.return_value = session
    drains = 0

    async def drain(**kwargs):
        nonlocal drains
        drains += 1
        if drains == 4:
            stop.set()
        return True

    settings = _settings(
        ingestion={
            "profile_refresh_worker_poll_interval_seconds": 0.001,
            "profile_refresh_worker_audit_pause_seconds": 300,
        }
    )
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    monkeypatch.setattr(worker, "session_factory", lambda: context)
    monkeypatch.setattr(worker, "refresh_pending_mapped_reaction_profiles", drain)
    monkeypatch.setattr(worker, "dispose_engine", AsyncMock())
    await asyncio.wait_for(worker.ThermodynamicProfileRefreshWorker().run(stop), 2)
    session.commit.assert_awaited_once()
    assert drains == 4
