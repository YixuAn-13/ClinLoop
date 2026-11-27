"""Durable demo workflow jobs and lab waits.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_jobs",
        sa.Column(
            "event_id",
            sa.String(64),
            sa.ForeignKey("clinical_events.event_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('PENDING', 'DONE', 'FAILED')", name="ck_workflow_jobs_status"),
        sa.CheckConstraint("attempts BETWEEN 0 AND 3", name="ck_workflow_jobs_attempts"),
    )
    op.create_index("ix_workflow_jobs_pending", "workflow_jobs", ["status", "created_at", "event_id"])

    op.create_table(
        "workflow_waits",
        sa.Column(
            "loop_id",
            sa.String(64),
            sa.ForeignKey("open_loops.loop_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("item_key", sa.String(128), nullable=False),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ready_event_id", sa.String(64), sa.ForeignKey("clinical_events.event_id")),
        sa.Column("ready_evidence_id", sa.String(64), sa.ForeignKey("evidence_nodes.evidence_id")),
        sa.Column("ready_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "(ready_event_id IS NULL AND ready_evidence_id IS NULL AND ready_at IS NULL) OR "
            "(ready_event_id IS NOT NULL AND ready_evidence_id IS NOT NULL AND ready_at IS NOT NULL)",
            name="ck_workflow_waits_ready_result",
        ),
    )


def downgrade() -> None:
    op.drop_table("workflow_waits")
    op.drop_index("ix_workflow_jobs_pending", table_name="workflow_jobs")
    op.drop_table("workflow_jobs")
