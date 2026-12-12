"""Seek within precomputed, scope-independent groups of workspace frames."""

import re
from collections import OrderedDict
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlmodel import col
from sqlmodel.ext.asyncio.session import AsyncSession

from tricycle_reaction_db.application.services.frame_search import frame_search_index
from tricycle_reaction_db.application.services.query_visibility import QueryVisibilityScope
from tricycle_reaction_db.db.models import FrameCatalogEpoch

# 0066 stores the high 40 bits, independent of how the UUID was generated.
_SUFFIX_BITS = 128 - 40
FRAME_SEEK_OFFSET = 256

# All positions in a slice have the same sources ordered by their ID bucket.
# Pick the earliest readable source, even if a later filename matched the search.
_BUCKET = """
    CASE WHEN projects[1] = ANY(:projects) THEN buckets[1]
         ELSE (SELECT min(bucket) FROM unnest(projects, buckets) AS s(project, bucket)
               WHERE project = ANY(:projects))
    END
"""
_VISIBLE = "(projects[1] = ANY(:projects) OR projects && CAST(:projects AS uuid[]))"


def _pattern(term: str) -> str:
    return "%" + term.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def _bucket_counts(
    scope: QueryVisibilityScope, search: str, blocks: list[int]
) -> tuple[str, dict[str, Any]]:
    """Resolve only the small blocks selected by the fixed rank vocabulary."""
    params: dict[str, Any] = {"projects": list(scope.project_ids), "blocks": blocks}
    # Index every candidate block. The first source might be hidden.
    predicate = f"""
        {_VISIBLE} AND frame_rank_blocks(buckets) && CAST(:blocks AS bigint[])
        AND (({_BUCKET}) >> 8) = ANY(:blocks)
    """
    if search:
        params["term"] = _pattern(search)
        full = """
            CASE WHEN cardinality(projects) = 1 OR projects <@ CAST(:projects AS uuid[])
                 THEN search_text LIKE lower(:term) ESCAPE '!'
                 ELSE (result_key || '/') LIKE lower(:term) ESCAPE '!' OR EXISTS (
                    SELECT 1 FROM unnest(projects, labels) AS s(project, label)
                    WHERE project = ANY(:projects) AND label LIKE lower(:term) ESCAPE '!'
                 )
            END
        """
        if search != ".log":
            prefix = search.rstrip("0123456789")
            params["number"] = ("/" if prefix else "") + search[len(prefix) :]
            return (
                f"""
                    SELECT {_BUCKET} AS bucket,
                           sum(CASE WHEN {full} THEN cardinality(s.positions)
                                    ELSE coalesce((p.matches ->> :number)::int, 0) END) AS n
                    FROM frame_catalog_slice s JOIN frame_number_pattern p
                      ON p.digest = sha256(array_send(s.positions))
                    WHERE {predicate} GROUP BY 1
                """,
                params,
            )
        predicate += f" AND ({full})"
    return (
        f"""SELECT {_BUCKET} AS bucket, sum(cardinality(positions)) AS n
            FROM frame_catalog_slice WHERE {predicate} GROUP BY 1""",
        params,
    )


# 0070 stores subtree sizes, independent of users and page sizes. A shared
# slice belongs to the first readable project. The alias bonus applies once
# if any matching alias is readable, even if several projects expose it.
_RANK_VISIBLE = """
    project_id = ANY(:projects) AND NOT (preceding && CAST(:projects AS uuid[]))
    AND (aliases = '{}' OR aliases && CAST(:projects AS uuid[]))
"""
# Walk only the parents overlapping the requested window. Each parent
# contains at most 256 children, each child at most 256 UUID buckets.
_RANK_BLOCKS = text(f"""
    WITH parents AS (
        SELECT block, sum(hits) AS n, sum(sum(hits)) OVER (ORDER BY block) AS hi
        FROM frame_catalog_rank
        WHERE shift = 16 AND term = ANY(:ranks) AND {_RANK_VISIBLE}
        GROUP BY block
    ), children AS (
        SELECT r.block, p.hi - p.n AS base, r.n
        FROM parents p CROSS JOIN LATERAL (
            SELECT block, sum(hits) AS n FROM frame_catalog_rank
            WHERE block BETWEEN (p.block << 8) AND (p.block << 8) + 255
              AND shift = 8 AND term = ANY(:ranks) AND {_RANK_VISIBLE}
            GROUP BY block
        ) r
        WHERE p.hi > :start AND p.hi - p.n < :stop AND p.n > 0
    ), bounds AS (
        SELECT block, n, base + sum(n) OVER (PARTITION BY block >> 8 ORDER BY block) AS hi
        FROM children WHERE n > 0
    )
    SELECT block, hi - n FROM bounds WHERE hi > :start AND hi - n < :stop ORDER BY block
""")


