"""Attach cumulative substring counts to versioned, ordered frame ID ranges."""

import sqlalchemy as sa
from alembic import op

revision = "0074_frame_search_counts"
down_revision = "0073_frame_text_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("frame_search_block", sa.Column("payload", sa.LargeBinary(), nullable=True))
    op.execute("ALTER TABLE frame_search_block ALTER COLUMN payload SET STORAGE EXTERNAL")
    # 0072 already marks every old and new source block. Group 16 of its
    # leaves per count index to bound the cost of a single rename.
    op.execute("""
        INSERT INTO frame_search_block (shift, block, version)
        SELECT 12, block >> 4, gen_random_uuid() FROM frame_search_block
        WHERE shift = 8 GROUP BY block >> 4
    """)
    op.execute("""
        CREATE FUNCTION mark_frame_count_block() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO frame_search_block (shift, block, version)
            VALUES (12, NEW.block >> 4, NEW.version)
            ON CONFLICT (shift, block) DO UPDATE SET version = excluded.version;
            RETURN NULL;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER mark_frame_count_block AFTER INSERT OR UPDATE OF version
        ON frame_search_block FOR EACH ROW WHEN (NEW.shift = 8)
        EXECUTE FUNCTION mark_frame_count_block()
    """)
    op.execute("""
        CREATE TRIGGER invalidate_frame_counts BEFORE UPDATE OF version
        ON frame_search_block FOR EACH ROW WHEN (NEW.version IS DISTINCT FROM OLD.version)
        EXECUTE FUNCTION invalidate_frame_text_index()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER invalidate_frame_counts ON frame_search_block")
    op.execute("DROP TRIGGER mark_frame_count_block ON frame_search_block")
    op.execute("DROP FUNCTION mark_frame_count_block()")
    op.execute("DELETE FROM frame_search_block WHERE shift = 12")
    op.drop_column("frame_search_block", "payload")
