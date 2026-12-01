"""announcements stage 2

Announcements become `important` or `news`, may be scheduled, and record when
sending began (ADR-0097, stage 2). Families may turn news off and the Mini App
remembers up to when they read the clinic's messages.

Revision ID: bd863e9f1aa2
Revises: 70c052139d34
Create Date: 2026-12-01 08:00:49.180525

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bd863e9f1aa2"
down_revision: str | None = "70c052139d34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "announcements",
        sa.Column("kind", sa.String(length=16), server_default="important", nullable=False),
    )
    op.add_column(
        "announcements", sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "announcements", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True)
    )
    # Every announcement so far was sent the moment it was written.
    op.execute("UPDATE announcements SET started_at = created_at")
    op.create_index("ix_announcements_started_at", "announcements", ["started_at"], unique=False)
    op.drop_constraint("announcements_status_known", "announcements", type_="check")
    op.create_check_constraint(
        "announcements_status_known",
        "announcements",
        "status IN ('scheduled', 'sending', 'done', 'stopped', 'cancelled')",
    )
    op.create_check_constraint(
        "announcements_kind_known", "announcements", "kind IN ('important', 'news')"
    )
    op.create_check_constraint(
        "announcements_scheduled_has_time",
        "announcements",
        "status <> 'scheduled' OR scheduled_for IS NOT NULL",
    )
    op.add_column(
        "users",
        sa.Column("news_opt_out", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "users", sa.Column("announcements_seen_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("users", "announcements_seen_at")
    op.drop_column("users", "news_opt_out")
    op.drop_constraint("announcements_scheduled_has_time", "announcements", type_="check")
    op.drop_constraint("announcements_kind_known", "announcements", type_="check")
    # Scheduled and cancelled ones have no place in the old schema.
    op.execute("DELETE FROM announcements WHERE status IN ('scheduled', 'cancelled')")
    op.drop_constraint("announcements_status_known", "announcements", type_="check")
    op.create_check_constraint(
        "announcements_status_known",
        "announcements",
        "status IN ('sending', 'done', 'stopped')",
    )
    op.drop_index("ix_announcements_started_at", table_name="announcements")
    op.drop_column("announcements", "started_at")
    op.drop_column("announcements", "scheduled_for")
    op.drop_column("announcements", "kind")
