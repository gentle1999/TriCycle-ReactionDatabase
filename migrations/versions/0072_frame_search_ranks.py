"""Version ordered frame ranges and persist exact, permission-scoped search ranks."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0072_frame_search_ranks"
down_revision = "0071_frame_search_partitions"
branch_labels = None
depends_on = None

_EVENTS = {
    "insert": "NEW TABLE AS added",
    "update": "OLD TABLE AS removed NEW TABLE AS added",
    "delete": "OLD TABLE AS removed",
}

# Every source can be a reader's first visible bucket. Touch both the old
# and new paths, even when only a later alias changed its name.
_MARK = """
    INSERT INTO frame_search_block (shift, block, version)
    SELECT shift, block, gen_random_uuid() FROM (
        SELECT DISTINCT shift, b >> shift AS block
        FROM ({source}) s, unnest(s.buckets) b, (VALUES (8), (16)) levels(shift)
    ) changed ORDER BY shift, block
    ON CONFLICT (shift, block) DO UPDATE SET version = excluded.version
"""


def _trigger(event: str, tables: str) -> None:
    sources = [f"SELECT buckets FROM {t}" for t in ("removed", "added") if t in tables]
    mark = _MARK.format(source=" UNION ALL ".join(sources))
    op.execute(
        f"""
        CREATE FUNCTION mark_frame_blocks_{event}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            {mark};
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        f"CREATE TRIGGER mark_frame_blocks_{event} AFTER {event} ON frame_catalog_slice "
        f"REFERENCING {tables} FOR EACH STATEMENT EXECUTE FUNCTION mark_frame_blocks_{event}()"
    )


def upgrade() -> None:
    op.create_table(
        "frame_search_block",
        sa.Column("shift", sa.SmallInteger(), primary_key=True),
        sa.Column("block", sa.BigInteger(), primary_key=True),
        sa.Column("version", sa.Uuid(), nullable=False),
    )
    op.create_table(
        "frame_search_directory",
        sa.Column("digest", sa.LargeBinary(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "frame_search_rank",
        sa.Column(
            "digest",
            sa.LargeBinary(),
            sa.ForeignKey("frame_search_directory.digest", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("shift", sa.SmallInteger(), primary_key=True),
        sa.Column("block", sa.BigInteger(), primary_key=True),
        sa.Column("version", sa.Uuid(), nullable=False),
        sa.Column("hits", sa.BigInteger(), nullable=False),
        sa.Column("children", ARRAY(sa.BigInteger()), nullable=False),
        sa.Column("stops", ARRAY(sa.BigInteger()), nullable=False),
    )
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("LOCK TABLE frame_catalog_slice IN SHARE ROW EXCLUSIVE MODE")
    op.execute(_MARK.format(source="SELECT buckets FROM frame_catalog_slice"))
    for event, tables in _EVENTS.items():
        _trigger(event, tables)
    op.execute("""
        CREATE FUNCTION clear_frame_blocks() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM frame_search_block;
            DELETE FROM frame_search_directory;
            RETURN NULL;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER mark_frame_blocks_truncate AFTER TRUNCATE ON frame_catalog_slice
        FOR EACH STATEMENT EXECUTE FUNCTION clear_frame_blocks()
    """)
    op.execute("ANALYZE frame_search_block")


def downgrade() -> None:
    for event in _EVENTS:
        op.execute(f"DROP TRIGGER mark_frame_blocks_{event} ON frame_catalog_slice")
        op.execute(f"DROP FUNCTION mark_frame_blocks_{event}()")
    op.execute("DROP TRIGGER mark_frame_blocks_truncate ON frame_catalog_slice")
    op.execute("DROP FUNCTION clear_frame_blocks()")
    op.drop_table("frame_search_rank")
    op.drop_table("frame_search_directory")
    op.drop_table("frame_search_block")
