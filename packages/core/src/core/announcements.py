"""Rules of announcements to families (ADR-0097), shared by the API and the worker.

What a message looks like in the chat, how long it may be, where its button
may lead and how often the clinic may write. The API checks a draft against
them; the worker renders the message by them — one place, so the preview in
the cabinet is what the family receives.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Final
from urllib.parse import urlsplit

from .config import Settings
from .languages import Language

#: Telegram takes 4096 characters; the header and a margin take the rest.
TEXT_MAX: Final = 3500
#: An inline button longer than this wraps or is cut on a phone.
LABEL_MAX: Final = 40

#: Above every announcement: the family must tell the clinic's word from the
#: bot's own messages (reminders, receipts) at a glance.
HEADER: Final[dict[Language, str]] = {
    "ru": "📢 Сообщение от клиники",
    "uz": "📢 Klinikadan xabar",
}

#: One announcement at a time and not more often than this: a family that
#: gets news every hour mutes the bot, and with it the reminders.
INTERVAL: Final = timedelta(minutes=5)

#: Telegram's own addresses: a link to a bot or a channel of the clinic.
TELEGRAM_HOSTS: Final = frozenset({"t.me", "telegram.me"})

#: A public Telegram name: what `t.me/<name>` and `@name` may point to.
_USERNAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")
#: `t.me/<word>` paths that are not a bot or a channel but an action: connect a
#: proxy, open any site in Instant View, share a link, join by invite, log in.
TELEGRAM_SERVICE_PATHS: Final = frozenset(
    {
        "proxy",
        "socks",
        "iv",
        "share",
        "joinchat",
        "addlist",
        "addstickers",
        "addemoji",
        "addtheme",
        "setlanguage",
        "login",
        "confirmphone",
        "invoice",
        "boost",
        "contact",
        "bg",
    }
)
#: Parameters a link to a bot may carry: the deep link and its group form.
_TELEGRAM_QUERY = frozenset({"start", "startapp"})

#: First labels of the stand's own hosts that are dropped to reach its domain:
#: `app.ketocare.uz` → `ketocare.uz`. Only these — `app.clinic.com.uz` must
#: give `clinic.com.uz`, not open the whole of `com.uz`.
_SERVICE_PREFIXES: Final = frozenset({"app", "tma", "www"})

#: A host name made of ASCII labels — after IDNA, nothing else is a host.
_HOST = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+"
)

#: What Telegram turns into a link in plain text: an address with a scheme, a
#: bare domain, an `@name`.
_TEXT_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_TEXT_DOMAIN = re.compile(r"(?i)(?<![@\w.-])(?:[a-z0-9-]+\.)+[a-z]{2,24}\b(?:/\S*)?")
_TEXT_MENTION = re.compile(r"(?<![\w@])@([A-Za-z0-9_]+)")


def render(text: str, language: Language) -> str:
    """The message exactly as the chat shows it."""

    return f"{HEADER[language]}\n\n{text.strip()}"


def our_hosts(settings: Settings) -> frozenset[str]:
    """Hosts a button may open: the stand's own and the domain behind them.

    `app.ketocare.uz` brings `ketocare.uz` and every `*.ketocare.uz` — the
    landing page and the Mini App — without a list to keep in step with DNS.
    """

    hosts: set[str] = set()
    for address in (settings.web_origin, settings.miniapp_origin, settings.miniapp_url):
        try:
            host = (urlsplit(address).hostname or "").lower()
        except ValueError:
            continue
        if not host:
            continue
        hosts.add(host)
        first, _, rest = host.partition(".")
        if first in _SERVICE_PREFIXES and "." in rest:
            hosts.add(rest)
    return frozenset(hosts)


def link_allowed(url: str, settings: Settings) -> bool:
    """A link leads to our stand or to a bot or channel in Telegram, over https.

    An announcement reaches every family at once from a sender they trust; a
    link anywhere else is the shape of phishing, whoever typed it. The address
    is judged the way a browser reads it: a backslash, a space or a control
    character makes Python and the browser see different hosts, so such an
    address is refused rather than interpreted.
    """

    url = url.strip()
    if any(char in url for char in "\\ \t\r\n") or not url.isprintable():
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or "@" in parts.netloc or port not in (None, 443):
        return False
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return False
    if not _HOST.fullmatch(host):
        return False
    if host in TELEGRAM_HOSTS:
        return _telegram_target_allowed(parts.path, parts.query, parts.fragment)
    return any(host == ours or host.endswith(f".{ours}") for ours in our_hosts(settings))


def _telegram_target_allowed(path: str, query: str, fragment: str) -> bool:
    """`t.me/<bot or channel>`, optionally with `?start=`: nothing else."""

    if fragment:
        return False
    name = path.strip("/")
    if not _USERNAME.fullmatch(name) or name.lower() in TELEGRAM_SERVICE_PATHS:
        return False
    if not query:
        return True
    keys = {pair.partition("=")[0] for pair in query.split("&")}
    return keys <= _TELEGRAM_QUERY


def mention_allowed(name: str) -> bool:
    return bool(_USERNAME.fullmatch(name)) and name.lower() not in TELEGRAM_SERVICE_PATHS


def foreign_links(text: str, settings: Settings) -> list[str]:
    """Links in the text that Telegram would make clickable and we would not allow.

    The rule of the button holds for the text too: Telegram turns a bare
    `evil.example`, a `https://…` and an `@name` into links by itself.
    """

    found: list[str] = []
    rest = text
    for match in _TEXT_URL.finditer(text):
        candidate = match.group(0).rstrip(".,;:!?)»\"'")
        address = candidate if "://" in candidate else f"https://{candidate}"
        if not link_allowed(address, settings):
            found.append(candidate)
        rest = rest.replace(match.group(0), " ")
    for match in _TEXT_DOMAIN.finditer(rest):
        candidate = match.group(0).rstrip(".,;:!?)»\"'")
        if not link_allowed(f"https://{candidate}", settings):
            found.append(candidate)
    for match in _TEXT_MENTION.finditer(text):
        if not mention_allowed(match.group(1)):
            found.append(match.group(0))
    return found
