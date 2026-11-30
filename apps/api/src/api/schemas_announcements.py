"""Schemas of announcements to families (ADR-0097).

The administrator sees texts and counts. No chat, no person, no child leaves
the server: who received an announcement is the families' business.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.announcements import LABEL_MAX, TEXT_MAX

AnnouncementStatus = Literal["sending", "done", "stopped"]


class AnnouncementDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text_ru: str = Field(min_length=1, max_length=TEXT_MAX)
    text_uz: str | None = Field(default=None, max_length=TEXT_MAX)
    button_url: str | None = Field(default=None, max_length=512)
    button_label_ru: str | None = Field(default=None, max_length=LABEL_MAX)
    button_label_uz: str | None = Field(default=None, max_length=LABEL_MAX)


class AnnouncementInput(AnnouncementDraft):
    #: The administrator read the warnings of `/check` and sends anyway.
    acknowledged_warnings: bool = False


class Audience(BaseModel):
    """How many family chats an announcement reaches now, by language."""

    total: int
    ru: int
    uz: int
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
    status: AnnouncementStatus
    finished_at: datetime | None
    #: `stopped`: `admin`, or Telegram refused the message itself — its reason.
    stop_reason: str | None
    counts: AnnouncementCounts


class AnnouncementPage(BaseModel):
    items: list[AnnouncementView]
    total: int
