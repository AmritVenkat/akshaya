"""Phone chat: pairing, privacy, cards. No network: the Bot API is an httpx.MockTransport."""

import asyncio
import json

import httpx
import pytest

from amrit import actions, config, telegram
from amrit.daemon import Daemon
from amrit.keys import KeyStore
from amrit.redact import redact
from tests.fakes import DictBackend
from tests.test_daemon import FakeModel

TOKEN = "123456789:" + "Zz" * 17 + "q"   # made up
ME, STRANGER = 1001, 2002


class FakeApi:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.fail = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if self.fail:
            raise httpx.ConnectError(f"cannot reach {request.url}", request=request)
        self.calls.append((method, json.loads(request.content)))
        result = self.updates if method == "getUpdates" else {}
        return httpx.Response(200, json={"ok": True, "result": result})

    def texts(self, chat: int = ME) -> list[str]:
        return [p["text"] for m, p in self.calls if m == "sendMessage" and p["chat_id"] == chat]

    def of(self, method: str) -> list[dict]:
        return [p for m, p in self.calls if m == method]


def run(fn, paired=True):
    async def main():
        config.ensure_home()
        api = FakeApi()
        keys = KeyStore(config.db_path(), DictBackend())
        keys.add("telegram", "main", TOKEN)
        d = Daemon(config.load(), clients={"ollama": FakeModel()}, keys=keys,
                   telegram_http=httpx.AsyncClient(transport=httpx.MockTransport(api.handler)))
        assert d.setup_telegram()   # no start(): the tests drive the updates themselves
        if paired:
            d.telegram.state["chat_id"] = ME
        try:
            await fn(d, d.telegram, api)
        finally:
            await d.close()

    asyncio.run(main())


def message(text, chat=ME, kind="private", uid=1):
    return {"update_id": uid, "message": {"chat": {"id": chat, "type": kind}, "text": text}}


def tap(data, chat=ME):
    return {"update_id": 9, "callback_query": {
        "id": "cb1", "data": data, "from": {"id": chat},
        "message": {"message_id": 5, "chat": {"id": chat}}}}


def test_token_is_redacted():
    for text in (TOKEN, f"https://api.telegram.org/bot{TOKEN}/getUpdates",
                 "999999:" + "a" * 35):
        assert "[REDACTED" in redact(text) and "a" * 35 not in redact(text) and TOKEN not in redact(text)


def test_pairing_success():
    async def fn(d, tg, api):
        code = tg.new_code()
        await tg.handle(message(f"/pair {code}", kind="group"))
        assert tg.chat_id is None and not api.calls
        await tg.handle(message(f"/pair {code}"))
        assert tg.chat_id == ME and telegram.load_state()["chat_id"] == ME
        assert api.texts()[0].startswith("Paired")
        await tg.handle(message(f"/pair {code}", chat=STRANGER))   # a code works once
        assert tg.chat_id == ME and api.texts(STRANGER) == ["This bot is private."]
        tg.unpair()
        assert "chat_id" not in telegram.load_state()

    run(fn, paired=False)


def test_pairing_wrong_code_expiry_and_five_tries(monkeypatch):
    async def fn(d, tg, api):
        code = tg.new_code()
        wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
        for _ in range(5):
            await tg.handle(message(f"/pair {wrong}"))
        assert api.texts()[:4] == ["Wrong code."] * 4
        assert api.texts()[4].startswith("Too many")
        await tg.handle(message(f"/pair {code}"))
        assert tg.chat_id is None

        code = tg.new_code()
        later = telegram.time.time() + telegram.CODE_TTL_S + 1
        monkeypatch.setattr(telegram.time, "time", lambda: later)
        await tg.handle(message(f"/pair {code}"))
        assert tg.chat_id is None

    run(fn, paired=False)


def test_non_paired_chat_is_ignored():
    async def fn(d, tg, api):
        for text in ("hello", "/inbox", "again"):
            await tg.handle(message(text, chat=STRANGER))
        assert api.texts(STRANGER) == ["This bot is private."]
        assert [m for m, _ in api.calls] == ["sendMessage"]
        assert not d.log.query(type="user_input")

    run(fn)


