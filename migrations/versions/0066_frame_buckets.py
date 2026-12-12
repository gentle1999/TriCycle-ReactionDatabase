"""Index frame positions in UUID order without storing project visibility."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision = "0066_frame_buckets"
down_revision = "0065_revision_frame_counts"
branch_labels = None
depends_on = None

_TRANSITIONS = {
    "insert": "REFERENCING NEW TABLE AS new_frames",
    "delete": "REFERENCING OLD TABLE AS old_frames",
    "update": "REFERENCING OLD TABLE AS old_frames NEW TABLE AS new_frames",
    "truncate": "",
}

# The leading 40 bits preserve UUID ordering even for imported non-v7 IDs.
_GROUPS = """
    SELECT parse_revision_id,
           ('x' || left(replace(id::text, '-', ''), 10))::bit(40)::bigint AS bucket,
           parse_completeness = 'complete' AS complete,
           array_agg(file_frame_index) AS positions
    FROM {source}
    GROUP BY 1, 2, 3 ORDER BY 1, 2, 3
"""


def upgrade() -> None:
    op.create_table(
        "parse_revision_frame_bucket",
        sa.Column(
            "parse_revision_id",
            sa.Uuid(),
            sa.ForeignKey("parse_revision.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("bucket", sa.BigInteger(), primary_key=True),
        sa.Column("complete", sa.Boolean(), primary_key=True),
        sa.Column("positions", ARRAY(sa.Integer()), nullable=False),
    )
    # Apply deltas under the row lock taken by UPDATE / ON CONFLICT. Empty
    # buckets carry no positions and disappear with their revision.
    op.execute(
        f"""
        CREATE FUNCTION sync_parse_revision_frame_bucket() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'TRUNCATE' THEN
                DELETE FROM parse_revision_frame_bucket;
                RETURN NULL;
            END IF;
            IF TG_OP IN ('DELETE', 'UPDATE') THEN
                UPDATE parse_revision_frame_bucket AS b
                SET positions = ARRAY(
                    SELECT unnest(b.positions) EXCEPT SELECT unnest(delta.positions)
                )
                FROM ({_GROUPS.format(source="old_frames")}) AS delta
                WHERE b.parse_revision_id = delta.parse_revision_id
                  AND b.bucket = delta.bucket AND b.complete = delta.complete;
            END IF;
            IF TG_OP IN ('INSERT', 'UPDATE') THEN
                INSERT INTO parse_revision_frame_bucket AS b
                    (parse_revision_id, bucket, complete, positions)
                {_GROUPS.format(source="new_frames")}
                ON CONFLICT (parse_revision_id, bucket, complete) DO UPDATE
                SET positions = b.positions || EXCLUDED.positions;
            END IF;
            RETURN NULL;
        END
        $$
        """
    )
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("LOCK TABLE calculation_frame IN SHARE ROW EXCLUSIVE MODE")
    op.execute(
        "INSERT INTO parse_revision_frame_bucket "
        "(parse_revision_id, bucket, complete, positions) "
        + _GROUPS.format(source="calculation_frame")
    )
    for operation, transitions in _TRANSITIONS.items():
        op.execute(
            f"CREATE TRIGGER revision_frame_bucket_after_{operation} "
            f"AFTER {operation} ON calculation_frame {transitions} "
            "FOR EACH STATEMENT EXECUTE FUNCTION sync_parse_revision_frame_bucket()"
        )
    op.execute("ANALYZE parse_revision_frame_bucket")


def downgrade() -> None:
    for operation in _TRANSITIONS:
        op.execute(f"DROP TRIGGER revision_frame_bucket_after_{operation} ON calculation_frame")
    op.execute("DROP FUNCTION sync_parse_revision_frame_bucket()")
    op.drop_table("parse_revision_frame_bucket")
