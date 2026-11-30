"""announcements

Announcements from the clinic to families in Telegram (ADR-0097): the text in
two languages and one delivery row per chat, which is the sending queue.

Revision ID: 70c052139d34
Revises: 1a58417f2f56
Create Date: 2026-11-30 20:56:06.329584

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "70c052139d34"
down_revision: str | None = "1a58417f2f56"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "announcements",
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("text_ru", sa.Text(), nullable=False),
        sa.Column("text_uz", sa.Text(), nullable=True),
        sa.Column("button_url", sa.String(length=512), nullable=True),
        sa.Column("button_label_ru", sa.String(length=64), nullable=True),
        sa.Column("button_label_uz", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("stop_reason", sa.String(length=128), nullable=True),
        sa.CheckConstraint(
            "status IN ('sending', 'done', 'stopped')", name="announcements_status_known"
        ),
        sa.CheckConstraint(
            "button_url IS NULL OR button_label_ru IS NOT NULL",
            name="announcements_button_has_label",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_announcements_created_at", "announcements", ["created_at"], unique=False)
    op.create_table(
        "announcement_deliveries",
        sa.Column("announcement_id", sa.UUID(), nullable=False),
        sa.Column("chat_id", sa.BIGINT(), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.String(length=128), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.CheckConstraint(
            "language IN ('ru', 'uz')", name="announcement_deliveries_language_known"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'blocked', 'failed', 'skipped')",
            name="announcement_deliveries_status_known",
        ),
        sa.ForeignKeyConstraint(
            ["announcement_id"],
            ["announcements.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("announcement_id", "chat_id", name="uq_announcement_delivery_chat"),
    )
    op.create_index(
        "ix_announcement_deliveries_status",
        "announcement_deliveries",
        ["announcement_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_announcement_deliveries_status", table_name="announcement_deliveries")
    op.drop_table("announcement_deliveries")
    op.drop_index("ix_announcements_created_at", table_name="announcements")
    op.drop_table("announcements")
