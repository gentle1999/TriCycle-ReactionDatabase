"""Exact content counts shared by the workspace file page and overview."""

import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy import func, text
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from tricycle_reaction_db.application.services.query_visibility import QueryVisibilityScope
from tricycle_reaction_db.core.observability import WORKSPACE_ARTIFACT_COUNTS
from tricycle_reaction_db.db.models import ArtifactFile


def deduplicate_artifacts(scope: QueryVisibilityScope) -> bool:
    # The project/digest unique constraint already covers single-project views.
    return scope.workspace and len(scope.project_ids) > 1


def artifact_count_expression(scope: QueryVisibilityScope) -> Any:
    if deduplicate_artifacts(scope):
        # The digest is lowercase ASCII and can use bytewise comparisons.
        return func.count(func.distinct(col(ArtifactFile.content_sha256).collate("C")))
    return func.count()


def can_share_artifact_count(scope: QueryVisibilityScope) -> bool:
    return (
        deduplicate_artifacts(scope)
        and scope.uses_project_owned_fast_path
        and scope.requested_project_id is None
    )


# Only simultaneous, unfiltered reads in the same database snapshot can
# share a count. Nothing survives the request that calculates the result.
_pending: dict[tuple[object, frozenset[UUID], str], asyncio.Future[int | None]] = {}


async def workspace_artifact_count(session: AsyncSession, scope: QueryVisibilityScope) -> int:
    """Count inside the caller's repeatable-read transaction, including its page."""
    if not can_share_artifact_count(scope):
        raise ValueError("expected an authorized multi-project workspace")
    snapshot, read_only, work_mem, increase = (
        await session.execute(
            text(
                """
                SELECT pg_current_snapshot()::text,
                       pg_current_xact_id_if_assigned() IS NULL
                           AND current_setting('transaction_isolation') = 'repeatable read',
                       current_setting('work_mem'),
                       pg_size_bytes(current_setting('work_mem')) < pg_size_bytes('32MB')
                """
            )
        )
    ).one()
    key = (session.get_bind(), scope.project_ids, snapshot)
    pending = _pending.get(key) if read_only else None
    if pending is not None:
        shared = await asyncio.shield(pending)
        if shared is not None:
            WORKSPACE_ARTIFACT_COUNTS.labels(source="shared").inc()
            return shared
        # The first request was cancelled or failed. Use this request's own
        # connection and transaction instead of propagating its cancellation.
    leader = read_only and pending is None
    if leader:
        pending = asyncio.get_running_loop().create_future()
        _pending[key] = pending
    result = None
    try:
        # One DISTINCT sort otherwise spills on a large workspace. Restore
        # the previous value before running any joins or frame queries.
        if increase:
            await session.execute(text("SET LOCAL work_mem = '32MB'"))
        count = await session.exec(
            select(artifact_count_expression(scope))
            .select_from(ArtifactFile)
            .where(scope.artifact_predicate())
        )
        if increase:
            await session.execute(
                text("SELECT set_config('work_mem', :previous, true)"), {"previous": work_mem}
            )
        result = int(count.one())
        WORKSPACE_ARTIFACT_COUNTS.labels(source="computed").inc()
        return result
    finally:
        if leader:
            _pending.pop(key).set_result(result)
