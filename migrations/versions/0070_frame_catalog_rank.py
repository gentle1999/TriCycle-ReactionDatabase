"""Maintain two levels of rank totals for workspace frame page seeks."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0070_frame_catalog_rank"
down_revision = "0069_frame_number_index"
branch_labels = None
depends_on = None

# Exactly one source can win per reader: its project must be readable and
# all preceding projects hidden. Count matching positions unconditionally
# for that winner. A matching name/key contributes only the remaining
# positions, and a different alias can do so only when its owner is visible.
# Store the shared positional part of "/21", " 21" and " · 21" as "#21".
# Literal text matches for each of those forms are independent.
_LEAVES = """
    SELECT t.term, s.buckets[i] >> 8 AS block, s.projects[i] AS project_id,
           s.projects[1:i-1] AS preceding, t.aliases, sum(s.sign * t.hits) AS hits
    FROM ({source}) s
    JOIN frame_number_pattern p ON p.digest = sha256(array_send(s.positions))
    CROSS JOIN LATERAL generate_subscripts(s.projects, 1) i
    CROSS JOIN LATERAL (
        SELECT '' AS term, '{{}}'::uuid[] AS aliases, cardinality(s.positions) AS hits
        UNION ALL
        SELECT replace(key, '/', '#'), '{{}}'::uuid[], value::int FROM jsonb_each_text(p.matches)
        WHERE length(ltrim(key, '/')) <= 3
        UNION ALL
        SELECT token,
               CASE WHEN cardinality(s.projects) = 1 OR strpos(s.result_key, token) > 0
                         OR strpos(s.labels[i], token) > 0 THEN '{{}}'::uuid[]
                    ELSE ARRAY(SELECT DISTINCT owner
                               FROM unnest(s.projects, s.labels) a(owner, label)
                               WHERE strpos(label, token) > 0 ORDER BY owner) END,
               cardinality(s.positions) - coalesce((p.matches ->> position_token)::int, 0)
        FROM frame_rank_terms(s.search_text)
    ) t
    WHERE NOT (s.projects[i] = ANY(s.projects[1:i-1])) AND t.hits > 0
    GROUP BY 1, 2, 3, 4, 5
"""

_RANKS = """
    WITH leaves AS MATERIALIZED ({leaves})
    SELECT term, 8 AS shift, block, project_id, preceding, aliases, hits
    FROM leaves WHERE hits <> 0
    UNION ALL
    SELECT term, 16, block >> 8, project_id, preceding, aliases, sum(hits)::bigint
    FROM leaves GROUP BY 1, 3, 4, 5, 6 HAVING sum(hits) <> 0
"""
_EVENTS = {
    "insert": "NEW TABLE AS added",
    "delete": "OLD TABLE AS removed",
    "update": "OLD TABLE AS removed NEW TABLE AS added",
}


def _ranks(source: str) -> str:
    return _RANKS.format(leaves=_LEAVES.format(source=source))


def _apply(source: str) -> str:
    # Acquire row locks in the same order on multi-row changes.
    return f"""
        INSERT INTO frame_catalog_rank AS r
        {_ranks(source)}
        ORDER BY 1, 2, 3, 4, 5, 6
        ON CONFLICT (term, shift, block, project_id, preceding, aliases)
        DO UPDATE SET hits = r.hits + excluded.hits
    """


def _trigger(event: str, tables: str) -> None:
    sources = []
    if "added" in tables:
        sources.append("SELECT 1 AS sign, * FROM added")
    if "removed" in tables:
        sources.append("SELECT -1 AS sign, * FROM removed")
    # Trigger names put these after index_frame_numbers_* so new patterns exist.
    op.execute(
        f"""
        CREATE FUNCTION rank_frame_slices_{event}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            {_apply(" UNION ALL ".join(sources))};
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        f"CREATE TRIGGER rank_frame_slices_{event} AFTER {event} ON frame_catalog_slice "
        f"REFERENCING {tables} FOR EACH STATEMENT EXECUTE FUNCTION rank_frame_slices_{event}()"
    )


