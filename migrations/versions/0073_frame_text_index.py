"""Persist the source text index and invalidate it atomically with each partition."""

import sqlalchemy as sa
from alembic import op

revision = "0073_frame_text_index"
down_revision = "0072_frame_search_ranks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("frame_search_partition", sa.Column("payload", sa.LargeBinary(), nullable=True))
    op.execute("ALTER TABLE frame_search_partition ALTER COLUMN payload SET STORAGE EXTERNAL")
    op.execute("""
        CREATE FUNCTION invalidate_frame_text_index() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.payload := NULL;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER invalidate_frame_text_index BEFORE UPDATE OF version
        ON frame_search_partition FOR EACH ROW WHEN (NEW.version IS DISTINCT FROM OLD.version)
        EXECUTE FUNCTION invalidate_frame_text_index()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER invalidate_frame_text_index ON frame_search_partition")
    op.execute("DROP FUNCTION invalidate_frame_text_index()")
    op.drop_column("frame_search_partition", "payload")
