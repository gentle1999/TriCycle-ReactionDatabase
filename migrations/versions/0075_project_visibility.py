"""Publish existing projects once. New projects start private."""

import sqlalchemy as sa
from alembic import op

revision = "0075_project_visibility"
down_revision = "0074_frame_search_counts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column(
        "project", sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.alter_column("project", "is_public", server_default=sa.false())


def downgrade() -> None:
    op.drop_column("project", "is_public")
