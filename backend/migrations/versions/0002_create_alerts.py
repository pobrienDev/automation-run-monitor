"""Create alerts

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("job_key", sa.Text(), nullable=False),
        sa.Column("slot_us", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("sent_at_us", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("job_key", "slot_us", "state", name="pk_alerts"),
        sa.ForeignKeyConstraint(
            ["job_key"], ["jobs.job_key"], name="fk_alerts_job_key"
        ),
        sa.CheckConstraint("state IN ('overdue', 'failed')", name="ck_alerts_state"),
    )


def downgrade() -> None:
    op.drop_table("alerts")
