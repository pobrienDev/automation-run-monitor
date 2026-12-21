"""Create jobs and runs

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("job_key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("anchor_at_us", sa.Integer(), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column("grace_seconds", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("job_key", name="pk_jobs"),
        sa.CheckConstraint(
            "anchor_at_us >= 0 AND anchor_at_us % 1000000 = 0", name="ck_jobs_anchor"
        ),
        sa.CheckConstraint(
            "interval_seconds BETWEEN 60 AND 604800", name="ck_jobs_interval"
        ),
        sa.CheckConstraint(
            "grace_seconds >= 0 AND grace_seconds < interval_seconds",
            name="ck_jobs_grace",
        ),
    )
    op.create_table(
        "runs",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("job_key", sa.Text(), nullable=False),
        sa.Column("scheduled_for_us", sa.Integer(), nullable=False),
        sa.Column("started_at_us", sa.Integer(), nullable=False),
        sa.Column("finished_at_us", sa.Integer(), nullable=False),
        sa.Column("received_at_us", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("records_processed", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("log_excerpt", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("run_id", name="pk_runs"),
        sa.ForeignKeyConstraint(["job_key"], ["jobs.job_key"], name="fk_runs_job_key"),
        sa.UniqueConstraint("job_key", "scheduled_for_us", name="uq_runs_job_slot"),
        sa.CheckConstraint(
            "scheduled_for_us >= 0 AND scheduled_for_us <= started_at_us"
            " AND started_at_us <= finished_at_us AND received_at_us >= 0",
            name="ck_runs_times",
        ),
        sa.CheckConstraint("status IN ('success', 'failure')", name="ck_runs_status"),
        sa.CheckConstraint(
            "records_processed BETWEEN 0 AND 2147483647", name="ck_runs_records"
        ),
        sa.CheckConstraint(
            "(status = 'failure') = (error_message IS NOT NULL)", name="ck_runs_error"
        ),
    )


def downgrade() -> None:
    op.drop_table("runs")
    op.drop_table("jobs")
