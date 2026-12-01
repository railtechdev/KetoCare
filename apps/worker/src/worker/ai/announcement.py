"""Draft of the Uzbek text of an announcement (ADR-0097, stage 3).

The administrator writes in Russian; the model drafts the Uzbek text into the
form field, and a human reads and corrects it before anything is sent. Nothing
is stored but the `ai_jobs` row every call writes.

Addresses, `@names`, e-mails and phones never reach the model: they are
replaced by `⟦n⟧` and put back into the draft (`core.announcements`). The
model cannot see a contact, and cannot "translate" a link into another one.
The text goes as the person's own words (`user_text`), so the client's
contact scrub runs over it as well.
"""

from __future__ import annotations

import json
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from core import announcements as rules
from core.models.enums import AiJobKind

from .client import AiClient, AiError, AiLimitExceeded, build_ai_client
from .parse import without_fence

#: Two texts of up to 3500 characters; Uzbek runs a little longer than Russian.
MAX_TOKENS = 4000
#: The administrator waits at the form; the API waits 45 s.
TIMEOUT_S = 40.0


@lru_cache(maxsize=1)
def prompt() -> str:
    """The system prompt lives in a file (section 10.4 of the TZ)."""

    return (Path(__file__).parent / "prompts" / "announcement_translation.md").read_text(
        encoding="utf-8"
    )


class BadDraft(AiError):
    """The model answered something other than the agreed JSON."""


async def draft_translation(
    client: AiClient,
    *,
    requested_by: uuid.UUID,
    text_ru: str,
    button_label_ru: str | None,
) -> dict[str, Any]:
    protected, marks = rules.protect_marks(text_ru)
    reply = await client.ask(
        kind=AiJobKind.ANNOUNCEMENT_TRANSLATION,
        requested_by=requested_by,
        # An announcement is about no child.
        patient_id=None,
        system=prompt(),
        payload={},
        user_text=json.dumps(
            {"text_ru": protected, "button_label_ru": button_label_ru}, ensure_ascii=False
        ),
        max_tokens=MAX_TOKENS,
        timeout_s=TIMEOUT_S,
    )
    try:
        data = json.loads(without_fence(reply.text))
    except json.JSONDecodeError as error:
        raise BadDraft("not json") from error
    if not isinstance(data, dict) or not isinstance(data.get("text_uz"), str):
        raise BadDraft("no text_uz")
    label = data.get("button_label_uz")
    return {
        "text_uz": rules.restore_marks(data["text_uz"], marks).strip(),
        "button_label_uz": label.strip() if isinstance(label, str) and button_label_ru else None,
        "ai_job_id": str(reply.job_id) if reply.job_id else None,
    }


async def translate_announcement(
    ctx: dict[str, object],
    requested_by: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """ARQ task; `POST /admin/announcements/translate` waits for it.

    Answers with an envelope, not an exception, as `content_draft` does: the
    API tells "the limit is spent" from "the model is unavailable".
    """

    try:
        draft = await draft_translation(
            build_ai_client(),
            requested_by=uuid.UUID(requested_by),
            text_ru=str(payload.get("text_ru") or ""),
            button_label_ru=payload.get("button_label_ru") or None,
        )
    except AiLimitExceeded as error:
        return {"status": "limited", "message": str(error)}
    except AiError:
        return {"status": "unavailable"}
    return {"status": "ok", **draft}
