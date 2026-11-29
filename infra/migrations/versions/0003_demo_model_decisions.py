"""Pin the configured decision mode and checkpoint model calls for demo jobs.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workflow_jobs",
        sa.Column("decision_mode", sa.String(16), nullable=False, server_default="scripted"),
    )
    op.add_column("workflow_jobs", sa.Column("model_name", sa.String(200), nullable=True))
    op.add_column("workflow_jobs", sa.Column("model_decision", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("workflow_jobs") as batch:
        batch.drop_column("model_decision")
        batch.drop_column("model_name")
        batch.drop_column("decision_mode")
