"""Keep reviewed bidirectional IRC evidence across clean reparses."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0080_verified_irc_evidence"
down_revision = "0079_conformer_candidates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "artifact_ingestion",
        sa.Column("verified_irc_evidence", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("artifact_ingestion", "verified_irc_evidence")
