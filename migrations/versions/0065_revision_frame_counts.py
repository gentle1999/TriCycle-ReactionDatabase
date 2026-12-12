"""Count persisted and complete frames per revision without scanning frame payloads."""

import sqlalchemy as sa
from alembic import op

revision = "0065_revision_frame_counts"
down_revision = "0064_shared_parse"
branch_labels = None
depends_on = None

_TRANSITIONS = {
    "insert": "REFERENCING NEW TABLE AS new_frames",
    "delete": "REFERENCING OLD TABLE AS old_frames",
    "update": "REFERENCING OLD TABLE AS old_frames NEW TABLE AS new_frames",
    "truncate": "",
}


def upgrade() -> None:
    op.create_table(
        "parse_revision_frame_count",
        sa.Column(
            "parse_revision_id",
            sa.Uuid(),
            sa.ForeignKey("parse_revision.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("frame_count", sa.BigInteger(), nullable=False),
        sa.Column("complete_frame_count", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "complete_frame_count BETWEEN 0 AND frame_count",
            name="ck_parse_revision_frame_count_bounds",
        ),
    )
    op.execute(
        """
        CREATE FUNCTION sync_parse_revision_frame_count() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'TRUNCATE' THEN
                DELETE FROM parse_revision_frame_count;
                RETURN NULL;
            END IF;
            IF TG_OP IN ('DELETE', 'UPDATE') THEN
                UPDATE parse_revision_frame_count AS c
                SET frame_count = c.frame_count - delta.n,
                    complete_frame_count = c.complete_frame_count - delta.complete
                FROM (
                    SELECT parse_revision_id, count(*) AS n,
                           count(*) FILTER (WHERE parse_completeness = 'complete') AS complete
                    FROM old_frames GROUP BY parse_revision_id
                ) AS delta
                WHERE c.parse_revision_id = delta.parse_revision_id;
            END IF;
            IF TG_OP IN ('INSERT', 'UPDATE') THEN
                INSERT INTO parse_revision_frame_count AS c
                    (parse_revision_id, frame_count, complete_frame_count)
                SELECT parse_revision_id, count(*),
                       count(*) FILTER (WHERE parse_completeness = 'complete')
                FROM new_frames GROUP BY parse_revision_id ORDER BY parse_revision_id
                ON CONFLICT (parse_revision_id) DO UPDATE
                SET frame_count = c.frame_count + EXCLUDED.frame_count,
                    complete_frame_count = c.complete_frame_count + EXCLUDED.complete_frame_count;
            END IF;
            RETURN NULL;
        END
        $$
        """
    )
    # Serialize the snapshot with frame writes, allowing concurrent reads. Fail
    # promptly on a busy writer rather than queuing a long chain of blocked work.
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("LOCK TABLE calculation_frame IN SHARE ROW EXCLUSIVE MODE")
    op.execute(
        """
        INSERT INTO parse_revision_frame_count
            (parse_revision_id, frame_count, complete_frame_count)
        SELECT parse_revision_id, count(*),
               count(*) FILTER (WHERE parse_completeness = 'complete')
        FROM calculation_frame GROUP BY parse_revision_id
        """
    )
    for operation, transitions in _TRANSITIONS.items():
        op.execute(
            f"CREATE TRIGGER revision_frame_count_after_{operation} "
            f"AFTER {operation} ON calculation_frame {transitions} "
            "FOR EACH STATEMENT EXECUTE FUNCTION sync_parse_revision_frame_count()"
        )
    op.execute("ANALYZE parse_revision_frame_count")


def downgrade() -> None:
    for operation in _TRANSITIONS:
        op.execute(f"DROP TRIGGER revision_frame_count_after_{operation} ON calculation_frame")
    op.execute("DROP FUNCTION sync_parse_revision_frame_count()")
    op.drop_table("parse_revision_frame_count")
