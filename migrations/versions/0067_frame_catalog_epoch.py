"""Invalidate workspace page offsets transactionally when their inputs change."""

import sqlalchemy as sa
from alembic import op

revision = "0067_frame_catalog_epoch"
down_revision = "0066_frame_buckets"
branch_labels = None
depends_on = None

_SOURCES = ("parse_revision_frame_bucket", "parse_revision", "artifact_file", "artifact_ingestion")


def upgrade() -> None:
    # Each backend updates its own counter. Concurrent uploads must not wait on
    # one global row. The sum changes atomically with the source transaction.
    op.create_table(
        "frame_catalog_epoch",
        sa.Column("writer_pid", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("changes", sa.BigInteger(), nullable=False),
    )
    op.execute(
        """
        CREATE FUNCTION bump_frame_catalog_epoch() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO frame_catalog_epoch AS e (writer_pid, changes)
            VALUES (pg_backend_pid(), 1)
            ON CONFLICT (writer_pid) DO UPDATE SET changes = e.changes + 1;
            RETURN NULL;
        END
        $$
        """
    )
    op.execute("SET LOCAL lock_timeout = '3s'")
    for table in _SOURCES:
        op.execute(
            f"CREATE TRIGGER invalidate_frame_catalog "
            f"AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION bump_frame_catalog_epoch()"
        )


def downgrade() -> None:
    for table in _SOURCES:
        op.execute(f"DROP TRIGGER invalidate_frame_catalog ON {table}")
    op.execute("DROP FUNCTION bump_frame_catalog_epoch()")
    op.drop_table("frame_catalog_epoch")
