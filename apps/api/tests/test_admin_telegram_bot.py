"""The Telegram bot's token in the cabinet (ADR-0096).

Consumers: the cabinet (`/admin/integrations/telegram`), the bot process
(`/auth/bot/credentials`, `apps/bot/src/bot/credentials.py`) and the uptime
monitor (`/health/bot`, `infra/scripts/uptime_check.py`).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import httpx
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import select

from api.services import telegram_bot as service
from api.services import telegram_initdata
from core import telegram_bot
from core.config import get_settings
from core.models import AppSetting, AuditLog
from core.models.enums import UserRole
from core.repositories import patients as patients_repo

URL = "/api/v1/admin/integrations/telegram"
CREDENTIALS_URL = "/api/v1/auth/bot/credentials"
HEALTH_URL = "/api/v1/health/bot"

TOKEN = "123456789:" + "A" * 35
OTHER = "987654321:" + "B" * 35
MONITOR = "m" * 40


@pytest_asyncio.fixture
async def admin(make_user):
    return await make_user(UserRole.ADMIN)


@pytest.fixture
def telegram(monkeypatch):
    """Telegram on a mock transport: knows `TOKEN` and `OTHER`, nothing else."""

    known = {TOKEN: ("ketocare_new_bot", 123456789), OTHER: ("ketocare_demo_bot", 987654321)}
    state = {"down": False, "calls": []}

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"].append(request.url.path)
        if state["down"]:
            raise httpx.ConnectError("down")
        _, token, method = request.url.path.split("/", 2)
        token = token.removeprefix("bot")
        if token not in known:
            return httpx.Response(401, json={"ok": False, "error_code": 401})
        username, bot_id = known[token]
        if method == "getMe":
            result = {"id": bot_id, "is_bot": True, "username": username}
        else:
            result = {"url": "", "pending_update_count": 3}
        return httpx.Response(200, json={"ok": True, "result": result})

    monkeypatch.setattr(
        service,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return state


@pytest.fixture
def no_env_bot(monkeypatch):
    monkeypatch.setattr(get_settings(), "bot_token", "")
    monkeypatch.setattr(get_settings(), "bot_username", "")


def bot_headers() -> dict[str, str]:
    token = get_settings().bot_api_token
    assert token, "BOT_API_TOKEN не задан: канал бота выключен, проверять нечего."
    return {"X-Bot-Token": token}


class TestAccess:
    @pytest.mark.parametrize("role", [UserRole.DOCTOR, UserRole.DIETITIAN, UserRole.PARENT])
    async def test_only_the_administrator(self, client, make_user, auth_headers, role, telegram):
        headers = auth_headers(await make_user(role))

        assert (await client.get(URL, headers=headers)).status_code == 403
        assert (await client.put(URL, json={"token": TOKEN}, headers=headers)).status_code == 403
        assert (await client.delete(URL, headers=headers)).status_code == 403
        assert telegram["calls"] == []

    async def test_anonymous_is_refused(self, client):
        assert (await client.get(URL)).status_code == 401


class TestReplace:
    async def test_a_known_token_is_stored_encrypted_and_names_the_bot(
        self, client, admin, auth_headers, telegram, session, no_env_bot
    ):
        response = await client.put(URL, json={"token": f"  {TOKEN} "}, headers=auth_headers(admin))

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["source"] == "admin"
        assert body["username"] == "ketocare_new_bot"
        assert body["stored"] is True
        assert body["hint"] == "…AAAA"
        assert body["updated_by_name"] == admin.full_name
        assert TOKEN not in response.text
        row = await session.get(AppSetting, telegram_bot.KEY)
        assert row is not None and TOKEN not in json.dumps(row.value)

    async def test_the_journal_keeps_the_name_not_the_token(
        self, client, admin, auth_headers, telegram, session
    ):
        headers = auth_headers(admin)
        await client.put(URL, json={"token": TOKEN}, headers=headers)
        await client.put(URL, json={"token": OTHER}, headers=headers)

        entries = (
            await session.scalars(
                select(AuditLog)
                .where(AuditLog.action == "telegram_bot_replaced")
                .order_by(AuditLog.created_at)
            )
        ).all()
        assert len(entries) == 2
        assert entries[1].before["username"] == "ketocare_new_bot"
        assert entries[1].after["username"] == "ketocare_demo_bot"
        assert TOKEN not in json.dumps([e.before for e in entries] + [e.after for e in entries])

    @pytest.mark.parametrize("token", ["", "abc", "123:short", f"{TOKEN} extra", "bot" + TOKEN])
    async def test_not_a_token_is_refused_without_asking_telegram(
        self, client, admin, auth_headers, telegram, token
    ):
        response = await client.put(URL, json={"token": token}, headers=auth_headers(admin))

        assert response.status_code == 422
        assert telegram["calls"] == []

    async def test_a_token_telegram_does_not_know_is_refused(
        self, client, admin, auth_headers, telegram, session
    ):
        unknown = "555555555:" + "C" * 35
        response = await client.put(URL, json={"token": unknown}, headers=auth_headers(admin))

        assert response.status_code == 422
        assert response.json()["error"]["details"] == {"field": "token"}
        assert await session.get(AppSetting, telegram_bot.KEY) is None

    async def test_telegram_down_saves_nothing(
        self, client, admin, auth_headers, telegram, session
    ):
        telegram["down"] = True
        response = await client.put(URL, json={"token": TOKEN}, headers=auth_headers(admin))

        assert response.status_code == 409
        assert response.json()["error"]["details"] == {"reason": "telegram_unavailable"}
        assert await session.get(AppSetting, telegram_bot.KEY) is None


class TestRemove:
    async def test_removing_falls_back_to_the_environment(
        self, client, admin, auth_headers, telegram, monkeypatch
    ):
        monkeypatch.setattr(get_settings(), "bot_token", OTHER)
        monkeypatch.setattr(get_settings(), "bot_username", "@env_bot")
        headers = auth_headers(admin)
        await client.put(URL, json={"token": TOKEN}, headers=headers)

        response = await client.delete(URL, headers=headers)

        assert response.status_code == 200
        body = response.json()
        assert body["source"] == "env"
        assert body["username"] == "env_bot"
        assert body["stored"] is False
        assert body["env_configured"] is True

    async def test_nothing_to_remove(self, client, admin, auth_headers):
        assert (await client.delete(URL, headers=auth_headers(admin))).status_code == 404

    async def test_no_bot_anywhere(self, client, admin, auth_headers, no_env_bot):
        body = (await client.get(URL, headers=auth_headers(admin))).json()

        assert body["source"] is None
        assert body["username"] is None
        assert body["env_configured"] is False


class TestBotCredentials:
    """The bot process asks here for the token it polls with."""

    async def test_the_bot_gets_the_cabinet_token(
        self, client, admin, auth_headers, telegram, no_env_bot
    ):
        await client.put(URL, json={"token": TOKEN}, headers=auth_headers(admin))

        response = await client.get(CREDENTIALS_URL, headers=bot_headers())

        assert response.status_code == 200
        assert response.json() == {
            "token": TOKEN,
            "username": "ketocare_new_bot",
            "source": "admin",
        }

    async def test_no_bot_is_an_empty_answer(self, client, no_env_bot):
        response = await client.get(CREDENTIALS_URL, headers=bot_headers())

        assert response.json() == {"token": None, "username": None, "source": None}

    async def test_without_the_service_token_nothing(self, client):
        assert (await client.get(CREDENTIALS_URL)).status_code == 401
        assert (
            await client.get(CREDENTIALS_URL, headers={"X-Bot-Token": "wrong"})
        ).status_code == 401

    @pytest.mark.parametrize("header", ["X-Forwarded-For", "X-Real-IP", "Forwarded"])
    async def test_never_through_the_proxy(self, client, header):
        """nginx sets these on everything from outside; a leaked service token
        alone must not hand out the Telegram token."""

        response = await client.get(
            CREDENTIALS_URL, headers={**bot_headers(), header: "203.0.113.7"}
        )

        assert response.status_code == 404

    async def test_not_in_the_public_schema(self, client):
        paths = (await client.get("/api/v1/openapi.json")).json()["paths"]
        assert CREDENTIALS_URL.removeprefix("/api/v1") not in paths
        assert "/api/v1/auth/bot/credentials" not in paths


class TestConsumers:
    async def test_links_in_access_codes_name_the_cabinet_bot(
        self, client, session, admin, auth_headers, telegram, make_user, make_patient, monkeypatch
    ):
        monkeypatch.setattr(get_settings(), "bot_username", "old_env_bot")
        await client.put(URL, json={"token": TOKEN}, headers=auth_headers(admin))
        doctor = await make_user(UserRole.DOCTOR)
        patient = await make_patient()
        await patients_repo.link_doctor(session, doctor_id=doctor.id, patient_id=patient.id)

        issued = await client.post(
            f"/api/v1/patients/{patient.id}/access-codes", headers=auth_headers(doctor)
        )

        assert issued.status_code == 201, issued.text
        assert issued.json()["deep_link"].startswith("https://t.me/ketocare_new_bot?start=")

    async def test_mini_app_launch_is_checked_with_the_cabinet_token(
        self, client, admin, auth_headers, telegram, monkeypatch, telegram_key
    ):
        """A launch signed by the cabinet bot passes the signature check (and
        then meets «not linked»); one signed by the old token does not."""

        monkeypatch.setattr(get_settings(), "bot_token", OTHER)
        await client.put(URL, json={"token": TOKEN}, headers=auth_headers(admin))

        signed_new = await client.post(
            "/api/v1/auth/telegram-init",
            json={"init_data": _init_data(TOKEN, signer=(123456789, telegram_key))},
        )
        signed_old = await client.post(
            "/api/v1/auth/telegram-init", json={"init_data": _init_data(OTHER)}
        )

        assert signed_old.status_code == 401
        assert signed_new.status_code != 401, signed_new.text

    async def test_the_administrator_cannot_sign_a_launch_with_the_token(
        self, client, admin, auth_headers, telegram, telegram_key
    ):
        """The administrator typed the token and could compute its HMAC for any
        parent. A cabinet bot's launch must carry Telegram's own signature."""

        await client.put(URL, json={"token": TOKEN}, headers=auth_headers(admin))
        forger = Ed25519PrivateKey.generate()

        hmac_only = await client.post(
            "/api/v1/auth/telegram-init", json={"init_data": _init_data(TOKEN)}
        )
        forged = await client.post(
            "/api/v1/auth/telegram-init",
            json={"init_data": _init_data(TOKEN, signer=(123456789, forger))},
        )
        other_bot = await client.post(
            "/api/v1/auth/telegram-init",
            json={"init_data": _init_data(TOKEN, signer=(987654321, telegram_key))},
        )

        assert hmac_only.status_code == 401
        assert forged.status_code == 401
        assert other_bot.status_code == 401


@pytest.fixture
def telegram_key(monkeypatch):
    """Telegram's signing key, replaced by one the test holds."""

    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    monkeypatch.setattr(telegram_initdata, "TELEGRAM_PUBLIC_KEY", public)
    return key