def _rank_terms(search: str) -> list[str]:
    """The positional prefix has the same counts for all four separators."""
    if search in ("", ".log"):
        return [search]
    match = re.fullmatch(r"(/| ?· | )?([0-9]{1,3})", search)
    if not match:
        return []
    return [search, "#" + match[2]] if match[1] else [search]


async def workspace_frame_count(session: AsyncSession, scope: QueryVisibilityScope) -> int:
    if not scope.workspace or not scope.uses_project_owned_fast_path:
        raise ValueError("A readable workspace scope is required")
    total = await session.scalar(
        text(f"""SELECT sum(hits) FROM frame_catalog_rank
                 WHERE shift = 16 AND term = '' AND {_RANK_VISIBLE}"""),
        {"projects": list(scope.project_ids)},
    )
    return int(total or 0)


# Keep only nearby offsets so consecutive pages can skip even the small
# aggregate over the persistent index. The second block covers page boundaries.
_WINDOW = 128
_windows: OrderedDict[tuple[frozenset[UUID], int, str, int], list[tuple[int, int, int]]] = (
    OrderedDict()
)


async def frame_page_ranges(
    session: AsyncSession,
    scope: QueryVisibilityScope,
    search: str,
    offset: int,
    limit: int,
) -> tuple[list[tuple[UUID, UUID]], int]:
    """Use the same repeatable-read snapshot for rank, page and source checks."""
    if not scope.workspace or not scope.uses_project_owned_fast_path:
        raise ValueError("A readable workspace scope is required")
    ranks = _rank_terms(search)
    if not ranks:
        buckets, skip = await frame_search_index.page(
            session, scope.project_ids, search, offset, limit
        )
        return _ranges(buckets), skip
    generation = await session.scalar(select(func.sum(col(FrameCatalogEpoch.changes))))
    start = offset // _WINDOW * _WINDOW
    key = (scope.project_ids, int(generation or 0), search, start)
    rows = _windows.get(key)
    if rows is None or limit > _WINDOW:
        stop = start + _WINDOW + max(_WINDOW, limit)
        selected = (
            await session.execute(
                _RANK_BLOCKS,
                {
                    "ranks": ranks,
                    "projects": list(scope.project_ids),
                    "start": start,
                    "stop": stop,
                },
            )
        ).all()
        if not selected:
            return [], 0
        blocks = [row[0] for row in selected]
        base = int(selected[0][1])
        counts, params = _bucket_counts(scope, search, blocks=blocks)
        statement = text(f"""
            WITH counts AS ({counts}), bounds AS (
                SELECT bucket, n, :base + sum(n) OVER (ORDER BY bucket) AS stop
                FROM counts WHERE n > 0
            )
            SELECT bucket, stop - n AS start, stop FROM bounds
            WHERE stop > :start AND stop - n < :stop ORDER BY bucket
        """)
        result = await session.execute(
            statement, {**params, "base": base, "start": start, "stop": stop}
        )
        rows = [(bucket, int(lo), int(hi)) for bucket, lo, hi in result]
        if limit <= _WINDOW:
            _windows[key] = rows
            while len(_windows) > 32:
                _windows.popitem(last=False)
    else:
        _windows.move_to_end(key)
    page = [(b, lo) for b, lo, hi in rows if hi > offset and lo < offset + limit]
    if not page:
        return [], 0
    return _ranges([b for b, _ in page]), offset - page[0][1]


def _ranges(buckets: list[int]) -> list[tuple[UUID, UUID]]:
    return [(UUID(int=b << _SUFFIX_BITS), UUID(int=((b + 1) << _SUFFIX_BITS) - 1)) for b in buckets]