def test_message_gets_answer_and_new_resets():
    async def fn(d, tg, api):
        await tg.handle(message("hi"))
        assert api.texts() == ["hello there"]
        ev = d.log.query(type="user_input")[-1]
        assert ev["trigger"] == "phone"
        from amrit.humanize import humanize

        assert humanize(ev) == "Phone: hi"
        assert len(tg.history) == 2
        await tg.handle(message("/new"))
        assert tg.history == []

    run(fn)


def test_commands():
    async def fn(d, tg, api):
        for text in ("/help", "/status", "/inbox", "/today", "/focus 30", "/stop", "/focus x"):
            await tg.handle(message(text))
        got = api.texts()
        assert "Local-only: off" in got[1] and got[2] == "Nothing waiting for you."
        assert got[4].startswith("Focus on for 30") and got[5] == "Timer stopped."
        assert got[6].startswith("Use /focus") and d.timer is None

    run(fn)


def test_private_reply_is_not_sent():
    async def fn(d, tg, api):
        await tg.handle(message("local: what is in my notes"))
        assert api.texts() == [telegram.PRIVATE_NOTICE]
        assert not any("hello there" in json.dumps(p) for _, p in api.calls)
        assert tg.history == []

    run(fn)


def test_sensitive_reply_is_not_sent():
    async def fn(d, tg, api):
        async def chat(messages, trigger, send, task="chat"):
            await send({"type": "done", "text": "C:/secret/plan.pdf", "sensitive": True})

        d.agent.chat = chat
        await tg.handle(message("where is my plan"))
        assert api.texts() == [telegram.PRIVATE_NOTICE]

    run(fn)


def test_card_push_and_callback(monkeypatch):
    done = []

    async def fake_execute(card, home, emit, idea):
        done.append(card["id"])
        return "done", "ok"

    monkeypatch.setattr(actions, "execute", fake_execute)

    async def fn(d, tg, api):
        cid = d.approvals.add("task", "Buy milk", {"title": "Buy milk", "due": None, "notes": ""})
        for _ in range(100):   # pushed by the on_add hook
            if api.of("sendMessage"):
                break
            await asyncio.sleep(0.01)
        yes, no = api.of("sendMessage")[0]["reply_markup"]["inline_keyboard"][0]
        nonce = d.approvals.get(cid)["nonce"]
        assert yes["callback_data"] == f"y:{cid}:{nonce}" and no["text"].endswith("No")

        await tg.handle(tap(f"y:{cid}:wrongnonce12"))
        await tg.handle(tap(yes["callback_data"], chat=STRANGER))
        assert d.approvals.get(cid)["status"] == "pending" and not done

        await tg.handle(tap(yes["callback_data"]))
        assert d.approvals.get(cid)["status"] == "done" and done == [cid]
        assert api.of("answerCallbackQuery")[-1]["text"] == "Done"
        assert api.of("editMessageReplyMarkup")[-1]["reply_markup"] == {"inline_keyboard": []}

        await tg.handle(tap(yes["callback_data"]))
        assert done == [cid] and api.of("answerCallbackQuery")[-1]["text"] == "Already handled"

    run(fn)


def test_local_only_skips_polling_and_sending():
    async def fn(d, tg, api):
        d.router.set_privacy(True)
        loop = asyncio.create_task(d._telegram_loop())
        await asyncio.sleep(0.05)
        loop.cancel()
        await tg.handle(message("hi"))
        await tg.push_card(d.approvals.add("task", "x", {"title": "x"}))
        with pytest.raises(telegram.TelegramError):
            await tg.say("nope")
        assert api.calls == []

    run(fn)


def test_poll_advances_offset():
    async def fn(d, tg, api):
        api.updates = [message("/help", uid=41)]
        assert await tg.poll_once() == 1
        assert telegram.load_state()["offset"] == 42
        await asyncio.gather(*list(d._tasks))
        assert api.texts()

    run(fn)


def test_token_never_in_errors_or_events(caplog):
    async def fn(d, tg, api):
        caplog.set_level("DEBUG")
        await tg.say("hi")
        api.fail = True
        with pytest.raises(telegram.TelegramError) as e:
            await tg.bot.get_updates(0)
        assert TOKEN not in str(e.value) and "http" not in str(e.value)
        assert e.value.__cause__ is None and e.value.__suppress_context__
        await tg.handle(message("/help"))
        assert TOKEN not in json.dumps(d.log.query(limit=100))
        assert TOKEN not in caplog.text

    run(fn)