def _init_data(token: str, *, signer: tuple[int, Ed25519PrivateKey] | None = None) -> str:
    """Mini App launch data signed as Telegram signs it: HMAC by the token and,
    with `signer`, Ed25519 by Telegram's key for that bot id."""

    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAE",
        "user": json.dumps({"id": 777000111, "first_name": "Test"}),
    }
    if signer is not None:
        bot_id, key = signer
        pairs = "\n".join(f"{name}={fields[name]}" for name in sorted(fields))
        signature = key.sign(f"{bot_id}:WebAppData\n{pairs}".encode())
        fields["signature"] = base64.urlsafe_b64encode(signature).decode().rstrip("=")
    check = "\n".join(f"{name}={fields[name]}" for name in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class TestMonitor:
    @pytest.fixture(autouse=True)
    def _monitor(self, monkeypatch):
        monkeypatch.setattr(get_settings(), "monitor_token", MONITOR)

    async def test_reports_the_bot_in_effect(self, client, admin, auth_headers, telegram):
        await client.put(URL, json={"token": TOKEN}, headers=auth_headers(admin))

        response = await client.get(HEALTH_URL, headers={"X-Monitor-Token": MONITOR})

        assert response.status_code == 200
        assert response.json() == {
            "configured": True,
            "source": "admin",
            "token_valid": True,
            "username": "ketocare_new_bot",
            "webhook_set": False,
            "pending_updates": 3,
            "error": None,
        }
        assert TOKEN not in response.text

    async def test_no_bot(self, client, no_env_bot):
        response = await client.get(HEALTH_URL, headers={"X-Monitor-Token": MONITOR})

        assert response.json()["configured"] is False

    async def test_telegram_down_is_named_not_quoted(self, client, monkeypatch, telegram):
        monkeypatch.setattr(get_settings(), "bot_token", TOKEN)
        telegram["down"] = True

        body = (await client.get(HEALTH_URL, headers={"X-Monitor-Token": MONITOR})).json()

        assert body["error"] == "ConnectError"
        assert TOKEN not in json.dumps(body)

    async def test_without_the_monitor_token_nothing(self, client):
        assert (await client.get(HEALTH_URL)).status_code == 401