def upgrade() -> None:
    op.create_table(
        "frame_catalog_rank",
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column("shift", sa.SmallInteger(), nullable=False),
        sa.Column("block", sa.BigInteger(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("preceding", ARRAY(sa.Uuid()), nullable=False),
        sa.Column("aliases", ARRAY(sa.Uuid()), nullable=False),
        sa.Column("hits", sa.BigInteger(), nullable=False),
    )
    op.execute("""
        CREATE FUNCTION frame_rank_terms(document text)
        RETURNS TABLE(token text, position_token text)
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT ROWS 60 AS $$
            WITH runs AS (
                SELECT m[1] AS prefix, m[2] AS digits
                FROM regexp_matches(document, '(/| ?· | )?([0-9]+)', 'g') m
            )
            SELECT substring(digits FROM i FOR n), substring(digits FROM i FOR n)
            FROM runs, generate_series(1, length(digits)) i, generate_series(1, 3) n
            WHERE i + n - 1 <= length(digits)
            UNION
            SELECT p || left(digits, n), '/' || left(digits, n)
            FROM runs, (VALUES ('/'), (' '), ('· '), (' · ')) AS t(p),
                 generate_series(1, 3) n
            WHERE right(prefix, length(p)) = p AND n <= length(digits)
            UNION SELECT '.log', '.log' WHERE strpos(document, '.log') > 0
        $$
    """)
    op.execute("""
        CREATE FUNCTION frame_rank_blocks(buckets bigint[]) RETURNS bigint[]
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$
            SELECT ARRAY(SELECT b >> 8 FROM unnest(buckets) b)
        $$
    """)
    op.execute("SET LOCAL lock_timeout = '3s'")
    # Build from a snapshot without blocking uploads. Only the catch-up,
    # index creation and trigger installation require a writer lock.
    op.execute("SET LOCAL work_mem = '128MB'")
    op.execute("CREATE TEMP TABLE rank_snapshot ON COMMIT DROP AS TABLE frame_catalog_slice")
    op.execute("ANALYZE rank_snapshot")
    op.execute(
        f"""INSERT INTO frame_catalog_rank
            {_ranks("SELECT 1 AS sign, * FROM rank_snapshot")}
            ORDER BY 1, 2, 3, 4, 5, 6"""
    )
    op.create_primary_key(
        "frame_catalog_rank_pkey",
        "frame_catalog_rank",
        ["term", "shift", "block", "project_id", "preceding", "aliases"],
    )
    op.execute("LOCK TABLE frame_catalog_slice IN SHARE ROW EXCLUSIVE MODE")
    op.execute(
        _apply("""
            SELECT 1 AS sign, *
            FROM (TABLE frame_catalog_slice EXCEPT ALL TABLE rank_snapshot) added
            UNION ALL
            SELECT -1 AS sign, *
            FROM (TABLE rank_snapshot EXCEPT ALL TABLE frame_catalog_slice) removed
        """)
    )
    op.create_index(
        "ix_frame_catalog_slice_blocks",
        "frame_catalog_slice",
        [sa.text("frame_rank_blocks(buckets)")],
        postgresql_using="gin",
    )
    for event, tables in _EVENTS.items():
        _trigger(event, tables)
    op.execute("""
        CREATE FUNCTION clear_frame_ranks() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM frame_catalog_rank;
            RETURN NULL;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER rank_frame_slices_truncate AFTER TRUNCATE ON frame_catalog_slice
        FOR EACH STATEMENT EXECUTE FUNCTION clear_frame_ranks()
    """)
    op.execute("ANALYZE frame_catalog_rank")
    op.execute("ANALYZE frame_catalog_slice")


def downgrade() -> None:
    for event in _EVENTS:
        op.execute(f"DROP TRIGGER rank_frame_slices_{event} ON frame_catalog_slice")
        op.execute(f"DROP FUNCTION rank_frame_slices_{event}()")
    op.execute("DROP TRIGGER rank_frame_slices_truncate ON frame_catalog_slice")
    op.execute("DROP FUNCTION clear_frame_ranks()")
    op.drop_index("ix_frame_catalog_slice_blocks", table_name="frame_catalog_slice")
    op.execute("DROP FUNCTION frame_rank_blocks(bigint[])")
    op.execute("DROP FUNCTION frame_rank_terms(text)")
    op.drop_table("frame_catalog_rank")
