"""Which Telegram token the bot polls with, and when to switch (ADR-0096).

The administrator types the token in the cabinet; the API keeps it encrypted
and hands it to the bot over the internal network (`GET /auth/bot/credentials`,
service token, never through the proxy). `BOT_TOKEN` in the environment is the
fallback — the same order the API and the worker follow.

The bot asks at start and then every `WATCH_INTERVAL_S`. A different answer
stops polling, and `main` starts it again with the new token: replacing the bot
in the cabinet needs no deploy and no one on the server.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import httpx
import structlog

logger = structlog.get_logger(__name__)

PATH = "/api/v1/auth/bot/credentials"

#: How often the bot asks whether its token changed. The API reads the cabinet
#: with the same half-minute cache, so asking more often would not be faster.
WATCH_INTERVAL_S = 30.0

#: While there is no token at all, how long to wait before asking again.
IDLE_INTERVAL_S = 30.0


@dataclass(frozen=True)
class Credentials:
    #: Out of `repr`: an error reporter prints the locals of a failing frame.
    token: str = field(repr=False)
    source: str


#: For logging only: «there is no token now».
NONE = Credentials(token="", source="none")


class Unavailable(Exception):
    """The API did not answer — not the same as «no token»."""


async def fetch(client: httpx.AsyncClient, *, service_token: str) -> str:
    """The cabinet's token, or the empty string when the cabinet has none.

    Raises `Unavailable` when the API cannot say: the caller then keeps what it
    has instead of dropping a working bot because the API restarts.
    """

    try:
        response = await client.get(PATH, headers={"X-Bot-Token": service_token})
    except httpx.HTTPError as error:
        raise Unavailable(type(error).__name__) from None
    if response.status_code == 404:
        # An API without the handle (an older release): the environment decides.
        return ""
    if response.status_code != 200:
        raise Unavailable(f"HTTP {response.status_code}")
    try:
        token = response.json().get("token")
    except (ValueError, AttributeError):
        raise Unavailable("not JSON") from None
    return token if isinstance(token, str) else ""


def choose(remote: str, env_token: str) -> Credentials | None:
    """The API's answer first, the environment as the fallback."""

    if remote:
        return Credentials(token=remote, source="api")
    if env_token:
        return Credentials(token=env_token, source="env")
    return None


async def resolve(
    client: httpx.AsyncClient, *, service_token: str, env_token: str
) -> Credentials | None:
    """The token to start with. An unreachable API means the environment's."""

    try:
        remote = await fetch(client, service_token=service_token)
    except Unavailable as error:
        logger.warning("bot_credentials_unavailable", reason=str(error))
        remote = ""
    return choose(remote, env_token)


async def wait_for_change(
    client: httpx.AsyncClient,
    *,
    service_token: str,
    env_token: str,
    current: Credentials | None,
    interval: float | None = None,
) -> Credentials | None:
    """Return as soon as the token in effect differs from `current`.

    An unreachable API is not a change: the bot keeps polling with what it has.
    """

    while True:
        await asyncio.sleep(WATCH_INTERVAL_S if interval is None else interval)
        try:
            remote = await fetch(client, service_token=service_token)
        except Unavailable as error:
            logger.warning("bot_credentials_unavailable", reason=str(error))
            continue
        fresh = choose(remote, env_token)
        if (fresh.token if fresh else "") != (current.token if current else ""):
            return fresh
