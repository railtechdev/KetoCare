"""Rules of announcements to families (ADR-0097), shared by the API and the worker.

What a message looks like in the chat, how long it may be, where its button
may lead and how often the clinic may write. The API checks a draft against
them; the worker renders the message by them — one place, so the preview in
the cabinet is what the family receives.
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from typing import Final, Literal
from urllib.parse import urlsplit

from .config import Settings
from .languages import Language

#: Telegram takes 4096 characters; the header and a margin take the rest.
TEXT_MAX: Final = 3500
#: An inline button longer than this wraps or is cut on a phone.
LABEL_MAX: Final = 40

Kind = Literal["important", "news"]
KINDS: Final[tuple[Kind, ...]] = ("important", "news")

#: Who an announcement is for. `staff` reads it as a banner in the cabinet:
#: doctors and dietitians have no Telegram in the system.
Target = Literal["families", "on_therapy", "staff"]
TARGETS: Final[tuple[Target, ...]] = ("families", "on_therapy", "staff")
#: How long a staff banner stays up unless closed earlier.
STAFF_BANNER_DAYS: Final = 14

#: Above every announcement: the family must tell the clinic's word from the
#: bot's own messages (reminders, receipts) at a glance — and news from what
#: must not be missed.
HEADER: Final[dict[Kind, dict[Language, str]]] = {
    "important": {"ru": "📢 Сообщение от клиники", "uz": "📢 Klinikadan xabar"},
    "news": {"ru": "📰 Новости клиники", "uz": "📰 Klinika yangiliklari"},
}

#: Under news: where to turn them off. A family that cannot stop the news
#: blocks the bot — and loses the reminders with it.
NEWS_FOOTER: Final[dict[Language, str]] = {
    "ru": "Новости можно отключить в приложении: ⚙️ Настройки.",
    "uz": "Yangiliklarni ilovada o‘chirish mumkin: ⚙️ Sozlamalar.",
}

#: A scheduled announcement goes out within these local hours: a message at
#: night is a mistake far more often than an intention, and at night it would
#: arrive silent anyway.
SCHEDULE_FROM: Final = time(8, 0)
SCHEDULE_TO: Final = time(21, 0)
#: How far ahead an announcement may be scheduled.
SCHEDULE_AHEAD_MAX: Final = timedelta(days=30)
#: Sooner than this is "now": the scheduler checks once a minute.
SCHEDULE_AHEAD_MIN: Final = timedelta(minutes=2)
#: A scheduled announcement this late (no bot, the worker down, a long queue)
#: is called off rather than sent: "closed on 1 January" a week late misleads.
SCHEDULE_LATE_MAX: Final = timedelta(hours=3)

#: Advisory lock under which the API and the worker decide what may start:
#: one announcement at a time, `INTERVAL` apart.
LOCK_KEY: Final = 970_097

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


def render(text: str, language: Language, kind: Kind = "important") -> str:
    """The message exactly as the chat shows it."""

    body = f"{HEADER[kind][language]}\n\n{text.strip()}"
    if kind == "news":
        body += f"\n\n{NEWS_FOOTER[language]}"
    return body


def kind_of(value: str) -> Kind:
    return "news" if value == "news" else "important"


def target_of(value: str) -> Target:
    if value == "on_therapy":
        return "on_therapy"
    if value == "staff":
        return "staff"
    return "families"


def schedule_hours_allow(moment_local: datetime) -> bool:
    """The local time of a scheduled announcement is within the day."""

    return SCHEDULE_FROM <= moment_local.time() <= SCHEDULE_TO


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


#: Contacts a model must not see and a translation must not change.
_TEXT_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
#: Seven digits and up with separators: a city number "123-45-67" too.
_TEXT_PHONE = re.compile(r"(?<!\d)\+?\d[\d\s()-]{5,}\d(?!\d)")
_MARK = re.compile(r"⟦(\d+)⟧")


def protect_marks(text: str) -> tuple[str, dict[str, str]]:
    """Replace every address, `@name`, e-mail and phone with `⟦n⟧`.

    The model translating an announcement gets the placeholders, never the
    contacts (section 10.2 of the TZ), and the translation gets back exactly
    the addresses of the Russian text: a link cannot be "translated" away.
    """

    # A literal bracket of ours in the source would be read back as a mark.
    text = text.replace("⟦", "[").replace("⟧", "]")
    marks: dict[str, str] = {}

    def keep(match: re.Match[str]) -> str:
        value = match.group(0)
        tail = ""
        while value and value[-1] in ".,;:!?)»\"'":
            tail = value[-1] + tail
            value = value[:-1]
        key = f"⟦{len(marks) + 1}⟧"
        marks[key] = value
        return key + tail

    for pattern in (_TEXT_EMAIL, _TEXT_URL, _TEXT_DOMAIN, _TEXT_MENTION, _TEXT_PHONE):
        text = pattern.sub(keep, text)
    return text, marks


def restore_marks(text: str, marks: dict[str, str]) -> str:
    """Put the protected values back; an unknown placeholder is dropped."""

    return _MARK.sub(lambda match: marks.get(match.group(0), ""), text)


def contact_marks(text: str) -> frozenset[str]:
    """Every address, `@name`, e-mail and phone in the text, as protected.

    A translation must carry the same set: a link lost in the Uzbek text sends
    those families nowhere, one added sends them where the Russian never did.
    """

    return frozenset(value.lower() for value in protect_marks(text)[1].values())
