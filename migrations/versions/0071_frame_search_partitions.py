"""Mark changed frame search partitions in the same transaction as each slice."""

import sqlalchemy as sa
from alembic import op

revision = "0071_frame_search_partitions"
down_revision = "0070_frame_catalog_rank"
branch_labels = None
depends_on = None

_EVENTS = {
    "insert": "NEW TABLE AS added",
    "update": "OLD TABLE AS removed NEW TABLE AS added",
    "delete": "OLD TABLE AS removed",
}

# Bound the in-process search directory by measuring both the document bytes
# and the number of aliases. The UUID changes even on a same-size rename.
_TOTALS = """
    SELECT hashtext(result_key) & 255 AS part, gen_random_uuid(),
           sum(sign * (octet_length(search_text)::bigint
                + (cardinality(projects) - 1) * octet_length(result_key)
                + 192 * cardinality(projects))) AS estimated_bytes
    FROM ({source}) s GROUP BY 1 ORDER BY 1
"""


def _trigger(event: str, tables: str) -> None:
    sources = []
    if "removed" in tables:
        sources.append("SELECT -1 AS sign, * FROM removed")
    if "added" in tables:
        sources.append("SELECT 1 AS sign, * FROM added")
    totals = _TOTALS.format(source=" UNION ALL ".join(sources))
    op.execute(
        f"""
        CREATE FUNCTION mark_frame_search_{event}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO frame_search_partition AS p (part, version, estimated_bytes)
            {totals}
            ON CONFLICT (part) DO UPDATE
                SET version = excluded.version,
                    estimated_bytes = p.estimated_bytes + excluded.estimated_bytes;
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        f"CREATE TRIGGER mark_frame_search_{event} AFTER {event} ON frame_catalog_slice "
        f"REFERENCING {tables} FOR EACH STATEMENT EXECUTE FUNCTION mark_frame_search_{event}()"
    )


def upgrade() -> None:
    op.create_table(
        "frame_search_partition",
        sa.Column("part", sa.SmallInteger(), primary_key=True, autoincrement=False),
        sa.Column("version", sa.Uuid(), nullable=False),
        sa.Column("estimated_bytes", sa.BigInteger(), nullable=False),
    )
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("LOCK TABLE frame_catalog_slice IN SHARE ROW EXCLUSIVE MODE")
    op.execute(
        "INSERT INTO frame_search_partition (part, version, estimated_bytes) "
        + _TOTALS.format(source="SELECT 1 AS sign, * FROM frame_catalog_slice")
    )
    op.create_index(
        "ix_frame_catalog_slice_part",
        "frame_catalog_slice",
        [sa.text("(hashtext(result_key) & 255)")],
    )
    for event, tables in _EVENTS.items():
        _trigger(event, tables)
    op.execute("""
        CREATE FUNCTION clear_frame_search() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM frame_search_partition;
            RETURN NULL;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER mark_frame_search_truncate AFTER TRUNCATE ON frame_catalog_slice
        FOR EACH STATEMENT EXECUTE FUNCTION clear_frame_search()
    """)
    op.execute("ANALYZE frame_catalog_slice")


def downgrade() -> None:
    for event in _EVENTS:
        op.execute(f"DROP TRIGGER mark_frame_search_{event} ON frame_catalog_slice")
        op.execute(f"DROP FUNCTION mark_frame_search_{event}()")
    op.execute("DROP TRIGGER mark_frame_search_truncate ON frame_catalog_slice")
    op.execute("DROP FUNCTION clear_frame_search()")
    op.drop_index("ix_frame_catalog_slice_part", table_name="frame_catalog_slice")
    op.drop_table("frame_search_partition")
