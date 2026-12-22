import os
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlmodel import col

from tricycle_reaction_db.application.services.additional_queries import (
    _catalog_page_ids,
    _nonthermal_page_window,
)
from tricycle_reaction_db.application.services.query_visibility import QueryVisibilityScope
from tricycle_reaction_db.db.models import ProjectGeometryCatalog
from tricycle_reaction_db.db.session import dispose_engine, session_factory

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("TRICYCLE_RUN_DATABASE_TESTS") != "1", reason="database tests disabled"
    ),
]


@pytest.mark.asyncio
async def test_index_merge_and_project_pruning_preserve_ties_and_visibility():
    # Projects 2/3 overlap and share timestamps. Project 5 is outside the
    # reader's scope and has records interleaved with the visible projects.
    scope = QueryVisibilityScope(
        principal=None,
        project_ids=frozenset(UUID(int=i) for i in range(1, 5)),
        workspace=True,
        requested_project_permitted=True,
    )
    try:
        async with session_factory() as session:
            await session.execute(
                text(
                    """
                    CREATE TEMP TABLE project_geometry_catalog ON COMMIT DROP AS
                    SELECT lpad(to_hex(p), 32, '0')::uuid AS project_id,
                           lpad(to_hex(i * 10 + p), 32, '0')::uuid AS geometry_id,
                           timestamp '2020-01-01' + ((i / 4) + gap) * interval '1 second'
                               AS geometry_created_at,
                           i % 7 = 0 AS has_thermodynamic_property
                    FROM (VALUES (1, 0), (2, 2000), (3, 2600), (4, 5000), (5, 2000)) t(p, gap)
                    CROSS JOIN generate_series(1, 5600) i
                    """
                )
            )
            await session.execute(
                text(
                    """
                    CREATE TEMP TABLE project_geometry_catalog_count ON COMMIT DROP AS
                    SELECT project_id, count(*) AS geometry_count
                    FROM project_geometry_catalog GROUP BY project_id
                    """
                )
            )
            expected = list(
                (
                    await session.execute(
                        text(
                            """
                            SELECT geometry_id FROM project_geometry_catalog
                            WHERE project_id = ANY(:owners) AND NOT has_thermodynamic_property
                            ORDER BY geometry_created_at, geometry_id
                            """
                        ),
                        {"owners": list(scope.project_ids)},
                    )
                ).scalars()
            )
            assert len(expected) == 19_200
            for offset in (0, 4700, 4798, 8200, 9599, 14_398, 17_000, 19_197, 19_200):
                narrowed, total, skip = await _nonthermal_page_window(
                    session, scope, len(expected), offset, 16
                )
                if offset == 8200:
                    assert narrowed.project_ids == {UUID(int=2), UUID(int=3)}
                    assert (total, skip) == (9600, 3400)
                page = _catalog_page_ids(
                    narrowed,
                    [~col(ProjectGeometryCatalog.has_thermodynamic_property)],
                    col(ProjectGeometryCatalog.geometry_created_at),
                    descending=False,
                    total=total,
                    offset=skip,
                    limit=16,
                )
                # The service restores display order after fetching just these IDs.
                assert set((await session.execute(page)).scalars()) == set(
                    expected[offset : offset + 16]
                )
    finally:
        await dispose_engine()
