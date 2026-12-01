"""Announcements from the clinic to families in Telegram (ADR-0097).

The administrator writes the text in Russian and in Uzbek; each family chat
gets it in the language of the adult whose chat it is. One row per
announcement and one per chat it goes to: the delivery rows are the queue, so
a worker restarted halfway resumes with the chats still pending. A chat whose
message Telegram took but whose answer was lost in transit may get it twice —
the only repeat possible.

An announcement is `important` (every family) or `news` (a family may turn
news off), and may be scheduled for later: its recipients are taken when it
starts, not when it is written (stage 2). Stage 3 adds the audience: all
families, families on therapy, or staff — a banner in the cabinet.

No child and no person is stored with a delivery — only the chat and its
language. The administrator reads counts, never the chats.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BIGINT,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, CreatedAtMixin, UUIDPkMixin


class Announcement(Base, UUIDPkMixin, CreatedAtMixin):
    __tablename__ = "announcements"
    __table_args__ = (
        CheckConstraint(
            "status IN ('scheduled', 'sending', 'done', 'stopped', 'cancelled')",
            name="announcements_status_known",
        ),
        CheckConstraint("kind IN ('important', 'news')", name="announcements_kind_known"),
        CheckConstraint(
            "audience IN ('families', 'on_therapy', 'staff')",
            name="announcements_audience_known",
        ),
        CheckConstraint(
            "audience <> 'staff' OR kind = 'important'", name="announcements_staff_is_important"
        ),
        CheckConstraint(
            "status <> 'scheduled' OR scheduled_for IS NOT NULL",
            name="announcements_scheduled_has_time",
        ),
        CheckConstraint(
            "button_url IS NULL OR button_label_ru IS NOT NULL",
            name="announcements_button_has_label",
        ),
        Index("ix_announcements_created_at", "created_at"),
        Index("ix_announcements_started_at", "started_at"),
    )

    created_by: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    text_ru: Mapped[str] = mapped_column(Text, nullable=False)
    #: `None` — nobody reads Uzbek today; the API refuses an empty one otherwise.
    text_uz: Mapped[str | None] = mapped_column(Text)
    button_url: Mapped[str | None] = mapped_column(String(512))
    button_label_ru: Mapped[str | None] = mapped_column(String(64))
    button_label_uz: Mapped[str | None] = mapped_column(String(64))
    #: Who reads it: `families` — every family chat; `on_therapy` — chats of
    #: children whose therapy has not ended; `staff` — doctors, dietitians and
    #: administrators, as a banner in the cabinet (no Telegram).
    audience: Mapped[str] = mapped_column(
        String(16), nullable=False, default="families", server_default="families"
    )
    #: `important` goes to every family chat; `news` skips the adults who
    #: turned news off (`users.news_opt_out`).
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="important", server_default="important"
    )
    #: `scheduled` until `scheduled_for`, then the recipients are taken and it
    #: is `sending` while any delivery is pending, then `done`. `stopped` — the
    #: administrator stopped it, or Telegram refused the message itself (not a
    #: chat): the chats still pending get nothing. `cancelled` — a scheduled one
    #: called off before its time; nobody got it.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="sending")
    #: When a scheduled announcement is due; `None` — sent at once.
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: When the recipients were taken and sending began: the moment families
    #: see as "sent" in the Mini App. `None` — not started yet.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Why it stopped: `admin`, or Telegram's refusal cut short.
    stop_reason: Mapped[str | None] = mapped_column(String(128))


class AnnouncementDelivery(Base, UUIDPkMixin):
    __tablename__ = "announcement_deliveries"
    __table_args__ = (
        UniqueConstraint("announcement_id", "chat_id", name="uq_announcement_delivery_chat"),
        CheckConstraint(
            "status IN ('pending', 'delivered', 'blocked', 'failed', 'skipped')",
            name="announcement_deliveries_status_known",
        ),
        CheckConstraint("language IN ('ru', 'uz')", name="announcement_deliveries_language_known"),
        Index("ix_announcement_deliveries_status", "announcement_id", "status"),
    )

    announcement_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("announcements.id"), nullable=False
    )
    chat_id: Mapped[int] = mapped_column(BIGINT, nullable=False)
    language: Mapped[str] = mapped_column(String(8), nullable=False)
    #: `pending` → `delivered`; `blocked` — the person blocked the bot or left
    #: Telegram (403); `failed` — Telegram refused for another reason;
    #: `skipped` — by the time its turn came the chat was unlinked or the
    #: account switched off.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Telegram's reason for a refusal, cut short. Never the text sent.
    error: Mapped[str | None] = mapped_column(String(128))
