"""announcements stage 3

Who an announcement is for — every family, families on therapy, or staff as a
banner in the cabinet — and a kind of AI job for the draft of its Uzbek text
(ADR-0097, stage 3). The enum value is added by hand: autogenerate does not
compare enum members (as in `a3d91c5e7b20`).

The downgrade refuses while the AI journal holds rows of the new kind: the
journal is not rewritten. Staff announcements have no place in the old schema
and are removed.

Revision ID: 7c09d17b8f90
Revises: bd863e9f1aa2
Create Date: 2026-12-01 11:40:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c09d17b8f90"
down_revision: str | None = "bd863e9f1aa2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS_BEFORE = (
    "assistant",
    "parse_meal",
    "parse_event",
    "doctor_summary",
    "content_draft",
    "recipe_import",
)
_KIND_TABLES = ("ai_jobs", "ai_traces")


def upgrade() -> None:
    op.execute(
        sa.text(
            "ALTER TYPE ai_job_kind ADD VALUE IF NOT EXISTS 'announcement_translation' "
            "AFTER 'recipe_import'"
        )
    )
    op.add_column(
        "announcements",
        sa.Column("audience", sa.String(length=16), server_default="families", nullable=False),
    )
    op.create_check_constraint(
        "announcements_audience_known",
        "announcements",
        "audience IN ('families', 'on_therapy', 'staff')",
    )
    op.create_check_constraint(
        "announcements_staff_is_important",
        "announcements",
        "audience <> 'staff' OR kind = 'important'",
    )


def downgrade() -> None:
    bind = op.get_bind()
    for table in _KIND_TABLES:
        used = bind.scalar(
            sa.text(f"SELECT count(*) FROM {table} WHERE kind::text = 'announcement_translation'")
        )
        if used:
            raise RuntimeError(
                f"Откат невозможен: в {table} {used} строк черновиков перевода объявлений. "
                "Журнал не переписывается; сначала решите, что делать с этими строками."
            )

    op.drop_constraint("announcements_staff_is_important", "announcements", type_="check")
    op.drop_constraint("announcements_audience_known", "announcements", type_="check")
    op.execute(
        sa.text(
            "DELETE FROM announcement_deliveries WHERE announcement_id IN "
            "(SELECT id FROM announcements WHERE audience = 'staff')"
        )
    )
    op.execute(sa.text("DELETE FROM announcements WHERE audience = 'staff'"))
    # The old schema would send a scheduled "families on therapy" one to all.
    op.execute(
        sa.text(
            "UPDATE announcements SET status = 'cancelled', stop_reason = 'downgrade', "
            "finished_at = now() WHERE audience = 'on_therapy' AND status = 'scheduled'"
        )
    )
    op.drop_column("announcements", "audience")

    values = ", ".join(f"'{value}'" for value in _KINDS_BEFORE)
    op.execute(sa.text(f"CREATE TYPE ai_job_kind_old AS ENUM ({values})"))
    for table in _KIND_TABLES:
        op.execute(
            sa.text(
                f"ALTER TABLE {table} ALTER COLUMN kind "
                "TYPE ai_job_kind_old USING kind::text::ai_job_kind_old"
            )
        )
    op.execute(sa.text("DROP TYPE ai_job_kind"))
    op.execute(sa.text("ALTER TYPE ai_job_kind_old RENAME TO ai_job_kind"))
