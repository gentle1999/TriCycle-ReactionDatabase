import asyncio
from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID

import pytest

from tricycle_reaction_db.application.services.artifact_counts import (
    can_share_artifact_count,
    workspace_artifact_count,
)
from tricycle_reaction_db.application.services.query_visibility import QueryVisibilityScope

SCOPE = QueryVisibilityScope(
    principal=None,
    project_ids=frozenset({UUID(int=1), UUID(int=2)}),
    requested_project_permitted=True,
    workspace=True,
)


class Session:
    def __init__(self, *, snapshot="A", value=17, pause=False):
        self.snapshot = snapshot
        self.value = value
        self.executions = 0
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.settings = []
        if not pause:
            self.resume.set()

    def get_bind(self):
        return "same-engine"

    async def execute(self, statement, params=None):
        if "pg_current_snapshot" in str(statement):
            return SimpleNamespace(one=lambda: (self.snapshot, True, "4MB", True))
        self.settings.append(params["previous"] if params else "32MB")

    async def exec(self, statement):
        self.executions += 1
        self.started.set()
        await self.resume.wait()
        return SimpleNamespace(one=lambda: self.value)


@pytest.mark.asyncio
async def test_only_concurrent_reads_of_the_same_snapshot_and_scope_share_counts():
    leader = Session(pause=True)
    first = asyncio.create_task(workspace_artifact_count(leader, SCOPE))
    await asyncio.wait_for(leader.started.wait(), 1)
    follower = Session()
    second = asyncio.create_task(workspace_artifact_count(follower, SCOPE))
    await asyncio.sleep(0)
    assert not second.done()
    other = replace(SCOPE, project_ids=frozenset({UUID(int=1), UUID(int=3)}))
    assert await workspace_artifact_count(Session(value=9), other) == 9
    assert await workspace_artifact_count(Session(snapshot="B", value=11), SCOPE) == 11
    leader.resume.set()
    assert await first == await second == 17
    assert leader.settings == ["32MB", "4MB"]
    assert follower.executions == 0 and not follower.settings
    assert await workspace_artifact_count(Session(value=12), SCOPE) == 12


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_leader", [False, True])
async def test_cancellation_never_cancels_another_count_request(cancel_leader):
    leader = Session(pause=True)
    first = asyncio.create_task(workspace_artifact_count(leader, SCOPE))
    await asyncio.wait_for(leader.started.wait(), 1)
    follower = Session()
    second = asyncio.create_task(workspace_artifact_count(follower, SCOPE))
    await asyncio.sleep(0)
    cancelled, survivor = (first, second) if cancel_leader else (second, first)
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    leader.resume.set()
    assert await asyncio.wait_for(survivor, 1) == 17
    assert follower.executions == int(cancel_leader)


def test_restricted_or_single_project_queries_cannot_use_the_shared_count():
    for changes in (
        {"requested_project_permitted": False},
        {"requested_project_id": UUID(int=1)},
        {"project_ids": frozenset({UUID(int=1)})},
        {"unrestricted": True},
        {"workspace": False},
    ):
        assert not can_share_artifact_count(replace(SCOPE, **changes))
