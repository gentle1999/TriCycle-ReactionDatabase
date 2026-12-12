"""Index decimal frame-number substrings once per distinct position list."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision = "0069_frame_number_index"
down_revision = "0068_frame_catalog_slices"
branch_labels = None
depends_on = None

# The pattern dictionary contains no keys, source names, projects or ranks.
# Unreferenced patterns can be reused by a later import; only a live slice
# with the exact same positions can contribute to a search.
_POPULATE = """
    INSERT INTO frame_number_pattern (digest, positions, matches)
    SELECT digest, positions, frame_number_matches(positions)
    FROM (
        SELECT DISTINCT positions, sha256(array_send(positions)) AS digest FROM {source}
    ) d
    WHERE NOT EXISTS (SELECT 1 FROM frame_number_pattern p WHERE p.digest = d.digest)
    ORDER BY digest
    ON CONFLICT (digest) DO NOTHING
"""


def upgrade() -> None:
    op.create_table(
        "frame_number_pattern",
        sa.Column("digest", sa.LargeBinary(), primary_key=True),
        sa.Column("positions", ARRAY(sa.Integer()), nullable=False),
        sa.Column("matches", JSONB(), nullable=False),
    )
    # A number such as 111 counts just once for "1". Prefixes are kept
    # separate: "/1" must never match 21. Text tokens preserve leading zeros.
    op.execute("""
        CREATE FUNCTION frame_number_matches(numbers integer[]) RETURNS jsonb
        LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$
            WITH digits AS (SELECT unnest(numbers)::text AS p),
            tokens AS (
                SELECT DISTINCT p, substring(p FROM i FOR n) AS token
                FROM digits, generate_series(1, length(p)) i,
                     generate_series(1, length(p) - i + 1) n
                UNION ALL
                SELECT p, '/' || left(p, n)
                FROM digits, generate_series(1, length(p)) n
            )
            SELECT coalesce(jsonb_object_agg(token, hits), '{}'::jsonb)
            FROM (SELECT token, count(*) hits FROM tokens GROUP BY token) totals
        $$
    """)
    op.execute(
        f"""
        CREATE FUNCTION index_frame_numbers() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            {_POPULATE.format(source="added")};
            RETURN NULL;
        END
        $$
        """
    )
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("LOCK TABLE frame_catalog_slice IN SHARE ROW EXCLUSIVE MODE")
    op.execute(_POPULATE.format(source="frame_catalog_slice"))
    op.create_index(
        "ix_frame_number_pattern_matches",
        "frame_number_pattern",
        ["matches"],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_frame_catalog_slice_positions",
        "frame_catalog_slice",
        ["positions"],
        postgresql_using="hash",
    )
    op.create_index(
        "ix_frame_catalog_slice_first_bucket",
        "frame_catalog_slice",
        [sa.text("(buckets[1])")],
    )
    for event in ("insert", "update"):
        op.execute(
            f"CREATE TRIGGER index_frame_numbers_{event} AFTER {event} ON frame_catalog_slice "
            "REFERENCING NEW TABLE AS added FOR EACH STATEMENT "
            "EXECUTE FUNCTION index_frame_numbers()"
        )
    op.execute("ANALYZE frame_number_pattern")
    op.execute("ANALYZE frame_catalog_slice")


def downgrade() -> None:
    for event in ("insert", "update"):
        op.execute(f"DROP TRIGGER index_frame_numbers_{event} ON frame_catalog_slice")
    op.drop_index("ix_frame_catalog_slice_first_bucket", table_name="frame_catalog_slice")
    op.drop_index("ix_frame_catalog_slice_positions", table_name="frame_catalog_slice")
    op.execute("DROP FUNCTION index_frame_numbers()")
    op.execute("DROP FUNCTION frame_number_matches(integer[])")
    op.drop_table("frame_number_pattern")
