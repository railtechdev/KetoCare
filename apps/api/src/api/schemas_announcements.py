"""Schemas of announcements to families (ADR-0097).

The administrator sees texts and counts. No chat, no person, no child leaves
the server: who received an announcement is the families' business.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from core.announcements import LABEL_MAX, TEXT_MAX, Kind, Target

AnnouncementStatus = Literal["scheduled", "sending", "done", "stopped", "cancelled"]


class AnnouncementDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text_ru: str = Field(min_length=1, max_length=TEXT_MAX)
    text_uz: str | None = Field(default=None, max_length=TEXT_MAX)
    button_url: str | None = Field(default=None, max_length=512)
    button_label_ru: str | None = Field(default=None, max_length=LABEL_MAX)
    button_label_uz: str | None = Field(default=None, max_length=LABEL_MAX)
    #: `important` — every family; `news` — not those who turned news off.
    kind: Kind = "important"
    #: `families`, `on_therapy` (therapy not ended) or `staff` (a banner in
    #: the cabinet, always `important`).
    audience: Target = "families"
    #: Send later, at this moment; `None` — now.
    scheduled_for: AwareDatetime | None = None


class AnnouncementInput(AnnouncementDraft):
    #: The administrator read the warnings of `/check` and sends anyway.
    acknowledged_warnings: bool = False


class Audience(BaseModel):
    """How many family chats an announcement reaches now, by language."""

    kind: Kind
    audience: Target
    #: Family chats, or for `staff` the people who will see the banner.
    total: int
    ru: int
    uz: int
    #: News only: family chats left out because the adult turned news off.
    opted_out: int
    #: No bot is connected: there is nothing to send with.
    bot_connected: bool
    #: An announcement is still going out: the next one waits for it.
    sending: bool
    #: Before this moment a new announcement is refused (`INTERVAL`).
    next_allowed_at: datetime | None


AnnouncementWarning = Literal["dosing", "therapy_change", "symptom_reading", "diagnosis"]


class AnnouncementCheck(BaseModel):
    audience: Audience
    #: The Russian text reads like medical advice; sending needs
    #: `acknowledged_warnings`.
    warnings: list[AnnouncementWarning]
    #: The message as the chat shows it, per language that has recipients.
    preview_ru: str
    preview_uz: str | None


class AnnouncementCounts(BaseModel):
    total: int
    pending: int
    delivered: int
    blocked: int
    failed: int
    #: The chat was unlinked or the account switched off before its turn.
    skipped: int


class AnnouncementView(BaseModel):
    id: uuid.UUID
    created_at: datetime
    created_by_name: str | None
    text_ru: str
    text_uz: str | None
    button_url: str | None
    button_label_ru: str | None
    button_label_uz: str | None
    kind: Kind
    audience: Target
    status: AnnouncementStatus
    #: Scheduled for this moment; `None` — sent when written.
    scheduled_for: datetime | None
    #: When sending began; `None` — scheduled and not started yet.
    started_at: datetime | None
    finished_at: datetime | None
    #: `stopped`: `admin`, or Telegram refused the message itself — its reason.
    stop_reason: str | None
    counts: AnnouncementCounts


class AnnouncementPage(BaseModel):
    items: list[AnnouncementView]
    total: int


class FamilyAnnouncement(BaseModel):
    """One message of the clinic as a family reads it, in its language."""

    id: uuid.UUID
    kind: Kind
    #: The text without the chat header: the screen has its own title.
    text: str
    button_url: str | None
    button_label: str | None
    sent_at: datetime
    unread: bool


class FamilyAnnouncements(BaseModel):
    items: list[FamilyAnnouncement]
    #: Sent since the list was last opened (news not counted if turned off).
    unread: int


class NotificationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Clinic news in Telegram. Important messages come regardless.
    news: bool


class StaffBanner(BaseModel):
    """The newest staff announcement the person has not closed."""

    id: uuid.UUID
    text: str
    button_url: str | None
    button_label: str | None
    sent_at: datetime
    author_name: str | None


class StaffBannerState(BaseModel):
    banner: StaffBanner | None


class TranslationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text_ru: str = Field(min_length=1, max_length=TEXT_MAX)
    button_label_ru: str | None = Field(default=None, max_length=LABEL_MAX)


TranslationWarning = Literal["links_differ", "too_long"]


class TranslationDraft(BaseModel):
    """A draft for a human to read and correct; nothing is stored."""

    text_uz: str
    button_label_uz: str | None
    #: `links_differ` — the draft lost or added a link or a @name;
    #: `too_long` — longer than the limit, cut.
    warnings: list[TranslationWarning]
    ai_job_id: uuid.UUID | None
